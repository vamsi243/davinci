"""Opens an uploaded file with every value kept as the original text.

Type guessing hides problems ("$1,200", 03/04/2026), so nothing is converted here.
Columns are renamed c0, c1... internally, which makes any header safe to use in SQL.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import duckdb

from app.intake.transform_template import load_table


class Source:
    """Use as a context manager. The table lives on disk, so files larger than memory work."""

    def __init__(self, path: Path) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="davinci_")
        self.con = duckdb.connect(str(Path(self._tmp.name) / "source.duckdb"))
        try:
            self.headers = load_table(self.con, path, "src")
            self.row_count = int(self.con.execute("SELECT count(*) FROM src").fetchone()[0])
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        self.con.close()
        self._tmp.cleanup()

    def __enter__(self) -> "Source":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
