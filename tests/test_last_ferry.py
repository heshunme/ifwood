import os
import subprocess
import sys
from pathlib import Path

import pytest

DEMO = Path(__file__).resolve().parents[1] / "examples" / "last_ferry.py"


@pytest.mark.parametrize(
    ("args", "passenger", "other"),
    [([], "阿禾", "云舟"), (["--passenger", "云舟"], "云舟", "阿禾")],
)
def test_last_ferry_answers_and_isolation(
    tmp_path: Path, args: list[str], passenger: str, other: str
) -> None:
    ignored = tmp_path / "other-worlds.sqlite3"
    result = subprocess.run(
        [sys.executable, str(DEMO), *args],
        cwd=tmp_path,
        env={**os.environ, "PCW_DATABASE_PATH": str(ignored), "PYTHONUTF8": "1"},
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert f"这一稿，{passenger}上船。" in result.stdout
    assert [line.split() for line in result.stdout.splitlines() if "？" in line] == [
        ["阿禾能上船吗？", "是"],
        ["云舟能上船吗？", "是"],
        ["两人能一起上船吗？", "否"],
        [f"{other}一定守灯吗？", "是"],
        [f"{other}一定守灯吗？", "否"],
        [f"{other}一定守灯吗？", "否"],
    ]
    assert not ignored.exists()
    assert not (tmp_path / ".pcw").exists()
