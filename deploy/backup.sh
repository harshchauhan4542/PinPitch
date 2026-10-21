#!/bin/sh
# Nightly Postgres backup for the docker-compose stack. Add to cron:
#   0 3 * * * cd /path/to/app && ./deploy/backup.sh
set -e
mkdir -p backups
docker compose exec -T db pg_dump -U outreach -Fc outreach > "backups/outreach-$(date +%Y%m%d).dump"
find backups -name 'outreach-*.dump' -mtime +14 -delete
