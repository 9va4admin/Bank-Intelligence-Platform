"""Guards for two API startup warnings: the dev schema script and the signature detector import."""
import re
import subprocess
import sys
from pathlib import Path

import pytest
from apps.api.dev_auth_server import _DEV_SCHEMA_DDL

ROOT = Path(__file__).resolve().parents[3]
_SQL = re.sub(r"--[^\n]*", "", _DEV_SCHEMA_DDL)


def _split(body: str) -> list:
    """Split on the commas that are not inside brackets or quotes."""
    parts, depth, quoted, current = [], 0, False, ""
    for char in body:
        quoted ^= char == "'"
        if not quoted:
            depth += (char in "([") - (char in ")]")
            if char == "," and depth == 0:
                parts.append(current.strip())
                current = ""
                continue
        current += char
    return parts + [current.strip()]


def test_no_table_in_the_dev_schema_defines_a_column_twice():
    for table, body in re.findall(r"CREATE TABLE IF NOT EXISTS (\S+) \((.*?)\n\);", _SQL, re.S):
        names = [p.split()[0] for p in _split(body) if not p.startswith(("PRIMARY", "CONSTRAINT", "UNIQUE"))]
        assert len(names) == len(set(names)), f"{table}: {names}"


def test_every_dev_seed_insert_names_each_column_once_and_fills_it():
    inserts = re.findall(r"INSERT INTO (\S+)\s*\((.*?)\)\s*VALUES(.*?)ON CONFLICT", _SQL, re.S)
    assert inserts
    for table, columns, rows in inserts:
        names = _split(columns)
        assert len(names) == len(set(names)), f"{table}: {names}"
        for row in _split(rows):
            assert len(_split(row[1:-1])) == len(names), f"{table}: {row[:60]}"


def _run(code: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", code], cwd=cwd, capture_output=True, text=True, timeout=180)


def test_signature_detector_imports_inside_the_api():
    result = _run("import apps.sig_detector.main", ROOT)
    assert result.returncode == 0, result.stderr[-800:]


def test_signature_detector_still_imports_on_its_own():
    result = _run("import main", ROOT / "apps" / "sig_detector")
    assert result.returncode == 0, result.stderr[-800:]


@pytest.mark.parametrize("env,expected", [("development", True), ("staging", False), ("production", False), ("", False)])
def test_the_dev_schema_and_demo_accounts_are_applied_only_in_development(env, expected):
    from apps.api.main import _applies_dev_schema

    assert _applies_dev_schema(env) is expected
