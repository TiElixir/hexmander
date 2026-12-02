"""Apply migrations/*.sql in filename order, each in its own transaction, once."""

import hashlib
import logging

from hexmander.config import get_settings
from hexmander.db import connect

log = logging.getLogger("hexmander.migrate")
LOCK_KEY = 7_342_001


def migrate() -> list[str]:
    applied_now: list[str] = []
    with connect(autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version text PRIMARY KEY, checksum text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = dict(conn.execute("SELECT version, checksum FROM schema_migrations").fetchall())

        for path in sorted(get_settings().migrations_dir.glob("*.sql")):
            sql = path.read_text()
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if path.name in done:
                if done[path.name] != checksum:
                    raise RuntimeError(f"migration {path.name} was modified after being applied")
                continue
            with conn.transaction():
                conn.execute(sql)
                conn.execute("INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)", (path.name, checksum))
            applied_now.append(path.name)
            log.info("applied %s", path.name)
        conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
    return applied_now


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    applied = migrate()
    log.info("migrations applied: %s", ", ".join(applied) if applied else "none (up to date)")
