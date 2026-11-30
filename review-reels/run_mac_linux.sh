#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "[!] ffmpeg 가 없습니다. macOS: brew install ffmpeg / Ubuntu: sudo apt install ffmpeg"
  exit 1
fi
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
python -m pip install -q --upgrade pip
pip install -q -r requirements.txt
python app.py
