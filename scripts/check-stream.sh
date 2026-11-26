#!/usr/bin/env bash
# Verifies SSE bodies stream through nginx unbuffered: the first `data:` event
# must arrive quickly while the full stream (ending in [DONE]) takes longer.
set -euo pipefail

URL="${URL:-http://localhost:8080/api/chat/completions}"
BODY='{"model":"parasail-llama-3.1-8b-instruct","messages":[{"role":"user","content":"Write a short paragraph about the sea."}]}'

fail() { echo "FAIL: $1"; exit 1; }

hdr=$(mktemp); out=$(mktemp)
trap 'rm -f "$hdr" "$out"' EXIT

start=$(perl -MTime::HiRes=time -e 'print time')
rc=0
# perl stamps each body line with its arrival time (high-res)
curl -sN --max-time 30 -D "$hdr" -H 'Content-Type: application/json' -d "$BODY" "$URL" \
  | perl -MTime::HiRes=time -e '$|=1; while(<STDIN>){ printf "%.6f %s", time, $_ }' > "$out" || rc=$?
[ "$rc" -eq 0 ] || fail "curl failed or timed out (exit $rc)"

status=$(awk 'NR==1{print $2}' "$hdr")
[ "$status" = "200" ] || fail "HTTP status $status, expected 200"

first=$(awk '$2 ~ /^data:/ && $3 != "" {print $1; exit}' "$out")
done_t=$(awk '$2=="data:" && $3=="[DONE]" {print $1; exit}' "$out")
[ -n "$first" ] || fail "no data event received"
[ -n "$done_t" ] || fail "stream ended without [DONE]"

first_s=$(awk -v a="$first" -v s="$start" 'BEGIN{printf "%.3f", a-s}')
total_s=$(awk -v a="$done_t" -v s="$start" 'BEGIN{printf "%.3f", a-s}')
echo "status=$status"
echo "first_event_s=$first_s"
echo "done_s=$total_s"

awk -v f="$first_s" 'BEGIN{exit !(f < 0.6)}' || fail "first event late (${first_s}s >= 0.6s): response is buffered"
awk -v t="$total_s" 'BEGIN{exit !(t > 1.0)}' || fail "stream finished in ${total_s}s (<= 1.0s): not a slow stream"
echo "PASS: first event at ${first_s}s, [DONE] at ${total_s}s"
