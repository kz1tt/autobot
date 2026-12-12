#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
if ! .venv/bin/python -c 'import httpx,reportlab' 2>/dev/null; then sh setup.sh; fi
if [ -n "${CODESPACES:-}" ] && [ -z "${GEMINI_API_KEY:-}" ]; then export LOCAL_ONLY=1; fi
exec .venv/bin/python bot.py
