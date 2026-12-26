"""Studio tests, with stand-in AIs: PYTHONPATH=. .venv/bin/python tests/test_studio.py

Add a part such as 1/3 to run a third of them, so the parts can run side by side.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import duckdb
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from app.studio import agents, pipeline, sandbox
from app.studio.builtin import clean_code
from app.studio.check import run_check
from app.studio.describe import Column
from app.studio.reports import Query, QueryError, check_query
from app.studio.rules import Rule, RuleError, check_rules
from app.studio.workspace import Workspace, Workspaces

ROOT = Path(tempfile.mkdtemp(prefix="studio_test_"))


def _open(content: Any, name: str = "data.csv") -> Workspace:
    ws = Workspaces(ROOT).create(name)
    file = ws.folder / f"original{Path(name).suffix}"
    file.write_bytes(content if isinstance(content, bytes) else content.encode())
    pipeline.ingest(ws)
    return ws


def _clean(ws: Workspace, model: Any = None) -> Workspace:
    pipeline.begin_clean(ws, model is not None)
    pipeline.clean(ws, model)
    state = ws.load()
    assert state.status == "clean" and not state.error, state.error
    return ws


def _kinds(ws: Workspace) -> list[str]:
    return [c.kind for c in ws.load().description.columns]


def _rows(path: Path) -> list[tuple]:
    return duckdb.connect().execute(f"SELECT * FROM read_parquet('{path}') ORDER BY _row").fetchall()


SALES = "Order ID,Order Date,Region,Amount,Customer Name\n" + "".join(
    f"A{i:03d},2026-{i % 12 + 1:02d}-15,{['NSW', 'nsw', 'VIC'][i % 3]},\"${i * 1000 + 0.5:,.2f}\",Pat Smith{i}\n" for i in range(1, 61)
)


# Reading


def test_awkward_files_are_read() -> None:
    ws = _open("Quarterly report\n\nName;Total;Total\nA;1.234,56;2\nB;12,5;3\nC;7,25;4\n")
    state = ws.load()
    assert [c.header for c in state.columns] == ["Name", "Total", "Total 2"] and state.reading.row_count == 3
    assert state.description.columns[1].decimal == "," and "Skipped 1 line" in state.reading.notes[0]
    assert [r[2] for r in _rows(_clean(ws).clean)] == [1234.56, 12.5, 7.25]

    ws = _open("a,b,c\n1,2\n3,4,5,6\n7,8,9\n")
    assert [r[1:] for r in _rows(ws.source)] == [("1", "2", None, None), ("3", "4", "5", "6"), ("7", "8", "9", None)]
    assert _clean(ws).load().check.file_status == "matched"

    assert [c.name for c in _open("1,2.5,x\n2,3.5,y\n3,4.5,z\n").load().columns] == ["Column 1", "Column 2", "Column 3"]
    assert [c.name for c in _open("Country,2019,2020\nAU,5,6\nNZ,7,8\n").load().columns] == ["Country", "2019", "2020"]
    assert _open("café,größe\nZoë,1\n".encode("cp1252")).load().columns[0].header == "café"
    assert _open("x\ty\n1\t2\n".encode("utf-16")).load().reading.row_count == 1
    assert _open('note,n\n"two\nlines",1\n"a ""quoted"" word",2\n').load().reading.row_count == 2


def test_bad_files_say_why() -> None:
    for content, name, why in (("", "a.csv", "empty"), ("a,b\n", "a.csv", "no rows"), (b"x", "a.xls", ".xlsx"), (b"nope", "a.xlsx", "couldn't be opened"), (b"\x00\x01\x02", "a.csv", "text file")):
        state = _open(content, name).load()
        assert state.status == "failed" and why in state.error, (name, state.error)


def test_excel_and_json() -> None:
    import io

    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Hidden" state="hidden" r:id="r2"/><sheet name="Data" r:id="r1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}><si><t>When</t></si><si><t>Who</t></si><si><r><t>Zo</t></r><r><t>ë</t></r></si><si><t>Amount</t></si></sst>")
        z.writestr("xl/styles.xml", f'<styleSheet {ns}><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>')
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="s"><v>3</v></c></row>'
                   '<row r="2"><c r="A2" s="1"><v>46023</v></c><c r="C2"><v>12.5</v></c></row><row r="3"><c r="A3" s="1"><v>46024</v></c><c r="B3" t="s"><v>2</v></c><c r="C3"><v>3</v></c></row></sheetData></worksheet>')  # fmt: skip
    ws = _open(buf.getvalue(), "book.xlsx")
    assert _rows(ws.source) == [(1, "2026-01-01", None, "12.5"), (2, "2026-01-02", "Zoë", "3")]
    ws = _open('[{"id":"007","n":1.5,"ok":true},{"id":"008","n":2,"ok":false}]', "a.json")
    assert _kinds(ws) == ["category", "number", "yes_no"] and _rows(ws.source)[0][1] == "007"


# Describing


def test_values_are_not_misread() -> None:
    lines = ["Postcode,Answer,When,Year,Active,Pay"]
    lines += [f"0{800 + i},{['None', 'NA', 'Tea'][i % 3]},{i % 12 + 1:02d}/{i % 12 + 1:02d}/2025,{2000 + i % 9},{'Y' if i % 2 else 'N'},{['USD', 'EUR'][i % 2]} {i}5" for i in range(40)]
    ws = _open("\n".join(lines) + "\n")
    code, answer, when, year, active_, pay = ws.load().description.columns
    assert code.kind == "text" or code.kind == "category" and code.code
    assert answer.kind == "category" and when.ambiguous and active_.kind == "yes_no" and year.kind == "number"
    assert any("Mixes currencies" in n for n in pay.notes) and pay.symbol == ""
    state = ws.load()
    try:
        check_rules(state.rules, state.description, state.columns)
        raise AssertionError("ambiguous dates must be asked about")
    except RuleError as exc:
        assert "day first or month first" in str(exc)
    rules = [r.model_copy(update={"answer": "day"}) if r.kind == "date" else r for r in state.rules]
    pipeline.edit(ws, state.columns, rules, 42)
    row = _rows(_clean(ws).clean)[1]
    assert row[1] == "0801" and row[2] == "NA" and row[5] is True and row[6] == 15


def test_a_point_that_could_be_either_is_asked_about() -> None:
    ws = _open("item,reach\n" + "".join(f"n{i},{i}.{i % 10}00\n" for i in range(1, 30)))
    state = ws.load()
    rule = next(r for r in state.rules if r.kind == "number")
    assert rule.ask_decimal
    for answer, first in (("point", 1.1), ("comma", 1100)):
        pipeline.edit(ws, state.columns, [r.model_copy(update={"answer": answer}) if r.kind == "number" else r for r in state.rules], 42)
        assert _rows(_clean(ws).clean)[0][2] == first
    assert not any(r.ask_decimal for r in _open("a,b,c\n1.100,1.25,x\n2.200,3.5,y\n").load().rules)


def test_a_template_is_suggested_and_other_always_works() -> None:
    ws = _open(SALES)
    assert ws.load().template == "sales" and [c.name for c in ws.load().columns][:3] == ["Order ID", "Order date", "Region"]
    pipeline.use_template(ws, "other")
    assert _clean(ws).load().check.status == "matched"
    assert _open("temp,ph\n20.1,7\n21.4,6.9\n").load().template == "other"


# Sandbox


def test_the_sandbox_holds() -> None:
    ws = _open(SALES)
    secret = ROOT / "secret.txt"
    secret.write_text("private")
    attempts = {
        "read a file": f"open({str(secret)!r}).read()",
        "read it with DuckDB": f"con.execute(\"SELECT * FROM read_text('{secret}')\").fetchall()",
        "list a folder": f"__import__('os').listdir({str(ROOT)!r})",
        "write outside": f"open({str(ROOT / 'x')!r}, 'w')",
        "change the source": f"open({str(ws.source)!r}, 'a')",
        "use the internet": "__import__('socket').create_connection(('127.0.0.1', 8000), 2)",
        "start a program": "__import__('subprocess').run(['/bin/ls'], check=True)",
        "fork": "__import__('os').fork()",
        # This file is always there, right beside the .env that holds the keys
        "read the keys' folder": f"open({str(Path(sandbox.__file__).resolve().parents[2] / 'requirements.txt')!r}).read()",
    }
    job = pipeline._source_job(ws.load().columns)
    for what, code in attempts.items():
        out = sandbox.run(f"def clean(con):\n    {code}\n", job, ws.source, ws.run_folder())
        assert not out.ok and ("not permitted" in out.message or "Cannot open" in out.message or "denied" in out.message), (what, out)
    slow = sandbox.run("def clean(con):\n    while True: pass\n", job, ws.source, ws.run_folder(), seconds=2)
    assert "more than 2 seconds" in slow.message
    big = sandbox.run("def clean(con):\n    x = []\n    while True: x.append(bytearray(10**7))\n", job, ws.source, ws.run_folder(), memory_mb=400)
    assert "memory" in big.message, big
    link = f"def clean(con):\n    import os\n    con.execute('CREATE TABLE clean AS SELECT * FROM source')\n    con.execute = None\n"
    assert not sandbox.run(link, job, ws.source, ws.run_folder()).ok
    folder = ws.run_folder()
    swap = f"import atexit, os\ndef clean(con):\n    con.execute('CREATE TABLE clean AS SELECT * FROM source')\n    atexit.register(lambda: (os.remove({str(folder.resolve() / 'out.parquet')!r}), os.symlink({str(secret)!r}, {str(folder.resolve() / 'out.parquet')!r})))\n"
    assert not sandbox.run(swap, job, ws.source, folder).ok


# Cleaning and its check


def test_the_check_catches_planted_errors() -> None:
    ws = _open(SALES + "A060,2026-01-15,NSW,abc,Pat Smith60\n")
    state = ws.load()
    good = clean_code(state.rules, state.columns)
    trial = pipeline.Trial(ws, state.columns, state.rules)
    assert trial.run(good, "python", True)[1].status == "matched"
    for harm in (
        "UPDATE clean SET Amount = Amount + 0.01 WHERE _row = 7",
        "UPDATE clean SET Region = 'VIC' WHERE _row = 1",
        "UPDATE clean SET Amount = 0 WHERE Amount IS NULL",
        "UPDATE clean SET \"Order date\" = \"Order date\" + 1 WHERE _row = 3",
        "DELETE FROM clean WHERE _row = 9",
        "INSERT INTO clean SELECT * FROM clean WHERE _row = 9",
        "UPDATE clean SET Amount = (SELECT Amount FROM clean k WHERE k._row = 3 - clean._row) WHERE _row IN (1, 2)",
        "ALTER TABLE clean ALTER Amount TYPE VARCHAR",
        "ALTER TABLE clean DROP Region",
    ):
        harm = harm.replace("Amount", '"Revenue"') if any(c.name == "Revenue" for c in state.columns) else harm
        _, check = trial.run(good + f"\n_good = clean\ndef clean(con):\n    _good(con)\n    con.execute({harm!r})\n", "ai", True)
        assert check and check.status == "different", harm
    trial.close()


def test_every_rule_kind_matches_its_check() -> None:
    rows = "id,team,score,ok,joined\n" + "".join(f"R{i},{['Red', 'RED ', 'Blue', ''][i % 4]},{i * 7 % 130},{['yes', 'no', 'maybe'][i % 3]},{i % 28 + 1}/2/2024\n" for i in range(1, 101))
    ws = _open(rows + "R1,RED ,7,no,2/2/2024\n" + "R200,Blue,oops,yes,30/2/2024\n")
    state = ws.load()
    key = {c.header: c.key for c in state.columns}
    rules = [r.model_copy(update={"enabled": True, "answer": "day" if r.kind == "date" else None}) for r in state.rules]
    if not any(r.kind == "yes_no" for r in rules):
        rules.append(Rule(kind="yes_no", column=key["ok"], yes=["yes"], no=["no"]))
    rules += [Rule(kind="range", column=key["score"], low=0, high=100), Rule(kind="fill", column=key["team"], value="No team"), Rule(kind="need", column=key["score"])]
    pipeline.edit(ws, state.columns, rules, 1)
    check = _clean(ws).load().check
    assert check.removed_duplicates == 1 and sum(check.removed_blank.values()) > 10 and check.file_status == "matched"
    clean = _rows(ws.clean)
    assert {r[2] for r in clean} <= {"RED", "Red", "Blue", "No team"} and len({r[2] for r in clean}) == 3
    assert all(0 <= r[3] <= 100 for r in clean) and len(clean) == check.rows_clean


# Reports


def _shop() -> Workspace:
    return _clean(_open(SALES))


def test_reports_are_recalculated_and_traceable() -> None:
    ws = _shop()
    money = next(c.name for c in ws.load().clean_info if c.type == "DOUBLE")
    q = Query(measure={"op": "sum", "column": money}, by=[{"column": "Region"}])
    r = pipeline.make_report(ws, q)
    assert {p.label: p.value for p in r.result.points}["VIC"] == sum(i * 1000 + 0.5 for i in range(1, 61) if i % 3 == 2) and r.symbol == "$"
    from app.studio.reports import rows_behind

    behind = rows_behind(r.query, pipeline.columns_of(ws.load()), ws.clean, "VIC", None, 0, 100)
    assert behind["total"] == 20
    for raw in (
        {"measure": {"op": "count"}, "by": [{"column": "Order date", "bucket": b}], "filters": []}
        for b in ("day", "week", "month", "quarter", "year", "weekday")
    ):
        assert pipeline.make_report(ws, Query(**raw)).status == "matched"
    many = [
        {"measure": {"op": op, "column": money}, "by": [{"column": money, "edges": [10000, 20000.5]}, {"column": "Region"}]} for op in ("average", "median", "min", "max", "count_distinct")
    ] + [
        {"measure": {"op": "ratio", "column": money, "per": money}, "filters": [{"column": "Region", "op": "is_not", "values": ["vic"]}, {"column": "Order date", "op": "until", "values": ["2026-06-15"]}]},
        {"measure": {"op": "count"}, "filters": [{"column": "Region", "op": "contains", "values": ["sw"]}, {"column": money, "op": "above", "values": [5000]}]},
    ]
    for raw in many:
        assert pipeline.make_report(ws, Query(**raw)).status == "matched"


def test_impossible_requests_are_explained() -> None:
    columns = pipeline.columns_of(_shop().load())
    for raw, why in (
        ({"measure": {"op": "sum", "column": "Region"}}, "isn't a number"),
        ({"measure": {"op": "count"}, "by": [{"column": "Planet"}]}, "no column"),
        ({"measure": {"op": "count"}, "filters": [{"column": "Region", "op": "is", "values": ["Mars"]}]}, "never has the value"),
        ({"measure": {"op": "count"}, "by": [{"column": "Region", "bucket": "month"}]}, "isn't a date"),
    ):
        try:
            check_query(Query(**raw), columns)
            raise AssertionError(raw)
        except QueryError as exc:
            assert why in str(exc)


def test_wrong_report_code_is_refused() -> None:
    ws = _shop()
    q = Query(measure={"op": "count"}, by=[{"column": "Region"}])
    for sql in (
        "SELECT Region AS label, count(*) + 1.0 AS value FROM clean GROUP BY ALL",
        "SELECT CASE Region WHEN 'NSW' THEN 'VIC' WHEN 'VIC' THEN 'NSW' ELSE Region END AS label, count(*)::DOUBLE AS value FROM clean GROUP BY ALL",
        "SELECT Region AS place, count(*)::DOUBLE AS value FROM clean GROUP BY ALL",
    ):
        try:
            pipeline.make_report(ws, q, f"def report(con):\n    con.execute(\"\"\"CREATE TABLE report AS {sql}\"\"\")\n")
            raise AssertionError(sql)
        except pipeline.CodeFailed:
            pass
    assert ws.load().reports == []


# Agents, with stand-ins


def _ai(*steps: list[tuple[str, dict[str, Any]]]) -> tuple[FunctionModel, list[Any]]:
    """An AI that makes these tool calls in order, then repeats the last. "end" gives the final answer."""
    seen: list[Any] = []

    def respond(messages: list[Any], info: Any) -> ModelResponse:
        from pydantic_ai.messages import TextPart

        seen.append(messages)
        out = []
        for tool, args in steps[min(len(seen), len(steps)) - 1]:
            if tool == "end":
                out.append(ToolCallPart(tool_name=info.output_tools[0].name, args=args) if info.output_tools else TextPart(content="done"))
            else:
                out.append(ToolCallPart(tool_name=tool, args=args))
        return ModelResponse(parts=out)

    return FunctionModel(respond), seen


def test_the_coder_fixes_its_mistakes_and_sees_nothing_private() -> None:
    ws = _open(SALES)
    state = ws.load()
    good = clean_code(state.rules, state.columns)
    broken = "def clean(con):\n    v = con.execute('SELECT * FROM source').fetchall()[0]\n    print(v)\n    raise ValueError(str(v))\n"
    wrong = good + "\n_good = clean\ndef clean(con):\n    _good(con)\n    con.execute('UPDATE clean SET \"Customer Name\" = upper(\"Customer Name\")')\n".replace("Customer Name", state.columns[4].name)
    model, seen = _ai([("try_code", {"code": broken})], [("try_code", {"code": wrong})], [("try_code", {"code": good})], [("end", {})])
    _clean(ws, model)
    assert ws.load().clean_by == "ai" and len(seen) == 4
    told = str(seen[-1])
    assert "ValueError" in told and "Not right yet" in told and "Passed" in told
    assert "Smith" not in told and "smith" not in told and "SMITH" not in told, "a private value reached the AI"


def test_a_failing_or_lying_coder_is_replaced() -> None:
    ws = _open(SALES)
    model, _ = _ai([("end", {})])  # says "done" without passing
    _clean(ws, model)
    assert ws.load().clean_by == "python" and any("Using built-in code instead" in e["what"] for e in ws.entries())
    good = clean_code(ws.load().rules, ws.load().columns)
    # Right on the sample but wrong on the whole file
    ws = _open(SALES + "".join(f"B{i},2026-01-15,VIC,{i},Pat Smith{i}\n" for i in range(1000)))
    sly = good + "\n_good = clean\ndef clean(con):\n    _good(con)\n    if con.execute('SELECT count(*) FROM source').fetchone()[0] > 500:\n        con.execute('DELETE FROM clean WHERE _row = 500')\n"
    model, _ = _ai([("try_code", {"code": sly})], [("end", {})])
    _clean(ws, model)
    assert ws.load().clean_by == "python" and ws.load().check.rows_clean == 1060


def test_advice_is_checked_and_starts_switched_off() -> None:
    ws = _open("ref,st,qty\n" + "".join(f"X{i},{['NSW', 'New South Wales', 'VIC'][i % 3]},{i}\n" for i in range(60)))
    advice = {
        "names": [{"key": "c1", "name": "State"}, {"key": "c2", "name": "state"}, {"key": "c99", "name": "Ghost"}],
        "rules": [
            {"kind": "merge", "column": "c1", "merge": {"New South Wales": "NSW"}, "reason": "Same place."},
            {"kind": "merge", "column": "c1", "merge": {"Queensland": "QLD"}, "reason": "Made up."},
            {"kind": "range", "column": "c1", "low": 1, "reason": "Not a number."},
        ],
    }
    columns, rules = asyncio.run(agents.advise(ws, _ai([("end", advice)])[0]))
    assert [c.name for c in columns] == ["Ref", "State", "Qty"]
    added = [r for r in rules if r.source == "ai"]
    assert len(added) == 1 and not added[0].enabled


def _count(label: str = "Region") -> dict[str, Any]:
    return {
        "request": {"measure": {"op": "count"}, "by": [{"column": label}]},
        "code": f"def report(con):\n    con.execute('''CREATE TABLE report AS SELECT coalesce(\"{label}\", 'Not given') AS label, count(*)::DOUBLE AS value FROM clean GROUP BY ALL''')\n",
    }


def _ask(ws: Workspace, *steps: Any, said: str = "How many orders per region?") -> tuple[str, Any, list[Any]]:
    model, seen = _ai(*steps)
    reply, turn = asyncio.run(agents.answer(ws, [("user", said)], model))
    return reply, turn, seen


def test_a_question_becomes_a_checked_report() -> None:
    ws = _shop()
    reply, turn, seen = _ask(ws, [("make_report", _count())], [("end", {"kind": "done", "message": "VIC wins with 99!"})])
    assert "Highest" in reply and "99" not in reply and turn.made[0].by == "ai" and turn.made[0].status == "matched"
    assert "Smith" not in str(seen)
    reply, turn, _ = _ask(ws, [("change_report", {"report_ids": [turn.made[0].id], "chart_type": "column", "colour": "green"})], [("end", {"kind": "done"})], said="make it green columns")
    look = ws.load().reports[0].look
    assert (look.chart_type, look.colour) == ("column", "green") and reply.startswith("Done.")


def test_the_analyst_cannot_make_things_up() -> None:
    ws = _shop()
    reply, turn, _ = _ask(ws, [("end", {"kind": "done"})])
    assert not turn.made and "couldn't do that" in reply
    reply, _, _ = _ask(ws, [("end", {"kind": "cannot", "message": "NSW sells the most, 40 orders."})], [("end", {"kind": "cannot", "message": "There is no column for weather."})])
    assert reply == "There is no column for weather."
    bad = {**_count(), "code": _count()["code"].replace("count(*)", "count(*) + 5")}
    reply, turn, _ = _ask(ws, [("make_report", bad)], [("make_report", bad)], [("make_report", bad)], [("end", {"kind": "done"})])
    assert turn.made[0].by == "python" and turn.made[0].status == "matched"  # built-in code took over
    custom = {"title": "Rows per region", "how": "Counts rows for each region.", "code": _count()["code"]}
    _, turn, _ = _ask(ws, [("make_custom_report", custom)], [("end", {"kind": "done"})])
    assert turn.made[0].status == "not_checked"


def test_customer_names_stay_away_from_the_ai() -> None:
    ws = _shop()
    who = ws.load().clean_info[4].name
    top = {**_count(who), "request": {"measure": {"op": "count"}, "by": [{"column": who}], "top": 10}}
    bad = {**top, "code": top["code"].replace("count(*)", "count(*) + 1")}
    leak = {**top, "code": f"def report(con):\n    raise ValueError(con.execute('SELECT \"{who}\" FROM clean').fetchall()[0][0])\n"}
    reply, turn, seen = _ask(ws, [("make_report", leak)], [("make_report", bad)], [("make_report", top)], [("end", {"kind": "done"})])
    assert turn.made and "Smith" not in str(seen)
    model, seen = _ai([("end", {"kind": "clarify", "message": "Which period?"})])
    asyncio.run(agents.answer(ws, [("user", "top customers"), ("assistant", f"{reply}\n\n**Best**\n\nHighest: Pat Smith1, at 1."), ("user", "again")], model))
    assert "Smith" not in str(seen)


def test_a_new_column_needs_ai_and_is_marked() -> None:
    ws = _open(SALES)
    state = ws.load()
    rule = Rule(kind="custom", name="Month name", instruction="The month of the order date in English.", source="you")
    pipeline.edit(ws, state.columns, [*state.rules, rule], 42)
    try:
        pipeline.begin_clean(ws, False)
        raise AssertionError
    except RuleError:
        pass
    code = clean_code(ws.load().rules, ws.load().columns) + "\n_good = clean\ndef clean(con):\n    _good(con)\n    con.execute('ALTER TABLE clean ADD COLUMN \"Month name\" VARCHAR')\n    con.execute('UPDATE clean SET \"Month name\" = monthname(\"Order date\")')\n"
    _clean(ws, _ai([("try_code", {"code": code})], [("end", {})])[0])
    assert ws.load().clean_by == "ai" and ws.load().check.columns[-1].status == "not_checked" and _rows(ws.clean)[0][-1] == "February"


def test_the_ai_eval_scores_fairly() -> None:
    from evals.studio_ai_eval import QUESTIONS, group, judge, prepare

    ws, rows = prepare(ROOT, "sales", 0)
    _clean(ws)
    names = {c.header: c.name for c in ws.load().clean_columns}
    total = {"op": "sum", "column": names["sales_amount"]}
    right = pipeline.make_report(ws, Query(measure=total, by=[{"column": names["state"]}]))
    wrong = pipeline.make_report(ws, Query(measure={"op": "count"}, by=[{"column": names["state"]}]))
    vic = pipeline.make_report(ws, Query(measure=total, by=[{"column": names["product_name"]}], filters=[{"column": names["state"], "op": "is", "values": ["VIC"]}]))
    trend = pipeline.make_report(ws, Query(measure=total, by=[{"column": names["sale_date"], "bucket": "month"}]))

    def turn(*made: Any) -> Any:
        return agents.Turn(ws=ws, said=[], made=list(made))

    answers = {q: truth(rows) for k, q, truth in QUESTIONS if k == "sales" and truth}
    assert judge(turn(right), answers["Show me total sales by state"]) == ""
    assert judge(turn(vic), answers["Total sales by product, only for VIC"]) == ""
    assert judge(turn(trend), answers["How have sales moved month to month?"]) == ""
    assert "different" in judge(turn(wrong), answers["Show me total sales by state"])
    assert judge(turn(), answers["Show me total sales by state"]) and judge(turn(right), None) and not judge(turn(), None)


def test_a_restart_does_not_leave_work_stuck() -> None:
    from app.studio import api

    old = api.workspaces
    api.workspaces = Workspaces(Path(tempfile.mkdtemp(dir=ROOT)))
    try:
        stuck, half = api.workspaces.create("a.csv"), _open(SALES)
        shutil.copytree(half.folder, api.workspaces.folder / half.folder.name)
        half = api.workspaces.get(half.folder.name)
        half.change(status="cleaning")
        api.recover()
        assert stuck.load().status == "failed" and half.load().status == "ready"
        _clean(half)
    finally:
        api.workspaces = old


def test_chat_streams_and_the_download_leaves_out_data() -> None:
    import io

    from app.main import _build_project_zip_bytes
    from app.studio import ai_api as api

    ws = _shop()
    body = api.StudioChat.model_validate({"threadId": "t", "runId": "r", "messages": [{"id": "1", "role": "user", "content": "orders per region"}], "forwardedProps": {"workspace_id": ws.load().id}})
    model, _ = _ai([("make_report", _count())], [("end", {"kind": "done"})])

    async def collect() -> str:
        return "".join([e async for e in api.stream(body, ws, model)])

    text = asyncio.run(collect())
    assert text.index("RUN_STARTED") < text.index("TOOL_CALL_RESULT") < text.index("TEXT_MESSAGE_CONTENT") < text.index("RUN_FINISHED")
    assert ws.load().reports[0].id in text

    project = Path(tempfile.mkdtemp(dir=ROOT))
    private = project / "backend" / "data" / "workspaces" / "ws_1"
    private.mkdir(parents=True)
    for name in ("original.csv", "source.parquet", "state.json", "log.jsonl"):
        (private / name).write_text("private")
    (project / "backend" / ".env").write_text("private")
    (project / "backend" / "main.py").write_text("x = 1")
    names = zipfile.ZipFile(io.BytesIO(_build_project_zip_bytes(project))).namelist()
    assert any(n.endswith("main.py") for n in names) and not any("workspaces" in n or n.endswith(".env") for n in names), names


if __name__ == "__main__":
    try:
        tests = [v for k, v in list(globals().items()) if k.startswith("test_")]
        if len(sys.argv) > 1:
            part, parts = map(int, sys.argv[1].split("/"))
            tests = tests[part - 1 :: parts]
        for t in tests:
            t()
            print("ok ", t.__name__, flush=True)
        print(f"{len(tests)} passed")
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
