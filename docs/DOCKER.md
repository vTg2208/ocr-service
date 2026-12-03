# Running AranyaSetu with Docker

This guide gets the complete AranyaSetu stack running on any Windows, macOS or
Linux computer. You do not need Python, PostgreSQL, PostGIS, Node.js or OCR
libraries installed on your computer: everything runs in containers.

## What runs

| Service | Image | Purpose | Reachable from your computer |
| --- | --- | --- | --- |
| `api` | built from `Dockerfile` | FastAPI backend **and** the browser frontend (static HTML/JS/Leaflet served by FastAPI), OCR, database migrations | `http://localhost:8000` |
| `worker` | built from `Dockerfile` (+ PyTorch) | Durable background jobs: archive extraction, satellite ingestion, land-cover inference | no |
| `db` | `postgis/postgis:16-3.4` | PostgreSQL 16 with PostGIS 3.4 | no (dev overlay: `localhost:5432`) |
| `redis` | `redis:7.4-alpine` | Shared request-rate counters | no |
| `clamav` | `clamav/clamav:1.4` | Malware scanning of every upload | no |

There is no separate frontend container: the frontend has no build step and is
served by the API, so a second web server would add nothing.

Services talk to each other by Compose service name (`db`, `redis`, `clamav`),
never `localhost`. Compose sets those addresses itself, so a `.env` written for
running the app outside Docker cannot point the containers at the wrong place.

### Persistent data (named volumes)

| Volume | Holds |
| --- | --- |
| `aranyasetu_postgres_data` | the database |
| `aranyasetu_private_uploads` | uploaded documents, OCR page images, satellite rasters and previews |
| `aranyasetu_land_cover_models` | Dynamic World land-cover weights |
| `aranyasetu_paddle_models` | downloaded PaddleOCR models |
| `aranyasetu_clamav_data` | virus definitions |

Volumes survive `docker compose down`, `restart`, image rebuilds and computer
restarts. **Only `docker compose down -v` deletes them.**

## Requirements

- **Docker Desktop** (Windows or macOS) or **Docker Engine with the Compose
  plugin** (Linux). Compose 2.24 or newer is needed; check with `docker compose version`.
  - Windows: Docker Desktop uses WSL 2. If Docker Desktop asks for it, run
    `wsl --install` in an administrator terminal and restart.
- **Memory:** give Docker at least **6 GB** (8 GB recommended). ClamAV alone
  uses about 1.5 GB; OCR and land-cover inference need more while running.
  Docker Desktop → Settings → Resources.
- **Disk:** about **10 GB** free for images, models and data.
- **Internet** for the first build, first OCR use, and satellite imagery.

## First-time setup

All commands run in a terminal opened in the repository folder. They are the
same in PowerShell, Command Prompt, macOS Terminal and Linux shells.

### 1. Clone and configure

```bash
git clone <repository-url> aranyasetu
cd aranyasetu
cp .env.example .env
```

(`cp` also works in PowerShell. In Command Prompt use `copy .env.example .env`.)

The defaults in `.env` are enough to start a local demonstration. Optionally
change these in `.env` before the first start:

