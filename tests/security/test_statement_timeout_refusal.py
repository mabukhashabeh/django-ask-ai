"""A query stopped by the statement timeout becomes an audited refusal.

``ASK_AI["STATEMENT_TIMEOUT_MS"]`` makes PostgreSQL (``SET LOCAL
statement_timeout``) or MySQL (``max_execution_time``) cancel a slow query.
The database then raises ``OperationalError``, which is not an ``AskError``:
it escaped ``ask()`` as an unhandled exception, with no ``AskLog`` row and no
``error_class``. It is now ``AskQueryTimeoutError``, so the pipeline audits it
and the user gets a plain message. Other database errors are not touched.

The suite runs on SQLite, which has no statement timeout, so the tests raise
the same exception the database drivers raise.
"""

from contextlib import contextmanager

import pytest
from django.db import OperationalError, connection

from django_ask_ai.engine.guardrails import is_statement_timeout, statement_timeout
from django_ask_ai.exceptions import AskError, AskQueryTimeoutError
from django_ask_ai.models import AskLog
from django_ask_ai.testing import mock_llm

pytestmark = [pytest.mark.security, pytest.mark.django_db]

QUESTION = "how many of my orders are paid?"
EXPR = 'Order.objects.filter(status="paid").count()'


class _PgQueryCanceled(Exception):
    """Stands in for psycopg2/psycopg QueryCanceled (SQLSTATE 57014)."""

    pgcode = "57014"
    sqlstate = "57014"


def _pg_timeout() -> OperationalError:
    try:
        raise _PgQueryCanceled("canceling statement due to statement timeout")
    except _PgQueryCanceled as cause:
        err = OperationalError("canceling statement due to statement timeout")
        err.__cause__ = cause
        return err


def _mysql_timeout() -> OperationalError:
    return OperationalError(
        3024,
        "Query execution was interrupted, maximum statement execution time exceeded",
    )


@contextmanager
def _orders_select_raises(error: Exception):
    """Make every SELECT on the orders table fail like a cancelled query."""

    def wrapper(execute, sql, params, many, context):
        if sql.lstrip().upper().startswith("SELECT") and "testapp_order" in sql:
            raise error
        return execute(sql, params, many, context)

    with connection.execute_wrapper(wrapper):
        yield


def test_postgres_timeout_is_recognised():
    assert is_statement_timeout(_pg_timeout())


def test_mysql_timeout_is_recognised():
    assert is_statement_timeout(_mysql_timeout())


def test_other_operational_errors_are_not_timeouts():
    assert not is_statement_timeout(OperationalError("database is locked"))
    assert not is_statement_timeout(
        OperationalError(2006, "MySQL server has gone away")
    )
    assert not is_statement_timeout(
        ValueError("canceling statement due to statement timeout")
    )


def test_statement_timeout_block_converts_the_timeout():
    with pytest.raises(AskQueryTimeoutError) as exc, statement_timeout():
        raise _pg_timeout()
    assert isinstance(exc.value, AskError)
    assert isinstance(exc.value.__cause__, OperationalError)


def test_statement_timeout_block_leaves_other_errors_alone():
    with pytest.raises(OperationalError), statement_timeout():
        raise OperationalError("database is locked")


def test_user_message_is_plain_and_names_the_limit(settings):
    settings.ASK_AI = {**settings.ASK_AI, "STATEMENT_TIMEOUT_MS": 2500}
    from django_ask_ai.conf import ask_settings

    ask_settings.reload()
    with pytest.raises(AskQueryTimeoutError) as exc, statement_timeout():
        raise _pg_timeout()
    message = exc.value.user_message
    assert "2.5 seconds" in message
    assert "57014" not in message
    assert "OperationalError" not in message


@pytest.mark.parametrize(
    "error", [_pg_timeout(), _mysql_timeout()], ids=["postgres", "mysql"]
)
def test_ask_refuses_and_audits_a_timed_out_query(error, customer_user, shop_data):
    from tests.testapp.models import Order

    with mock_llm(returns={"type": "queryset_expr", "value": EXPR}):
        with _orders_select_raises(error):
            result = Order.objects.ask(QUESTION, user=customer_user)
    assert result.blocked
    assert "too long" in result.answer
    log = AskLog.objects.get(pk=result.audit_id)
    assert log.blocked
    assert log.error_class == "AskQueryTimeoutError"


def test_timeout_is_not_sent_back_for_a_repair_round(customer_user, shop_data):
    from tests.testapp.models import Order

    # a second LLM answer is available; a timeout must not use it
    with (
        mock_llm(
            returns=[
                {"type": "queryset_expr", "value": EXPR},
                {"type": "queryset_expr", "value": "Order.objects.count()"},
            ]
        ) as provider,
        _orders_select_raises(_pg_timeout()),
    ):
        result = Order.objects.ask(QUESTION, user=customer_user)
    assert result.blocked
    assert provider._calls == 1


def test_non_timeout_database_error_still_propagates(customer_user, shop_data):
    from tests.testapp.models import Order

    with mock_llm(returns={"type": "queryset_expr", "value": EXPR}):
        with _orders_select_raises(OperationalError("database is locked")):
            with pytest.raises(OperationalError):
                Order.objects.ask(QUESTION, user=customer_user)
