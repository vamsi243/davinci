"""Differences between Windows, macOS, Linux and the browser version."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

IN_BROWSER = sys.platform == "emscripten"
KEEP = ("PATH", "HOME", "TMPDIR", "LANG", "SYSTEMROOT", "TEMP", "TMP")  # never the app's API keys


def child_env() -> dict[str, str]:
    """What a separate Python process needs. Windows can't start one without SYSTEMROOT."""
    return {k: v for k, v in os.environ.items() if k.upper() in KEEP}


def replace(tmp: Path, target: Path) -> None:
    """Swap in a finished file. Windows refuses while anything is still reading the old one."""
    for wait in (0.05, 0.1, 0.2, 0.4, 0.8, 1.6):
        try:
            return os.replace(tmp, target)
        except PermissionError:
            if os.name != "nt":
                raise
            time.sleep(wait)
    os.replace(tmp, target)
