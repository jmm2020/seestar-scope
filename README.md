# seestar-scope

Private repo for the Seestar S50 telescope control and imaging portal.

## Architecture

```
Browser
  │
  ▼
┌─────────────────────────────────────────────┐
│  portal (Streamlit)  :8502                                       │
│  UI — control, imaging, live-stack, sequences, GoTo, conditions  │
└──────────────────┬──────────────────────────┘
                   │ ASCOM ALPACA REST
                   ▼
┌─────────────────────────────────────────────┐
│  portal backend  :8503  (FastAPI)           │
│  REST + WebSocket — status, stacking, jobs  │
└──────────────────┬──────────────────────────┘
                   │ ASCOM ALPACA REST (native) + seestar_alp bridge
                   ▼
             Seestar S50
      :32323  (address is DHCP and has changed three times —
               portal/clients/discovery.py finds it automatically)
```

| Service | Port | Notes |
|---------|------|-------|
| portal (Streamlit) | 8502 | Main control UI |
| portal backend (FastAPI) | 8503 | REST + WebSocket; published to host for browser WS |
| seestar-enhance | 8504 | AI post-stack (GraXpert + StarNet++) — UCIS-v1 service |

## Quick Start — Docker Compose

```bash
# Clone
git clone git@github.com:jmm2020/seestar-scope.git
cd seestar-scope

# Configure environment
cp .env.example .env
# Edit .env: set SEESTAR_IP to your S50's IP address; verify SEESTAR_PORT=32323

# Build and start all services
docker compose build
docker compose up -d

# Portal UI is available at http://localhost:8502
# View logs:
docker compose logs -f
```

> **Auth prerequisite**: The portal requires Supabase credentials to log in.
> Follow `docs/auth-billing-setup.md` §1 to provision a free Supabase project and capture
> `SUPABASE_URL`, `SUPABASE_ANON_KEY`, and `SUPABASE_JWT_SECRET`. Without them the
> login form will appear but all submissions will silently fail.
> For local development without Supabase, set `AUTH_DISABLED=true` in `.env` to
> bypass the Streamlit auth gate (dev only — never in production).

## Quick Start — Workstation Dev

```bash
# Clone
git clone git@github.com:jmm2020/seestar-scope.git
cd seestar-scope

# Start portal (talks directly to the S50's native ALPACA at :32323)
cd portal
pip install -r requirements.txt
streamlit run app.py --server.port 8502
```

> **Auth prerequisite**: The portal requires Supabase credentials to log in.
> Follow `docs/auth-billing-setup.md` §1 to provision a free Supabase project and capture
> `SUPABASE_URL`, `SUPABASE_ANON_KEY`, and `SUPABASE_JWT_SECRET`. Without them the
> login form will appear but all submissions will silently fail.
> For local development without Supabase, set `AUTH_DISABLED=true` in the
> environment (`AUTH_DISABLED=true streamlit run app.py --server.port 8502`) to
> bypass the Streamlit auth gate (dev only — never in production). `streamlit run`
> does not read `.env`, so set the variable in the shell, not in a file.

## Quick Start — local (workstation)

The stack runs with plain docker compose on the workstation:

```bash
cp .env.example .env          # then set SEESTAR_IP to your S50's address
docker compose up -d
# UI       http://localhost:8502
# backend  http://localhost:8503
```

For development, use the override so edits reach the browser without a rebuild
(`server.runOnSave`) and you get a lint/test container:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml --profile dev up -d
docker exec seestar-portal-dev sh -c "cd /app && ruff check . && python -m pytest tests -q"
```

Note the compose `command:` in the dev file **replaces** the image CMD rather
than appending to it — the flags have to be repeated in full. The dev services
also set `PYTHONDONTWRITEBYTECODE=1`: containers run as root and root-owned
`__pycache__` under a bind mount will break the next `docker build`.

## Quick Start — Jetson Deploy (not the current deployment)

As of 2026-12-05 the stack runs on the workstation; the Jetson is not involved.
The path below is kept for a future ARM cutover. Note `deploy/jetson/setup.sh:96`
writes `SEESTAR_PORT=11111` instead of `32323` — fix that before using it.

```bash
# From the seestar-scope repo root (or run standalone on the Jetson):
bash deploy/jetson/setup.sh
```

The script is idempotent — safe to re-run. It installs Docker, clones the repo,
configures `.env`, builds the ARM64 images, and installs the `seestar-stack` systemd service.

See `deploy/jetson/README.md` for the full first-boot checklist, requirements, and troubleshooting.
See `docs/jetson_build_notes.md` for ARM64 dependency verification and `docker buildx` build commands.

When ready to cut over from workstation to Jetson, follow `docs/migration_runbook.md`
(pre-flight checklist, `scripts/smoke_test.sh` validation, rollback procedure).

## Optional: Stellarium Integration

The portal integrates with [Stellarium](https://stellarium.org/) to let you click a target in its sky map and slew the telescope to it. Features appear in the Dashboard, GoTo, and Sequence views. Stellarium is **optional** — the portal works without it.

### Enabling Remote Control in Stellarium

1. Open Stellarium
2. Go to **Configuration** (F2) → **Plugins** → **Remote Control**
3. Click **Configure**, enable **Start server**, set port to `8090`
4. Save settings and restart Stellarium (or toggle the plugin off/on)

### Docker Networking

In the Docker deployment, `localhost` inside the container does **not** reach the Jetson host or your workstation. If Stellarium runs on a different machine, set `STELLARIUM_HOST` in your `.env` file:

```env
STELLARIUM_HOST=192.168.1.150  # workstation IP where Stellarium runs
STELLARIUM_PORT=8090
```

To verify the connection:
```bash
curl http://<stellarium-host>:8090/api/main/status
```

A JSON response confirms Remote Control is active.
