"""docs/threat-model.md must stay true: cited settings and tests must exist."""

import re
from pathlib import Path

from django_ask_ai.conf import DEFAULTS

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "docs" / "threat-model.md"
THREAT_IDS = [f"T{i}" for i in range(1, 10)]


def _text():
    return DOC.read_text(encoding="utf-8")


def _sections():
    """Threat id -> section body, split on '### T<n>' headings."""
    parts = re.split(r"^### (T\d+)\b", _text(), flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2]))


def test_doc_lists_threats_t1_to_t9():
    assert list(_sections()) == THREAT_IDS


def test_every_threat_has_mitigation_evidence_and_residual_risk():
    for threat, body in _sections().items():
        for label in ("**Threat**", "**Mitigation**", "**Evidence**", "**Residual risk**"):
            assert label in body, f"{threat} is missing {label}"


def test_cited_settings_exist():
    cited = set(re.findall(r'ASK_AI\["([A-Z_]+)"\]', _text()))
    assert cited, "the doc should cite the settings behind each mitigation"
    unknown = sorted(cited - set(DEFAULTS))
    assert not unknown, f"threat model cites unknown settings: {unknown}"


def test_cited_test_files_exist():
    cited = set(re.findall(r"`(tests/[\w/]+\.(?:py|txt))`", _text()))
    evidence = {}
    for threat, body in _sections().items():
        line = body.split("**Evidence**", 1)[1].split("\n- ")[0]
        evidence[threat] = re.findall(r"`(tests/[\w/]+\.py)`", line)
    assert all(evidence.values()), f"threats without an evidence test: {evidence}"
    missing = sorted(path for path in cited if not (ROOT / path).is_file())
    assert not missing, f"threat model cites missing files: {missing}"


def test_mkdocs_nav_lists_threat_model_after_security():
    nav = (ROOT / "mkdocs.yml").read_text(encoding="utf-8").splitlines()
    security = next(i for i, line in enumerate(nav) if "security-model.md" in line)
    assert "threat-model.md" in nav[security + 1]
