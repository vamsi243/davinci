"""Turns one uploaded file into the standard dataset.

Usage:  python transform.py INPUT_FILE OUTPUT_FOLDER     (needs: pip install duckdb)

Writes to OUTPUT_FOLDER:
  clean.csv, clean.parquet  the standard dataset
  bad_rows.csv              rows left out, with the reasons and their original values
  flags.csv                 rows kept, but worth a look
  report.json               counts and checks
"""

import codecs
import json
import sys
from pathlib import Path

import duckdb

CONFIG = {}

SPACE = " \t\r\n\u00a0"  # the last is the hard space that web pages and Excel add
BLANKS = ("", "null", "na", "n/a", "none", "nan", "-")
SQL_TYPES = {"string": "VARCHAR", "category": "VARCHAR", "date": "DATE", "decimal": "DOUBLE", "integer": "BIGINT"}
MAX_REJECTED = 0.05  # more than this share of bad rows needs a person to look


def text(value):
    """A value as a safely quoted SQL string."""
    return "'" + str(value).replace("'", "''") + "'"


def name(value):
    """A column name, safely quoted for SQL."""
    return '"' + str(value).replace('"', '""') + '"'


def is_utf8(path):
    """False for older Excel exports, which use Latin-1 text encoding."""
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        with Path(path).open("rb") as f:
            while True:
                chunk = f.read(1 << 20)
                decoder.decode(chunk, final=not chunk)
                if not chunk:
                    return True
    except UnicodeDecodeError:
        return False


def load_table(con, path, table):
    """Load every value as its original text, in columns c0, c1... Returns the headers."""
    if Path(path).suffix.lower() == ".parquet":
        reader = f"read_parquet({text(path)})"
    else:
        encoding = "utf-8" if is_utf8(path) else "latin-1"
        reader = f"read_csv({text(path)}, all_varchar=true, header=true, encoding='{encoding}')"
    headers = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {reader}").fetchall()]
    blanks = ", ".join(text(b) for b in BLANKS)
    columns = []
    for i, header in enumerate(headers):
        value = f"trim(CAST({name(header)} AS VARCHAR), {text(SPACE)})"
        columns.append(f"CASE WHEN lower({value}) IN ({blanks}) THEN NULL ELSE {value} END AS c{i}")
    con.execute(f"CREATE TABLE {table} AS SELECT {', '.join(columns)} FROM {reader}")
    return headers


def number_sql(col):
    """Read 1200, "$1,200.50", "12.5%", "AUD 40" and "(35.00)" (negative).

    "1.234,56" is refused: dropping its comma would silently turn it into 1.23.
    """
    clean = f"regexp_replace(upper({col}), '[$€£%\\s]|AUD|NZD|USD|GBP|EUR', '', 'g')"
    plain = f"regexp_replace(replace({clean}, ',', ''), '^\\((.+)\\)$', '-\\1')"
    grouped = "\\(?-?[0-9]{1,3}(,[0-9]{2,3})*,[0-9]{3}(\\.[0-9]+)?\\)?"  # 1,234,567.8 or 12,34,567
    readable = f"NOT contains({clean}, ',') OR regexp_full_match({clean}, '{grouped}')"
    digits = "[+-]?([0-9]+\\.?[0-9]*|\\.[0-9]+)(E[+-]?[0-9]+)?"  # so "inf" isn't read as infinity
    return f"CASE WHEN ({readable}) AND regexp_full_match({plain}, '{digits}') THEN TRY_CAST({plain} AS DOUBLE) END"


def date_sql(col, fmt):
    parsed = f"TRY_STRPTIME({col}, {text(fmt)})"
    return f"CASE WHEN year({parsed}) BETWEEN 1900 AND 2100 THEN {parsed} END"


def value_sql(field, col):
    """The SQL that converts one source column to its field's type. NULL when unreadable."""
    kind = field["type"]
    if kind == "date":
        return f"CAST({date_sql(col, field['date_format'])} AS DATE)"
    if kind == "decimal":
        return f"round({number_sql(col)} * {field['multiply_by']}, 6)"
    if kind == "integer":
        n = number_sql(col)
        return f"CASE WHEN {n} = floor({n}) THEN CAST({n} AS BIGINT) END"
    if field["known_values"]:
        whens = " ".join(f"WHEN {text(k)} THEN {text(v)}" for k, v in field["known_values"].items())
        return f"CASE lower({col}) {whens} ELSE {col} END"
    return col


