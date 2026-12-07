"""Copy the hosted services' logs from Render into the local Loki, labelled deployment="live".

Started and stopped by monitoring/scripts/live.sh (compose profile "live"). Uses only the Python
standard library. Reads Render's log API (read-only key) every POLL_SECONDS and pushes new lines
to Loki, so the Grafana logs panel and the Correlation ID box work for the live site too.

Environment:
  RENDER_API_KEY   read-only Render API key (from the git-ignored .env; never printed)
  LOKI_URL         default http://loki:3100
  SERVICE_PREFIX   Render service names to follow, default "studyroom-" (name minus prefix = service label)
  POLL_SECONDS     default 5 (Render allows 30 API requests per window; one poll is one request)
  LOOKBACK_SECONDS on start, also copy this much recent history, default 600
"""
import json
import os
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = "https://api.render.com/v1"
KEY = os.environ.get("RENDER_API_KEY", "")
LOKI_URL = os.environ.get("LOKI_URL", "http://loki:3100").rstrip("/")
PREFIX = os.environ.get("SERVICE_PREFIX", "studyroom-")
POLL_SECONDS = float(os.environ.get("POLL_SECONDS", "5"))
LOOKBACK_SECONDS = int(os.environ.get("LOOKBACK_SECONDS", "600"))

running = True


def say(level: str, message: str, **fields) -> None:
    """Our own status lines, in the project's JSON log format."""
    line = {"timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": level, "service": "render-logs", "correlation_id": "-", "message": message}
    line.update(fields)
    print(json.dumps(line), flush=True)


def stop(*_):
    global running
    running = False


def render_get(path: str, params: list) -> tuple:
    """GET from the Render API. Returns (status, parsed body or None, seconds to wait if rate-limited)."""
    req = urllib.request.Request(f"{API}{path}?{urllib.parse.urlencode(params)}",
                                 headers={"Authorization": f"Bearer {KEY}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.load(resp), 0
    except urllib.error.HTTPError as err:
        wait = int(err.headers.get("ratelimit-reset") or err.headers.get("retry-after") or 30)
        return err.code, None, wait


def to_ns(ts: str) -> int:
    """RFC 3339 timestamp with up to nanoseconds -> integer nanoseconds since the epoch."""
    base, _, rest = ts.rstrip("Z").partition(".")
    seconds = int(datetime.fromisoformat(base).replace(tzinfo=timezone.utc).timestamp())
    return seconds * 1_000_000_000 + int((rest or "0").ljust(9, "0")[:9])


def to_rfc3339(ns: int) -> str:
    seconds, frac = divmod(ns, 1_000_000_000)
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + f".{frac:09d}Z"


def discover() -> tuple:
    """Find the owner ID and our services' IDs, so nothing workspace-specific is committed."""
    status, body, _ = render_get("/services", [("limit", "100")])
    if status != 200:
        raise RuntimeError(f"Render API returned HTTP {status} when listing services")
    services, owner = {}, None
    for item in body:
        svc = item["service"]
        if svc["name"].startswith(PREFIX):
            services[svc["id"]] = svc["name"][len(PREFIX):]
            owner = svc["ownerId"]
    if not services:
        raise RuntimeError(f"no Render services named {PREFIX}*")
    return owner, services


def push(entries: list) -> None:
    """entries: (service, level, ns, line). One Loki stream per service and level."""
    streams = {}
    for service, level, ns, line in entries:
        streams.setdefault((service, level), []).append([str(ns), line])
    payload = {"streams": [{"stream": {"service": s, "level": lvl, "deployment": "live", "source": "render"},
                            "values": sorted(vals)} for (s, lvl), vals in streams.items()]}
    req = urllib.request.Request(f"{LOKI_URL}/loki/api/v1/push", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=10).close()


def main() -> int:
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    if not KEY:
        say("ERROR", "RENDER_API_KEY is not set; add it to .env")
        return 1
    try:
        owner, services = discover()
    except Exception as err:  # bad key, no network, wrong permissions
        say("ERROR", f"could not list Render services: {err}")
        return 1
    say("INFO", "forwarding Render logs", services=sorted(services.values()))

    cursor = time.time_ns() - LOOKBACK_SECONDS * 1_000_000_000
    seen = set()          # (ns, resource, line) already pushed at the cursor's edge
    first_poll = True
    while running:
        params = [("ownerId", owner), ("type", "app"), ("direction", "forward"), ("limit", "100"),
                  ("startTime", to_rfc3339(cursor)), ("endTime", to_rfc3339(time.time_ns()))]
        params += [("resource", rid) for rid in services]
        status, body, wait = render_get("/logs", params)
        if status == 429:
            say("WARNING", "Render rate limit reached; waiting", seconds=wait)
            time.sleep(wait)
            continue
        if status != 200:
            say("ERROR", "Render log API failed; retrying", status=status)
            time.sleep(max(POLL_SECONDS, 15))
            continue

        entries, newest = [], cursor
        for log in body.get("logs", []):
            labels = {label["name"]: label["value"] for label in log.get("labels", [])}
            ns, line = to_ns(log["timestamp"]), log.get("message", "")
            key = (ns, labels.get("resource"), line)
            if key in seen or labels.get("resource") not in services:
                continue
            seen.add(key)
            try:
                level = json.loads(line).get("level", "INFO")
            except (ValueError, AttributeError):
                level = labels.get("level", "info").upper()
            entries.append((services[labels["resource"]], level, ns, line))
            newest = max(newest, ns)
        if entries:
            try:
                push(entries)
            except Exception as err:
                say("ERROR", f"could not push to Loki; retrying: {err}")
                time.sleep(POLL_SECONDS)
                continue
        if first_poll:
            say("INFO", "first poll ok", lines=len(entries))
            first_poll = False

        if body.get("hasMore") and body.get("nextStartTime"):
            cursor = to_ns(body["nextStartTime"])          # more history waiting: fetch it next
        else:
            cursor = newest                                 # caught up: start at the newest line seen
            seen = {k for k in seen if k[0] >= newest}
            time.sleep(POLL_SECONDS)
    say("INFO", "stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
