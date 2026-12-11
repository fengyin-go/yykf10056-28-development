#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
# 部分预装镜像使用无 pip 的 venv，但依赖已经就位；此时不要因 pip 缺失中断启动。
if [ -x .venv/bin/pip ]; then
  .venv/bin/pip install -q -r requirements.txt
elif ! .venv/bin/python -c 'import fastapi, uvicorn'; then
  echo "后端依赖缺失，且 .venv 中没有 pip；请先安装 requirements.txt。" >&2
  exit 1
fi
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
