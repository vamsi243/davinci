"""Model choice, Gemini's signature rule, Jev, the Docker sandbox and the browser version, all with stand-ins:

    PYTHONPATH=. .venv/bin/python tests/test_models.py
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
from pydantic_ai.models.function import FunctionModel

from app.agent import judge, models
from app.config import settings
from app.studio import agents, sandbox
from tests.test_studio import ROOT, _ai, _ask, _count, _open, _shop

BACKEND = Path(__file__).resolve().parents[1]


def _config(**env: str) -> dict[str, Any]:
    """The settings a fresh start would have with only these keys."""
    code = "import json, sys\nimport dotenv\ndotenv.load_dotenv = lambda *a, **k: None\nfrom app.config import settings as s\nprint(json.dumps({**s.models, 'jev': bool(s.jev_api_key), 'key': s.has_llm_key}))"
    done = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env={"PATH": os.environ["PATH"], **env}, capture_output=True, text=True, check=True)
    return json.loads(done.stdout)


def test_each_key_picks_a_suitable_mix() -> None:
    mix = _config(GEMINI_API_KEY="x", TYPESAFE_API_KEY="y")
    assert mix["advice"].endswith("flash-lite") and mix["code"] == mix["chat"] == "google-gla:gemini-3.8-flash" and mix["backup"].endswith("gemini-4-carbon")
    assert mix["jev"] and mix["key"] and _config(JEV_API_KEY="y") == {**_config(), "jev": True}
    assert not _config(JEV_API_KEY="y")["key"], "Jev alone can't write code or chat"
    assert _config(GEMINI_API_KEY="x", DAVINCI_MODEL_CODE="openai:abc", DAVINCI_MODEL_BACKUP="none")["code"] == "openai:abc"
    assert _config(GEMINI_API_KEY="x", DAVINCI_MODEL_BACKUP="none")["backup"] == ""
    assert _config(GEMINI_API_KEY="x", DAVINCI_LLM_MODEL="openai:abc")["chat"] == "openai:abc"


class StrictGemini(BaseHTTPRequestHandler):
    """Refuses a tool call that comes back without its signature, as Google does for Gemini 3 and 4."""

    protocol_version = "HTTP/1.1"
    refused = 0

    def log_message(self, *_: Any) -> None:
        pass

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        parts = [p for c in body["contents"] for p in c["parts"]]
        calls = [p for p in parts if "functionCall" in p]
        if any(p.get("thoughtSignature") != "c2lnbmVk" for p in calls):
            type(self).refused += 1
            return self.reply(400, {"error": {"code": 400, "message": "missing a thought_signature", "status": "INVALID_ARGUMENT"}})
        part = {"text": "done"} if calls else {"functionCall": {"name": "look", "args": {"at": "x"}}, "thoughtSignature": "c2lnbmVk"}
        self.reply(200, {"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3, "totalTokenCount": 10}, "modelVersion": "m"})

    def reply(self, status: int, data: Any) -> None:
        raw = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def test_gemini_gets_its_signatures_back_in_every_event_loop() -> None:
    from google.genai import Client
    from pydantic_ai import Agent
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.providers.google import GoogleProvider

    server = ThreadingHTTPServer(("127.0.0.1", 0), StrictGemini)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"

    def look(at: str) -> str:
        return "seen"

    def run(model: Any) -> Any:
        return asyncio.run(asyncio.wait_for(Agent(model, tools=[look]).run("hi"), 20))

    try:
        for _ in range(2):  # cleaning uses a new event loop each time
            result = run(models._gemini("gemini-3.8-flash", url))
            assert result.output == "done" and result.usage().input_tokens == 14
        assert StrictGemini.refused == 0
        plain = GoogleModel("gemini-3.8-flash", provider=GoogleProvider(client=Client(api_key="x", http_options={"base_url": url})))
        try:
            run(plain)
            raise AssertionError("The library handles signatures now, so the fix in models.py can go")
        except Exception as exc:
            assert "400" in str(exc), exc
    finally:
        server.shutdown()


def _broken(*_: Any) -> Any:
    error = RuntimeError("secret-key-123 is out of credit")
    error.status_code = 429  # type: ignore[attr-defined]
    raise error


def test_the_backup_takes_over_only_when_nothing_was_made() -> None:
    ws = _shop()
    good, _ = _ai([("make_report", _count())], [("end", {"kind": "done"})])
    with patch.object(agents, "candidates", lambda job, model=None: [FunctionModel(_broken), good]):
        reply, turn = asyncio.run(agents.answer(ws, [("user", "How many orders per region?")]))
    assert len(turn.made) == 1 and "Sorry" not in reply
    log = json.dumps(ws.entries())
    assert "rate limit or no credit" in log and "secret-key" not in log and '"tokens_in"' in log

    ws = _shop()
    steps = iter([lambda *a: good.function(*a), _broken])
    flaky = FunctionModel(lambda m, i: next(steps)(m, i))
    with patch.object(agents, "candidates", lambda job, model=None: [flaky, FunctionModel(_broken)]):
        good, _ = _ai([("make_report", _count())], [("end", {"kind": "done"})])
        reply, turn = asyncio.run(agents.answer(ws, [("user", "How many orders per region?")]))
    assert len(ws.load().reports) == 1 and "may be missing" in reply, reply


def test_jev_is_asked_properly_and_odd_answers_are_refused() -> None:
    seen: list[Any] = []

    def transport(status: int, noul: Any) -> Any:
        def answer(request: httpx.Request) -> httpx.Response:
            seen.append((str(request.url), json.loads(request.content)))
            return httpx.Response(status, json={"answers": {k: {"type": "noul", "noul": noul} for k in seen[-1][1]["questions"]}})

        return httpx.AsyncClient(transport=httpx.MockTransport(answer))

    assert asyncio.run(judge.ask("s", {"a": "Is it?"}, transport(200, 0.8))) == {"a": 0.8}
    assert seen[0] == ("https://api.typesafe.ai/v1/systemone", {"model": "jev-latest", "state": "s", "questions": {"a": {"type": "noul", "instructions": "Is it?"}}})
    for status, noul in ((401, 0.9), (200, 7), (200, None)):
        try:
            asyncio.run(judge.ask("s", {"a": "Is it?"}, transport(status, noul)))
            raise AssertionError((status, noul))
        except (RuntimeError, ValueError, TypeError):
            pass


def test_jev_flags_doubts_and_its_failure_changes_nothing() -> None:
    states: list[Any] = []

    async def says(state: Any, questions: Any, client: Any = None) -> dict[str, float]:
        states.append(state)
        return dict.fromkeys(questions, 0.1)

    async def fails(*_: Any, **__: Any) -> Any:
        raise RuntimeError("down")

    steps = ([("make_report", _count())], [("end", {"kind": "done"})])
    with patch.object(judge, "available", lambda: True):
        with patch.object(judge, "ask", says):
            ws = _shop()
            reply, turn, _ = _ask(ws, *steps)
            assert "may not be what you asked for" in reply and ws.load().reports[0].doubted
            shown = json.dumps(states)
            summary = turn.made[0].summary
            assert summary and summary not in shown and set(states[0]) == {"earlier_messages", "person_asked", "report_title", "report_shows"}
        with patch.object(judge, "ask", fails):
            ws = _shop()
            reply, _, _ = _ask(ws, *steps)
            assert "may not be" not in reply and not ws.load().reports[0].doubted and "Jev couldn't be used" in json.dumps(ws.entries())


def test_jev_removes_merges_that_change_the_meaning() -> None:
    ws = _open("Id,Region\n" + "".join(f"{i},{['NSW', 'New South Wales', 'North', 'North East'][i % 4]}\n" for i in range(1, 81)))
    rule = {"kind": "merge", "column": "c1", "merge": {"New South Wales": "NSW", "North East": "North"}, "reason": "Same place."}

    async def says(state: Any, questions: Any, client: Any = None) -> dict[str, float]:
        return {k: 0.1 if "North East" in q else 0.95 for k, q in questions.items()}

    model, _ = _ai([("end", {"names": [], "rules": [rule]})])
    with patch.object(judge, "available", lambda: True), patch.object(judge, "ask", says):
        asyncio.run(agents.advise(ws, model))
    assert [r.merge for r in ws.load().rules if r.source == "ai"] == [{"New South Wales": "NSW"}]


# A pretend `docker` that turns the container's paths back into real ones. "holds" runs the code inside
# the Mac sandbox, "leaks" runs it with no protection at all, and "off" is Docker not running.
FAKE_DOCKER = '''#!{python}
import re, subprocess, sys
sys.path.insert(0, {backend!r})
args = sys.argv[1:]
if {mode!r} == "off":
    sys.exit(1)
if args[0] != "run":
    sys.exit(0)
text = " ".join(args)
assert "--network none" in text and "--read-only" in text and "--cap-drop ALL" in text and "--user" in text and "--memory" in text
mounts = dict((m.group(2), m.group(1)) for a in args for m in [re.match(r'type=bind,"source=(.*)",target=([^,]+)', a)] if m)
from pathlib import Path
from app.studio import sandbox
data, out = Path(mounts["/work/data.parquet"]), Path(mounts["/work/out"])
command = sandbox._command(data, out) if {mode!r} == "holds" else [sys.executable, "-I", mounts["/work/runner.py"], str(data), str(out)]
sys.exit(subprocess.run(command, cwd=out).returncode)
'''


def test_docker_is_trusted_only_after_it_blocks_everything() -> None:
    ws = _shop()
    job = {"view": "clean", "columns": [["_row", "_row"]], "function": "f", "table": "t", "order": None}
    for mode, trusted in (("off", False), ("leaks", False), ("holds", True)):
        folder = Path(tempfile.mkdtemp(dir=ROOT, prefix="it's, here "))
        fake = folder / "docker"
        fake.write_text(FAKE_DOCKER.format(python="/usr/bin/env python3", backend=str(BACKEND), mode=mode).replace("/usr/bin/env python3", "/bin/sh\n\"exec\" \"" + sys.executable + "\" \"$0\" \"$@\"", 1))
        fake.chmod(0o755)
        fresh = {"holds": False, "again": 0.0}
        with patch.object(sandbox, "PROGRAM", "/missing"), patch.object(sandbox, "_docker", fresh), patch.dict(os.environ, {"PATH": f"{folder}:{os.environ['PATH']}"}):
            assert sandbox.kind() == ("docker" if trusted else ""), mode
            ours = sandbox.run("def f(con):\n    con.execute('CREATE TABLE t AS SELECT * FROM clean')", job, ws.clean, ws.run_folder(), ours=True)
            assert ours.ok and ours.rows, ours
            try:
                out = sandbox.run("def f(con):\n    con.execute('CREATE TABLE t AS SELECT * FROM clean')", job, ws.clean, folder / "o, u't")
                assert trusted and out.ok and out.rows == ours.rows, out
            except sandbox.SandboxMissing:
                assert not trusted


def test_different_rows_never_count_as_copies() -> None:
    from app.studio import check

    ws = _open("Id,Region\n1,NSW\n2,VIC\n2,VIC\n3,\n")
    state = ws.load()
    raw = {"columns": [c.model_dump() for c in state.columns], "rules": [r.model_dump() for r in state.rules], "source": str(ws.source)}
    with patch.object(check, "hash", lambda _: 0, create=True):  # the worst hash() there could be
        assert check._duplicate_rows(raw) == [3]


BROWSER = '''
import asyncio, json, os, sys
os.environ["DAVINCI_DATA_DIR"] = sys.argv[1]
from app import system
system.IN_BROWSER = True
class Missing:  # what the page doesn't have
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("pydantic_ai", "openai", "google", "anthropic", "pandas", "polars") or name in ("app.studio.agents", "app.studio.ai_api", "app.agent", "app.report"):
            raise ModuleNotFoundError(name)
sys.meta_path.insert(0, Missing())
from app.studio import browser

async def go():
    async def call(method, path, data=None, query="", kind="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data).encode() if data is not None else b""
        status, headers, out = await browser.handle(method, path, query, kind if body else "", body)
        return status, headers, out
    csv = b"Order ID,Region,Amount\\n" + b"".join(b"A%d,%s,$%d.50\\n" % (i, [b"NSW", b"VIC"][i % 2], i) for i in range(1, 60001))
    form = b'--b\\r\\nContent-Disposition: form-data; name="file"; filename="shop.csv"\\r\\nContent-Type: text/csv\\r\\n\\r\\n' + csv + b"\\r\\n--b--\\r\\n"
    status, _, out = await call("POST", "/api/studio/workspaces", form, "template=sales", "multipart/form-data; boundary=b")
    assert status == 200, out
    url = "/api/studio/workspaces/" + json.loads(out)["id"]
    async def until(want):
        for _ in range(200):
            await asyncio.sleep(0.05)
            view = json.loads((await call("GET", url))[2])
            if view["status"] == want:
                return view
        raise AssertionError(view["status"] + view["error"])
    view = await until("ready")
    assert view["template"] == "sales" and not view["ai"] and not view["sandboxed"]
    status, _, out = await call("POST", url + "/clean")
    assert status == 200, out
    view = await until("clean")
    assert view["check"]["status"] == "matched" and view["check"]["file_status"] == "matched", view["check"]
    found = json.loads((await call("GET", url + "/suggested"))[2])
    status, _, out = await call("POST", url + "/reports", found[0]["query"])
    assert status == 200 and json.loads(out)["report"]["status"] == "matched", out
    status, headers, out = await call("GET", url + "/download/clean.csv")
    assert status == 200 and out.count(b"\\n") == 60001 and "attachment" in headers["content-disposition"]
    assert (await call("GET", "/api/studio/workspaces/ws_000000000000"))[0] == 404
    print("works")

asyncio.run(go())
'''


def test_the_browser_version_answers_the_same_routes() -> None:
    folder = tempfile.mkdtemp(dir=ROOT)
    done = subprocess.run([sys.executable, "-W", "ignore", "-c", BROWSER, folder], cwd=BACKEND, env={"PATH": os.environ["PATH"], "HOME": folder}, capture_output=True, text=True)
    assert done.stdout.strip() == "works", done.stderr[-2000:]


if __name__ == "__main__":
    try:
        for t in [v for k, v in list(globals().items()) if k.startswith("test_")]:
            t()
            print("ok ", t.__name__, flush=True)
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
