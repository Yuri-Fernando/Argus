"""`PromptRegistry` — a versioned, file-backed store of prompt templates with rollback.

Design mirrors `agents/recommendation/approval_queue.py`'s "small, auditable state machine over
a simple persisted store" shape (that one in-memory + a queue abstraction, this one a YAML file
+ an append-only version history) rather than reaching for a database — this platform's number of
distinct prompts is small (a handful today), and the whole point is human-readable, diffable,
git-trackable history, which a YAML file gives for free.

Storage format (`prompts.yaml`):

    prompts:
      <prompt_id>:
        current_version: <int>
        versions:
          - version: <int>
            text: <str>
            created_at: <ISO-8601 str>
            change_note: <str>
          ...

`current_version` is a pointer, never a destructive truncation — `rollback()` only moves the
pointer backward; every version a prompt ever had stays in `versions`, so "what did we roll back
from, and why" is always answerable later.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

DEFAULT_REGISTRY_PATH = Path(__file__).parent / "prompts.yaml"


class PromptNotFoundError(KeyError):
    """Raised when a `prompt_id` (or a specific `version` of it) doesn't exist in the registry."""


@dataclass(frozen=True)
class PromptVersion:
    """One immutable, persisted version of a prompt."""

    prompt_id: str
    version: int
    text: str
    created_at: str
    change_note: str


class PromptRegistry:
    """Versioned prompt store backed by a single YAML file.

    Not thread-safe across processes (no file locking) — fine for this platform's current use
    (single-process local dev / CI eval gate), same scope limitation `approval_queue.py`'s
    in-memory `get_queue()` singleton already accepts. A `threading.Lock` guards against
    same-process concurrent writers (e.g. two agents registering prompts in parallel threads).
    """

    def __init__(self, path: str | Path = DEFAULT_REGISTRY_PATH) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"prompts": {}}
        with open(self.path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        data.setdefault("prompts", {})
        return data

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            yaml.safe_dump(self._data, f, sort_keys=False, allow_unicode=True)

    def _versions_entry(self, prompt_id: str) -> dict[str, Any] | None:
        return self._data["prompts"].get(prompt_id)

    def register(self, prompt_id: str, text: str, *, change_note: str = "") -> PromptVersion:
        """Append a new version of `prompt_id` and make it current. Creates the prompt if it
        doesn't exist yet (its first version is always version 1)."""
        with self._lock:
            entry = self._data["prompts"].setdefault(prompt_id, {"current_version": 0, "versions": []})
            next_version = len(entry["versions"]) + 1
            record = {
                "version": next_version,
                "text": text,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "change_note": change_note,
            }
            entry["versions"].append(record)
            entry["current_version"] = next_version
            self._save()
            return PromptVersion(prompt_id=prompt_id, **record)

    def get(self, prompt_id: str, *, version: int | None = None) -> PromptVersion:
        """Return the given `version` of `prompt_id`, or its current version if `version` is
        omitted."""
        entry = self._versions_entry(prompt_id)
        if entry is None:
            raise PromptNotFoundError(f"No prompt registered under id={prompt_id!r}")

        target_version = version if version is not None else entry["current_version"]
        for record in entry["versions"]:
            if record["version"] == target_version:
                return PromptVersion(prompt_id=prompt_id, **record)

        raise PromptNotFoundError(f"prompt_id={prompt_id!r} has no version {target_version}")

    def get_text(self, prompt_id: str, *, version: int | None = None) -> str:
        """Convenience accessor for just the rendered template text — the common case for
        callers like `mcp/prompts/enterprise_analytics.py` that only need the string."""
        return self.get(prompt_id, version=version).text

    def history(self, prompt_id: str) -> list[PromptVersion]:
        """Full, ordered version history of a prompt (oldest first) — the audit trail a hardcoded
        string constant could never give you."""
        entry = self._versions_entry(prompt_id)
        if entry is None:
            raise PromptNotFoundError(f"No prompt registered under id={prompt_id!r}")
        return [PromptVersion(prompt_id=prompt_id, **record) for record in entry["versions"]]

    def current_version_number(self, prompt_id: str) -> int:
        entry = self._versions_entry(prompt_id)
        if entry is None:
            raise PromptNotFoundError(f"No prompt registered under id={prompt_id!r}")
        return entry["current_version"]

    def rollback(self, prompt_id: str, to_version: int, *, change_note: str = "") -> PromptVersion:
        """Move `current_version`'s pointer back to `to_version` — non-destructive: `versions`
        keeps every entry, including whatever was current before the rollback, so a rollback can
        itself be undone by rolling forward again.

        Raises `PromptNotFoundError` if `to_version` never existed — rolling back to a version
        that was never registered is a configuration error, not a no-op.
        """
        with self._lock:
            entry = self._versions_entry(prompt_id)
            if entry is None:
                raise PromptNotFoundError(f"No prompt registered under id={prompt_id!r}")
            if not any(r["version"] == to_version for r in entry["versions"]):
                raise PromptNotFoundError(f"prompt_id={prompt_id!r} has no version {to_version} to roll back to")

            entry["current_version"] = to_version
            self._save()
            return self.get(prompt_id, version=to_version)

    def list_prompt_ids(self) -> list[str]:
        return sorted(self._data["prompts"].keys())


_default_registry: PromptRegistry | None = None
_default_registry_lock = threading.Lock()


def get_default_registry() -> PromptRegistry:
    """Process-wide singleton over `prompts.yaml`, lazily constructed — mirrors
    `agents/recommendation/approval_queue.py::get_queue()`'s singleton pattern. Callers needing an
    isolated registry (tests, the eval harness) should construct `PromptRegistry(path=...)`
    directly instead of using this singleton.
    """
    global _default_registry
    with _default_registry_lock:
        if _default_registry is None:
            _default_registry = PromptRegistry(DEFAULT_REGISTRY_PATH)
        return _default_registry
