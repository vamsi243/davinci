"""The studio inside a web page: the same routes and the same checks, run by Python in the browser.

The page's worker (frontend/src/light/worker.ts) starts Python with Pyodide, copies these files in and
passes each request to `handle`. Nothing leaves the page, there is no AI, and closing the tab ends it.
"""

from __future__ import annotations

from typing import Any

import anyio.to_thread


async def _same_thread(work: Any, *args: Any, **_: Any) -> Any:
    return work(*args)


anyio.to_thread.run_sync = _same_thread  # a page has no threads, and the web framework expects them

from fastapi import FastAPI  # noqa: E402

from app.studio.api import router  # noqa: E402

app = FastAPI()
app.include_router(router)


async def handle(method: str, path: str, query: str, kind: str, body: Any) -> tuple[int, dict[str, str], bytes]:
    """One request, answered without a network. Returns the status, headers and body."""
    if hasattr(body, "to_bytes"):  # the page passes a JavaScript buffer
        body = body.to_bytes()
    sent = False
    status, headers, parts = 500, {}, []  # type: ignore[var-annotated]

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(event: dict[str, Any]) -> None:
        nonlocal status, headers
        if event["type"] == "http.response.start":
            status, headers = event["status"], {k.decode("latin-1"): v.decode("latin-1") for k, v in event["headers"]}
        else:
            parts.append(event.get("body", b""))

    raw: list[tuple[bytes, bytes]] = [(b"host", b"page"), (b"content-length", str(len(body)).encode())]
    if kind:
        raw.append((b"content-type", kind.encode("latin-1")))
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http", "path": path,
        "raw_path": path.encode(), "query_string": query.encode(), "root_path": "", "headers": raw, "client": None, "server": ("page", 80),
    }  # fmt: skip
    await app(scope, receive, send)
    return status, headers, b"".join(parts)
