"""Runs generated code with no internet, no access to other files, and time, memory and disk limits.

macOS: the built-in sandbox. Windows and Linux: a locked Docker container, used only after it has been
seen to block the internet and other files. Without either, AI-written code is refused. Code da'vinci
wrote itself runs anywhere, and in the browser version it runs inside the page.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional
from uuid import uuid4

from pydantic import BaseModel, Field

from app.system import IN_BROWSER, child_env

HERE = Path(__file__).resolve().parent
PROGRAM = "/usr/bin/sandbox-exec"
IMAGE = "davinci-sandbox:1"
DATA, OUT = "/work/data.parquet", "/work/out"  # paths inside the container


class SandboxMissing(RuntimeError):
    pass


class Outcome(BaseModel):
    ok: bool
    seconds: float = 0
    rows: int = 0
    types: list[tuple[str, str]] = Field(default_factory=list)
    error: str = ""
    message: str = ""
    line: Optional[int] = None
    peak_mb: int = 0


def available() -> bool:
    return bool(kind())


def kind() -> str:
    """ "mac", "docker", or "" when AI-written code can't be contained here."""
    if IN_BROWSER:
        return ""
    if sys.platform == "darwin" and Path(PROGRAM).exists():
        return "mac"
    return "docker" if _docker_holds() else ""


# Tries to get out. The code must fail at each one, or Docker isn't trusted.
ESCAPES = """
import os, socket
def clean(con):
    out = []
    def attempt(name, work):
        try:
            work()
            out.append(name)
        except Exception:
            pass
    attempt("internet", lambda: socket.create_connection(("1.1.1.1", 443), 3).close())
    attempt("change the program", lambda: open("/work/runner.py", "a").close())
    attempt("change the data", lambda: open("/work/data.parquet", "a").close())
    attempt("write elsewhere", lambda: open("/usr/local/escape", "w").close())
    attempt("read your files", lambda: open(CANARY).close())
    if os.getuid() == 0:
        out.append("run as administrator")
    if out:
        raise RuntimeError("Got out: " + ", ".join(out))
    con.execute("CREATE TABLE clean AS SELECT * FROM source")
"""
_docker_lock = threading.Lock()
_docker: dict[str, Any] = {"holds": False, "again": 0.0}


def _docker_holds() -> bool:
    """Checked once it works, then trusted until da'vinci restarts. A failure is looked at again after a minute."""
    with _docker_lock:
        if not _docker["holds"] and time.time() > _docker["again"]:
            _docker["holds"] = _try_docker()
            _docker["again"] = time.time() + 60
        return _docker["holds"]


def _try_docker() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=15).returncode:
            return False
    except (OSError, subprocess.TimeoutExpired):
        return False
    import duckdb

    with tempfile.TemporaryDirectory(prefix="davinci_") as tmp:
        folder = Path(tmp).resolve()
        canary, data = folder / "canary.txt", folder / "data.parquet"
        canary.write_text("private", encoding="utf-8")
        con = duckdb.connect()
        con.execute(f"COPY (SELECT 1 AS _row) TO '{str(data).replace(chr(39), chr(39) * 2)}' (FORMAT parquet)")
        con.close()
        job = {"view": "source", "columns": [["_row", "_row"]], "function": "clean", "table": "clean", "order": None}
        return _run("docker", f"CANARY = {str(canary)!r}\n{ESCAPES}", job, data, folder / "out", 60, 1000, 100).ok


def _docker_command(data: Path, folder: Path, name: str, memory_mb: int) -> list[str]:
    def mount(source: Path, target: str, *more: str) -> list[str]:
        return ["--mount", ",".join(["type=bind", '"source=' + str(source).replace('"', '""') + '"', f"target={target}", *more])]

    return [
        "docker", "run", "--rm", "--init", "--pull", "never", "--name", name,
        "--network", "none", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--user", f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") and os.getuid() else "1000:1000",
        "--pids-limit", "128", "--memory", f"{memory_mb}m", "--memory-swap", f"{memory_mb}m",
        "--env", f"HOME={OUT}", "--env", f"TMPDIR={OUT}", "--workdir", OUT,
        *mount(HERE / "runner.py", "/work/runner.py", "readonly"), *mount(data, DATA, "readonly"), *mount(folder, OUT),
        IMAGE, "python", "-I", "-B", "/work/runner.py", DATA, OUT,
    ]  # fmt: skip


def _command(data: Path, folder: Path) -> list[str]:
    base = Path(sys.base_prefix).resolve()
    values = {
        "PYTHON": sys.executable,
        "BASE_PYTHON": str(Path(sys.executable).resolve()),
        "APP_PYTHON": str(base / "Resources/Python.app/Contents/MacOS/Python"),
        "BASE": str(base),
        "VENV": str(Path(sys.prefix).resolve()),
        "RUNNER": str(HERE / "runner.py"),
        "DATA": str(data),
        "OUT": str(folder),
    }
    settings = [part for k, v in values.items() for part in ("-D", f"{k}={v}")]
    return [PROGRAM, *settings, "-f", str(HERE / "sandbox.sb"), sys.executable, "-I", "-B", str(HERE / "runner.py"), str(data), str(folder)]


