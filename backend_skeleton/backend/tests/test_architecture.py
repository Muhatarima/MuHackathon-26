"""Hexagonal rule: nothing under app/domain may import an adapter, a framework, a DB driver, an HTTP client,
an LLM SDK, a telemetry client, Git or Kubernetes libraries."""
import ast
import pathlib

DOMAIN = pathlib.Path(__file__).resolve().parents[1] / "app" / "domain"
FORBIDDEN = {"fastapi", "starlette", "pydantic", "sqlalchemy", "sqlite3", "requests", "httpx", "urllib3", "aiohttp",
             "anthropic", "google", "openai", "opentelemetry", "git", "kubernetes", "yaml", "psycopg2", "redis",
             "app.adapters", "app.core", "app.routers", "app.agent", "app.config", "app.database", "app.models"}


def imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                yield a.name
        elif isinstance(n, ast.ImportFrom) and n.module:
            yield n.module


def test_domain_has_no_forbidden_imports():
    bad = []
    for f in DOMAIN.glob("*.py"):
        for mod in imports(f):
            if any(mod == b or mod.startswith(b + ".") for b in FORBIDDEN):
                bad.append(f"{f.name} imports {mod}")
    assert not bad, bad


def test_the_checker_can_fail(tmp_path):
    f = tmp_path / "x.py"
    f.write_text("import httpx\nfrom app.adapters import fixture\n")
    mods = list(imports(f))
    assert any(m == "httpx" for m in mods) and any(m.startswith("app.adapters") for m in mods)


def test_domain_files_exist():
    names = {f.stem for f in DOMAIN.glob("*.py")}
    assert {"ports", "slo", "attribution", "guardrails", "agent", "lifecycle", "verify", "resilience", "acl"} <= names
