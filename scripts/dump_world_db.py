"""Snapshot SQLite under a read transaction; validate restoration before publishing."""

import os
import sqlite3
import sys
import tempfile
from pathlib import Path


def dump(database: Path, output: Path):
    database = database.expanduser().resolve()
    output = output.expanduser().resolve()
    if output == database:
        raise ValueError("输出不能覆盖数据库本身。")
    if output == Path(".pcw/pcw.sqlite3.sql").resolve():
        raise ValueError("此路径是保留的旧世界快照；请使用新的输出路径。")
    # mode=ro also refuses a missing source instead of creating an empty database.
    with tempfile.TemporaryDirectory(prefix="pcw-snapshot-") as directory:
        source = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
        stable = sqlite3.connect(Path(directory) / "stable.sqlite3")
        try:
            source.backup(stable)
            body = "\n".join(stable.iterdump()) + "\n"
            counts = []
            tables = stable.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            for (name,) in tables:
                quoted = '"' + name.replace('"', '""') + '"'
                count = stable.execute(f"SELECT count(*) FROM {quoted}").fetchone()[0]
                counts.append(f"-- {name}: {count}")
            restored = sqlite3.connect(Path(directory) / "restored.sqlite3")
            try:
                restored.executescript(body)
                again = "\n".join(restored.iterdump()) + "\n"
                if (
                    body != again
                    or restored.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                ):
                    raise ValueError("往返校验失败；输出文件未修改。")
                if restored.execute("PRAGMA foreign_key_check").fetchall():
                    raise ValueError("恢复后的外键检查失败；输出文件未修改。")
            finally:
                restored.close()
        finally:
            source.close()
            stable.close()
    content = (
        "-- PCW complete SQLite checkpoint; verified round trip\n" + "\n".join(counts) + "\n" + body
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=output.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(f"已导出 {output}；完整往返与外键校验通过。")


if __name__ == "__main__":
    try:
        dump(Path(sys.argv[1]), Path(sys.argv[2]))
    except (OSError, sqlite3.Error, ValueError) as exc:
        sys.exit(str(exc))
