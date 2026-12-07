#!/bin/sh
# Demo traffic for the dashboard: normal bookings, then a burst of double-bookings (409 errors).
#
#   ./monitoring/scripts/demo.sh                     local app (http://localhost/api)
#   ./monitoring/scripts/demo.sh live                live site (https://studyroom-booking.vercel.app/api)
#
# Tune with env vars, e.g.  N_OK=20 N_FAIL=10 ./monitoring/scripts/demo.sh live
# For live, turn on live scraping first (./monitoring/scripts/live.sh on) and set the
# dashboard's Deployment dropdown to "live".
#
# Every normal booking is cancelled right after, so the script can run again and again
# without using up slots. It creates one student per run (the API cannot delete students).
# Needs: curl, jq.

set -eu

case "${1:-local}" in
  local) BASE="${BASE:-http://localhost/api}" ;;
  live)  BASE="${BASE:-https://studyroom-booking.vercel.app/api}" ;;
  *)     echo "Usage: $0 [local|live]" >&2; exit 2 ;;
esac
TARGET="${1:-local}"

N_OK="${N_OK:-30}"          # normal bookings (each one is booked, then cancelled)
N_FAIL="${N_FAIL:-15}"      # double-bookings of a slot that is already taken (409)
SLEEP_OK="${SLEEP_OK:-0.5}"
SLEEP_FAIL="${SLEEP_FAIL:-0.25}"
ROOM_ID="${ROOM_ID:-1}"
# Tomorrow, so the slots are in the future (macOS date, then GNU date).
DAY="${DAY:-$(date -u -v+1d +%F 2>/dev/null || date -u -d tomorrow +%F)}"
STAMP=$(date +%s)

command -v jq >/dev/null 2>&1 || { echo "ERROR: jq is not installed." >&2; exit 1; }

if [ "$TARGET" = "live" ]; then
  live=$(curl -fsS --max-time 5 "${PROM_URL:-http://localhost:9090}/api/v1/targets?state=active" 2>/dev/null \
    | jq '[.data.activeTargets[] | select(.labels.deployment == "live")] | length' 2>/dev/null || echo 0)
  if [ "${live:-0}" -eq 0 ]; then
    echo "WARNING: live monitoring is OFF, so Grafana will not record this traffic."
    echo "         Run ./monitoring/scripts/live.sh on first, then run this script again."
    echo
  fi
fi

# api METHOD PATH CORRELATION_ID [JSON_BODY]  -> prints the body, then the HTTP code on the last line
api() {
  if [ $# -ge 4 ]; then
    curl -sS --max-time 90 -X "$1" -H "X-Correlation-ID: $3" -H 'Content-Type: application/json' \
      -d "$4" -w '\n%{http_code}' "$BASE$2"
  else
    curl -sS --max-time 90 -X "$1" -H "X-Correlation-ID: $3" -w '\n%{http_code}' "$BASE$2"
  fi
}
body() { sed '$d'; }
code() { tail -n 1; }

echo "Target: $TARGET ($BASE), room $ROOM_ID, $DAY"

# --- Setup: one demo student, and the room's slots for the day -------------------------------
student_body="{\"name\": \"Demo student\", \"email\": \"demo-$STAMP@example.edu\"}"
resp=$(api POST /students "demo-$STAMP-setup" "$student_body")
[ "$(echo "$resp" | code)" = "201" ] || { echo "ERROR: could not create a student: $resp" >&2; exit 1; }
STUDENT_ID=$(echo "$resp" | body | jq -r .id)

resp=$(api GET "/rooms/$ROOM_ID/slots?date=$DAY" "demo-$STAMP-setup")
[ "$(echo "$resp" | code)" = "200" ] || { echo "ERROR: could not list slots: $resp" >&2; exit 1; }
FREE_SLOTS=$(echo "$resp" | body | jq -r '[.[] | select(.reserved == false) | .id] | join(" ")')
set -- $FREE_SLOTS
[ $# -ge 2 ] || { echo "ERROR: need at least 2 free slots in room $ROOM_ID on $DAY; try ROOM_ID=2 or another DAY." >&2; exit 1; }
HELD_SLOT=$1; shift     # booked once and kept during phase 2, so it is "taken"
CYCLE_SLOT=$1           # booked and cancelled over and over in phase 1
echo "Student $STUDENT_ID. Normal bookings use slot $CYCLE_SLOT; double-bookings target slot $HELD_SLOT."

# --- Phase 1: normal bookings -------------------------------------------------------------------
echo "Phase 1: $N_OK bookings, each cancelled right after (expect 201 then 200)"
i=1
while [ "$i" -le "$N_OK" ]; do
  cid="demo-$STAMP-ok-$(printf '%02d' "$i")"
  resp=$(api POST /bookings "$cid" "{\"student_id\": $STUDENT_ID, \"slot_id\": $CYCLE_SLOT}")
  if [ "$(echo "$resp" | code)" = "201" ]; then
    booking=$(echo "$resp" | body | jq -r .id)
    c=$(api DELETE "/bookings/$booking" "$cid" | code)
    [ "$c" = "200" ] && printf "." || printf "[cancel %s]" "$c"
  else
    printf "[%s]" "$(echo "$resp" | code)"
  fi
  sleep "$SLEEP_OK"
  i=$((i + 1))
done
echo

# --- Phase 2: double-bookings -------------------------------------------------------------------
resp=$(api POST /bookings "demo-$STAMP-hold" "{\"student_id\": $STUDENT_ID, \"slot_id\": $HELD_SLOT}")
[ "$(echo "$resp" | code)" = "201" ] || { echo "ERROR: could not book slot $HELD_SLOT: $resp" >&2; exit 1; }
HELD_BOOKING=$(echo "$resp" | body | jq -r .id)

echo "Phase 2: $N_FAIL double-bookings of slot $HELD_SLOT (expect 409)"
fail_body="{\"student_id\": $STUDENT_ID, \"slot_id\": $HELD_SLOT}"
i=1
while [ "$i" -le "$N_FAIL" ]; do
  c=$(api POST /bookings "demo-$STAMP-fail-$(printf '%02d' "$i")" "$fail_body" | code)
  printf "%s " "$c"
  sleep "$SLEEP_FAIL"
  i=$((i + 1))
done
echo

# --- Cleanup: free the held slot ----------------------------------------------------------------
c=$(api DELETE "/bookings/$HELD_BOOKING" "demo-$STAMP-cleanup" | code)
[ "$c" = "200" ] || echo "WARNING: could not cancel booking $HELD_BOOKING (HTTP $c); slot $HELD_SLOT stays taken."

echo
echo "Done. The error spike is on the Grafana dashboard (App overview, Deployment: $TARGET)."
echo "A failed request's correlation ID: demo-$STAMP-fail-01"
echo "Type it into the Correlation ID box on the dashboard, or in Grafana > Explore > Loki:"
echo "  {deployment=\"$TARGET\", service=~\"student-service|room-service|booking-service\"} | json | correlation_id=\"demo-$STAMP-fail-01\""
if [ "$TARGET" = "live" ]; then
  echo "(Live logs need live.sh on with a RENDER_API_KEY; they arrive about 5-10 seconds later.)"
fi
