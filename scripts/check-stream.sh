#!/usr/bin/env bash
set -euo pipefail

URL="${URL:-http://localhost:8080/api/chat/completions}"
BODY='{"model":"parasail-llama-3.1-8b-instruct","messages":[{"role":"user","content":"Write a short paragraph about the sea."}]}'

out=$(curl -sN -o /dev/null -w '%{time_starttransfer} %{time_total}' \
  -H 'Content-Type: application/json' -d "$BODY" "$URL")
start=${out% *}
total=${out#* }
echo "time_starttransfer=$start"
echo "time_total=$total"

if awk -v s="$start" -v t="$total" 'BEGIN{exit !(s < 0.6 && t > 1.0)}'; then
  echo "PASS: streaming is not buffered"
else
  echo "FAIL: expected time_starttransfer < 0.6 and time_total > 1.0"
  exit 1
fi
