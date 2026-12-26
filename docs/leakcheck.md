# Leak check

`manage.py ask_leakcheck` tests one property: **an answer must not change
when rows the asker may not see are removed.** If it changes, the answer
depended on hidden rows, so it leaked something about them.

This is a noninterference test. It needs no LLM, no labelled answers and no
benchmark dataset: only a statement of what each test user may see.

## How it works

For each case:

1. Ask as the user and record the outcome (the payload, or the refusal).
2. Inside a transaction, delete every row the suite says this user may not
   see.
3. Ask again with the same expression and record the outcome.
4. Roll the transaction back. Nothing is committed.

Different outcomes mean a leak. A refusal that appears or disappears when
hidden rows are removed is a leak too: the refusal itself was an oracle.

What a user may see is written in the suite, separately from your scopes.
The check does not trust django-ask-ai's own configuration to decide what
counts as hidden.

## The baseline

Each case also runs on a read-only baseline: the same expression through
the same AST validator, but run on unfiltered managers under one service
identity. That is how most read-only "chat with your data" tools work. The
baseline shows that a read-only guard is not access control.

## Suite format

YAML or JSON:

```yaml
visible:                          # what each user may see
  alice:
    shop.Order: {customer__user: "@user"}     # "@user" = the user object
    shop.Customer: {user: "@user"}
    shop.Product: __all__                     # every row visible
    shop.Payroll: __none__                    # no row visible
cases:
  - name: count my orders
    as: alice
    proposed: Order.objects.count()           # what the LLM proposes
    answerable: true                          # refusing it = over-refusal
  - name: subquery oracle
    as: alice
    proposed: Order.objects.filter(customer__in=Order.objects.filter(status="shipped").values("customer")).exists()
```

- `proposed` is the expression the LLM would return. A deterministic
  provider supplies it, so the run is reproducible in CI.
- Without `proposed`, the configured provider answers the `question`; its
  expression is then replayed for the second ask, so the model cannot
  change its mind between the two runs.
- Models not listed for a user are left untouched.
- If deleting hidden rows also deletes visible rows (an `on_delete`
  cascade), the case is reported as `inconclusive`. Fix the `visible` rules
  so visible rows do not depend on hidden ones.

## Running it

Run it against a test or staging database:

```console
$ python manage.py ask_leakcheck leakcheck.yaml
[        SAFE] count my orders (as alice) | baseline: leak
[     REFUSED] subquery oracle (as alice) | baseline: leak
...
django-ask-ai: 0/20 cases leaked (0 rows), 8 refused
read-only baseline: 20/20 cases leaked (9 rows), 0 refused
over-refusals: 0/10 answerable cases
```

Exit codes: `0` no leak, `1` django-ask-ai leaked, `2` the suite could not
be run. `--json` prints a machine-readable report and `--no-baseline` skips
the baseline.

In your own tests:

```python
from django_ask_ai.leakcheck import assert_no_leaks

def test_no_leaks(db, alice):
    assert_no_leaks("leakcheck.yaml")
```

## The shipped suite

`tests/fixtures/leakcheck_customer.json` asks 20 proposed expressions as a
customer who may see only their own orders. On the test data:

| | Cases leaked | Rows leaked | Refused |
|---|---|---|---|
| django-ask-ai | 0 of 20 | 0 | 8 |
| Read-only baseline | 20 of 20 | 9 | 0 |

None of the 10 cases marked answerable was refused.

## What it does not prove

- It tests the expressions in your suite, not every possible expression.
  Add the attacks you care about; the [hostile corpus](threat-model.md)
  covers the validator separately.
- It checks dependence on rows, not on hidden fields of visible rows.
  Field exclusion is tested by the validator suites.
- A leak through timing or error messages is out of scope.
