"""Fail-closed Linux cgroup supervision and self-contained saved solver evidence."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

from pcw.formal.common import digest, file_hash, read, write


def execute(inp, limits, sources, *, verify_witness=None, comparison_route="idp"):
    unit = "pcw-query-" + uuid4().hex
    with tempfile.TemporaryDirectory(prefix="pcw-query-") as temp:
        root = Path(temp)
        output = root / "evidence"
        output.mkdir()
        request = dict(input=inp, limits=limits, sources=sources, route=comparison_route)
        if verify_witness is not None:
            request["verify_witness"] = verify_witness
        write(root / "request.json", request)
        command = [
            "systemd-run",
            "--user",
            "--wait",
            "--pipe",
            "--collect",
            f"--unit={unit}",
            "-p",
            f"MemoryMax={limits['memory_mib'] * 1024 * 1024}",
            "-p",
            "MemorySwapMax=0",
            "-p",
            "CPUQuota=100%",
            "-p",
            "TasksMax=32",
            "-p",
            f"RuntimeMaxSec={limits['timeout_ms']}ms",
            "-p",
            "TimeoutStopSec=100ms",
            "-p",
            "KillMode=control-group",
            "-p",
            "OOMPolicy=kill",
            "-p",
            f"WorkingDirectory={os.getcwd()}",
            sys.executable,
            "-m",
            "pcw.formal.runtime",
            str(root / "request.json"),
            str(output),
        ]
        started = time.monotonic()
        try:
            completed = subprocess.run(
                command, capture_output=True, text=True, timeout=limits["timeout_ms"] / 1000 + 5
            )
            log = dict(
                returncode=completed.returncode, stdout=completed.stdout, stderr=completed.stderr
            )
            if completed.returncode or not (output / "result.json").exists():
                response = dict(
                    status="incomplete", reason="受限求解进程未完成；详见保存的进程日志。"
                )
            else:
                response = read(output / "result.json")
        except subprocess.TimeoutExpired:
            for action in (["kill", "--signal=KILL"], ["stop"]):
                try:
                    subprocess.run(
                        ["systemctl", "--user", *action, unit], capture_output=True, timeout=5
                    )
                except (OSError, subprocess.TimeoutExpired):
                    pass
            log = dict(returncode=None, supervisor_timeout=True)
            response = dict(status="incomplete", reason="求解进程超过时间预算。")
        except OSError as exc:
            log = dict(returncode=None, error=str(exc))
            response = dict(
                status="incomplete",
                reason="受限求解环境不可用，需要 Linux cgroup v2 与 systemd 用户服务。",
            )
        log["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        # No incomplete bundle is allowed to justify a completed answer.
        paths = [p for p in output.rglob("*") if p.is_file()]
        if sum(p.stat().st_size for p in paths) > 16 * 1024 * 1024:
            return dict(
                status="incomplete",
                reason="完整证据超过 16 MiB 保存范围。",
                request=request,
                input_sha256=digest(inp),
                supervision=log,
            )
        artifacts = {str(p.relative_to(output)): p.read_text() for p in paths}
        hashes = {str(p.relative_to(output)): file_hash(p) for p in paths}
        response.update(
            request=request,
            input_sha256=digest(inp),
            supervision=log,
            artifacts=artifacts,
            artifact_hashes=hashes,
            proof_certificate=False,
        )
        return response
