"""Local storage only. Environment files are never loaded implicitly."""

import os
from pathlib import Path


def database_path() -> Path:
    return Path(os.environ.get("PCW_DATABASE_PATH", ".pcw/worlds.sqlite3")).expanduser()
