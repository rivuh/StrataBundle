#!/bin/sh
cd "$(dirname "$0")" || exit 1
if ! python3 -c "import sys; sys.exit(sys.version_info < (3,10))" 2>/dev/null; then
  echo "Install Python 3.10 or newer first. On Ubuntu or Debian: sudo apt install python3 python3-venv"
  exit 1
fi
exec python3 app/server.py "$@"
