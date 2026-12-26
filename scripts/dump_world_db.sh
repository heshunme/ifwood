#!/usr/bin/env bash
# 当前世界库的完整文本检查点；先验证往返，再原子替换输出文件。
# 用法：scripts/dump_world_db.sh [database] [output.sql]
set -euo pipefail
cd "$(dirname "$0")/.."
uv run python scripts/dump_world_db.py "${1:-.pcw/worlds.sqlite3}" "${2:-.pcw/worlds.sqlite3.sql}"
