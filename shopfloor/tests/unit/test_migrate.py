from pathlib import Path

import pytest

from shopfloor_common.migrate import Migration, MigrationError, discover, pending

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


def test_repo_migrations_are_well_formed():
    migrations = discover(MIGRATIONS_DIR)
    versions = [m.version for m in migrations]
    assert versions == sorted(versions)
    assert versions[0] == "0001"
    assert len(set(versions)) == len(versions)


def test_discover_orders_by_version(tmp_path):
    (tmp_path / "0002_b.sql").write_text("SELECT 2;")
    (tmp_path / "0001_a.sql").write_text("SELECT 1;")
    assert [m.version for m in discover(tmp_path)] == ["0001", "0002"]


@pytest.mark.parametrize("name", ["1_short.sql", "0001-dash.sql", "0001_Upper.sql"])
def test_bad_file_names_are_rejected(tmp_path, name):
    (tmp_path / name).write_text("SELECT 1;")
    with pytest.raises(MigrationError):
        discover(tmp_path)


def test_duplicate_versions_are_rejected(tmp_path):
    (tmp_path / "0001_a.sql").write_text("SELECT 1;")
    (tmp_path / "0001_b.sql").write_text("SELECT 1;")
    with pytest.raises(MigrationError, match="duplicate"):
        discover(tmp_path)


def test_pending_skips_applied():
    a, b = Migration("0001", "a", "SELECT 1;"), Migration("0002", "b", "SELECT 2;")
    assert pending([a, b], {"0001": a.checksum}) == [b]
    assert pending([a, b], {"0001": a.checksum, "0002": b.checksum}) == []


def test_changed_checksum_is_rejected():
    original = Migration("0001", "a", "CREATE TABLE t (id int);")
    edited = Migration("0001", "a", "CREATE TABLE t (id bigint);")
    with pytest.raises(MigrationError, match="changed after it was applied"):
        pending([edited], {"0001": original.checksum})
