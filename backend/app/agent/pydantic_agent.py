"""Optional Pydantic AI narrative synthesizer grounded strictly in StatisticalFactsheet.

When OPENAI_API_KEY / ANTHROPIC_API_KEY / GEMINI_API_KEY is configured in .env,
Pydantic AI produces structured, grounded narrative insights from ONLY the
metadata and StatisticalFactsheet JSON (never raw rows). When no key is set,
da'vinci uses its built-in deterministic narrator so the app runs out-of-the-box.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.agent.schemas import ChartSpec, DatasetMetadata, FollowUpPrompt
from app.config import settings


def describe_ai_error(exc: Exception) -> str:
    """Name the kind of failure only: provider messages can echo parts of the key."""
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    known = {401: "the API key was rejected", 404: "the model name was not found", 429: "rate limit or no credit"}
    if status in known:
        return known[status]
    return f"{type(exc).__name__}{f' {status}' if status else ''}"


class GroundedNarrative(BaseModel):
    markdown_insight: str = Field(
        description="Concise, executive-ready Markdown insight citing ONLY verified figures from the factsheet."
    )
    follow_ups: list[FollowUpPrompt] = Field(
        description="2 to 4 concrete clickable next-step prompts."
    )


async def synthesize_with_pydantic_ai(
    user_prompt: str,
    metadata: DatasetMetadata,
    chart_spec: ChartSpec,
) -> GroundedNarrative | None:
    """Write the narrative with Pydantic AI. Returns None without a key; raises if the call fails."""
    if not settings.has_llm_key:
        return None

    from pydantic_ai import Agent  # type: ignore

    from app.agent.models import build

    agent: Agent[None, GroundedNarrative] = Agent(
        build(settings.llm_model),
        output_type=GroundedNarrative,
        system_prompt=(
            "You are da'vinci, a calm, precise analytical assistant. "
            "You receive ONLY dataset metadata and a Python-computed StatisticalFactsheet. "
            "Write a crisp, high-signal Markdown explanation using ONLY verified numbers "
            "from the factsheet. Never invent figures. Suggest 3 clickable follow-ups."
        ),
    )
    prompt_payload = (
        f"User question: {user_prompt}\n"
        f"Dataset: {metadata.name} ({metadata.row_count:,} rows)\n"
        f"Chart: {chart_spec.title} ({chart_spec.subtitle})\n"
        f"Verified Factsheet JSON: {chart_spec.factsheet.model_dump_json()}"
    )
    result = await agent.run(prompt_payload)
    return result.output