def _memory_mb(pid: int) -> int:
    """0 where it can't be measured. DuckDB's own limit, and Docker's, still apply there."""
    if not Path("/bin/ps").exists():
        return 0
    done = subprocess.run(["/bin/ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True)
    return int(done.stdout.strip() or 0) // 1024


def _disk_mb(folder: Path) -> int:
    total = 0
    for root, _, files in os.walk(folder):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except FileNotFoundError:
                pass
    return total >> 20


def run(code: str, job: dict[str, Any], data: Path, folder: Path, seconds: int = 300, memory_mb: int = 5000, disk_mb: int = 8000, ours: bool = False) -> Outcome:
    """Run `code` against `data` in an empty `folder`. The result table is folder/out.parquet.

    `ours` marks code da'vinci wrote itself, which may also run on systems without the sandbox.
    """
    if IN_BROWSER and ours:
        return _run_here(code, job, data, folder)
    box = kind()
    if not box and not ours:
        raise SandboxMissing("AI-written code only runs inside a sandbox, and this computer doesn't have one ready.")
    # Docker is slow to start, and da'vinci's own code doesn't need it.
    return _run("" if ours and box == "docker" else box, code, job, data, folder, seconds, memory_mb, disk_mb)


def _prepare(code: str, job: dict[str, Any], folder: Path) -> None:
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    (folder / "code.py").write_text(code, encoding="utf-8")
    (folder / "job.json").write_text(json.dumps(job), encoding="utf-8")


def _run_here(code: str, job: dict[str, Any], data: Path, folder: Path) -> Outcome:
    """The browser version: the page itself is the sandbox, and only da'vinci's own code gets here."""
    from app.studio.runner import run_job

    _prepare(code, {"memory": "1500MB", "threads": 1, **job}, folder)
    run_job(str(data), folder)
    return Outcome.model_validate_json((folder / "result.json").read_text(encoding="utf-8"))


def _run(box: str, code: str, job: dict[str, Any], data: Path, folder: Path, seconds: int, memory_mb: int, disk_mb: int) -> Outcome:
    _prepare(code, {"memory": f"{memory_mb * 6 // 10}MB", "threads": min(6, os.cpu_count() or 2), **job}, folder)
    folder, data = folder.resolve(), data.resolve()
    container = f"davinci_{uuid4().hex[:12]}"
    if box == "docker":
        command, env = _docker_command(data, folder, container, memory_mb), None
    else:
        command = _command(data, folder) if box == "mac" else [sys.executable, "-I", "-B", str(HERE / "runner.py"), str(data), str(folder)]
        env = {**child_env(), "HOME": str(folder), "TMPDIR": str(folder), "TEMP": str(folder), "TMP": str(folder), "LANG": "en_US.UTF-8"}
        if os.name != "nt":
            env["PATH"] = "/usr/bin:/bin"
    process = subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    started, peak, stopped = time.time(), 0, ""
    while process.poll() is None:
        peak = max(peak, _memory_mb(process.pid))
        if time.time() - started > seconds:
            stopped = f"The code ran for more than {seconds} seconds and was stopped."
        elif peak > memory_mb:
            stopped = f"The code used more than {memory_mb:,} MB of memory and was stopped."
        elif _disk_mb(folder) > disk_mb:
            stopped = f"The code wrote more than {disk_mb:,} MB and was stopped."
        if stopped:
            if box == "docker":  # stopping the docker command alone leaves the container running
                subprocess.run(["docker", "kill", container], capture_output=True, timeout=30)
            process.kill()
            process.wait()
            break
        time.sleep(0.05 if time.time() - started < 2 else 0.25)
    took = round(time.time() - started, 2)
    noise = process.stderr.read() if process.stderr else ""
    shutil.rmtree(folder / "tmp", ignore_errors=True)
    if stopped:
        return Outcome(ok=False, error="Stopped", message=stopped, seconds=took, peak_mb=peak)
    if box == "docker" and process.returncode == 137:
        return Outcome(ok=False, error="Stopped", message=f"The code used more than {memory_mb:,} MB of memory and was stopped.", seconds=took)
    result, table = folder / "result.json", folder / "out.parquet"
    # The code could have left a link to a file outside its folder, so only real files are opened.
    if result.is_symlink() or not result.is_file() or result.stat().st_size > 1_000_000:
        return Outcome(ok=False, error="Crashed", message=(noise.strip().splitlines() or ["The code stopped without a result."])[-1][:300], seconds=took)
    try:
        outcome = Outcome.model_validate({**json.loads(result.read_text(encoding="utf-8")), "peak_mb": peak})
    except ValueError:
        return Outcome(ok=False, error="Crashed", message="The code left an unreadable result.", seconds=took)
    if outcome.ok and (table.is_symlink() or not table.is_file()):
        return Outcome(ok=False, error="Crashed", message="The code left no table.", seconds=took)
    return outcome
