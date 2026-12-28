#!/usr/bin/env bash
# Installs "just" on PythonAnywhere, in the app's virtualenv: bash ~/AttendEase/scripts/install-just.sh
set -euo pipefail
venv="$HOME/.virtualenvs/attendease"

[ -x "$venv/bin/python" ] || { echo "No virtualenv in $venv. Run 'just deploy' on your computer first." >&2; exit 1; }
"$venv/bin/python" -m pip install --quiet --no-cache-dir rust-just
"$venv/bin/just" --version
echo "Run this in every new console before using just:"
echo "  source $venv/bin/activate"
