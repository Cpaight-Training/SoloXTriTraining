"""The one way to open a warehouse for reading.

DuckDB refuses a second connection to the same file, in the same process,
with different settings. The coach, the eval, the checks and the report can
all read the same file at once (the eval does, from several threads), so
they all connect through here with identical settings.

Read-only stops writes. Disabling external access stops SQL from reading
local files or the network (read_csv, read_text, ATTACH, httpfs), and
locking the configuration stops a query from switching that back on.
"""

from pathlib import Path

import duckdb

READ_ONLY_CONFIG = {"enable_external_access": "false", "lock_configuration": "true"}


def connect_read_only(path: Path) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(path), read_only=True, config=READ_ONLY_CONFIG)
