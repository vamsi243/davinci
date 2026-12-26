"""Runs one piece of generated code inside the sandbox. Started by sandbox.py. Only the browser version imports it.

    python runner.py DATA_FILE RUN_FOLDER

RUN_FOLDER holds code.py and job.json. The code gets a DuckDB connection with one read-only view and
must leave one table behind. What it prints is thrown away, because the AI must not see rows.
"""

import json
import os
import sys
import time
import traceback
from pathlib import Path

import duckdb


def run_job(data, folder):
    job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    started = time.time()

    def finish(**result):
        (folder / "result.json").write_text(json.dumps({**result, "seconds": round(time.time() - started, 2)}), encoding="utf-8")

    con = duckdb.connect()
    con.execute(f"SET memory_limit='{job['memory']}'")
    con.execute(f"SET threads={job['threads']}")
    con.execute("SET temp_directory='" + str(folder / "tmp").replace("'", "''") + "'")
    cells = ", ".join('"%s" AS "%s"' % (a.replace('"', '""'), b.replace('"', '""')) for a, b in job["columns"])
    con.execute(f"CREATE VIEW {job['view']} AS SELECT {cells} FROM read_parquet('" + data.replace("'", "''") + "')")
    try:
        space = {"__name__": "generated"}
        exec(compile((folder / "code.py").read_text(encoding="utf-8"), "code.py", "exec"), space)
        if not callable(space.get(job["function"])):
            raise NameError(f"The code must define {job['function']}(con).")
        space[job["function"]](con)
        table = job["table"]
        types = [[r[0], r[1]] for r in con.execute(f"DESCRIBE SELECT * FROM {table}").fetchall()]
        order = f" ORDER BY {job['order']}" if job.get("order") else ""
        con.execute(f"COPY (SELECT * FROM {table}{order}) TO '" + str(folder / "out.parquet").replace("'", "''") + "' (FORMAT parquet)")
        finish(ok=True, types=types, rows=con.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
    except BaseException as exc:
        line = next((f.lineno for f in reversed(traceback.extract_tb(exc.__traceback__)) if f.filename == "code.py"), getattr(exc, "lineno", None))
        finish(ok=False, error=type(exc).__name__, message=str(exc)[:1500], line=line)
    finally:
        con.close()


if __name__ == "__main__":
    sys.stdout = sys.stderr = open(os.devnull, "w")
    run_job(sys.argv[1], Path(sys.argv[2]))
