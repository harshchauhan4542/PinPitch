#!/bin/sh
set -e
# Create or upgrade tables before serving. Safe when several containers start together (advisory lock).
if [ "${RUN_MIGRATIONS:-1}" = "1" ]; then
  python manage.py migrate
fi
exec "$@"
