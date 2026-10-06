"""Tests for `mdm/governance/catalog.py` against the real, checked-in
`glossary.yaml` -- not a mock fixture, the actual file other modules'
docstrings point readers at.
"""
from __future__ import annotations

from mdm.governance.catalog import list_terms, load_glossary, lookup_term, search_terms


def test_glossary_file_loads_and_is_non_empty():
    glossary = load_glossary()
    assert len(glossary) > 0
    assert "golden_record" in glossary


def test_lookup_term_is_case_insensitive():
    entry = lookup_term("GOLDEN_RECORD")
    assert entry is not None
    assert "master_customer_id" in entry["definition"]


def test_lookup_term_returns_none_for_unknown_term():
    assert lookup_term("not_a_real_term") is None


def test_every_term_has_domain_and_definition():
    glossary = load_glossary()
    for name, entry in glossary.items():
        assert entry.get("domain"), f"{name} missing domain"
        assert entry.get("definition"), f"{name} missing definition"


def test_every_related_term_reference_resolves():
    """Catches a typo'd cross-reference (e.g. `related: [golde_record]`)
    before it ships -- every name under `related:` must itself be a real
    glossary entry."""
    glossary = load_glossary()
    for name, entry in glossary.items():
        for related in entry.get("related", []):
            assert related in glossary, f"{name} references unknown related term {related!r}"


def test_search_terms_finds_match_confidence_via_definition_text():
    hits = search_terms("weakest")
    assert "match_confidence" in hits


def test_list_terms_filters_by_domain():
    governance_terms = list_terms(domain="governance")
    assert "data_steward" in governance_terms
    assert "golden_record" not in governance_terms  # that one is domain: mdm
