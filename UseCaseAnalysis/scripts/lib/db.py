"""DuckDB helpers. All analysis tables live in data/analysis.duckdb."""
import duckdb

import config

ANALYSIS_DB_PATH = config.DATA_DIR / "analysis.duckdb"


def connect(read_only=False):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(ANALYSIS_DB_PATH), read_only=read_only)
    # Store and compare everything in UTC; convert to local time explicitly where needed.
    con.execute("SET TimeZone = 'UTC'")
    return con


def local_hour(column):
    """SQL expression: local (Europe/Zurich) hour of a TIMESTAMPTZ column."""
    return f"hour(timezone('{config.LOCAL_TZ.key}', {column}))"


def table_exists(con, name):
    return con.execute(
        "SELECT count(*) FROM information_schema.tables WHERE table_name = ?", [name]
    ).fetchone()[0] > 0
