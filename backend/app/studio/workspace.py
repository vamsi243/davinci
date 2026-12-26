"""One folder per upload. Holds the original file, the tables, every version of the code, and the log.

  original.*       the upload, never changed
  source.parquet   the same data as text, with row numbers
  clean.parquet    the clean table, once every value has been checked
  reports/*.parquet  one small table per report
  code/            every version of every script that ran
  log.jsonl        what happened, in order
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, Field

from app.studio.check import Check
from app.studio.describe import Description
from app.studio.reading import Reading
from app.studio.reports import ColumnInfo, StudioReport
from app.studio.rules import ColumnChoice, Rule
from app.system import replace

Status = Literal["reading", "ready", "cleaning", "clean", "failed"]


class State(BaseModel):
    id: str
    name: str
    file: str
    size: int
    created: str
    status: Status = "reading"
    error: str = ""
    asked_template: str = ""  # chosen before uploading
    template: str = "other"
    suggested_template: str = "other"
    seed: int = 42
    reading: Optional[Reading] = None
    description: Optional[Description] = None
    columns: list[ColumnChoice] = Field(default_factory=list)
    rules: list[Rule] = Field(default_factory=list)
    # What the clean table was made with. The columns and rules above may have been edited since.
    clean_columns: list[ColumnChoice] = Field(default_factory=list)
    clean_rules: list[Rule] = Field(default_factory=list)
    clean_info: list[ColumnInfo] = Field(default_factory=list)
    clean_code: str = ""  # file name in code/
    clean_by: Literal["", "ai", "python"] = ""
    check: Optional[Check] = None
    reports: list[StudioReport] = Field(default_factory=list)


class Workspace:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.lock = threading.RLock()

    @property
    def source(self) -> Path:
        return self.folder / "source.parquet"

    @property
    def clean(self) -> Path:
        return self.folder / "clean.parquet"

    @property
    def original(self) -> Path:
        return next(self.folder.glob("original.*"))

    def load(self) -> State:
        with self.lock:
            return State.model_validate_json((self.folder / "state.json").read_text(encoding="utf-8"))

    def save(self, state: State) -> State:
        with self.lock:
            tmp = self.folder / f"state.{uuid4().hex}.tmp"
            tmp.write_text(state.model_dump_json(), encoding="utf-8")
            replace(tmp, self.folder / "state.json")
            return state

    def change(self, **values: Any) -> State:
        with self.lock:
            state = self.load()
            for key, value in values.items():
                setattr(state, key, value)
            return self.save(state)

    def log(self, who: Literal["python", "ai", "you"], step: str, what: str, **detail: Any) -> None:
        with self.lock:
            entry = {"time": datetime.now().isoformat(timespec="seconds"), "who": who, "step": step, "what": what, "detail": detail}
            with (self.folder / "log.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")

    def entries(self) -> list[dict[str, Any]]:
        file = self.folder / "log.jsonl"
        return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()] if file.exists() else []

    def save_code(self, code: str, label: str) -> str:
        with self.lock:
            folder = self.folder / "code"
            folder.mkdir(exist_ok=True)
            name = f"{len(list(folder.glob('*.py'))) + 1:04d}_{label}.py"
            (folder / name).write_text(code, encoding="utf-8")
            return name

    def run_folder(self) -> Path:
        return self.folder / "runs" / uuid4().hex[:12]


def fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class Workspaces:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._open: dict[str, Workspace] = {}
        self._lock = threading.Lock()

    def create(self, file_name: str) -> Workspace:
        id_ = f"ws_{uuid4().hex[:12]}"
        folder = self.folder / id_
        (folder / "reports").mkdir(parents=True)
        name = Path(file_name).name
        ws = Workspace(folder)
        ws.save(State(id=id_, name=Path(name).stem.replace("_", " "), file=name, size=0, created=datetime.now().isoformat(timespec="seconds")))
        with self._lock:
            self._open[id_] = ws
        return ws

    def get(self, id_: str) -> Workspace:
        if not re.fullmatch(r"ws_[0-9a-f]{12}", id_) or not (self.folder / id_ / "state.json").exists():
            raise KeyError(id_)
        with self._lock:
            return self._open.setdefault(id_, Workspace(self.folder / id_))

    def all(self) -> list[Workspace]:
        found = [self.get(p.parent.name) for p in self.folder.glob("ws_*/state.json")]
        return sorted(found, key=lambda w: w.load().created, reverse=True)

    def delete(self, id_: str) -> None:
        folder = self.get(id_).folder
        with self._lock:
            self._open.pop(id_, None)
        for file in folder.glob("original.*"):
            file.chmod(0o644)  # Windows won't delete a read-only file
        shutil.rmtree(folder)
