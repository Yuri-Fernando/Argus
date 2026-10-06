"""A queryable, versioned glossary for the MDM domain -- in code, not
only as the static Markdown `governance/data_catalog.md` /
`governance/lineage.md` already provide.

Those two files remain the right place for the Unity Catalog / Snowflake
*table* catalog (schemas, grants, lineage systems) -- this module is
narrower and complementary: the **business-term glossary** for the MDM
layer specifically (what is a "golden record", a "survivorship rule", a
"false merge"?), loaded from a versioned YAML file so it's diffable in
git history like everything else in this repo, and queryable from Python
(a dashboard page, an agent tool, a notebook) instead of only readable by
a human opening a `.md` file.

This directly supports the audit gap's "glossary/catalog ... avalie se
faz sentido um glossário ... consultável em código (não só markdown
estático)".
"""
from __future__ import annotations

from pathlib import Path

import yaml

GLOSSARY_PATH = Path(__file__).resolve().parent / "glossary.yaml"


def load_glossary(path: Path | None = None) -> dict[str, dict]:
    path = path or GLOSSARY_PATH
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return data.get("terms", {})


def lookup_term(term: str, *, path: Path | None = None) -> dict | None:
    """Case-insensitive exact lookup. Returns the term's
    `{definition, domain, related}` dict, or `None` if not found."""
    glossary = load_glossary(path)
    key = term.strip().lower()
    for name, entry in glossary.items():
        if name.lower() == key:
            return entry
    return None


def search_terms(query: str, *, path: Path | None = None) -> list[str]:
    """Substring search (case-insensitive) over term names and
    definitions; returns matching term names."""
    glossary = load_glossary(path)
    q = query.strip().lower()
    hits = []
    for name, entry in glossary.items():
        if q in name.lower() or q in str(entry.get("definition", "")).lower():
            hits.append(name)
    return sorted(hits)


def list_terms(*, domain: str | None = None, path: Path | None = None) -> list[str]:
    glossary = load_glossary(path)
    if domain is None:
        return sorted(glossary)
    return sorted(name for name, entry in glossary.items() if entry.get("domain") == domain)