def convert(con, headers):
    """Create `parsed`: one row per source row, with converted values and reasons to leave it out."""
    selects, reasons = [], []
    for field in CONFIG["fields"]:
        if field["column"] is None:
            continue
        col = f"r.c{headers.index(field['column'])}"
        value = value_sql(field, col)
        selects.append(f"{value} AS {field['name']}")
        if field["on_missing"] == "reject":
            reasons.append(f"CASE WHEN {col} IS NULL THEN {text(field['label'] + ' is missing')} END")
        if field["on_invalid"] == "reject":
            unreadable = text(field["label"] + " could not be read")
            reasons.append(f"CASE WHEN {col} IS NOT NULL AND ({value}) IS NULL THEN {unreadable} END")
    for field in CONFIG["fields"]:
        if field["column"] is None:
            number_rows = field["name"] == "line_number" and field["generate"]
            order = next(f for f in CONFIG["fields"] if f["name"] == "order_id")["column"]
            selects.append(
                f"row_number() OVER (PARTITION BY r.c{headers.index(order)} ORDER BY r.rowid) AS line_number"
                if number_rows
                else f"CAST(NULL AS {SQL_TYPES[field['type']]}) AS {field['name']}"
            )
    con.execute(
        f"""CREATE TABLE parsed AS SELECT r.rowid + 1 AS row_number, {', '.join(selects)},
            list_filter([{', '.join(reasons)}], x -> x IS NOT NULL) AS reasons FROM raw r"""
    )
    fields = ", ".join(f["name"] for f in CONFIG["fields"])
    con.execute(f"CREATE TABLE clean AS SELECT row_number, {fields} FROM parsed WHERE len(reasons) = 0")


def count_order_totals_once(con):
    """The source repeats an order's total on every row. Keep it on the first row only."""
    con.execute(
        """CREATE TABLE repeats AS SELECT row_number FROM (
             SELECT row_number, row_number() OVER (PARTITION BY order_id ORDER BY row_number) AS n,
                    min(revenue) OVER (PARTITION BY order_id) AS lo, max(revenue) OVER (PARTITION BY order_id) AS hi
             FROM clean) WHERE n > 1 AND lo = hi"""
    )
    con.execute("UPDATE clean SET revenue = NULL WHERE row_number IN (SELECT row_number FROM repeats)")


def flag_rows(con, headers):
    """Create `flags`: rows that were kept but deserve a look."""
    con.execute("CREATE TABLE flags (row_number BIGINT, field VARCHAR, issue VARCHAR, value VARCHAR)")

    def flag(label, issue, where, value="NULL"):
        con.execute(
            f"""INSERT INTO flags SELECT k.row_number, {text(label)}, {text(issue)}, CAST({value} AS VARCHAR)
                FROM clean k JOIN raw r ON r.rowid + 1 = k.row_number WHERE {where}"""
        )

    for field in CONFIG["fields"]:
        if field["column"] is None:
            continue
        col, value, label = f"r.c{headers.index(field['column'])}", f"k.{field['name']}", field["label"]
        counted_once = field["name"] == "revenue" and CONFIG["revenue_is_order_total"]
        flag(label, "Missing", f"{col} IS NULL")
        if not counted_once:
            flag(label, "Could not be read, left blank", f"{col} IS NOT NULL AND {value} IS NULL", col)
        if field["warn_below"] is not None:
            flag(label, f"Below {field['warn_below']:g}, maybe a refund or return", f"{value} < {field['warn_below']}", value)
        if field["min"] is not None:
            flag(label, f"Below {field['min']:g}", f"{value} < {field['min']}", value)
        if field["max"] is not None:
            flag(label, f"Above {field['max']:g}", f"{value} > {field['max']}", value)
        if field["known_values"]:
            known = ", ".join(text(v) for v in sorted(set(field["known_values"].values())))
            flag(label, "Not one of the usual values", f"{value} NOT IN ({known})", value)
        if field["same_within_order"]:
            differs = f"SELECT order_id FROM clean GROUP BY 1 HAVING count(DISTINCT {field['name']}) > 1"
            flag(label, "Differs between rows of the same order", f"k.order_id IN ({differs})", value)
    if CONFIG["revenue_is_order_total"]:
        flag("Revenue", "Order total, counted once on the order's first row", "k.row_number IN (FROM repeats)")

    line = next(f for f in CONFIG["fields"] if f["name"] == "line_number")
    if line["column"] is None:
        same = ", ".join(f"c{i}" for i in range(len(headers)))
        issue = "Identical to another row"
        twins = f"SELECT row_number FROM (SELECT rowid + 1 AS row_number, count(*) OVER (PARTITION BY {same}) AS n FROM raw) WHERE n > 1"
    else:
        issue = "Same order ID and line number as another row"
        twins = "SELECT row_number FROM (SELECT row_number, line_number, count(*) OVER (PARTITION BY order_id, line_number) AS n FROM clean) WHERE n > 1 AND line_number IS NOT NULL"
    flag("Whole row", issue, f"k.row_number IN ({twins})")


