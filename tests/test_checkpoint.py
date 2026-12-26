import importlib.util
import sqlite3
from pathlib import Path

import pytest
from conftest import accepted
from test_semantics import bella

from pcw.presets import bella_questions, checks
from pcw.service import PCWService

spec = importlib.util.spec_from_file_location(
    "dump_world_db", Path(__file__).parents[1] / "scripts/dump_world_db.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_complete_checkpoint_preserves_world_candidates_queries_and_history(svc, heirs, tmp_path):
    accepted(svc, heirs + [bella()])
    before = svc.read("test")
    q = svc.query("test", checks(3, bella_questions()))
    output = tmp_path / "world.sql"
    module.dump(svc.repo.path, output)
    content = output.read_text()
    restored = tmp_path / "restored.sqlite3"
    with sqlite3.connect(restored) as conn:
        conn.executescript(content)
    reopened = PCWService(restored)
    assert reopened.read("test") == before
    assert reopened.repo.events("test") == svc.repo.events("test")
    assert reopened.repo.query_record(q["id"]) == svc.repo.query_record(q["id"])
    assert reopened.candidate("test") == svc.candidate("test")
    module.dump(svc.repo.path, output)
    assert output.read_text() == content


def test_dump_failure_does_not_overwrite_output_or_create_source(tmp_path):
    out = tmp_path / "valuable.sql"
    out.write_text("existing checkpoint")
    missing = tmp_path / "missing.sqlite3"
    with pytest.raises(sqlite3.Error):
        module.dump(missing, out)
    assert out.read_text() == "existing checkpoint"
    assert not missing.exists()


def test_dump_refuses_overwriting_database(svc):
    before = svc.repo.path.read_bytes()
    with pytest.raises(ValueError):
        module.dump(svc.repo.path, svc.repo.path)
    assert svc.repo.path.read_bytes() == before
