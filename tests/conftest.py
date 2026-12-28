"""Shared pytest fixtures."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture
def temp_db(tmp_path: Path):
    """A fresh database with the schema applied, isolated per test."""
    from clauseiq.audit.log import connect, init_db

    conn = init_db(connect(tmp_path / "test.db"))
    yield conn
    conn.close()


@pytest.fixture(scope="session")
def labels(repo_root: Path) -> dict:
    import json

    out = {}
    for path in sorted((repo_root / "data/labels").glob("*.json")):
        if path.name.startswith("_"):
            continue
        label = json.loads(path.read_text())
        out[label["doc_id"]] = label
    return out


@pytest.fixture
def isolated_data(tmp_path: Path, monkeypatch) -> Path:
    """Point every folder the app writes to at a temporary one, and use no model.

    A test that uploads or approves something must not leave a file in ``data/`` or a row
    in the real audit log, which by design could never be removed again.
    """
    from clauseiq.config import load_config

    cfg = load_config()
    for name in ("pages", "out", "cache", "db"):
        target = tmp_path / "data" / Path(cfg.get(f"paths.{name}")).name
        monkeypatch.setitem(cfg.data["paths"], name, str(target))
    monkeypatch.setitem(cfg.data["llm"], "backend", "heuristic")
    return tmp_path / "data"