def check(con, headers):
    """Compare the result with the source, using fresh queries on the original data."""

    def one(sql):
        return con.execute(sql).fetchone()[0]

    revenue = next(f for f in CONFIG["fields"] if f["name"] == "revenue")
    col = f"c{headers.index(revenue['column'])}"
    amount = value_sql(revenue, col)
    source, clean = one("SELECT count(*) FROM raw"), one("SELECT count(*) FROM clean")
    bad = one("SELECT count(*) FROM parsed WHERE len(reasons) > 0")
    checks = [
        {
            "label": "Every row is accounted for",
            "ok": source == clean + bad,
            "detail": f"{source:,} rows in the file = {clean:,} clean + {bad:,} left out",
        },
        {
            "label": "Few rows were left out",
            "ok": source > 0 and bad <= source * MAX_REJECTED,
            "detail": f"{bad / source:.1%} left out" if source else "The file has no rows",
        },
    ]

    clean_total = one("SELECT coalesce(sum(revenue), 0) FROM clean")
    kept = "SELECT row_number FROM clean"
    if CONFIG["revenue_is_order_total"]:
        order = f"c{headers.index(next(f for f in CONFIG['fields'] if f['name'] == 'order_id')['column'])}"
        expected = one(
            f"""SELECT coalesce(sum(CASE WHEN lo = hi THEN lo ELSE total END), 0) FROM (
                  SELECT min(v) lo, max(v) hi, sum(v) total FROM (
                    SELECT {order} AS o, {amount} AS v FROM raw WHERE rowid + 1 IN ({kept})) GROUP BY o)"""
        )
        detail = f"{clean_total:,.2f} in the clean data, counting each order's total once"
    else:
        left_out = one(f"SELECT coalesce(sum({amount}), 0) FROM raw WHERE rowid + 1 NOT IN ({kept})")
        source_total = one(f"SELECT coalesce(sum({amount}), 0) FROM raw")
        expected = source_total - left_out
        detail = f"{source_total:,.2f} in the file = {clean_total:,.2f} clean + {left_out:,.2f} left out"
    checks.append(
        {"label": "Revenue adds up", "ok": abs(clean_total - expected) <= max(0.01, abs(expected) * 1e-9), "detail": detail}
    )

    found = con.execute(
        f"SELECT DISTINCT unnest(regexp_extract_all(upper({col}), 'AUD|NZD|USD|GBP|EUR|€|£')) FROM raw ORDER BY 1"
    ).fetchall()
    currencies = sorted({{"€": "EUR", "£": "GBP"}.get(c, c) for (c,) in found})
    checks.append(
        {
            "label": "Only one currency",
            "ok": len(currencies) <= 1,
            "detail": f"Found {', '.join(currencies)}. Totals would mix currencies." if len(currencies) > 1 else "No mix found",
        }
    )
    return {"rows_in_file": source, "rows_clean": clean, "rows_left_out": bad, "revenue_total": round(clean_total, 2), "revenue_is_order_total": CONFIG["revenue_is_order_total"], "currencies": currencies, "checks": checks}


def save(con, headers, out, report):
    fields = ", ".join(f["name"] for f in CONFIG["fields"])
    original = ", ".join(f"r.c{i} AS {name(h)}" for i, h in enumerate(headers))
    con.execute(f"COPY (SELECT {fields} FROM clean ORDER BY row_number) TO {text(out / 'clean.csv')} (HEADER)")
    con.execute(f"COPY (SELECT {fields} FROM clean ORDER BY row_number) TO {text(out / 'clean.parquet')} (FORMAT parquet)")
    con.execute(
        f"""COPY (SELECT p.row_number AS "Row (header not counted)", array_to_string(p.reasons, '; ') AS "Why it was left out", {original}
            FROM parsed p JOIN raw r ON r.rowid + 1 = p.row_number WHERE len(p.reasons) > 0 ORDER BY 1)
            TO {text(out / 'bad_rows.csv')} (HEADER)"""
    )
    con.execute(
        f"""COPY (SELECT row_number AS "Row (header not counted)", field AS "Column", issue AS "Issue", value AS "Value"
            FROM flags ORDER BY 1, 2, 3) TO {text(out / 'flags.csv')} (HEADER)"""
    )
    reasons = "SELECT unnest(reasons) AS reason FROM parsed"
    report["left_out"] = [
        {"reason": r, "rows": n}
        for r, n in con.execute(f"SELECT reason, count(*) FROM ({reasons}) GROUP BY 1 ORDER BY 2 DESC, 1").fetchall()
    ]
    report["flags"] = [
        {"field": f, "issue": i, "rows": n}
        for f, i, n in con.execute("SELECT field, issue, count(*) FROM flags GROUP BY 1, 2 ORDER BY 3 DESC, 1, 2").fetchall()
    ]
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


def main(source, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    work = out / "work.duckdb"  # on disk, so files larger than memory work
    work.unlink(missing_ok=True)
    con = duckdb.connect(str(work))
    try:
        con.execute("SET memory_limit = '2GB'")
        headers = load_table(con, source, "raw")
        missing = [f["column"] for f in CONFIG["fields"] if f["column"] and f["column"] not in headers]
        if missing:
            sys.exit("This file has no column called: " + ", ".join(missing))
        convert(con, headers)
        if CONFIG["revenue_is_order_total"]:
            count_order_totals_once(con)
        flag_rows(con, headers)
        report = check(con, headers)
        save(con, headers, out, report)
    finally:
        con.close()
        work.unlink(missing_ok=True)
    print(f"{report['rows_clean']:,} clean rows, {report['rows_left_out']:,} left out")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
