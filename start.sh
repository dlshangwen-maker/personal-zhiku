#!/usr/bin/env bash
# 个人智库启动脚本（Mac、Linux）
# 用法：在终端里进入本文件夹，执行  bash start.sh
cd "$(dirname "$0")" || exit 1

PY=""
for c in python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done

if [ -z "$PY" ]; then
  echo "没有找到 Python 3.9 或更高版本。请先安装 Python（https://www.python.org/downloads/），再重新运行本脚本。"
  exit 1
fi

exec "$PY" server/app.py "$@"
