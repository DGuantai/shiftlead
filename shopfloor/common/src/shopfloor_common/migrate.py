"""Forward-only SQL migration runner (ADR-0003).

Applies ``NNNN_name.sql`` files in order, each in its own transaction together
with its ``schema_migrations`` row, under a Postgres advisory lock so that
concurrent runs serialise. Applied files are immutable: a changed checksum is
an error, fix forward with a new file.

Run as a one-shot job: ``python -m shopfloor_common.migrate --dir migrations``.
"""

import argparse
import hashlib
import logging
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import psycopg

from shopfloor_common.config import BaseServiceSettings, load_settings
from shopfloor_common.logging import configure_logging, error_text, log_event

logger = logging.getLogger("shopfloor.migrate")

# Arbitrary but fixed: every migrate run contends for this one lock.
ADVISORY_LOCK_ID = 7_202_611

_FILENAME = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    text PRIMARY KEY,
    name       text NOT NULL,
    checksum   text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
)
"""


class MigrationError(Exception):
    pass


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode()).hexdigest()


def discover(directory: Path) -> list[Migration]:
    """Read migrations from ``directory`` in version order, rejecting bad names."""
    migrations: list[Migration] = []
    seen: set[str] = set()
    for path in sorted(directory.glob("*.sql")):
        match = _FILENAME.match(path.name)
        if match is None:
            raise MigrationError(f"bad migration file name: {path.name} (want NNNN_name.sql)")
        version, name = match.groups()
        if version in seen:
            raise MigrationError(f"duplicate migration version {version}")
        seen.add(version)
        migrations.append(Migration(version, name, path.read_text()))
    return migrations


def pending(migrations: list[Migration], applied: dict[str, str]) -> list[Migration]:
    """Return migrations not yet applied; fail if an applied one has been edited."""
    for migration in migrations:
        recorded = applied.get(migration.version)
        if recorded is not None and recorded != migration.checksum:
            raise MigrationError(
                f"migration {migration.version}_{migration.name} changed after it was applied"
            )
    return [m for m in migrations if m.version not in applied]


def run(database_url: str, directory: Path) -> int:
    """Apply pending migrations. Returns the number applied."""
    migrations = discover(directory)
    with psycopg.connect(database_url, autocommit=True, connect_timeout=10) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (ADVISORY_LOCK_ID,))
        try:
            conn.execute(_CREATE_TABLE)
            rows = conn.execute("SELECT version, checksum FROM schema_migrations").fetchall()
            todo = pending(migrations, {version: checksum for version, checksum in rows})
            for migration in todo:
                with conn.transaction():
                    # bytes: the file is trusted SQL, possibly several statements.
                    conn.execute(migration.sql.encode())
                    conn.execute(
                        "INSERT INTO schema_migrations (version, name, checksum)"
                        " VALUES (%s, %s, %s)",
                        (migration.version, migration.name, migration.checksum),
                    )
                log_event(
                    logger,
                    "migration.applied",
                    f"applied {migration.version}_{migration.name}",
                    migration_version=migration.version,
                    migration_name=migration.name,
                )
            return len(todo)
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (ADVISORY_LOCK_ID,))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=Path("migrations"))
    args = parser.parse_args()

    configure_logging("migrate", os.environ.get("SERVICE_VERSION", "unknown"))
    settings = load_settings(BaseServiceSettings)
    configure_logging("migrate", settings.service_version, settings.log_level)
    try:
        applied = run(settings.database_url, args.dir)
    except (MigrationError, psycopg.Error) as exc:
        log_event(
            logger,
            "migration.failed",
            "migration run failed",
            level=logging.ERROR,
            error=error_text(exc),
        )
        sys.exit(1)
    log_event(logger, "migration.completed", f"{applied} migration(s) applied", applied=applied)


if __name__ == "__main__":
    main()
