"""Which AI model does which job, and how each one is reached.

Jobs: "advice" suggests names and rules, "code" writes cleaning code, "chat" answers questions,
"backup" takes over when the usual model fails. Each can be set in .env; the defaults suit your key.
"""

from __future__ import annotations

from typing import Any, Literal

from app.config import settings

Job = Literal["advice", "code", "chat", "backup"]
TIMEOUT = 120


def candidates(job: Job, model: Any = None) -> list[Any]:
    """The models to try, in order. A model passed in by a test or an eval is used alone."""
    if model is not None:
        return [model]
    names = [settings.models[job], *([settings.models["backup"]] if job != "advice" else [])]
    return list(dict.fromkeys(n for n in names if n))


def build(model: Any) -> Any:
    """A ready model from "provider:name".

    Each has its own connection. Pydantic AI shares one between all runs, but cleaning runs in its own
    event loop, and a connection left over from a finished loop fails.
    """
    if not isinstance(model, str):
        return model
    import httpx

    provider, _, name = model.partition(":")
    if provider in ("google-gla", "google", "gemini"):
        return _gemini(name)
    if provider == "openai":
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider

        return OpenAIChatModel(name, provider=OpenAIProvider(api_key=settings.openai_api_key, http_client=httpx.AsyncClient(timeout=TIMEOUT)))
    if provider == "anthropic":
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider

        return AnthropicModel(name, provider=AnthropicProvider(api_key=settings.anthropic_api_key, http_client=httpx.AsyncClient(timeout=TIMEOUT)))
    return model


def _gemini(name: str, base_url: str = "") -> Any:
    from google.genai import Client
    from pydantic_ai.messages import ToolCallPart
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.providers.google import GoogleProvider

    class Gemini(GoogleModel):
        """Gemini 3 and later refuse a tool conversation unless each call comes back with its signature.

        Pydantic AI 0.8, the last version for Python 3.9, drops them.
        https://aistudio.google.com/docs/thought-signatures?generate-content=true
        """

        def _process_response(self, response: Any) -> Any:
            out = super()._process_response(response)
            calls = [p for p in response.candidates[0].content.parts if p.function_call]
            for part, call in zip((p for p in out.parts if isinstance(p, ToolCallPart)), calls):
                if call.thought_signature:
                    self.__dict__.setdefault("signatures", {})[part.tool_call_id] = call.thought_signature
            return out

        async def _map_messages(self, messages: Any) -> Any:
            system, contents = await super()._map_messages(messages)
            for content in contents:
                for part in content["parts"]:
                    signature = self.__dict__.get("signatures", {}).get((part.get("function_call") or {}).get("id"))
                    if signature:
                        part["thought_signature"] = signature
            return system, contents

    options = {"timeout": TIMEOUT * 1000, **({"base_url": base_url} if base_url else {})}
    return Gemini(name, provider=GoogleProvider(client=Client(api_key=settings.gemini_api_key or "missing", http_options=options)))
