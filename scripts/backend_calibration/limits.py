"""Fail-closed cgroup supervision for each isolated experiment process."""

from __future__ import annotations

import json
import subprocess
import time
import uuid
from pathlib import Path

from .common import ROOT, write


def bounded(command: list[str], log: Path, seconds: int = 30, memory_mib: int = 2048) -> dict:
    unit = "pcw-calibration-" + uuid.uuid4().hex
    wrapped = [
        "systemd-run",
        "--user",
        "--wait",
        "--pipe",
        "--collect",
        f"--unit={unit}",
        "-p",
        f"MemoryMax={memory_mib * 1024 * 1024}",
        "-p",
        "MemorySwapMax=0",
        "-p",
        "CPUQuota=100%",
        "-p",
        "TasksMax=32",
        "-p",
        f"RuntimeMaxSec={seconds}",
        "-p",
        "TimeoutStopSec=100ms",
        "-p",
        "KillMode=control-group",
        "-p",
        "OOMPolicy=kill",
        "-p",
        f"WorkingDirectory={ROOT}",
        *command,
    ]
    started = time.monotonic()
    try:
        result = subprocess.run(wrapped, capture_output=True, text=True, timeout=seconds + 5)
        data = dict(
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
            supervisor_timeout=False,
        )
    except subprocess.TimeoutExpired as exc:
        # A broken user service manager is a failed run, never an unlimited fallback.
        subprocess.run(
            ["systemctl", "--user", "kill", "--signal=KILL", unit], capture_output=True, timeout=5
        )
        subprocess.run(["systemctl", "--user", "stop", unit], capture_output=True, timeout=5)
        data = dict(
            returncode=-1,
            stdout=str(exc.stdout or ""),
            stderr=str(exc.stderr or ""),
            supervisor_timeout=True,
        )
    data.update(command=wrapped, elapsed_ms=round((time.monotonic() - started) * 1000))
    write(log, data)
    return data


def preflight(output: Path) -> dict:
    probe = """
import json, pathlib
path = pathlib.Path('/sys/fs/cgroup') / pathlib.Path('/proc/self/cgroup').read_text().strip().split('::')[1].lstrip('/')
print(json.dumps({n: (path/n).read_text().strip() for n in ['memory.max','memory.swap.max','cpu.max','pids.max']}), flush=True)
"""
    measured = bounded(["/usr/bin/python3", "-c", probe], output / "quota.json")
    readings = json.loads(measured["stdout"])
    if measured["returncode"] or readings != {
        "memory.max": "2147483648",
        "memory.swap.max": "0",
        "cpu.max": "100000 100000",
        "pids.max": "32",
    }:
        raise RuntimeError("Actual cgroup quotas differ from the declared limits")
    timeout = bounded(
        [
            "/usr/bin/python3",
            "-c",
            "import subprocess,time; subprocess.Popen(['sleep','60']); time.sleep(60)",
        ],
        output / "timeout.json",
        seconds=1,
    )
    if timeout["returncode"] == 0 or "timeout" not in timeout["stderr"].lower():
        raise RuntimeError("Wall-clock termination preflight failed")
    # Each child fits by itself; their aggregate exceeds the shared 64 MiB cgroup.
    oom = bounded(
        [
            "/usr/bin/python3",
            "-c",
            "import subprocess,time; "
            "[subprocess.Popen(['/usr/bin/python3','-c','import time; x=bytearray(40*1024*1024); time.sleep(20)']) for _ in range(2)]; time.sleep(20)",
        ],
        output / "aggregate-memory.json",
        seconds=5,
        memory_mib=64,
    )
    if oom["returncode"] == 0 or "oom-kill" not in oom["stderr"].lower():
        raise RuntimeError("Aggregate memory termination preflight failed")
    summary = dict(
        quotas=readings,
        timeout_terminated=True,
        aggregate_memory_terminated=True,
        timeout_elapsed_ms=timeout["elapsed_ms"],
        oom_elapsed_ms=oom["elapsed_ms"],
    )
    write(output / "summary.json", summary)
    return summary
