#!/usr/bin/env bash
# nginx's access log (docker/logs/nginx/access.log), archived every day by
# cyanhouse-nginx-logs.timer (systemd/, DEPLOY.md "The access log"):
#
#   1. the log is moved aside (access.log.rotating) and nginx told to open a
#      new one;
#   2. after a pause -- so the monitor (api/services/access_log.py), which
#      reads the moved file to its end, gets the last lines -- its lines go
#      to archive/access-YYYY-MM-DD.log by the day they are of (UTC, as the
#      log's times are), appended: a day split over two runs ends up whole;
#   3. a day older than FRESH_DAYS is gzipped, one older than KEEP_DAYS
#      deleted.
#
# Run as claudio (the docker group, for `docker exec`). Safe to run again:
# a moved log still there (nginx didn't reopen) is archived first.
set -euo pipefail

LOG_DIR="${LOG_DIR:-$(cd "$(dirname "$0")/.." && pwd)/docker/logs/nginx}"
ARCHIVE="$LOG_DIR/archive"
FRESH_DAYS="${FRESH_DAYS:-60}"
KEEP_DAYS="${KEEP_DAYS:-730}"
PAUSE="${PAUSE:-20}"
NGINX="${NGINX_CONTAINER:-cyanhouse-nginx}"

log="$LOG_DIR/access.log"
moving="$LOG_DIR/access.log.rotating"
mkdir -p "$ARCHIVE"

if [[ ! -e "$moving" ]]; then
  [[ -s "$log" ]] || { echo "nothing to archive"; exit 0; }
  mv "$log" "$moving"
  docker exec "$NGINX" nginx -s reopen
fi
# nginx writes to the new file once it reopened: wait for it, and leave the
# moved one be if it never does (it is still being written to).
for _ in $(seq 1 30); do [[ -e "$log" ]] && break; sleep 1; done
if [[ ! -e "$log" ]]; then
  echo "nginx did not open a new access.log; $moving left as it is" >&2
  exit 1
fi
sleep "$PAUSE"

awk -v dir="$ARCHIVE" '
  BEGIN { split("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec", m, " "); for (i = 1; i <= 12; i++) mon[m[i]] = sprintf("%02d", i) }
  {
    # [16/Dec/2026:21:03:58 +0000] is the 4th field.
    d = substr($4, 2, 11)
    day = substr(d, 8, 4) "-" mon[substr(d, 4, 3)] "-" substr(d, 1, 2)
    if (day !~ /^[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]$/) day = "unparsed"
    f = dir "/access-" day ".log"
    if (f != last) { if (last != "") close(last); last = f }
    print >> f
  }' "$moving"
rm -f "$moving"

today=$(date -u +%s)
for f in "$ARCHIVE"/access-????-??-??.log "$ARCHIVE"/access-????-??-??.log.gz; do
  [[ -e "$f" ]] || continue
  name=$(basename "$f"); day=${name:7:10}
  age=$(( (today - $(date -u -d "$day" +%s)) / 86400 ))
  if (( age > KEEP_DAYS )); then
    rm -f "$f"
  elif (( age > FRESH_DAYS )) && [[ "$f" == *.log ]]; then
    gzip -9 "$f"
  fi
done
echo "archived to $ARCHIVE"
