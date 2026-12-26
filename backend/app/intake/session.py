"""Keeps recently analysed uploads open, and stores the mappings users confirm."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

from app.intake.mapping import MappingResult, Question, find_questions, suggest_mapping, value_score
from app.intake.profile import profile
from app.intake.sample import Sample, smart_sample
from app.intake.source import Source
from app.intake.target import TargetDataset

KEEP_OPEN = 4


class MappingChoice(BaseModel):
    """What the user sees on screen: field -> column, and question id|column -> answer."""

    columns: dict[str, Optional[str]] = Field(default_factory=dict)
    answers: dict[str, str] = Field(default_factory=dict)


class MappingCheck(BaseModel):
    errors: list[str]
    warnings: dict[str, str]  # field -> message
    questions: list[Question]


class IntakeSession:
    def __init__(self, path: Path, target: TargetDataset) -> None:
        self.target = target
        self.lock = threading.Lock()  # one DuckDB connection, many web requests
        self.src = Source(path)
        try:
            self.profile = profile(self.src)
            self.mapping: MappingResult = suggest_mapping(self.src, self.profile, target)
        except Exception:
            self.src.close()
            raise

    def sample(self, size: int, seed: int) -> Sample:
        with self.lock:
            return smart_sample(self.src, self.profile, size, seed)

    def check(self, choice: MappingChoice) -> MappingCheck:
        """Judge the user's own choices with the same data checks as the suggestions."""
        fields = {f.name: f for f in self.target.fields}
        cols = {c.header: c for c in self.profile.columns}
        chosen = {f: c for f, c in choice.columns.items() if c}
        errors = [f"Unknown field: {f}" for f in chosen if f not in fields]
        errors += [f"This file has no column called {c}" for c in chosen.values() if c not in cols]
        used = list(chosen.values())
        errors += [f'"{c}" is used more than once' for c in sorted({c for c in used if used.count(c) > 1})]
        if errors:
            return MappingCheck(errors=errors, warnings={}, questions=[])
        missing = [f.label for f in self.target.fields if f.required and f.name not in chosen]
        if missing:
            errors.append("Choose a column for: " + ", ".join(missing))
        kinds = {"date": "dates", "decimal": "numbers", "integer": "whole numbers"}
        warnings = {}
        for name, header in chosen.items():
            if value_score(cols[header], fields[name]) == 0:
                expected = kinds.get(fields[name].type, f"a {fields[name].label.lower()}")
                warnings[name] = f'The values in "{header}" don\'t look like {expected}'
        with self.lock:
            questions = find_questions(self.src, self.profile, self.target, chosen)
        return MappingCheck(errors=errors, warnings=warnings, questions=questions)


class SessionCache:
    def __init__(self) -> None:
        self._items: OrderedDict[tuple[str, str], IntakeSession] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, dataset_id: str, path: Path, target: TargetDataset) -> IntakeSession:
        key = (dataset_id, f"{target.name}_v{target.version}")
        with self._lock:
            if key not in self._items:
                self._items[key] = IntakeSession(path, target)
                if len(self._items) > KEEP_OPEN:
                    _, old = self._items.popitem(last=False)
                    with old.lock:
                        old.src.close()
            self._items.move_to_end(key)
            return self._items[key]


class SavedMappings:
    """One small JSON file per file layout, so the same export is recognised next time."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def _file(self, target: TargetDataset, headers: list[str]) -> Path:
        layout = json.dumps([target.name, target.version, sorted(headers)])
        return self.folder / f"{target.name}_{hashlib.sha256(layout.encode()).hexdigest()[:16]}.json"

    def load(self, target: TargetDataset, headers: list[str]) -> Optional[MappingChoice]:
        try:
            return MappingChoice.model_validate_json(self._file(target, headers).read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None

    def save(self, target: TargetDataset, headers: list[str], choice: MappingChoice) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        file = self._file(target, headers)
        tmp = file.with_suffix(".tmp")
        tmp.write_text(choice.model_dump_json(indent=2))
        os.replace(tmp, file)
