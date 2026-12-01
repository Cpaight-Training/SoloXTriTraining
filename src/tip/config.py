"""Paths and settings. Everything is overridable by environment variable."""

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parents[1]

DATA_DIR = Path(os.environ.get("TIP_DATA_DIR", REPO_ROOT / "data"))
RAW_DIR = DATA_DIR / "raw"
DB_PATH = DATA_DIR / "warehouse.duckdb"

SQL_DIR = PACKAGE_DIR / "sql"
SEEDS_DIR = PACKAGE_DIR / "seeds"

# Session tokens cached by a one-time interactive login. No password is stored.
GARMIN_TOKENSTORE = Path(
    os.environ.get("GARMIN_TOKENSTORE", Path.home() / ".garminconnect")
)
