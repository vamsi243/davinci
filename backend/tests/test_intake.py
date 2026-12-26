"""Tests for upload profiling, sampling and column mapping. Run: PYTHONPATH=. python tests/test_intake.py"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import duckdb

from app.engine.pointer_store import PointerStore
from app.intake.ai_mapping import build_payload, suggest_with_ai
from app.intake.mapping import suggest_mapping
from app.intake.profile import profile
from app.intake.sample import smart_sample
from app.intake.session import IntakeSession, MappingChoice, SavedMappings
from app.intake.source import Source
from app.intake.target import load_target
from app.intake.transform import TransformError, build_config, generate_script, transform
from app.intake.transform_template import number_sql


def _write(text: str, encoding: str = "utf-8") -> Path:
    path = Path(tempfile.mkdtemp()) / "it's a file.csv"
    path.write_text(text, encoding=encoding)
    return path


def _sales(n: int = 400) -> str:
    """A rare broken date and amount sit on one row each, and one region appears once."""
    lines = ["Order ID,Order Date,Sales,Customer Email,State"]
    for i in range(n):
        date = "not a date" if i == 250 else f"{i % 28 + 1:02d}/03/2026"
        amount = "oops" if i == 300 else f'"$1,{i % 900 + 100}.50"'
        lines.append(f"A-{i},{date},{amount},p{i}@example.com,{'TAS' if i == 350 else 'NSW'}")
    return "\n".join(lines)


def test_profile_reads_formats_over_all_rows() -> None:
    with Source(_write(_sales())) as src:
        by = {c.header: c for c in profile(src).columns}
    assert by["Order Date"].kind == "date" and by["Order Date"].date_format == "%d/%m/%Y"
    assert by["Order Date"].unparsed == 1 and not by["Order Date"].ambiguous_dates
    assert by["Sales"].kind == "number" and by["Sales"].unparsed == 1 and by["Sales"].min == 1100.5


def test_ambiguous_dates_and_negative_brackets() -> None:
    with Source(_write("Order Date,Sales\n" + "\n".join(f"0{i % 9 + 1}/04/2026,(5{i}.00)" for i in range(20)))) as src:
        date, sales = profile(src).columns
    assert date.ambiguous_dates and sales.max == -50.0


def test_sample_is_repeatable_covers_rare_rows_and_masks() -> None:
    with Source(_write(_sales())) as src:
        prof = profile(src)
        a, b, c = (smart_sample(src, prof, 60, seed) for seed in (1, 1, 2))
    assert a == b and a != c and len(a.rows) == 60
    for s in (a, c):  # whatever the seed
        assert {251, 301, 351} <= {r.row_number for r in s.rows}
        assert {"Order ID", "Customer Email"} <= set(s.masked_columns)
        assert "example.com" not in s.model_dump_json()


def test_mapping_ignores_misleading_columns() -> None:
    text = "Order ID,Ship Date,Unit Price,Order Total\n" + "\n".join(f"A{i},2026-01-0{i % 9 + 1},{i}.5,{i}.9" for i in range(50))
    with Source(_write(text)) as src:
        result = suggest_mapping(src, profile(src), load_target("sales"))
    assert {s.field: s.column for s in result.suggestions if s.column} == {"order_id": "Order ID"}
    assert result.missing_required == ["Order date", "Product line", "Revenue"]


def test_profit_is_not_margin_and_region_beats_state() -> None:
    text = "Order ID,State,Region,Profit\n" + "\n".join(f"A{i},Texas,West,{i}.5" for i in range(50))
    with Source(_write(text)) as src:
        result = suggest_mapping(src, profile(src), load_target("sales"))
    got = {s.field: s.column for s in result.suggestions}
    assert got["region"] == "Region" and got["margin_pct"] is None


def test_date_question_shows_a_date_that_differs() -> None:
    days = ["09/09/2026"] * 5 + ["03/04/2026"] * 2
    with Source(_write("Order Date\n" + "\n".join(days))) as src:
        questions = suggest_mapping(src, profile(src), load_target("sales")).questions
    assert [o.label for o in questions[0].options] == ["3 April 2026", "4 March 2026"]


def test_small_and_odd_files() -> None:
    for text in ("Order ID,Sales\n", "Order ID,Sales\nA1,\n", 'a "quoted" col,Sales\nx,1\n'):
        with Source(_write(text)) as src:
            prof = profile(src)
            smart_sample(src, prof)
            suggest_mapping(src, prof, load_target("sales"))


def test_app_accepts_real_world_files() -> None:
    store = PointerStore(Path(tempfile.mkdtemp()), sample_rows=100)
    path = _write("Product Name,Postal Code,lifetime_value\nCafé,2000,5\nThé,3000,7\n", encoding="latin-1")
    meta = store.register_file(path, dataset_id="ds_x")
    assert {c.name: c.semantic_type for c in meta.columns}["lifetime_value"] == "numeric"
    rows, _, _ = store.execute_aggregation("ds_x", "Product Name", "lifetime_value")
    assert rows[0]["dimension"] == "Thé"
    with Source(path) as src:
        assert profile(src).columns[0].top_values[0][0] == "Café"


ODD = "Receipt,Merchandise,Takings,Shipped On,Contact Name\n" + "\n".join(
    f"R-{i},{'Lamp' if i % 2 else 'Desk'},{i}.25,2026-01-{i % 28 + 1:02d},Jane Doe{i}" for i in range(80)
)


def _fake_model(answer: list[dict], seen: list[str]):
    """Stands in for the AI: records what it is shown and replies with `answer`."""
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    def reply(messages, info):
        seen.append(str(messages))
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {"matches": answer})])

    return FunctionModel(reply)


def test_ai_suggestions_are_checked_and_never_see_private_values() -> None:
    session = IntakeSession(_write(ODD), load_target("sales"))
    match = lambda f, c: {"field": f, "column": c, "reason": "because"}  # noqa: E731
    answer = [
        match("product_line", "Merchandise"),  # good
        match("revenue", "Takings"),  # good
        match("region", "Merchandise"),  # column already used
        match("units", "Contact Name"),  # text cannot be a number
        match("order_date", "Shipped On"),  # ruled out by the target definition
        match("segment", "Invented"),  # no such column
        match("made_up", "Receipt"),  # no such field
    ]
    seen: list[str] = []
    sample = session.sample(200, 42)
    found = asyncio.run(suggest_with_ai(session.profile, sample, session.target, session.mapping, _fake_model(answer, seen)))
    assert {s.field: s.column for s in found} == {"product_line": "Merchandise", "revenue": "Takings"}
    assert all(s.status == "confirm" and s.source == "ai" for s in found)
    assert "Lamp" in seen[0] and "Jane" not in seen[0]
    payload = json.dumps(build_payload(session.profile, sample, session.target, session.mapping))
    assert "Jane" not in payload and len(payload) < 10_000


def test_check_and_remember_a_mapping() -> None:
    target = load_target("sales")
    session = IntakeSession(_write(ODD), target)
    ok = {"order_id": "Receipt", "product_line": "Merchandise", "revenue": "Takings", "order_date": "Shipped On"}
    assert session.check(MappingChoice(columns=ok)).errors == []
    assert "Order date" in session.check(MappingChoice(columns={**ok, "order_date": None})).errors[0]
    assert session.check(MappingChoice(columns={**ok, "region": "Receipt"})).errors == ['"Receipt" is used more than once']
    assert "revenue" in session.check(MappingChoice(columns={**ok, "revenue": "Contact Name"})).warnings
    saved = SavedMappings(Path(tempfile.mkdtemp()))
    choice = MappingChoice(columns=ok)
    saved.save(target, ["a", "b"], choice)
    assert saved.load(target, ["b", "a"]) == choice and saved.load(target, ["a"]) is None


def test_numbers_are_read_or_refused_never_guessed() -> None:
    cases = {"1200": 1200, "$1,200.50": 1200.5, "12.5%": 12.5, "AUD 40": 40, "(1,200.00)": -1200, "12,34,567.8": 1234567.8}
    cases.update({"1.234,56": None, "1,5": None, "1,2345": None, "abc": None})
    for value, expected in cases.items():
        assert duckdb.execute(f"SELECT {number_sql('x')} FROM (SELECT ? AS x)", [value]).fetchone()[0] == expected, value


NASTY = "x'); import os #\"{}\\"


def test_script_stands_alone_and_file_text_stays_data() -> None:
    header = NASTY.replace('"', '""')
    lines = [f'"{header}",Date,Item,Sales'] + [f"A{i},2026-01-0{i % 9 + 1},Lamp' OR 1=1,{i}.5" for i in range(40)]
    path = _write("\n".join(lines))
    session = IntakeSession(path, load_target("sales"))
    choice = MappingChoice(columns={"order_id": NASTY, "order_date": "Date", "product_line": "Item", "revenue": "Sales"})
    out = Path(tempfile.mkdtemp())
    report = transform(session, path, choice, out)
    assert report["rows_clean"] == 40 and all(c["ok"] for c in report["checks"])
    assert generate_script(build_config(session.profile, session.target, choice)) == (out / "transform.py").read_text()
    # Next month: same script, new file. A file with other columns is refused clearly.
    again = [sys.executable, str(out / "transform.py")]
    assert subprocess.run([*again, str(path), str(out / "next")], capture_output=True).returncode == 0
    other = subprocess.run([*again, str(_write("a,b\n1,2\n")), str(out / "other")], capture_output=True, text=True)
    assert other.returncode != 0 and "no column called" in other.stderr


def test_mixed_currency_and_many_bad_rows_are_reported() -> None:
    rows = [f"A{i},2026-01-01,Lamp,{'NZD' if i % 2 else 'AUD'} {i}" if i % 5 else f"A{i},2026-01-01,Lamp," for i in range(50)]
    path = _write("Order ID,Date,Item,Sales\n" + "\n".join(rows))
    session = IntakeSession(path, load_target("sales"))
    choice = MappingChoice(columns={"order_id": "Order ID", "order_date": "Date", "product_line": "Item", "revenue": "Sales"})
    report = transform(session, path, choice, Path(tempfile.mkdtemp()))
    assert [c["label"] for c in report["checks"] if not c["ok"]] == ["Few rows were left out", "Only one currency"]
    choice.columns["order_date"] = "Item"
    try:
        transform(session, path, choice, Path(tempfile.mkdtemp()))
        raise AssertionError("text accepted as dates")
    except TransformError as exc:
        assert "look like dates" in str(exc)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
