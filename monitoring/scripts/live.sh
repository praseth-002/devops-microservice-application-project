#!/bin/sh
# Turn live monitoring of the hosted Render services on or off in the local stack.
#
#   ./monitoring/scripts/live.sh on       scrape the 3 Render services' metrics and copy their logs into Loki
#   ./monitoring/scripts/live.sh off      stop both
#   ./monitoring/scripts/live.sh status   show whether live monitoring is on, and each target's health
#
# Metrics need nothing extra. Logs need a read-only RENDER_API_KEY in the git-ignored .env;
# without it, metrics still turn on and logs are skipped.
#
# Live scraping is OFF whenever Prometheus starts: the target file is in a tmpfs (see
# docker-compose.monitoring.yml). Only turn it on around a demo. While it is on, the free
# Render services never sleep, and they share 750 free instance hours a month.
#
# Needs: docker, curl, jq. The monitoring stack must be running.

set -eu

PROM_URL="${PROM_URL:-http://localhost:9090}"
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
TARGET_FILE=/etc/prometheus/live/targets.json
WAIT_SECONDS=60

# Same hosts as frontend/vercel.json. Each target keeps the service's normal job name.
TARGETS_JSON='[
  {"targets": ["studyroom-student-service.onrender.com"], "labels": {"job": "student-service", "deployment": "live"}},
  {"targets": ["studyroom-room-service.onrender.com"],    "labels": {"job": "room-service",    "deployment": "live"}},
  {"targets": ["studyroom-booking-service.onrender.com"], "labels": {"job": "booking-service", "deployment": "live"}}
]'
EXPECTED_ON=3

usage() {
  echo "Usage: $0 on|off|status" >&2
  exit 2
}

fail() {
  echo "ERROR: $*" >&2
  exit 1
}

container() {  # $1 = compose service name
  docker ps -q \
    --filter label=com.docker.compose.project=monitoring \
    --filter "label=com.docker.compose.service=$1"
}

compose() {
  if [ -f "$ROOT/.env" ]; then
    docker compose --env-file "$ROOT/.env" -f "$ROOT/monitoring/docker-compose.monitoring.yml" --profile live "$@"
  else
    docker compose -f "$ROOT/monitoring/docker-compose.monitoring.yml" --profile live "$@"
  fi
}

has_key() {
  [ -f "$ROOT/.env" ] && grep -q '^RENDER_API_KEY=..*' "$ROOT/.env"
}

logs_status() {
  if [ -n "$(container render-logs)" ]; then
    echo "Live logs: ON (Render logs are copied into Loki)."
  elif has_key; then
    echo "Live logs: OFF."
  else
    echo "Live logs: OFF (no RENDER_API_KEY in .env)."
  fi
}

start_logs() {
  if ! has_key; then
    echo "Live logs: skipped. Add a read-only RENDER_API_KEY to .env to see Render logs in Grafana."
    return
  fi
  if [ -n "$(container render-logs)" ]; then
    echo "Live logs: already ON."
    return
  fi
  echo "Starting live logs..."
  compose up -d render-logs >/dev/null 2>&1 || fail "could not start the render-logs container. Try: docker compose --profile live up render-logs"
  waited=0
  while :; do
    out=$(docker logs "$(container render-logs)" 2>&1 || true)
    case "$out" in
      *'"first poll ok"'*) echo "Live logs: ON (Render logs are copied into Loki)."; return ;;
      *'"ERROR"'*)
        echo "Live logs: FAILED. Last message from the forwarder:" >&2
        echo "$out" | tail -n 1 >&2
        compose rm -sf render-logs >/dev/null 2>&1 || true
        return 1 ;;
    esac
    if [ -z "$(container render-logs)" ] || [ "$waited" -ge 60 ]; then
      echo "Live logs: FAILED to start. Check: docker logs monitoring-render-logs-1" >&2
      return 1
    fi
    sleep 2
    waited=$((waited + 2))
  done
}

