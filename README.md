# splitflap-middleware

Unified FastAPI middleware for ESP32-C3 split-flap displays. One codebase powers four deployment targets with minimal variation:

1. **Raspberry Pi Model 3 A+ (512 MB RAM)** — native Python `venv` + `systemd` (~45 MB RAM, zero Docker overhead).
2. **Standalone Docker (NAS / Pi 4 / Mini PC)** — multi-arch (`linux/amd64`, `linux/arm64`) OCI image via `docker-compose.yml`.
3. **Home Assistant OS (HA App)** — runs the exact same `ghcr.io` image, auto-reading `/data/options.json` and storing SQLite in `/data/splitflap.db`.
4. **Google Cloud Run** — `--target cloud` image with `DEPLOY_MODE=cloud`, Firestore persistence, MQTT publishing, and Cloud Scheduler triggering `POST /internal/tick`.

---

## Configuration Precedence

Settings are loaded in strict priority order:

1. **Environment variables** (highest priority)
2. **`/data/options.json`** (Home Assistant Supervisor options file, if present)
3. **`.env` file** (local development / systemd)
4. **Built-in defaults** (`BOARD_HOST=http://192.168.0.90`, `TIMEZONE=America/Chicago`, `POLL_INTERVAL_SECONDS=60`, `PORT=8080`)

If `DATA_DIR` is not explicitly set, `/data` is used automatically when it exists and is writable; otherwise `./data` is used.

---

## Deployment Guides

### 1. Raspberry Pi Model 3 A+ (Pi OS Lite)

```bash
git clone https://github.com/rbd3453/splitflap-middleware.git
cd splitflap-middleware
chmod +x deploy/install_pi.sh
./deploy/install_pi.sh
```

Non-interactive flags are also supported:

```bash
./deploy/install_pi.sh --non-interactive --board-host http://192.168.0.90 --timezone America/Chicago
```

### 2. Standalone Docker (NAS / Pi 4 / Mini PC)

```bash
curl -O https://raw.githubusercontent.com/rbd3453/splitflap-middleware/main/docker-compose.yml
BOARD_HOST=http://192.168.0.90 docker compose up -d
```

### 3. Home Assistant OS (HA App)

1. In Home Assistant, go to **Settings → Apps → App Store → ⋮ → Repositories**.
2. Add `https://github.com/rbd3453/splitflap-middleware`.
3. Install **Split-Flap Middleware**, set `board_host` (e.g. `http://192.168.0.90`), and start the app.

#### Home Assistant `rest_command` Example

```yaml
rest_command:
  splitflap_display:
    url: "http://localhost:8080/api/v1/display"
    method: POST
    content_type: "application/json"
    payload: >
      {
        "text": "{{ text }}",
        "transient": {{ transient | default(true) | tojson }},
        "hold_seconds": {{ hold_seconds | default(30) }},
        "priority": {{ priority | default(80) }}
      }
```

### 4. Google Cloud Run + Cloud Scheduler

Build and deploy the `cloud` target:

```bash
docker build --target cloud -t gcr.io/YOUR_GCP_PROJECT/splitflap-middleware .
docker push gcr.io/YOUR_GCP_PROJECT/splitflap-middleware

gcloud run deploy splitflap-middleware \
  --image gcr.io/YOUR_GCP_PROJECT/splitflap-middleware \
  --region us-central1 \
  --set-env-vars DEPLOY_MODE=cloud,GCP_PROJECT=YOUR_GCP_PROJECT,BOARD_ID=default,CLOUD_TICK_SECRET=REPLACE_ME,MQTT_BROKER=broker.hivemq.com,MQTT_PORT=8883

gcloud scheduler jobs create http splitflap-tick \
  --schedule="* * * * *" \
  --uri="https://YOUR_CLOUD_RUN_URL/internal/tick" \
  --http-method=POST \
  --headers="X-Tick-Secret=REPLACE_ME"
```

---

## Local Development (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest -v

$env:BOARD_HOST="http://192.168.0.90"
.\.venv\Scripts\uvicorn.exe splitflap_middleware.main:app --host 0.0.0.0 --port 8080 --workers 1
```

---

## REST API Summary

- `GET /api/v1/health` — Liveness & board reachability
- `GET /api/v1/board` — Live or cached `BoardDevice` metadata & rotor states
- `POST /api/v1/display` — Format & push text (with optional `transient`, `hold_seconds`, `priority`)
- `POST /api/v1/layout` — Set board `rows` x `cols` layout
- `POST /api/v1/calibrate/action` — Proxy calibration command to ESP32-C3
- `GET /api/v1/rotors/discovered`, `POST /api/v1/rotors/identify`, `POST /api/v1/rotors/pair` — Discovery & pairing (with `/api/slaves/*` firmware fallback)
- `GET /api/v1/catalog`, `POST /api/v1/catalog/{channel_type}/preview` — Server-driven channel schemas and live/sample grid preview
- `GET /api/v1/recipes`, `PUT /api/v1/recipes/{recipe_id}`, `DELETE /api/v1/recipes/{recipe_id}`, `POST /api/v1/recipes/{recipe_id}/push`
- `GET /api/v1/schedules`, `PUT /api/v1/schedules/{schedule_id}`, `DELETE /api/v1/schedules/{schedule_id}`
- `POST /internal/tick` — External stateless scheduler trigger (`X-Tick-Secret` / `Authorization: Bearer`)

---

## Adding Custom Channels & Plugins

On Raspberry Pi, Docker, and Home Assistant (`ENABLE_PLUGINS=true`, the default in `local` mode), you can drop any custom Python channel into `{DATA_DIR}/plugins/` (e.g. `/data/plugins/`) and restart the middleware—the new channel immediately appears in `GET /api/v1/catalog` and the mobile app with zero app updates.

1. Copy [`examples/countdown_plugin.py`](examples/countdown_plugin.py) to `{DATA_DIR}/plugins/countdown_plugin.py` as a starting template.
2. Subclass `RecipeProvider` and implement `descriptor()`, `sample_preview()`, and `async def fetch_text()`.
3. Files starting with `_` are ignored, and errors in one plugin file are logged as warnings without blocking startup.
