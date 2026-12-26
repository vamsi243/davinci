"""Compares what the app is about to show with recount.py's separate answer from the original file."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel

from app.report.analyses import Headline, Result, show
from app.system import child_env

RECOUNT = Path(__file__).with_name("recount.py")
FILE = "recount.json"
TIMEOUT_SECONDS = 900
LABEL = "Matches your original file"


class SourceCheck(BaseModel):
    """`matched` is only ever set when every figure was compared and agreed."""

    status: Literal["matched", "different", "not_checked"]
    compared: int = 0
    detail: str
    wrong: list[str] = []  # chart ids and headline labels whose figures differ


def run_recount(config: dict[str, Any], headers: list[str], source: Path, out: Path) -> dict[str, Any]:
    """Run recount.py in its own process. A failure is returned as a problem, never as a pass."""
    fields = [{**f, "index": headers.index(f["column"]) if f["column"] else None} for f in config["fields"]]
    answer: dict[str, Any]
    with tempfile.TemporaryDirectory(prefix="davinci_") as tmp:
        settings, result = Path(tmp) / "config.json", Path(tmp) / FILE
        settings.write_text(json.dumps({**config, "fields": fields, "width": len(headers)}), encoding="utf-8")
        command = [sys.executable, "-I", str(RECOUNT), str(settings), str(source.resolve()), str(result)]
        try:
            done = subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT_SECONDS, env=child_env())
            answer = json.loads(result.read_text(encoding="utf-8")) if done.returncode == 0 else {"problem": "the second check stopped early"}
        except subprocess.TimeoutExpired:
            answer = {"problem": "the second check took too long"}
    (out / FILE).write_text(json.dumps(answer, ensure_ascii=False), encoding="utf-8")
    return answer


def check_clean(report: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
    """The line on the cleaning screen."""
    if "problem" in answer:
        return {"label": LABEL, "ok": False, "detail": f"Couldn't be checked: {answer['problem']}."}
    pairs = [
        ("rows in the file", report["rows_in_file"], answer["rows_in_file"]),
        ("clean rows", report["rows_clean"], answer["rows_clean"]),
        ("revenue", report["revenue_total"], answer["headlines"]["Revenue"]),
    ]
    wrong = [f"{what}: {ours:,} here, {theirs:,} when recounted" for what, ours, theirs in pairs if not _same(ours, theirs, 0.011)]
    detail = "; ".join(wrong) if wrong else "Rows and revenue were recounted from your upload by a separate program, and agree"
    return {"label": LABEL, "ok": not wrong, "detail": detail}


def _both(ours: Optional[float], theirs: Optional[float], unit: Any, symbol: str) -> tuple[str, str]:
    """Two differing figures in words, in full when rounding would make them look the same."""
    a, b = show(ours, unit, symbol), show(theirs, unit, symbol)
    return (f"{ours:,.4f}".rstrip("0"), f"{theirs:,.4f}".rstrip("0")) if a == b and ours is not None and theirs is not None else (a, b)


def _same(a: Optional[float], b: Optional[float], slack: float = 1e-4) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= max(slack, abs(b) * 1e-9)


def check_report(folder: Path, results: dict[str, tuple[str, Result]], headlines: list[Headline], symbol: str) -> tuple[SourceCheck, list[str]]:
    """Compare every figure. `results` is chart id -> (title, result). Also returns one warning per difference."""
    path = folder / FILE
    answer = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"problem": "it was cleaned before this check existed"}
    if "problem" in answer:
        detail = f"These figures weren't compared with your original file: {answer['problem']}."
        return SourceCheck(status="not_checked", detail=detail), []  # the page shows this next to the title

    compared, wrong, warnings = 0, [], []
    for h in headlines:
        compared += 1
        theirs = answer["headlines"].get(h.label)
        if not _same(h.value, theirs):
            wrong.append(h.label)
            mine, file = _both(h.value, theirs, h.unit, symbol)
            warnings.append(f"{h.label} is {mine} here, but your original file gives {file}.")
    for id_, (title, result) in results.items():
        ours, theirs = dict(zip(result.labels, result.values)), answer["charts"].get(id_, {})
        every = list(dict.fromkeys([*ours, *theirs]))
        compared += len(every)
        bad = [k for k in every if k not in ours or k not in theirs or not _same(ours[k], theirs[k])]
        if bad or len(ours) != len(result.labels):
            wrong.append(id_)
            k = bad[0] if bad else result.labels[0]
            mine, file = _both(ours.get(k), theirs.get(k), result.unit, symbol)
            mine, file = mine if k in ours else "missing", file if k in theirs else "nothing"
            more = f", and {len(bad) - 1} more differ" if len(bad) > 1 else ""
            warnings.append(f"{title}: {k} is {mine} here, but your original file gives {file}{more}.")
    if wrong:
        return SourceCheck(status="different", compared=compared, wrong=wrong, detail="Some figures don't match your original file."), warnings
    detail = f"All {compared:,} totals and chart figures were worked out again from your original file, by a separate program, and agree. Text that people type isn't checked."
    return SourceCheck(status="matched", compared=compared, detail=detail), []