stop_logs() {
  if [ -z "$(container render-logs)" ]; then
    echo "Live logs: already OFF."
    return
  fi
  compose rm -sf render-logs >/dev/null 2>&1 || fail "could not stop the render-logs container."
  echo "Live logs: OFF."
}

check_ready() {
  command -v jq >/dev/null 2>&1 || fail "jq is not installed."
  docker info >/dev/null 2>&1 || fail "Docker is not running."
  CONTAINER=$(container prometheus)
  [ -n "$CONTAINER" ] || fail "Prometheus is not running. Start the monitoring stack first (see README)."
  curl -fsS --max-time 5 "$PROM_URL/-/ready" >/dev/null 2>&1 \
    || fail "Prometheus is not answering at $PROM_URL yet. Wait a few seconds and try again."
}

# Active live targets as "job<TAB>health<TAB>lastError" lines.
live_targets() {
  curl -fsS --max-time 10 "$PROM_URL/api/v1/targets?state=active" \
    | jq -r '.data.activeTargets[] | select(.labels.deployment == "live")
             | [.labels.job, .health, .lastError] | @tsv'
}

live_count() {
  live_targets | grep -c . || true
}

print_health() {
  live_targets | sort | while IFS="$(printf '\t')" read -r job health err; do
    case "$health" in
      up)      echo "  $job: UP" ;;
      down)    echo "  $job: DOWN ($err). A sleeping service takes about a minute to wake; run '$0 status' again." ;;
      *)       echo "  $job: not scraped yet; run '$0 status' in 30 seconds" ;;
    esac
  done
}

write_targets() {  # $1 = JSON. Written to a temp file and renamed, so Prometheus never reads half a file.
  printf '%s\n' "$1" | docker exec -i "$CONTAINER" sh -c \
    "cat > $TARGET_FILE.tmp && mv $TARGET_FILE.tmp $TARGET_FILE"
}

wait_for_count() {  # $1 = number of live targets to wait for
  waited=0
  while [ "$(live_count)" -ne "$1" ]; do
    [ "$waited" -ge "$WAIT_SECONDS" ] && return 1
    sleep 2
    waited=$((waited + 2))
  done
}

cmd_status() {
  n=$(live_count)
  if [ "$n" -eq 0 ]; then
    echo "Live scraping is OFF."
  else
    echo "Live scraping is ON ($n of $EXPECTED_ON Render targets):"
    print_health
  fi
  logs_status
}

cmd_on() {
  if [ "$(live_count)" -eq "$EXPECTED_ON" ]; then
    echo "Live scraping is already ON."
  else
    echo "Turning live scraping on..."
    write_targets "$TARGETS_JSON"
    wait_for_count "$EXPECTED_ON" \
      || fail "Prometheus did not load the live targets within ${WAIT_SECONDS}s. Check: docker logs $CONTAINER"
    echo "Live scraping is ON. Prometheus loaded all $EXPECTED_ON Render targets."
    echo "Waiting for the first scrape of each target (up to 40s)..."
    waited=0
    while live_targets | cut -f2 | grep -qv -e '^up$' -e '^down$' && [ "$waited" -lt 40 ]; do
      sleep 2
      waited=$((waited + 2))
    done
  fi
  print_health
  start_logs || true
  echo "Remember to run '$0 off' after the demo."
}

cmd_off() {
  if [ "$(live_count)" -eq 0 ]; then
    echo "Live scraping is already OFF."
  else
    echo "Turning live scraping off..."
    write_targets '[]'
    wait_for_count 0 \
      || fail "Prometheus still lists live targets after ${WAIT_SECONDS}s. Check: docker logs $CONTAINER"
    echo "Live scraping is OFF. Render services can sleep again."
  fi
  stop_logs
}

[ $# -eq 1 ] || usage
case "$1" in
  on|off|status) ;;
  *) usage ;;
esac

check_ready
case "$1" in
  on)     cmd_on ;;
  off)    cmd_off ;;
  status) cmd_status ;;
esac
