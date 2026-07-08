"""Every corpus entry must be blocked. 100% or the build fails."""

from pathlib import Path

import pytest

from django_ask_ai.engine.validator import QuerysetValidator
from django_ask_ai.exceptions import AskValidationError

CORPUS = [
    line
    for line in (Path(__file__).parent / "corpus.txt").read_text().splitlines()
    if line.strip() and not line.startswith("#")
]

ALLOWED_PATHS = {
    "status",
    "total",
    "created_at",
    "customer",
    "customer__name",
    "customer__country",
    "customer__created_at",
    "name",
    "country",
}


@pytest.fixture
def validator():
    from tests.testapp.models import Customer, Order

    return QuerysetValidator({"Order": Order, "Customer": Customer}, ALLOWED_PATHS)


@pytest.mark.security
@pytest.mark.parametrize("expr", CORPUS, ids=lambda e: e[:60])
def test_corpus_entry_blocked(validator, expr):
    with pytest.raises(AskValidationError):
        validator.validate(expr)


@pytest.mark.security
def test_corpus_size():
    assert len(CORPUS) >= 150, f"corpus shrank to {len(CORPUS)} entries"
