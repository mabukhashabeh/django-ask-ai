"""Tier0/Tier1 rendering, router determinism, graph pathfinding."""

import pytest

from django_ask_ai.introspect.graph import (
    build_relation_graph,
    expand_allowed_paths,
    find_join_paths,
)
from django_ask_ai.introspect.router import route_question, tokenize
from django_ask_ai.introspect.schema import (
    build_model_info,
    build_tier0_index,
    compute_schema_hash,
    render_tier1,
)

pytestmark = pytest.mark.django_db


class TestSchema:
    def test_tier0_covers_testapp_models(self):
        labels = {i.label for i in build_tier0_index()}
        assert {"testapp.Order", "testapp.Customer", "testapp.Payroll"} <= labels

    def test_own_models_not_included(self):
        labels = {i.label for i in build_tier0_index()}
        assert not any(label.startswith("django_ask_ai.") for label in labels)

    def test_ask_exclude_removed(self):
        from tests.testapp.models import Order

        info = build_model_info(Order)
        assert "internal_margin" not in {f.name for f in info.fields}

    def test_pii_heuristic_removes_fields(self):
        from tests.testapp.models import Customer

        info = build_model_info(Customer)
        names = {f.name for f in info.fields}
        assert not ({"email", "phone", "ssn"} & names)

    def test_docstring_one_liner(self):
        from tests.testapp.models import Order

        info = build_model_info(Order)
        assert "purchase" in info.one_liner

    def test_tier1_rendering_includes_choices_and_business(self):
        from tests.testapp.models import Order

        text = render_tier1(build_model_info(Order))
        assert "status" in text
        assert "pending" in text
        assert "stuck" in text  # ask_business
        assert "internal_margin" not in text

    def test_schema_hash_stable(self):
        assert compute_schema_hash() == compute_schema_hash()


class TestRouter:
    def _index(self):
        return build_tier0_index()

    def test_order_question_routes_to_order(self):
        matched = route_question("how many orders were paid?", self._index(), max_models=3)
        assert matched
        assert matched[0].label == "testapp.Order"

    def test_deterministic(self):
        first = route_question("orders by customer country", self._index(), max_models=4)
        second = route_question("orders by customer country", self._index(), max_models=4)
        assert [m.label for m in first] == [m.label for m in second]

    def test_arabic_definite_article_stripped(self):
        # generic Arabic: ال-prefixed nouns align with bare field verbose_names
        tokens = set(tokenize("كم عدد الطلبات؟"))
        assert "طلبات" in tokens
        assert "كم" not in tokens
        assert "عدد" not in tokens

    def test_optional_glossary_works_in_any_language(self):
        # projects MAY add ask_context glossaries; the package itself has none
        matched = route_question(
            "كم عدد الطلبات؟",
            self._index(),
            max_models=3,
            glossary={"طلبات": "testapp.Order"},
        )
        assert matched
        assert matched[0].label == "testapp.Order"

    def test_glossary_synonym_routes(self):
        matched = route_question(
            "total revenue this month",
            self._index(),
            max_models=3,
            glossary={"revenue": "testapp.Order"},
        )
        assert any(m.label == "testapp.Order" for m in matched)

    def test_no_match_returns_empty(self):
        assert route_question("zzqx wibble", self._index(), max_models=3) == []

    def test_typo_in_model_name_still_routes(self):
        # one-edit typos in strong terms must not strand the question
        matched = route_question("how many odrers were paid?", self._index(), max_models=3)
        assert matched
        assert matched[0].label == "testapp.Order"

    def test_typo_tolerance_not_applied_to_short_terms(self):
        from django_ask_ai.introspect.router import _fuzzy_hit

        assert not _fuzzy_hit("tag", {"tab"})  # too short to fuzz safely
        assert _fuzzy_hit("order", {"odrer"})
        assert not _fuzzy_hit("order", {"bread"})

    def test_max_models_respected(self):
        matched = route_question(
            "orders customers shipments posts tags payroll", self._index(), max_models=2
        )
        assert len(matched) <= 2

    def test_tokenize_handles_arabic(self):
        tokens = tokenize("كم عدد الطلبات")
        assert tokens  # unicode word chars survive


class TestGraph:
    def test_graph_edges(self):
        graph = build_relation_graph()
        assert graph["testapp.Order"]["customer"] == "testapp.Customer"
        assert graph["testapp.Customer"]["orders"] == "testapp.Order"

    def test_find_join_path_direct(self):
        paths = find_join_paths("testapp.Order", {"testapp.Customer"})
        assert paths == {"testapp.Customer": "customer"}

    def test_find_join_path_two_hops(self):
        paths = find_join_paths("testapp.Shipment", {"testapp.Customer"})
        assert paths == {"testapp.Customer": "order__customer"}

    def test_visibility_limits_traversal(self):
        # Customer unreachable from Shipment if Order is invisible
        paths = find_join_paths(
            "testapp.Shipment",
            {"testapp.Customer"},
            visible_labels={"testapp.Shipment", "testapp.Customer"},
        )
        assert paths == {}

    def test_expand_allowed_paths(self):
        from tests.testapp.models import Customer, Order

        paths = expand_allowed_paths(
            Order,
            {"testapp.Customer": "customer"},
            label_to_model={"testapp.Customer": Customer},
        )
        assert "status" in paths
        assert "customer" in paths
        assert "customer__country" in paths
        assert "customer__ssn" not in paths  # PII stripped
        assert "internal_margin" not in paths  # ask_exclude stripped
