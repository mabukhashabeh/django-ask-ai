"""Metadata answers must come from host introspection, not LLM invention."""

from django_ask_ai.engine.metadata import render_schema_facts


def _order_payload():
    return {
        "model": "shop.Order",
        "verbose_name": "order",
        "about": "A customer purchase.",
        "fields": [
            {
                "name": "status",
                "verbose_name": "الحالة",
                "type": "CharField",
                "help": "Lifecycle state",
                "related_model": None,
                "choices": [
                    {"value": "paid", "label": "Paid"},
                    {"value": "draft", "label": "Draft"},
                ],
            },
            {
                "name": "total",
                "verbose_name": "total",
                "type": "DecimalField",
                "help": "",
                "related_model": None,
                "choices": [],
            },
        ],
    }


def test_schema_facts_include_fields_and_choices():
    text = render_schema_facts(_order_payload())
    assert "shop.Order" in text
    assert "A customer purchase." in text
    assert "status" in text
    assert "paid=Paid" in text
    assert "draft=Draft" in text
    assert "debt" not in text.lower()


def test_schema_facts_focus_choices_for_status_question():
    text = render_schema_facts(
        _order_payload(),
        question="ما هي الحالات التي يمكن للطلب ان يكون عليها",
    )
    assert "Allowed values for الحالة" in text or "status" in text
    assert "paid: Paid" in text or "paid=Paid" in text
    assert "total" not in text  # full dump avoided
    assert "Fields (" not in text


def test_schema_facts_empty_about_omitted():
    text = render_schema_facts({"model": "shop.Order", "fields": []})
    assert "About:" not in text
