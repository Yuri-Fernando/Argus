"""Real tests for `agents/prompt_registry/registry.py` — a plain YAML file under a pytest
`tmp_path`, no mocking: every assertion here is against the actual file-backed behavior (version
bump, rollback as a non-destructive pointer move, history ordering, not-found errors).
"""

from __future__ import annotations

import pytest

from agents.prompt_registry.registry import PromptNotFoundError, PromptRegistry


@pytest.fixture
def registry(tmp_path):
    return PromptRegistry(path=tmp_path / "prompts.yaml")


def test_register_creates_version_1(registry):
    version = registry.register("greeting", "Hello, {name}!", change_note="initial")

    assert version.version == 1
    assert version.text == "Hello, {name}!"
    assert registry.current_version_number("greeting") == 1


def test_register_again_bumps_version_and_keeps_history(registry):
    registry.register("greeting", "Hello, {name}!", change_note="v1")
    v2 = registry.register("greeting", "Hi there, {name}!", change_note="v2: friendlier tone")

    assert v2.version == 2
    assert registry.current_version_number("greeting") == 2
    assert registry.get_text("greeting") == "Hi there, {name}!"

    history = registry.history("greeting")
    assert [v.version for v in history] == [1, 2]
    assert history[0].text == "Hello, {name}!"
    assert history[1].change_note == "v2: friendlier tone"


def test_get_specific_version_after_newer_one_registered(registry):
    registry.register("greeting", "Hello, {name}!")
    registry.register("greeting", "Hi there, {name}!")

    assert registry.get("greeting", version=1).text == "Hello, {name}!"
    assert registry.get("greeting", version=2).text == "Hi there, {name}!"


def test_rollback_moves_current_pointer_without_deleting_history(registry):
    registry.register("greeting", "Hello, {name}!")
    registry.register("greeting", "Hi there, {name}!")
    registry.register("greeting", "Yo, {name}!!!")  # v3, a regression someone wants to undo

    rolled_back = registry.rollback("greeting", 2, change_note="v3 was too casual for prod")

    assert rolled_back.version == 2
    assert registry.current_version_number("greeting") == 2
    assert registry.get_text("greeting") == "Hi there, {name}!"
    # v3 still exists in history — rollback is a pointer move, not a deletion.
    assert len(registry.history("greeting")) == 3
    assert registry.get("greeting", version=3).text == "Yo, {name}!!!"


def test_rollback_to_nonexistent_version_raises():
    import tempfile

    registry = PromptRegistry(path=tempfile.mktemp(suffix=".yaml"))
    registry.register("greeting", "Hello, {name}!")

    with pytest.raises(PromptNotFoundError):
        registry.rollback("greeting", 99)


def test_get_unknown_prompt_id_raises(registry):
    with pytest.raises(PromptNotFoundError):
        registry.get("does_not_exist")


def test_get_unknown_version_raises(registry):
    registry.register("greeting", "Hello, {name}!")
    with pytest.raises(PromptNotFoundError):
        registry.get("greeting", version=5)


def test_registry_persists_to_disk_and_reloads(tmp_path):
    path = tmp_path / "prompts.yaml"
    first = PromptRegistry(path=path)
    first.register("greeting", "Hello, {name}!", change_note="initial")

    second = PromptRegistry(path=path)  # fresh instance, same file
    assert second.get_text("greeting") == "Hello, {name}!"
    assert second.history("greeting")[0].change_note == "initial"


def test_list_prompt_ids_sorted(registry):
    registry.register("zebra", "z")
    registry.register("apple", "a")
    assert registry.list_prompt_ids() == ["apple", "zebra"]
