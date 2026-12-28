#!/usr/bin/env bash
# Runs on PythonAnywhere after the code is checked out; called by deploy_pythonanywhere.py.
set -euo pipefail
cd "$(dirname "$0")/.."
version="$1"
venv="$HOME/.virtualenvs/attendease"

[ -x "$venv/bin/python$version" ] || "python$version" -m venv --clear "$venv"
"$venv/bin/pip" install --quiet --no-cache-dir -r requirements.txt
"$venv/bin/python" manage.py migrate --noinput
"$venv/bin/python" manage.py ensure_cache_table
# PythonAnywhere's starter project leaves an own copy of the admin files, which would win over Django's.
if [ -d static/admin ]; then
	git clean -fdq static/admin
	rm -rf staticfiles
fi
"$venv/bin/python" manage.py collectstatic --noinput
"$venv/bin/python" manage.py shell -c "
from django.conf import settings
from django.db import connection
if connection.vendor == 'mysql' and settings.TIME_ZONE != 'UTC':
    with connection.cursor() as cursor:
        cursor.execute(\"SELECT CONVERT_TZ('2026-01-01', 'UTC', %s)\", [settings.TIME_ZONE])
        if cursor.fetchone()[0] is None:
            print('WARNING: MySQL has no timezone tables, date filters will match nothing. Set INSTITUTION_TIME_ZONE=UTC.')
"