| Setting | Why change it |
| --- | --- |
| `POSTGRES_PASSWORD` | Any letters-and-digits password. Set it **before the first start**; see [Reset everything](#reset-everything) to change it later. |
| `AUTH_SECRET` | Signs login sessions. Generate one without installing Python: `docker run --rm python:3.11-slim python -c "import secrets; print(secrets.token_hex(32))"` |
| `DEMO_ACCESS_CODE` | The four-digit staff demo code (default `1234`). |
| `API_PORT` | If port 8000 is already used on your computer. |
| `API_BIND` | Set to `0.0.0.0` to let other computers on your network open your instance during a team demo. |

### 2. Build and start

```bash
docker compose up --build
```

The first build takes 10–20 minutes (it downloads PaddleOCR, PyTorch and the
base images). The first ClamAV start downloads virus definitions and can take
a few more minutes; the API waits for it. Later starts take under a minute.

To run in the background instead, add `-d`:

```bash
docker compose up -d --build
docker compose ps        # every service should become "healthy"
```

On start the API container applies all database migrations automatically, and
the PostGIS image creates the spatial extensions on its very first start.

### 3. Install the land-cover model (once)

Satellite land-cover analysis needs the 1 MB pretrained Dynamic World weights.
They are downloaded from the pinned upstream revision and checksum-verified into
the `land_cover_models` volume. They are not part of the image.

```bash
docker compose run --rm --no-deps worker python -m scripts.install_land_cover_model
docker compose restart worker
```

Everything else works without this step; only land-cover jobs need the weights.

### 4. Verify the installation

```bash
docker compose exec api python -m scripts.docker_smoke_test
docker compose exec worker python -m scripts.docker_smoke_test --role worker
```

Every line should say `[ OK ]` and the summary should report `0 failed`. The
checks cover the database and PostGIS spatial functions, migrations, Redis,
ClamAV (it confirms the standard EICAR test file is rejected), private storage
shared between api and worker, frontend files, the health endpoints, sign-in,
an authenticated GIS API call, and the worker's model runtime.

Add `--ocr` to the api command to also run OCR on a generated image. The first
run downloads the PaddleOCR models, which takes a minute or two.

### 5. Open the application and sign in

| Page | URL |
| --- | --- |
| Sign in | <http://localhost:8000/login> |
| FRA staff workspace | <http://localhost:8000/fra> |
| Citizen / community workspace | <http://localhost:8000/my-plots> |
| Staff services | <http://localhost:8000/staff-services> |
| Cadastral evidence | <http://localhost:8000/cadastral-evidence> |
| API documentation | <http://localhost:8000/docs> |

Ways to sign in on a local instance:

- **Staff demo:** on the sign-in page, use the access code from
  `DEMO_ACCESS_CODE` (default `1234`). You get a `reviewer` session.
- **Citizen account:** use the sign-in page's create-account form. New accounts
  get the `user` role and open the plot workspace.
- **Named staff or admin account:**

  ```bash
  docker compose exec api python -m scripts.create_user priya --display-name "Priya" --role admin
  docker compose exec api python -m scripts.set_account_password priya
  ```

  Use a lowercase username. The second command asks for the password twice
  (10–128 characters). Roles are `user`, `reviewer` and `admin`.

### 6. Load demonstration data (optional)

All bundled demonstration data is synthetic or clearly labelled public
reference data. Never present it as real case data.

```bash
docker compose exec api python -m scripts.import_aliases data/administrative_aliases.json
docker compose exec api python -m scripts.import_parcels data/synthetic_example_village.geojson
docker compose exec api python -m scripts.seed_tamil_nadu_fra_demo
docker compose exec api python -m scripts.seed_tamil_nadu_fra_pilot
docker compose exec api python -m scripts.seed_community_portal --confirm-synthetic
```

The commands are safe to run more than once. The worker processes the seeded
job queue automatically. See [the demonstration flow](DEMO_FLOW.md) for the
walkthrough order.

## Everyday commands

| Task | Command |
| --- | --- |
| Start (foreground, Ctrl+C stops) | `docker compose up` |
| Start in the background | `docker compose up -d` |
| Status and health | `docker compose ps` |
| Follow all logs | `docker compose logs -f` |
| Follow one service | `docker compose logs -f api` (or `worker`, `db`, `clamav`) |
| Stop, keep containers | `docker compose stop` |
| Stop and remove containers (data kept) | `docker compose down` |
| Restart one service | `docker compose restart worker` |
| Rebuild after pulling new code | `docker compose up -d --build` |
| Rebuild from scratch (no cache) | `docker compose build --no-cache && docker compose up -d` |
| Open a shell in the API container | `docker compose exec api sh` |
| Open a database prompt | `docker compose exec db psql -U ocr -d ocr_land` |
| Show the database migration version | `docker compose exec api alembic current` |

Use your `POSTGRES_USER` and `POSTGRES_DB` values in the commands above and
below if you changed them from `ocr` and `ocr_land`.

### Limit a reviewer to a district

```sh
docker compose exec api python -m scripts.assign_jurisdiction --admin <admin> --user <reviewer> --area Thanjavur --department forest
docker compose exec api python -m scripts.assign_jurisdiction --list
```

Use `--area "District/Block"` for a single block and `--state-wide` to remove the limit.

### Check every module in a browser

The repeatable walkthrough runs the app against a throwaway synthetic database and drives Chromium through every workspace. It runs on the host (it needs Playwright's Chromium), not in the containers:

```sh
python -m scripts.validate_modules --skip-imagery   # offline
python -m scripts.validate_modules                  # also runs the real Sentinel-2 worker (internet + models/dynamic_world.pt)
```

Screenshots and `walkthrough.json` are written to `tmp/module-walkthrough/`.

### Scheduled forest monitoring and demo sensors

The worker processes land-cover jobs; something must queue them on a schedule.
Preview first (writes nothing), then apply:

```sh
docker compose exec worker python -m scripts.monitor_fra_land_cover --actor <reviewer> --right-type CFR
docker compose exec worker python -m scripts.monitor_fra_land_cover --actor <reviewer> --right-type CFR --min-interval-days 30 --apply
```

Run the `--apply` line from the host's cron (Linux/macOS) or Task Scheduler
(Windows), for example weekly. Cases analysed within `--min-interval-days` are
skipped, so frequent runs do not repeat work. Change alerts appear in Asset
Intelligence → CFR change monitoring and require the Dynamic World weights in
the `models` volume.

To try the IoT panel without hardware, add clearly labelled synthetic sensors
to synthetic villages (they are shown as "synthetic demo"):

```sh
docker compose exec api python -m scripts.seed_synthetic_sensors --actor <reviewer> --confirm-synthetic
```

Real devices are registered in Asset Intelligence → Field sensors (or
`POST /api/iot/devices`), and post readings to `POST /api/iot/readings` with
the `X-Device-Token` header. The token is shown once; rotate it with
`POST /api/iot/devices/{id}/token`.

## Development mode (hot reload)

The development overlay mounts your source folders into the containers, reloads
the API whenever a file under `app/` changes, turns on debug logging, includes
the test tools, and publishes PostgreSQL on `localhost:5432` (localhost only)
for database tools such as pgAdmin or DBeaver.

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
```

- Reload uses polling, so it works on Windows and macOS bind mounts.
- The worker does not reload. After changing job code:
  `docker compose -f docker-compose.yml -f docker-compose.dev.yml restart worker`
- Run the test suite inside the container:
  `docker compose -f docker-compose.yml -f docker-compose.dev.yml exec api python -m pytest tests -q`
- Database changes still go through Alembic migrations in `migrations/versions/`.
  The API applies them on restart.
- If port 5432 is taken by a local PostgreSQL, set `POSTGRES_PORT=5433` in `.env`.

Development images are tagged `:dev`, so they never replace the standard `:local` images.

## Production-shaped mode

```bash
cp .env.production.example .env.production   # then fill in every value
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Production mode:

- sets `ENVIRONMENT=production`. The app then refuses to start unless OIDC
  sign-in is configured, local and demo sign-in are off, malware scanning is
  required, Redis is set, and `AUTH_SECRET` is a real secret
- refuses to start unless `POSTGRES_PASSWORD` is set in `.env`
- rotates container logs (10 MB × 5 files per service)
- uses the runtime image, which has no test tools or source mounts
- keeps the database unpublished and the app on `127.0.0.1:8000`

Put an HTTPS reverse proxy (your load balancer, nginx, Caddy or Traefik) in front
of port 8000; production session cookies require HTTPS. OIDC, SMTP and Twilio
setup is described in [Project readiness](PROJECT_READINESS.md#production-configuration).

## Backup and restore

Both the database **and** the private uploads volume must be backed up
together. Database rows refer to files stored in the uploads volume.

### Back up

```bash
mkdir backups
docker compose exec db pg_dump -U ocr -d ocr_land -Fc -f /tmp/aranyasetu.dump
docker compose cp db:/tmp/aranyasetu.dump ./backups/aranyasetu.dump
docker compose exec db rm /tmp/aranyasetu.dump
docker compose cp api:/var/lib/aranyasetu/private_uploads ./backups/private_uploads
```

The `backups/` folder is ignored by Docker builds. Keep it out of Git, because it contains personal
documents, and store it somewhere protected.

### Restore

This **replaces** the current database and adds the backed-up files to the
uploads volume. The stack must already be running.

```bash
docker compose stop api worker
docker compose cp ./backups/aranyasetu.dump db:/tmp/aranyasetu.dump
docker compose exec db dropdb -U ocr ocr_land
docker compose exec db createdb -U ocr ocr_land
docker compose exec db pg_restore -U ocr -d ocr_land --no-owner /tmp/aranyasetu.dump
docker compose exec db rm /tmp/aranyasetu.dump
docker compose start api
docker compose cp ./backups/private_uploads/. api:/var/lib/aranyasetu/private_uploads/
docker compose start worker
```

The restore recreates the PostGIS extension from the backup. When the API
starts it applies any migrations that are newer than the backup.

### Check that data survives a restart

```bash
docker compose exec api python -m scripts.docker_smoke_test --write-marker
docker compose down
docker compose up -d
docker compose exec api python -m scripts.docker_smoke_test --check-marker
```

The last command must report `Persistence after restart` as `[ OK ]`.

## Reset everything

This **permanently deletes** the database, uploads, downloaded models and virus
definitions on your computer. Back up first if you need anything.

```bash
docker compose down -v
docker compose up -d --build
```

You also need this after changing `POSTGRES_PASSWORD`. PostgreSQL stores the
password when the volume is first created and ignores later changes.

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `docker: command not found` / `Cannot connect to the Docker daemon` | Docker Desktop is not installed or not running. Start it and wait until it reports "Engine running". |
| `env_file ... unknown key "path"` or similar Compose error | Compose is older than 2.24. Update Docker Desktop or the Compose plugin. |
| `Bind for 127.0.0.1:8000 failed: port is already allocated` | Another program uses port 8000. Set `API_PORT=8080` in `.env` and open `http://localhost:8080`. |
| `api` stays `starting` for several minutes on the first run | ClamAV is downloading virus definitions. Watch `docker compose logs -f clamav`. |
| `clamav` keeps restarting or the whole computer slows down | Docker has too little memory. Raise it to 6–8 GB in Docker Desktop → Settings → Resources. |
| `password authentication failed for user "ocr"` in `api` logs | `POSTGRES_PASSWORD` was changed after the database volume was created. Set it back, or [reset everything](#reset-everything). |
| `api` logs show `Application database ... migration` errors | Usually a backup restored from a newer code version. Pull the latest code and rebuild. |
| `/health/ready` returns 503 | The database or Redis is unreachable. Run `docker compose ps` and check the `db` and `redis` logs. |
| Uploads fail with "Malware scanner is unavailable" | `clamav` is not healthy yet, or it ran out of memory. Check `docker compose ps`. |
| OCR is slow on the first document | PaddleOCR downloads its models on first use into the `paddle_models` volume. Later runs reuse them. |
| Land-cover jobs fail mentioning weights | Run [step 3](#3-install-the-land-cover-model-once). |
| Satellite jobs fail with network errors | The worker needs internet access to the STAC catalogue (`planetarycomputer.microsoft.com` / Earth Search). Check proxy and firewall settings. |
| Build fails installing `paddlepaddle` on an Apple Silicon Mac | Build and run the Intel images under emulation: set `DOCKER_DEFAULT_PLATFORM=linux/amd64` in your terminal, then `docker compose build --no-cache`. This is slower but works. |
| Code changes are not picked up | Standard mode bakes code into the image: run `docker compose up -d --build`. Development mode reloads `app/` automatically; restart `worker` yourself. |
| Windows: `exec format error` or `\r` errors in a container | A script was saved with Windows line endings. Run `git config core.autocrlf input` and re-clone the repository. |
| Everything looks wrong after many experiments | [Reset everything](#reset-everything). |

## Secrets and large files

- Never commit `.env`, `.env.production`, or `backups/`. They are already in
  `.gitignore` and `.dockerignore`, so they also never get copied into images.
- Share real credentials (OIDC, SMTP, Twilio, cloud storage) through a password
  manager or secret store, never in chat or Git.
- Model weights and satellite data are not baked into images. They are fetched
  on demand into named volumes: land-cover weights by step 3, OCR models on
  first use, and satellite scenes per analysis job.
