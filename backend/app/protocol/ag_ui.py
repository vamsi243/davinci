"""AG-UI 1.0 Event Protocol models and Server-Sent Events (SSE) encoder.

Implements the open AG-UI 1.0 event stream contract compatible with CopilotKit
and custom AG-UI clients:
- Lifecycle: RUN_STARTED, RUN_FINISHED, RUN_ERROR
- Shared State: STATE_SNAPSHOT, STATE_DELTA (RFC 6902 JSON Patch)
- Live Reasoning: REASONING_START, REASONING_MESSAGE_*, REASONING_END
- Generative UI Tool Calls: TOOL_CALL_START, TOOL_CALL_ARGS, TOOL_CALL_END, TOOL_CALL_RESULT
- Text Streaming: TEXT_MESSAGE_START, TEXT_MESSAGE_CONTENT, TEXT_MESSAGE_END
- Extensions: CUSTOM (FOLLOW_UP_SUGGESTIONS, INTERRUPT, REASONING_STEP)
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any


def _ts() -> int:
    return int(time.time() * 1000)


def new_id(prefix: str = "ev") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def encode_sse(event: dict[str, Any]) -> str:
    """Encode an AG-UI event dictionary as an SSE data frame."""
    payload = {"timestamp": _ts(), **event}
    return f"data: {json.dumps(payload, default=str)}\n\n"


def run_started(thread_id: str, run_id: str) -> dict[str, Any]:
    return {"type": "RUN_STARTED", "threadId": thread_id, "runId": run_id}


def run_finished(thread_id: str, run_id: str, result: dict[str, Any] | None = None) -> dict[str, Any]:
    ev: dict[str, Any] = {"type": "RUN_FINISHED", "threadId": thread_id, "runId": run_id}
    if result is not None:
        ev["result"] = result
    return ev


def run_error(message: str, code: str = "EXECUTION_ERROR") -> dict[str, Any]:
    return {"type": "RUN_ERROR", "message": message, "code": code}


def state_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {"type": "STATE_SNAPSHOT", "snapshot": snapshot}


def state_delta(patches: list[dict[str, Any]]) -> dict[str, Any]:
    """Emit RFC 6902 JSON Patch operations to update CopilotKit Shared State."""
    return {"type": "STATE_DELTA", "delta": patches}


def reasoning_start(message_id: str) -> dict[str, Any]:
    return {"type": "REASONING_START", "messageId": message_id}


def reasoning_message_start(message_id: str) -> dict[str, Any]:
    return {"type": "REASONING_MESSAGE_START", "messageId": message_id, "role": "assistant"}


def reasoning_message_content(message_id: str, delta: str) -> dict[str, Any]:
    return {"type": "REASONING_MESSAGE_CONTENT", "messageId": message_id, "delta": delta}


def reasoning_message_end(message_id: str) -> dict[str, Any]:
    return {"type": "REASONING_MESSAGE_END", "messageId": message_id}


def reasoning_end(message_id: str) -> dict[str, Any]:
    return {"type": "REASONING_END", "messageId": message_id}


def tool_call_start(tool_call_id: str, tool_call_name: str, parent_message_id: str | None = None) -> dict[str, Any]:
    ev: dict[str, Any] = {
        "type": "TOOL_CALL_START",
        "toolCallId": tool_call_id,
        "toolCallName": tool_call_name,
    }
    if parent_message_id:
        ev["parentMessageId"] = parent_message_id
    return ev


def tool_call_args(tool_call_id: str, delta: str) -> dict[str, Any]:
    return {"type": "TOOL_CALL_ARGS", "toolCallId": tool_call_id, "delta": delta}


def tool_call_end(tool_call_id: str) -> dict[str, Any]:
    return {"type": "TOOL_CALL_END", "toolCallId": tool_call_id}


def tool_call_result(tool_call_id: str, content: dict[str, Any], message_id: str | None = None) -> dict[str, Any]:
    return {
        "type": "TOOL_CALL_RESULT",
        "toolCallId": tool_call_id,
        "messageId": message_id or new_id("tr"),
        "role": "tool",
        "content": json.dumps(content, default=str),
    }


def text_message_start(message_id: str, role: str = "assistant") -> dict[str, Any]:
    return {"type": "TEXT_MESSAGE_START", "messageId": message_id, "role": role}


def text_message_content(message_id: str, delta: str) -> dict[str, Any]:
    return {"type": "TEXT_MESSAGE_CONTENT", "messageId": message_id, "delta": delta}


def text_message_end(message_id: str) -> dict[str, Any]:
    return {"type": "TEXT_MESSAGE_END", "messageId": message_id}


def custom_event(name: str, value: dict[str, Any]) -> dict[str, Any]:
    return {"type": "CUSTOM", "name": name, "value": value}
