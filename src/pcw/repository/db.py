"""Immutable snapshots and evidence, with one transaction for accepting a candidate."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from pcw.models import PCWError, Snapshot, digest, encode, new_id, read_json

SCHEMA = [
    "CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS worlds (id TEXT PRIMARY KEY, name TEXT NOT NULL, scope TEXT NOT NULL, head TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS revisions (
       id TEXT PRIMARY KEY, world TEXT NOT NULL REFERENCES worlds(id), parent TEXT,
       snapshot TEXT NOT NULL, hash TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS candidates (
       id TEXT PRIMARY KEY, world TEXT NOT NULL REFERENCES worlds(id), base TEXT NOT NULL REFERENCES revisions(id),
       document TEXT NOT NULL, hash TEXT NOT NULL, created_at TEXT NOT NULL,
       accepted_revision TEXT REFERENCES revisions(id))""",
    """CREATE TABLE IF NOT EXISTS queries (
       id TEXT PRIMARY KEY, world TEXT NOT NULL REFERENCES worlds(id), target TEXT NOT NULL,
       document TEXT NOT NULL, hash TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS events (
       id TEXT PRIMARY KEY, world TEXT NOT NULL REFERENCES worlds(id),
       candidate TEXT NOT NULL UNIQUE REFERENCES candidates(id), before_revision TEXT NOT NULL REFERENCES revisions(id),
       after_revision TEXT NOT NULL REFERENCES revisions(id), actor TEXT NOT NULL, created_at TEXT NOT NULL)""",
]


def now() -> str:
    return datetime.now(UTC).isoformat()


class Repository:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init()

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def init(self):
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            tables = {
                row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if tables:
                if "metadata" not in tables:
                    raise PCWError(
                        "incompatible_database",
                        "该文件不是当前静态世界库。请指定新数据库路径；不提供旧库迁移。",
                    )
                row = conn.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()
                if row is None or row[0] != "pcw-static-1":
                    raise PCWError("incompatible_database", "数据库格式不支持。")
            for statement in SCHEMA:
                conn.execute(statement)
            conn.execute("INSERT OR IGNORE INTO metadata VALUES ('schema', 'pcw-static-1')")

    def create_world(self, world_id: str, name: str, scope: str, actor: str) -> str:
        snapshot = Snapshot(world=world_id, scope=scope, entries=[])
        revision = new_id("revision")
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM worlds WHERE id=?", (world_id,)).fetchone():
                raise PCWError("world_exists", f"世界 {world_id} 已存在。")
            conn.execute("INSERT INTO worlds VALUES (?,?,?,?)", (world_id, name, scope, revision))
            self._insert_revision(conn, revision, snapshot, None, actor)
        return revision

    def _insert_revision(self, conn, revision, snapshot, parent, actor):
        conn.execute(
            "INSERT INTO revisions VALUES (?,?,?,?,?,?,?)",
            (revision, snapshot.world, parent, encode(snapshot), digest(snapshot), actor, now()),
        )

    def world(self, world_id: str) -> dict:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM worlds WHERE id=?", (world_id,)).fetchone()
        if row is None:
            raise PCWError("not_found", f"未找到世界 {world_id}。")
        return dict(row)

    def worlds(self) -> list[dict]:
        with self.connection() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM worlds ORDER BY id")]

    def revision(self, revision: str) -> dict:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM revisions WHERE id=?", (revision,)).fetchone()
        if row is None:
            raise PCWError("not_found", f"未找到版本 {revision}。")
        record = dict(row)
        record["snapshot"] = read_json(record["snapshot"])
        if digest(record["snapshot"]) != record["hash"]:
            raise PCWError("evidence_changed", "版本内容与已保存的摘要不一致。")
        return record

    def save_candidate(self, document: dict) -> dict:
        with self.connection() as conn:
            conn.execute(
                "INSERT INTO candidates VALUES (?,?,?,?,?,?,NULL)",
                (
                    document["id"],
                    document["world"],
                    document["base"],
                    encode(document),
                    digest(document),
                    now(),
                ),
            )
        return self.candidate(document["id"])

    @staticmethod
    def _candidate(row) -> dict:
        if row is None:
            raise PCWError("not_found", "未找到候选。")
        doc = read_json(row["document"])
        if (
            digest(doc) != row["hash"]
            or doc["id"] != row["id"]
            or doc["world"] != row["world"]
            or doc["base"] != row["base"]
        ):
            raise PCWError("evidence_changed", "候选及其依据与保存的摘要不一致。")
        return {**doc, "accepted_revision": row["accepted_revision"]}

    def candidate(self, candidate: str) -> dict:
        with self.connection() as conn:
            return self._candidate(
                conn.execute("SELECT * FROM candidates WHERE id=?", (candidate,)).fetchone()
            )

    def latest_candidate(self, world: str) -> str:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT id FROM candidates WHERE world=? ORDER BY rowid DESC LIMIT 1", (world,)
            ).fetchone()
        if row is None:
            raise PCWError("not_found", "这个世界还没有候选。")
        return row[0]

    def accept(self, candidate: str, actor: str, validate: Callable[[dict, dict], None]) -> str:
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            record = self._candidate(
                conn.execute("SELECT * FROM candidates WHERE id=?", (candidate,)).fetchone()
            )
            if record["accepted_revision"] is not None:
                return record["accepted_revision"]
            current = conn.execute("SELECT * FROM worlds WHERE id=?", (record["world"],)).fetchone()
            if current["head"] != record["base"]:
                raise PCWError("stale_base", "世界版本已变化；请重新读取并提交整组修改。")
            base = conn.execute("SELECT * FROM revisions WHERE id=?", (record["base"],)).fetchone()
            base_doc = read_json(base["snapshot"])
            if digest(base_doc) != base["hash"] or base["hash"] != record["base_hash"]:
                raise PCWError("evidence_changed", "检查所依据的基准内容已经变化。")
            validate(record, base_doc)
            snapshot = Snapshot.model_validate(record["snapshot"])
            revision = new_id("revision")
            self._insert_revision(conn, revision, snapshot, record["base"], actor)
            conn.execute("UPDATE worlds SET head=? WHERE id=?", (revision, record["world"]))
            conn.execute(
                "INSERT INTO events VALUES (?,?,?,?,?,?,?)",
                (
                    new_id("event"),
                    record["world"],
                    candidate,
                    record["base"],
                    revision,
                    actor,
                    now(),
                ),
            )
            conn.execute(
                "UPDATE candidates SET accepted_revision=? WHERE id=?", (revision, candidate)
            )
            return revision

    def save_query(self, world: str, target: str, document: dict) -> str:
        ref = new_id("query")
        with self.connection() as conn:
            conn.execute(
                "INSERT INTO queries VALUES (?,?,?,?,?,?)",
                (ref, world, target, encode(document), digest(document), now()),
            )
        return ref

    def query_record(self, ref: str) -> dict:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM queries WHERE id=?", (ref,)).fetchone()
        if row is None:
            raise PCWError("not_found", "未找到查询记录。")
        doc = read_json(row["document"])
        if digest(doc) != row["hash"]:
            raise PCWError("evidence_changed", "查询记录内容已经变化。")
        return {"id": row["id"], "world": row["world"], "target": row["target"], "record": doc}

    def events(self, world: str) -> list[dict]:
        self.world(world)
        with self.connection() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    "SELECT * FROM events WHERE world=? ORDER BY rowid", (world,)
                )
            ]
