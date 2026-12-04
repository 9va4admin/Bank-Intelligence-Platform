"""get_secret is async. A call without await hands a coroutine to the database as the encryption key
or pepper, so the write fails on a real system while mocked tests still pass."""
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[3]


def test_every_config_service_get_secret_call_is_awaited():
    bad = []
    for top in ("apps/api", "modules", "shared"):
        for path in (ROOT / top).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            awaited = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Await)}
            for n in ast.walk(tree):
                if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get_secret"
                        and isinstance(n.func.value, ast.Name) and n.func.value.id in ("config_service", "_cs")
                        and id(n) not in awaited):
                    bad.append(f"{path.relative_to(ROOT)}:{n.lineno}")
    assert bad == []
