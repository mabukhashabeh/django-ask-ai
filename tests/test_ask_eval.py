"""ask_eval management command."""

from __future__ import annotations

from pathlib import Path

import pytest
from django.core.management import call_command

pytestmark = pytest.mark.django_db

SUITE = Path(__file__).parent / "fixtures" / "eval_suite.json"


def test_ask_eval_suite_passes(shop_data, capsys):
    with pytest.raises(SystemExit) as exc:
        call_command("ask_eval", str(SUITE))
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "PASS" in out or "passed" in out


def test_ask_eval_json_report(shop_data, capsys):
    with pytest.raises(SystemExit) as exc:
        call_command("ask_eval", str(SUITE), "--json")
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert '"failed": 0' in out or '"failed":0' in out
