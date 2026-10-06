"""Versioned prompt registry — closes the "prompt registry" gap from the portfolio audit §2.

Before this module, every prompt used by this platform's agents/MCP prompts lived as a hardcoded
module-level string constant (e.g. `mcp/prompts/enterprise_analytics.py`'s
`ASK_BUSINESS_QUESTION_TEMPLATE`) — editing a prompt meant editing source code, with no history
of what changed, when, or why, and no way to roll back a regression without `git revert`-ing a
possibly-unrelated commit. See `registry.py` for the implementation and
`docs/decisions/ADR-026-hybrid-search-reranker-crag.md` for the decision record.
"""

from agents.prompt_registry.registry import (
    PromptNotFoundError,
    PromptRegistry,
    PromptVersion,
    get_default_registry,
)

__all__ = ["PromptNotFoundError", "PromptRegistry", "PromptVersion", "get_default_registry"]
