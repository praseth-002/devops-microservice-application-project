# Making a service observable (5-minute setup)

For student-service, room-service and booking-service. Doing this gets you everything the
contract (`docs/CONTRACT.md` sections 2, 4, 5) asks for, and your service will show up on the
Grafana dashboard and in Loki without extra work. Questions: ask Sett.

## 1. Copy the helper
Copy `docs/snippets/observability.py` into your service folder next to `main.py`
(each service is its own Docker build context, so it can't be imported from `docs/`).

Add to `requirements.txt`:
```
prometheus-fastapi-instrumentator
httpx            # only if you call other services
```

## 2. Two lines in `main.py`
```python
from fastapi import FastAPI
from observability import setup_observability, correlation_headers, log

app = FastAPI()
setup_observability(app, "booking-service")   # exactly your compose service name
```
This adds `GET /health` and `GET /metrics`, so don't define them yourself.

## 3. Forward the correlation ID on every call to another service
```python
r = httpx.get(f"{STUDENT_SERVICE_URL}/students/{student_id}", headers=correlation_headers())
```
Without this, the demo can't follow one request across services.

## 4. Log the reason when something fails
```python
log.warning("booking rejected: slot not available",
            extra={"fields": {"room_id": room_id, "slot": slot}})
```
The correlation ID, timestamp and service name are added automatically. Every request is also
logged for you (method, path, status, duration), so only log the *why*.

## 5. Status codes (the dashboard and demo depend on these)
| Situation | Code |
|---|---|
| Student not found | `404` |
| Slot already taken | `409` |
| Other service unreachable (`httpx.RequestError`) | `502` |
| Anything unexpected | `500` (the helper does this for you) |

## 6. Dockerfile
Start uvicorn with `--no-access-log` (the helper logs requests itself, in JSON):
```dockerfile
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
```
And give the service a healthcheck in `docker-compose.yml`, e.g.
```yaml
healthcheck:
  test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"]
  interval: 10s
  retries: 5
```

## Check it works
```bash
curl -i -H "X-Correlation-ID: test-123" localhost:<port>/<some endpoint>   # response has X-Correlation-ID: test-123
curl localhost:<port>/metrics | grep http_requests_total                    # metrics exist
docker compose logs <service>                                               # one JSON object per line, correlation_id = test-123
```
