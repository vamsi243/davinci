"""Writes a standalone Python script from a confirmed mapping, and runs it safely.

The script is transform_template.py with CONFIG filled in. No AI writes any of it, and values
from the user's file only ever appear as quoted data.
"""

from __future__ import annotations

import json
import pprint
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from app.intake.profile import SWAPPED, Profile
from app.intake.sample import Sample
from app.intake.session import IntakeSession, MappingChoice
from app.intake.source import Source
from app.intake.target import TargetDataset
from app.intake.transform_template import name, text
from app.report.source_check import check_clean, run_recount
from app.system import child_env

TEMPLATE = Path(__file__).with_name("transform_template.py")
FILES = ("transform.py", "clean.csv", "clean.parquet", "bad_rows.csv", "flags.csv", "report.json")
TIMEOUT_SECONDS = 900


class TransformError(Exception):
    """Something the user can act on."""


def build_config(prof: Profile, target: TargetDataset, choice: MappingChoice) -> dict[str, Any]:
    columns = {c.header: c for c in prof.columns}
    agree = {f for c in target.dataset_checks if c["id"] == "order_fields_agree" for f in c["fields"]} - {"order_id"}
    fields = []
    for f in target.fields:
        header = choice.columns.get(f.name)
        col = columns[header] if header else None

        def answer(question: str) -> str | None:
            return choice.answers.get(f"{question}|{header}")

        date_format = None
        if f.type == "date" and col:
            date_format = col.date_format
            if not date_format:
                raise TransformError(f'The values in "{header}" don\'t look like dates. Choose another column.')
            if col.ambiguous_dates and answer("ambiguous_dates") == "month_first":
                date_format = SWAPPED[date_format]
        on_missing = f.on_missing
        if on_missing == "ask":
            on_missing = "reject" if answer("missing_values") == "reject" else "flag"
        known = {v.lower(): k for k, others in f.known_values.items() for v in (k, *others)}
        fields.append(
            {
                "name": f.name,
                "label": f.label,
                "column": header or None,
                "type": f.type,
                "date_format": date_format,
                "multiply_by": 100 if answer("percent_scale") == "fraction" else 1,
                "on_missing": on_missing,
                "on_invalid": f.on_invalid,
                "min": f.min,
                "max": f.max,
                "warn_below": f.warn_below,
                "known_values": known,
                "same_within_order": f.name in agree,
                "generate": f.if_unmapped == "generate",
            }
        )
    revenue = choice.columns.get("revenue")
    return {
        "target": f"{target.name}_v{target.version}",
        "revenue_is_order_total": choice.answers.get(f"repeated_order_total|{revenue}") == "order_total",
        "fields": fields,
    }


def generate_script(config: dict[str, Any]) -> str:
    template = TEMPLATE.read_text(encoding="utf-8")
    marker = "\nCONFIG = {}\n"
    assert template.count(marker) == 1
    literal = pprint.pformat(config, width=110, sort_dicts=False)
    return template.replace(marker, f"\n# Your confirmed column matches and answers.\nCONFIG = {literal}\n")


def run_script(script: Path, source: Path, out: Path) -> dict[str, Any]:
    """Run in a separate process with a time limit and without the app's API keys."""
    command = [sys.executable, "-I", str(script), str(source.resolve()), str(out.resolve())]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT_SECONDS, env=child_env(), cwd=out)
    except subprocess.TimeoutExpired as exc:
        raise TransformError("Cleaning took too long and was stopped.") from exc
    if done.returncode:
        last_line = (done.stderr.strip().splitlines() or ["unknown error"])[-1]
        raise TransformError(f"The script stopped: {last_line[:300]}")
    return json.loads((out / "report.json").read_text(encoding="utf-8"))


def _write_sample(src: Source, sample: Sample, path: Path) -> None:
    """The sample's real, unmasked rows. Used locally and deleted straight after."""
    columns = ", ".join(f"c{i} AS {name(h)}" for i, h in enumerate(src.headers))
    ids = ", ".join(str(r.row_number - 1) for r in sample.rows) or "-1"
    src.con.execute(f"COPY (SELECT {columns} FROM src WHERE rowid IN ({ids}) ORDER BY rowid) TO {text(path)} (HEADER)")


def transform(session: IntakeSession, source: Path, choice: MappingChoice, out: Path) -> dict[str, Any]:
    """Generate the script, prove it on the sample, then run it on the full file."""
    out.mkdir(parents=True, exist_ok=True)
    script = out / "transform.py"
    config = build_config(session.profile, session.target, choice)
    script.write_text(generate_script(config), encoding="utf-8")
    sample = session.sample(200, 42)
    with tempfile.TemporaryDirectory(prefix="davinci_") as tmp:
        folder = Path(tmp)
        with session.lock:
            _write_sample(session.src, sample, folder / "sample.csv")
        (folder / "out").mkdir()
        tested = run_script(script, folder / "sample.csv", folder / "out")
    # The sample is full of odd rows on purpose, so only the accounting has to hold.
    broken = [c["label"] for c in tested["checks"] if not c["ok"] and c["label"] in ("Every row is accounted for", "Revenue adds up")]
    if broken:
        raise TransformError("The test on the sample failed: " + ", ".join(broken))
    with ThreadPoolExecutor(1) as pool:  # both read the whole file, so do them at the same time
        recount = pool.submit(run_recount, config, session.src.headers, source, out)
        report = run_script(script, source, out)
        report["checks"].append(check_clean(report, recount.result()))
    report["sample_rows_tested"] = tested["rows_in_file"]
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report
