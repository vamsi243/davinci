"""Report tests: PYTHONPATH=. .venv/bin/python tests/test_report.py"""

from __future__ import annotations

import io
import json
import tempfile
import zipfile
from pathlib import Path

import duckdb
import pandas as pd
from pydantic import ValidationError

from app.report.analyses import CleanData, show
from app.report.report import Look, ReportEdit, ReportStore, build_report

COLUMNS = ["order_id", "line_number", "order_date", "region", "product_line", "segment", "revenue", "units", "discount_pct", "margin_pct"]


def _run(rows: list[dict], **report: object) -> Path:
    """A finished cleaning run, as the transform step leaves it."""
    folder = Path(tempfile.mkdtemp())
    df = pd.DataFrame(rows).reindex(columns=COLUMNS)
    df.to_csv(folder / "clean.csv", index=False)
    types = ["VARCHAR", "BIGINT", "DATE", "VARCHAR", "VARCHAR", "VARCHAR", "DOUBLE", "BIGINT", "DOUBLE", "DOUBLE"]
    columns = ", ".join(f"'{c}': '{t}'" for c, t in zip(COLUMNS, types))
    read = f"read_csv('{folder / 'clean.csv'}', header=true, columns={{{columns}}}, quote='\"', escape='\"')"
    duckdb.connect().execute(f"COPY (SELECT * FROM {read}) TO '{folder / 'clean.parquet'}' (FORMAT parquet)")
    run = {"rows_left_out": 0, "revenue_is_order_total": False, "currencies": [], "checks": [], **report}
    (folder / "report.json").write_text(json.dumps(run))
    return folder


def _rows(n: int = 24, **extra: object) -> list[dict]:
    return [
        {"order_id": f"A{i}", "order_date": f"2026-{i % 6 + 1:02d}-10", "product_line": f"P{i % 3}", "revenue": 10.0 * (i + 1), **extra}
        for i in range(n)
    ]


def test_only_supported_analyses_are_offered_with_reasons() -> None:
    with CleanData(_run(_rows(region="NSW"))) as data:
        found = data.suggest()
        assert [a.id for a in found.available] == ["revenue_by_date", "revenue_by_product_line"]
        reasons = {u.title: u.reason for u in found.unavailable}
        assert "only one region" in reasons["Revenue by region"] and "no margin column" in reasons["Margin by product line"]
        assert [h.label for h in data.headlines()] == ["Revenue", "Orders", "Average order value"]


def test_long_lists_odd_names_and_blanks_still_add_up() -> None:
    rows = _rows(60)
    for i, row in enumerate(rows):
        row["product_line"] = f"O'Brien \"{i % 14}\" <b>" if i % 15 else None
    with CleanData(_run(rows)) as data:
        result = data.run_analysis("revenue_by_product_line")
    assert len(result.labels) == 11 and result.labels[-1].startswith("All others (") and result.check_ok
    assert abs(sum(result.values) - sum(r["revenue"] for r in rows)) < 1e-6


def test_time_gaps_show_as_zero_and_part_months_are_called_out() -> None:
    rows = [r for r in _rows(60) if r["order_date"] != "2026-03-10"] + _rows(1, order_date=None)
    with CleanData(_run(rows)) as data:
        result = data.run_analysis("revenue_by_date")
    assert result.labels[2] == "Mar 2026" and result.values[2] == 0
    assert any("incomplete" in n for n in result.notes) and any("1 row has no date" in n for n in result.notes)
    assert result.check_ok


def test_refunds_do_not_produce_silly_shares() -> None:
    rows = _rows(6) + [{"order_id": "R", "order_date": "2026-01-01", "product_line": "Returned", "revenue": -150.0, "margin_pct": 10}]
    with CleanData(_run(rows)) as data:
        assert "%" not in data.run_analysis("revenue_by_product_line").summary
        margin = data.run_analysis("margin_by_product_line")
    assert set(margin.values) == {None} and "couldn't be worked out" in margin.summary


def test_orders_in_two_regions_are_explained() -> None:
    rows = [{**r, "region": ["NSW", "VIC"][i % 2], "order_id": f"A{i // 2}"} for i, r in enumerate(_rows(8))]
    with CleanData(_run(rows)) as data:
        result = data.run_analysis("order_value_by_region")
    assert any("more than one region" in n for n in result.notes) and result.check_ok


def test_a_chart_that_does_not_add_up_is_reported() -> None:
    with CleanData(_run(_rows())) as data:
        ok, detail = data._check("revenue", [(1.0, 0)], 0, "")
    assert not ok and "but the overall figure is" in detail


def test_app_download_leaves_out_uploaded_data() -> None:
    from app.main import _build_project_zip_bytes

    root = Path(tempfile.mkdtemp())
    private = ("backend/data/customers.csv", "backend/data/runs/run_1/clean.csv", "backend/data/reports/rep_1.json", "backend/.env")
    for name in ("backend/app/main.py", *private):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("x")
    names = zipfile.ZipFile(io.BytesIO(_build_project_zip_bytes(root))).namelist()
    assert names == ["da-vinci/backend/app/main.py"]


def test_amounts_read_naturally() -> None:
    cases = {12.5: "$12.50", 1234.4: "$1,234", 999_960: "$1.00 million", -2_500_000: "-$2.50 million", 0: "$0.00"}
    for value, expected in cases.items():
        assert show(value, "money", "$") == expected, value


def test_edits_change_the_look_but_never_the_numbers() -> None:
    store = ReportStore(Path(tempfile.mkdtemp()) / "reports")
    folder = _run(_rows(), checks=[{"label": "Only one currency", "ok": False, "detail": "Found AUD, NZD."}])
    report = build_report("run_000000000000", folder, "Sales", ["revenue_by_date", "revenue_by_product_line"])
    store.save(report)
    assert report.warnings == ["Only one currency: Found AUD, NZD."]
    looks = [b.look.model_copy() for b in reversed(report.blocks)]
    looks[0].chart_type, looks[0].colour, looks[0].title = "table", "violet", "What sells"
    edited = store.edit(report.id, ReportEdit(title="New", intro="Hi", looks=looks))
    assert store.load(report.id) == edited and edited.blocks[0].look.title == "What sells"
    assert [b.result for b in reversed(edited.blocks)] == [b.result for b in report.blocks]

    looks[0].chart_type = "line"  # product lines have no order, so a line would mislead
    for bad in (looks, looks[:1], [looks[1], looks[1]]):
        try:
            store.edit(report.id, ReportEdit(title="x", intro="", looks=bad))
            raise AssertionError("bad edit accepted")
        except ValueError:
            pass
    try:
        Look(id="revenue_by_date", title="x", chart_type="line", values=[1])  # type: ignore[call-arg]
        raise AssertionError("numbers accepted in an edit")
    except ValidationError:
        pass
    try:
        store.load("../../etc/passwd")
        raise AssertionError("bad id accepted")
    except KeyError:
        pass


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
