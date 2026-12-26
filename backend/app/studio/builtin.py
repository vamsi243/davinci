"""Writes the Python that cleans data and builds reports, without any AI.

Used when there is no API key, and as the fallback when AI-written code fails its checks. The values
themselves are read in SQL here. check.py reads them again in plain Python and compares.
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

SPACES = " \t\r\n\u00a0\u202f\ufeff"
CODES = r"AUD|NZD|USD|GBP|EUR|CAD|INR|JPY|CNY|SGD|HKD|CHF|ZAR|AED|RS\."


def quote(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def name(value: object) -> str:
    return '"' + str(value).replace('"', '""') + '"'


def trimmed_sql(col: str, missing: Iterable[str]) -> str:
    value = f"trim({col}, {quote(SPACES)})"
    blanks = ", ".join(quote(w.lower()) for w in ("", *missing))
    return f"CASE WHEN lower({value}) NOT IN ({blanks}) THEN {value} END"


def bare_sql(col: str) -> str:
    s = f"replace(replace(upper({col}), '\u00a0', ' '), '\u202f', ' ')"
    s = f"trim(regexp_replace({s}, '[$€£¥₹%]', '', 'g'))"
    return f"trim(regexp_replace({s}, '^({CODES})|({CODES})$', ''))"


def signed_sql(s: str) -> str:
    return f"CASE WHEN regexp_full_match({s}, '\\([^+-].*\\)') THEN '-' || trim(trim({s}, '()')) ELSE {s} END"


def cast_sql(s: str, decimal: str = ".") -> str:
    if decimal == ",":
        pattern = r"[+-]?([0-9]{1,3}((\.[0-9]{3})+|( [0-9]{3})+)(,[0-9]+)?|[0-9]+(,[0-9]+)?)"
        cast = f"TRY_CAST(replace(replace(replace({s}, '.', ''), ' ', ''), ',', '.') AS DOUBLE)"
    else:
        pattern = (
            r"[+-]?([0-9]{1,3}((,[0-9]{3})+|( [0-9]{3})+|(,[0-9]{2})+,[0-9]{3})(\.[0-9]+)?|([0-9]+\.?[0-9]*|\.[0-9]+)(E[+-]?[0-9]+)?)"
        )
        cast = f"TRY_CAST(replace(replace({s}, ',', ''), ' ', '') AS DOUBLE)"
    return f"CASE WHEN regexp_full_match({s}, {quote(pattern)}) AND isfinite({cast}) THEN {cast} END"


def number_sql(col: str, decimal: str = ".") -> str:
    return cast_sql(signed_sql(bare_sql(col)), decimal)


def date_sql(col: str, formats: Sequence[str]) -> str:
    tries = [f"CASE WHEN year(TRY_STRPTIME({col}, {quote(f)})) BETWEEN 1900 AND 2100 THEN TRY_STRPTIME({col}, {quote(f)}) END" for f in formats]
    return f"coalesce({', '.join(tries)})"


def _steps(rules: list[Any], names: dict[str, str], types: dict[str, str]) -> list[tuple[str, dict[str, str]]]:
    """What happens to the columns, in order. Each step reads the result of the step before."""
    from app.studio.rules import date_formats, decimal_mark, is_whole

    tidy: dict[str, str] = {n: f"tidy({name(n)})" for n in names.values()}
    merge: dict[str, str] = {}
    bare: dict[str, str] = {}
    signed: dict[str, str] = {}
    number: dict[str, str] = {}
    whole: dict[str, str] = {}
    other: dict[str, str] = {}
    limit: dict[str, str] = {}
    fill: dict[str, str] = {}
    for r in rules:
        if r.column not in names:
            continue
        n = names[r.column]
        v = name(n)
        if r.kind == "merge":
            merge[n] = f"CASE {v} {' '.join(f'WHEN {quote(a)} THEN {quote(b)}' for a, b in r.merge.items())} ELSE {v} END"
        elif r.kind == "number":
            bare[n], signed[n] = f"bare({v})", f"signed({v})"
            number[n] = f"{'as_comma_number' if decimal_mark(r) == ',' else 'as_number'}({v})"
            if is_whole(r):
                whole[n] = f"only_whole({v})"
        elif r.kind == "date":
            tries = [f"read_date({v}, {quote(f)})" for f in date_formats(r)]
            other[n] = tries[0] if len(tries) == 1 else f"coalesce({', '.join(tries)})"
        elif r.kind == "yes_no":
            yes, no = (", ".join(quote(w.lower()) for w in words) for words in (r.yes, r.no))
            other[n] = f"CASE WHEN lower({v}) IN ({yes}) THEN TRUE WHEN lower({v}) IN ({no}) THEN FALSE END"
        elif r.kind == "range":
            limits = [f"{v} >= {r.low!r}"] * (r.low is not None) + [f"{v} <= {r.high!r}"] * (r.high is not None)
            limit[n] = f"CASE WHEN {' AND '.join(limits)} THEN {v} END"
        elif r.kind == "fill":
            fill[n] = f"coalesce({v}, {r.value!r})" if isinstance(r.value, float) else f"coalesce({v}, {quote(r.value)})"
    typed = {n: f"CAST({name(n)} AS {types[k]})" for k, n in names.items()}
    steps = [
        ("Tidy the text", tidy),
        ("Merge different spellings", merge),
        ("Numbers: take off currency and percent signs", bare),
        ("Numbers: brackets mean minus", signed),
        ("Numbers: read them", number),
        ("Numbers: whole ones only", whole),
        ("Read dates, and yes or no", other),
        ("Blank out values outside the limits", limit),
        ("Fill blanks", fill),
        ("Store each column as its own type", typed),
    ]
    return [(about, cells) for about, cells in steps if cells]


def clean_code(rules: list[Any], columns: list[Any]) -> str:
    """Python source defining clean(con). Custom rules need AI, so they aren't covered here."""
    from app.studio.rules import active, final_types, text

    on = [r for r in active(rules, columns) if r.kind != "custom"]
    types = final_types(rules, columns)
    names = {c.key: c.name for c in columns}
    missing = next((r.words for r in on if r.kind == "missing"), [])
    kept_names = {c.key: c.name for c in columns if c.keep}
    steps = _steps(on, kept_names, types)
    used = " ".join(sql for _, cells in steps for sql in cells.values())
    helpers = {
        "tidy(v)": ("Remove outer spaces, and turn words that mean missing into blanks", trimmed_sql("v", missing)),
        "bare(v)": ("Remove one currency code, and any currency and percent signs", bare_sql("v")),
        "signed(v)": ('"(35)" means minus 35', signed_sql("v")),
        "as_number(v)": ("Read 1200.5 or 1,200.5. Anything unclear becomes blank", cast_sql("v")),
        "as_comma_number(v)": ("Read 1200,5 or 1.200,5. Anything unclear becomes blank", cast_sql("v", ",")),
        "only_whole(v)": ("Blank out numbers with a fraction", "CASE WHEN v = floor(v) THEN v END"),
        "read_date(v, f)": (
            "Read a date in format f, if its year is between 1900 and 2100",
            "CASE WHEN year(TRY_STRPTIME(v, f)) BETWEEN 1900 AND 2100 THEN TRY_STRPTIME(v, f) END",
        ),
    }
    lines = ['"""Written by da\'vinci from the rules you approved. No AI was used."""', "", "# The rules"]
    lines += [f"# {i}. {' '.join(text(r, names).split())}" for i, r in enumerate(on, 1)]
    lines += ["", "HELPERS = {"]
    for head, (about, sql) in helpers.items():
        if head == "tidy(v)" or head.split("(")[0] + "(" in used:
            lines += [f"    # {about}", f"    {head!r}: {sql!r},"]
    lines += ["}", "", "# Each step works on the result of the step before", "STEPS = ["]
    for about, cells in steps:
        lines += [f"    # {about}", "    {", *(f"        {n!r}: {sql!r}," for n, sql in cells.items()), "    },"]
    lines += ["]", "", "", "def quoted(name):", "    return '\"' + name.replace('\"', '\"\"') + '\"'"]
    needed = [names[r.column] for r in on if r.kind == "need"]
    once = any(r.kind == "duplicates" for r in on)
    lines += ["", "", "def clean(con):", "    for head, sql in HELPERS.items():", "        con.execute('CREATE MACRO ' + head + ' AS ' + sql)"]
    if once:
        every = ", ".join(f"tidy({name(source_name(c))})" for c in columns)
        lines += [
            "    # Rows with the same fingerprint might be identical. Compare those in full, and keep the first of each",
            f"    every = {every!r}",
            "    con.execute('CREATE TABLE prints AS SELECT _row, hash(' + every + ') AS print FROM source')",
            "    con.execute('CREATE TABLE maybe AS SELECT _row FROM prints WHERE print IN (SELECT print FROM prints GROUP BY print HAVING count(*) > 1)')",
            "    same = 'SELECT _row, min(_row) OVER (PARTITION BY ' + every + ') AS first FROM source WHERE _row IN (SELECT _row FROM maybe)'",
            "    con.execute('CREATE TABLE copies AS SELECT _row FROM (' + same + ') WHERE _row > first')",
        ]
    kept = ", ".join(name(n) for n in kept_names.values())
    where = " WHERE _row NOT IN (SELECT _row FROM copies)" if once else ""
    lines += [
        f"    query = {f'SELECT _row, {kept} FROM source{where}'!r}",
        "    for step in STEPS:",
        "        changes = ', '.join(sql + ' AS ' + quoted(name) for name, sql in step.items())",
        "        query = 'SELECT * REPLACE (' + changes + ') FROM (' + query + ')'",
        "    con.execute('CREATE TABLE clean AS ' + query)",
    ]
    if needed:
        lines += [f"    for name in {needed!r}:", "        con.execute('DELETE FROM clean WHERE ' + quoted(name) + ' IS NULL')"]
    return "\n".join(lines) + "\n"


def source_name(column: Any) -> str:
    """What the `source` view calls a column: the user's name, or its key if they dropped it."""
    return column.name if column.keep else f"dropped_{column.key}"
