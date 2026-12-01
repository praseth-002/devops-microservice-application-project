# Study Room Booking (DevOps Project, Team 1, SE-G4)

Students book study rooms online. Frontend (Nginx) + 3 FastAPI services (Student, Room, Booking),
one PostgreSQL DB each. The focus is the DevOps lifecycle: Docker Compose, GitHub Actions CI/CD,
deploy to Vercel, Render and Neon, Prometheus/Grafana metrics, Loki logs.

**Read `docs/CONTRACT.md` before writing any service code.** It defines the shared rules
(ports, health/metrics endpoints, log format, correlation ID) that monitoring depends on.
Backend devs: `docs/SERVICE_OBSERVABILITY.md` covers all of the monitoring rules with one copied file.

## Layout
```
frontend/           Nginx + static UI
student-service/    FastAPI + students_db
room-service/       FastAPI + rooms_db
booking-service/    FastAPI + bookings_db
monitoring/         Prometheus, Grafana, Loki, Promtail, cAdvisor (own compose file)
docs/               Contract and notes
.github/workflows/  CI/CD pipeline
docker-compose.yml  Main app stack (owned by Containerization role)
```

## Run locally
```bash
cp .env.example .env
docker network create app-net            # once
docker compose up -d --build             # app stack
docker compose --env-file .env -f monitoring/docker-compose.monitoring.yml up -d   # monitoring
```
Grafana: http://localhost:3000  |  Prometheus: http://localhost:9090 (bound to localhost only)

Monitoring data (Prometheus, Grafana, Loki) lives in Docker volumes and survives restarts.
`docker compose -f monitoring/docker-compose.monitoring.yml down -v` wipes it.

## Deployment

| Part | Online host |
|---|---|
| Frontend | Vercel |
| Student, Room and Booking Services | 3 Render free web services, run from Docker Hub images |
| Databases | 3 Neon free projects, one per backend |
| Monitoring | Not online: runs locally with Docker Compose |

Monitoring tracks the **local** app only. Demonstrate metrics and logs locally.

### Pipeline
1. Every push, and PRs to `main`: test the backends and build the images.
2. Push to `main` with `PUBLISH_ENABLED=true`: push all 4 images to Docker Hub.
3. With `DEPLOY_ENABLED=true`: also deploy the backends to Render, then the frontend to Vercel,
   then call each backend's `/health`.

A passing deploy run does not prove the new backend version is live. Check the Render dashboard.
While both switches are off, services without code are skipped, so a passing run may have tested nothing.

### First-time setup (in this order)
1. Add the secrets `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN`.
2. When all 4 services are in `main`, set the variable `PUBLISH_ENABLED=true` and re-run the latest `main` run.
3. **Neon:** create 3 projects and copy each connection string.
4. **Render:** create 3 web services from an existing image, `docker.io/<user>/studyroom-<service>:latest`,
   on the Free instance type. Set `PORT=8000` and `DATABASE_URL` (that service's Neon string) on each.
   On Booking Service also set `STUDENT_SERVICE_URL` and `ROOM_SERVICE_URL` to the Render URLs.
   Set the health check path to `/health`.
5. Put the 3 Render URLs in `frontend/vercel.json` (replace the `REPLACE-` hosts) through a PR.
6. **Vercel:** create the project with Root Directory `frontend` and framework preset "Other".
   To get the IDs, run `vercel link` in the repo root and open `.vercel/project.json` (never commit it).
7. Add the GitHub Actions secrets and variables below.
8. Set `DEPLOY_ENABLED=true` and re-run the latest `main` run.

| Secret | Value |
|---|---|
| `RENDER_DEPLOY_HOOK_STUDENT` | Deploy hook URL from the Student Service settings |
| `RENDER_DEPLOY_HOOK_ROOM` | Deploy hook URL from the Room Service settings |
| `RENDER_DEPLOY_HOOK_BOOKING` | Deploy hook URL from the Booking Service settings |
| `VERCEL_TOKEN` | Vercel access token |
| `VERCEL_ORG_ID` | `orgId` in `.vercel/project.json` |
| `VERCEL_PROJECT_ID` | `projectId` in `.vercel/project.json` |

| Variable (not secret) | Value |
|---|---|
| `STUDENT_SERVICE_PUBLIC_URL` | `https://...onrender.com` |
| `ROOM_SERVICE_PUBLIC_URL` | `https://...onrender.com` |
| `BOOKING_SERVICE_PUBLIC_URL` | `https://...onrender.com` |

### Before a demo
Free services sleep when idle. Open each backend's `/health`, then make a test booking, because
`/health` may not wake the database.
