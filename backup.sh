#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
mkdir -p backups
file=backups/home-$(date -u +%F).dump
trap 'rm -f "$file.tmp"' EXIT
docker compose exec -T db pg_dump -U postgres -Fc postgres > "$file.tmp"
docker compose exec -T db pg_restore -f /dev/null < "$file.tmp"
mv "$file.tmp" "$file"
find backups -type f -name 'home-????-??-??.dump' -mtime +6 -delete
