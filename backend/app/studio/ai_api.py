"""The studio's routes that use AI: suggestions and the chat."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.agent.pydantic_agent import describe_ai_error
from app.config import settings
from app.report.chat import ChatMessage, _event
from app.studio import agents, sandbox
from app.studio.api import View, cleaned, idle, open_workspace, view
from app.studio.workspace import Workspace

router = APIRouter(prefix="/api/studio")
NO_KEY = "Questions need an AI key. Add one to backend/.env and restart the backend. Until then, pick from the suggested reports or build one yourself."
NO_BOX = "Questions need a sandbox for the AI's code, and this computer doesn't have one ready. On Windows or Linux, start Docker and build the image once (see the README). You can still use the suggested reports."


@router.post("/workspaces/{id_}/advice", response_model=View)
async def ask_for_advice(id_: str) -> View:
    ws = open_workspace(id_)
    idle(ws)
    if not settings.has_llm_key:
        raise HTTPException(409, "AI suggestions need a key in backend/.env.")
    try:
        await agents.advise(ws)
    except Exception as exc:  # provider and network errors come in many types
        raise HTTPException(502, f"The AI couldn't help: {describe_ai_error(exc)}. You can carry on without it.") from exc
    return view(ws.load())


# Chat, over AG-UI, the protocol CopilotKit speaks


class StudioProps(BaseModel):
    workspace_id: str


class StudioChat(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    thread_id: str = Field(alias="threadId")
    run_id: str = Field(alias="runId")
    messages: list[ChatMessage]
    props: StudioProps = Field(alias="forwardedProps")


async def stream(chat: StudioChat, ws: Workspace, model: Any = None) -> AsyncIterator[str]:
    ids = {"threadId": chat.thread_id, "runId": chat.run_id}
    yield _event("RUN_STARTED", **ids)
    texts = [(m.role, m.text) for m in chat.messages if m.role in ("user", "assistant") and m.text.strip()]
    turn = None
    if not texts or texts[-1][0] != "user":
        reply = "What would you like to see?"
    elif not sandbox.available():
        reply = NO_BOX
    elif model is None and not settings.has_llm_key:
        reply = NO_KEY
    else:
        try:
            reply, turn = await agents.answer(ws, texts, model)
        except Exception as exc:  # provider and network errors come in many types
            ws.log("ai", "ask", f"The AI couldn't be used: {describe_ai_error(exc)}")
            reply = f"The AI couldn't finish ({describe_ai_error(exc)}). Any report it had already made is still there."
    call = f"reports_{uuid4().hex}"  # tells the page to load the reports again
    yield _event("TOOL_CALL_START", toolCallId=call, toolCallName="reports_changed")
    yield _event("TOOL_CALL_ARGS", toolCallId=call, delta="{}")
    yield _event("TOOL_CALL_END", toolCallId=call)
    made = [{"id": r.id, "title": r.look.title, "status": r.status} for r in turn.made] if turn else []
    yield _event("TOOL_CALL_RESULT", messageId=uuid4().hex, toolCallId=call, role="tool", content=json.dumps({"made": made}))
    message = uuid4().hex
    yield _event("TEXT_MESSAGE_START", messageId=message, role="assistant")
    yield _event("TEXT_MESSAGE_CONTENT", messageId=message, delta=reply)
    yield _event("TEXT_MESSAGE_END", messageId=message)
    yield _event("RUN_FINISHED", **ids)


@router.post("/chat")
async def chat(message: StudioChat) -> StreamingResponse:
    ws, _ = await run_in_threadpool(cleaned, message.props.workspace_id)
    return StreamingResponse(stream(message, ws), media_type="text/event-stream")
