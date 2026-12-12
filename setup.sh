#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
unset GEMINI_API_KEY TELEGRAM_BOT_TOKEN
if [ ! -x .venv/bin/python ]; then python3 -m venv .venv; fi
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest -v
