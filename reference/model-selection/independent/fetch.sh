#!/bin/bash
# usage: fetch.sh <filename> <url> [extra curl args...]
B=/g/projects/research-orchestrator/reference/model-selection/independent
f="$1"; u="$2"; shift 2
[ -f "$B/receipts.tsv" ] || printf 'file\turl\thttp_status\tsha256\tbytes\tutc_time\n' > "$B/receipts.tsv"
code=$(curl -sS -L --max-time 120 --compressed -A "Mozilla/5.0 (research-fetch)" -o "$B/raw/$f" -w '%{http_code}' "$@" "$u" 2>"$B/raw/.err")
if [ -f "$B/raw/$f" ]; then
  sha=$(sha256sum "$B/raw/$f" | cut -d' ' -f1); n=$(stat -c %s "$B/raw/$f")
else sha=NA; n=0; fi
t=$(date -u +%FT%TZ)
printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$f" "$u" "$code" "$sha" "$n" "$t" >> "$B/receipts.tsv"
echo "$f $code $n $(head -c 200 "$B/raw/.err")"
