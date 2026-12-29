from contextlib import closing
from datetime import date, timedelta
import gzip
import json
import sqlite3

import brotli
import pytest

from loopback import CHAT

IMPORT = ("stats", "import-tgstat", CHAT, "--file")
ROWS = [((date(2025, 1, 1) + timedelta(days=i)).isoformat(), i + 1) for i in range(65)]


def daily(rows):
    return json.dumps({"status": "ok", "response": [
        {"period": day, "views_count": value} for day, value in rows
    ]}).encode()


def stored(db):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        return conn.execute(
            "SELECT day, value FROM daily_stats WHERE chat_id=? AND source='tgstat' "
            "AND graph='views' AND series='views_count' ORDER BY day", (int(CHAT),)
        ).fetchall()


def test_rollback_after_first_batch(cli):
    path = cli.home / "daily.json"
    original = [(ROWS[0][0], 999)]
    path.write_bytes(daily(original))
    cli(*IMPORT, path)
    db = cli.profile / "stats.sqlite"
    # Force SQLite itself to reject row 65 after the first batch updated and inserted rows.
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("""CREATE TRIGGER reject_late BEFORE INSERT ON daily_stats
                        WHEN NEW.value = 65 BEGIN SELECT RAISE(ABORT, 'rejected'); END""")
        conn.commit()
    path.write_bytes(daily(ROWS))
    cli(*IMPORT, path, error="cannot save TGStat data")
    assert stored(db) == original


@pytest.mark.parametrize("suffix,compress,corrupt", [
    ("GZ", gzip.compress, "invalid gzip"),
    ("BR", brotli.compress, "invalid Brotli"),
])
def test_compressed_import(cli, suffix, compress, corrupt):
    path = cli.home / f"Daily.json.{suffix}"
    path.write_bytes(compress(daily(ROWS)))
    result = cli(*IMPORT, path)
    db = cli.profile / "stats.sqlite"
    assert result["daily_points"] == 65 and stored(db) == ROWS

    # Update the first batch and the single row in the second.
    path = cli.home / f"Daily.json.{suffix.title()}"
    updated = [(day, value + 100) for day, value in ROWS]
    path.write_bytes(compress(daily(updated)))
    assert cli(*IMPORT, path)["daily_points"] == 65
    assert stored(db) == updated

    limit = 8 * 1024 * 1024
    for data, error in [
        (compress(daily(ROWS))[:-4], corrupt),
        (compress(daily(ROWS).ljust(limit + 1)), "maximum 8 MiB"),
        (b"x" * (limit + 1), "maximum 8 MiB"),
        (compress(daily(ROWS + [ROWS[0]])), "expected unique TGStat"),
    ]:
        path.write_bytes(data)
        cli(*IMPORT, path, error=error)
        assert stored(db) == updated
