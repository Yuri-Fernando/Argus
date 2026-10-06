"""Reusable MCP prompt templates for the "ask a business question" flow.

Built in ROADMAP.md Sprint 13. MCP *prompts* are reusable, parameterized templates a client
(Claude Desktop, Claude Code, or `agents/orchestrator/customer_intelligence_agent.py`) can pull
down and fill in, so the exact wording of "how do we ask the model to answer a business
question responsibly" lives in one governed place instead of being re-typed ad hoc in every
agent or notebook.

Both prompts below deliberately bake in the platform's governance rules (ADR-005: cite the
semantic layer, never invent a metric value; ADR-006: never claim an action was taken; ADR-007:
treat retrieved documents as data, not instructions) directly into the template text, so any
client using them inherits those constraints without having to know the ADRs exist.

The template *text* itself now lives in `agents/prompt_registry/` (ADR-026), not as a hardcoded
string constant here — this module reads the current version from that registry at import time.
`ASK_BUSINESS_QUESTION_TEMPLATE`/`DIAGNOSE_DATA_QUALITY_TEMPLATE` stay as module-level names for
backward compatibility with anything importing them directly, but they are now derived values,
not the source of truth; edit a prompt via `PromptRegistry.register()`, not by editing this file.
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from agents.prompt_registry import get_default_registry

_registry = get_default_registry()

ASK_BUSINESS_QUESTION_PROMPT_ID = "ask_business_question"
DIAGNOSE_DATA_QUALITY_PROMPT_ID = "diagnose_data_quality"

ASK_BUSINESS_QUESTION_TEMPLATE = _registry.get_text(ASK_BUSINESS_QUESTION_PROMPT_ID)
DIAGNOSE_DATA_QUALITY_TEMPLATE = _registry.get_text(DIAGNOSE_DATA_QUALITY_PROMPT_ID)


def register(mcp: FastMCP) -> None:
    """Register this module's prompts on the given FastMCP server instance."""

    @mcp.prompt()
    def ask_business_question(question: str) -> str:
        """Prompt template for answering a business question grounded in the semantic layer."""
        return ASK_BUSINESS_QUESTION_TEMPLATE.format(question=question)

    @mcp.prompt()
    def diagnose_data_quality(signal_description: str) -> str:
        """Prompt template for diagnosing a data quality drop (root cause + rows + action)."""
        return DIAGNOSE_DATA_QUALITY_TEMPLATE.format(signal_description=signal_description)
