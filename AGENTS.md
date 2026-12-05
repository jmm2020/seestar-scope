# AGENTS.md — seestar-scope

Canonical project topology and operational facts for any coding agent (Claude Code, Cursor, Codex, etc.). Read this FIRST before assuming where anything runs.

---

## Hosts & Ports (CRITICAL — check this FIRST)

> **Rewritten 2026-12-05.** Everything above this line in this section was
> stale in a way that cost time: this table said the workstation runs nothing
> and that `docker ps` there is irrelevant. The entire portal stack has run on
> the workstation since 2026-12-03, and the Jetson is not involved at all.

| Host | IP | Role | Listens on |
|---|---|---|---|
| **Workstation (AISuperStation)** | **192.168.1.150** | Source **and** the running stack, via `docker compose` in this repo. This is the machine you are usually on. | 5555 (seestar_alp action), 7556 (MJPEG), 8091 (Stellarium), 8502 (portal-ui), 8503 (portal-backend) |
| Scope (S50) | **192.168.1.137** (DHCP — has moved .0.132 → .1.136 → .1.137) | Seestar S50, ALPACA **1.3.4**. Runs its own ALPACA server. | 32323 (ALPACA — **works, this is the main path**), 4700/4701 (JSON-RPC — **accepts TCP, never replies**; see below), 4800/4801 (imaging streams — **open but send zero bytes** unless the scope is streaming), 80 (bare static server) |
| Jetson ("George") | 192.168.1.234 | **Not part of this stack.** Reachable over SSH from the host only (no key from inside the dsh-web container). | — |

## Scope channels: what actually works (verified live 2026-12-05, ALPACA 1.3.4)

Open TCP ports on the S50 prove nothing — it accepts on 4700/4701/4800/4801 and
answers none of them. Test for **data**, not connectivity.

| Capability | Path | Status |
|---|---|---|
| Telescope RA/Dec/**Alt/Az**, tracking, park/home | ALPACA `:32323` | **works** |
| Focuser position/temp/maxstep, filter wheel, dew, camera state/gain | ALPACA `:32323` | **works** |
| **Single-frame capture** (`startexposure` → `imagearray`) | ALPACA `:32323` | **works** — real 1080x1920 frames |
| Slew / park / unpark commands | ALPACA `:32323` | **works** (firmware does real horizon checks; error 1279 = below horizon) |
| Camera `temperature`, `imagesize`, `bitsperpixel`, `isimageready` as GET | ALPACA `:32323` | not implemented (HTTP 400 on the route) |
| Scope operational history (PiStatus temp, last GoTo/Home/Imaging/Exposure/PlateSolve, tracking errors) | bridge `:5555`, **direct action `get_event_state`** | **works** — the only native data available without the PEM |
| `get_device_state` (battery, wifi, storage, sensors, firmware) | bridge → native `:4700` | **dead** — scope never replies |
| `get_view_state` / `iscope_start_view` (starts live view) | bridge → native `:4700` | **dead** — same gate, so MJPEG `/0/vid` serves a black placeholder |
| MJPEG live stream | `:7556/0/vid` (device **0**, not 1) | transport works, **content is a black placeholder** until the scope starts its view mode |
| Onboard archive browsing via guest `:4701` | native `:4701` | **no longer replies** — the old note claiming the guest channel works for whitelisted methods is FALSE on this firmware |
| Portal backend | `:8503` | works |

The `:4700` gate is the PEM/signed-verify requirement identified in May 2026. It
is **not** fixed by the firmware update. `seestar_alp` can accept a PEM at runtime
(`device/config.py:533`, `req.media["interop_pem"]`) but **no .pem file exists**
on the workstation or in any container. Until that is solved, use
`AlpacaClient.get_event_state()` for scope history and ALPACA capture for imaging.

## Request Flow

```
browser → portal-backend (.234:8503) → seestar_alp action PUT (.234:5555)
                                      → scope JSON-RPC (.132:4700)  ← BLOCKED on 7.34
```

Independent path (works without auth):
```
browser → ALPACA (.132:32323) ← scope firmware native
```

## Onboard archive (gallery) — previously claimed working, now broken

The old note said guest `:4701` answers `get_albums` without a PEM (verified on
firmware 7.34, 2026-05-14). **On ALPACA 1.3.4 that is no longer true**: `:4701`
accepts a TCP connection and never replies, same as `:4700`. Raw probes on
2026-12-05 returned nothing for `get_albums` or `get_device_state`.

The scope's HTTP server on `:80` is also just a bare static file server now —
`/`, `/api`, `/status`, `/getstatus`, `/device`, `/json` all return
`File not found`. Album paths like `/MyWorks/{thn}` may still serve content if
you already know them, but there is no directory listing and no JSON endpoint.

Consequence: `views/gallery.py` "Scope onboard" source will come back empty
until `:4701` is fixed or an alternative listing source is found. Local captures
(SQLite gallery DB) still work.

## Containers on the workstation

`docker ps` on this machine shows the live seestar stack:

- `seestar-portal-ui` — 8502
- `seestar-portal-backend` — 8503
- `seestar-alp` — 5555, 7556
- `seestar-stellarium` — 8091 → 8090
- `seestar-portal-dev` — dev-only lint/test runner, `--profile dev`
- `seestar-cloudflared` — only with `--profile tunnel`

Logs: `docker logs seestar-alp` is empty by default because
`log_to_stdout = false`. Read the file instead:
`docker exec seestar-alp tail -60 /home/seestar/seestar_alp/alpyca.log`

## Config — one value, three files (a recurring bug source)

The scope address is read independently by three components, and they drift:

| File | Read by |
|---|---|
| `.env` → `SEESTAR_IP` | portal backend |
| `portal/config.toml` → `[seestar] ip_address` | Streamlit UI (the UI container gets **no** `SEESTAR_IP` env var) |
| `alp-config/config.toml` → `[[seestars]] ip_address` | seestar_alp bridge |

Edit the file, then `docker compose up -d` (or `docker restart`) to apply. This
split caused the 2026-12-03 outage and the 2026-12-05 one.

**Mitigation shipped 2026-12-05:** `portal/clients/discovery.py` sweeps the /24
for TCP 32323 and confirms the responder is a Seestar via
`GET /api/v1/telescope/0/name` (returns "Seestar s50.jmm2020ai.com Telescope").
`app.py` uses it when the configured address is silent and warns in the sidebar
that config is stale. Full /24 takes ~1.3s. A DHCP reservation is still the
proper fix. Standard discovery does NOT work here: ALPACA UDP :32227 is
unimplemented by the firmware, mDNS does not resolve, passive UDP 4700/4720 is
silent, and `s50.jmm2020ai.com` resolves to Cloudflare edge IPs and 404s on the
ALPACA API.

## Root cause of the degraded native panels (2026-05-12, re-verified 2026-12-05)

**Authentication, not a timeout.** The scope's `:4700` channel requires every
JSON-RPC message to carry a *signed* `verify` token. Without the matching PEM the
scope accepts the connection and silently never replies.

What that looks like on the wire today:
1. `method_sync` PUT on :5555 → ~10s later returns `ErrorNumber: 0` with the
   failure NESTED: `Value["0"]["result"] = "Error: Exceeded allotted wait time for result"`.
   **A client that only checks ErrorNumber reads a total failure as success** —
   this is why the Dashboard rendered "Idle — no active session" for a scope it
   could not read at all.
2. `alpyca.log` shows `IncomingMsgThread:Seestar Alpha Socket timeout` every ~5s
   and `Failed to wait for message response. 10.0s data={'method': ...}`.
3. **One-way events still arrive**: `{'Event': 'PiStatus', 'temp': 45.3}`. The
   socket carries the event stream; only request/response is gated.

Config state: `verify_injection = false` (stops a crash loop, does not unlock
anything), `guest_mode_init = true` (the UDP intro is sent; events flow but
commands still get no answer). **No `.pem` file exists** anywhere on the
workstation or in the containers. `seestar_alp` can take one at runtime —
`device/config.py:533` reads `req.media["interop_pem"]`.

## What works and what does not (2026-12-05, ALPACA 1.3.4)

| Capability | Path | Status |
|---|---|---|
| Telescope state incl. Alt/Az | ALPACA `:32323` | **works** |
| **GoTo / Slew / Park / Unpark / Tracking** | ALPACA `:32323` | **works** — the old "broken, requires PEM" line was WRONG. Firmware validates targets itself (error 1279 = below horizon, 1032 = invalid operation) |
| **Single-frame capture** | ALPACA `:32323` | **works** — real 1080x1920 frames |
| Focuser / filter wheel / dew | ALPACA `:32323` | **works** |
| Portal backend | `:8503` → `:5555` | works |
| Conditions (weather + astronomy) | `:8503/api/conditions/*` | **works** — was silently using Half Moon Bay, CA coordinates until 2026-12-05 |
| Siril stacking, autofocus, plate solve backends | `:8503/api/*` | endpoints healthy; results unverified without a lit frame |
| Scope operational history | bridge direct action **`get_event_state`** | **works** — use this, it needs no PEM |
| Device health (battery/wifi/storage/sensors) | `get_device_state` via `:4700` | **degraded** — shows honest warning + PiStatus temp fallback |
| Session status panel | `get_view_state` via `:4700` | **degraded** — reports "No active view state", never a false "Idle" |
| MJPEG live video | `:7556/0/vid` | **black placeholder** — needs `iscope_start_view`, which needs `:4700`. UI auto-falls back to ALPACA snapshots |
| Onboard gallery | guest `:4701` | **broken** on this firmware (worked on 7.34) |

## Device inventory (read live from the scope, 2026-12-05)

`GET /api/v1/<device>/0/{name,driverversion}` on `:32323`:

| Device | Name reported | Driver | Real? |
|---|---|---|---|
| telescope | `Seestar s50.jmm2020ai.com Telescope` | 1.3.4 | yes |
| camera | `Seestar s50.jmm2020ai.com Telephoto Camera` | 1.3.4 | yes |
| focuser | `Seestar s50.jmm2020ai.com Telephoto Focuser` | 1.3.4 | yes |
| filterwheel | `Seestar s50.jmm2020ai.com Filter Wheel` | 1.3.4 | yes, `['Dark','IR','LP']` |
| switch | `Alpaca Switch Simulator` / "ASCOM SwitchV2 Simulator Driver" | **0.4** | **yes — this IS the dew heater** |

**Do not dismiss the switch as a stub.** Its driver string reads like a simulator,
which is alarming, but `maxswitch = 1` and `getswitchname(Id=0)` returns
**"Dew heater"** — ALPACA models accessory outputs as switch channels, and the
firmware implements exactly one, wired to the dew heater. `AlpacaClient.set_dew_heater()`
targets `switch/0/setswitchvalue Id=0`, which is correct. Verified end-to-end:
read `False` → set `True` → readback `True` → restored `False`. Settings ->
Fetch Device Info now prints the channel name so the row explains itself.

## Operational Notes

- Source **and** running stack: `/media/jmm2020/AIDrive1/code/seestar-scope/`
- **Dev loop (use this, not CI):** `docker compose -f docker-compose.yml -f docker-compose.dev.yml --profile dev up -d`
  binds `./portal` into the UI with `server.runOnSave`, so edits hit
  `http://127.0.0.1:8502` without a rebuild. Lint/test:
  `docker exec seestar-portal-dev sh -c "cd /app && ruff check . && python -m pytest tests -q"`
  Two traps: compose `command:` **replaces** the image CMD (repeat `uvicorn
  backend.main:app ...` in full); and containers run as root, so writable
  `__pycache__` through the bind mount breaks `docker build` — set
  `PYTHONDONTWRITEBYTECODE=1` (already in the dev file).
- **Pushing from inside the dsh-web container fails** ("Host key verification
  failed") — no SSH keys here. Push via the host: `nsenter` into the host
  namespace, or have John push.
- ALPACA on the scope (`:32323`) ≠ ALPACA on seestar_alp (`:5555`). The bridge
  serves the "Alpaca Sample Rotator" device and 404s on telescope/focuser
  properties the scope itself provides.
- DeviceNumber is **0**, not 1. `/0/vid` works, `/1/vid` returns HTTP 500.
- `vendor/seestar_alp/` is a submodule checkout; the container runs **v3.4.0**.
  Diff inside the container before patching:
  `docker exec seestar-alp sed -n '860,880p' /home/seestar/seestar_alp/device/seestar_device.py`
- **Cloudflared tunnel `831e21c1-a274-4f14-8b29-b91097f96c92` is SHARED with the
  workstation UCIS-constellation tunnel** (`cloudflared/config.yml`). Rotating
  credentials on the workstation breaks seestar-scope silently —
  `seestar-cloudflared` keeps running but loses its route.
- `deploy/jetson/setup.sh:96` still writes `SEESTAR_PORT=11111` instead of
  `32323`. Not relevant to the workstation deployment, but a real bug if the
  Jetson is ever used again.

## Open question for next session

How does the current firmware establish trust with a new client? Leads, in order:
1. `seestar_alp` accepts `interop_pem` at runtime (`device/config.py:533`) —
   find or generate the key the scope expects. Upstream
   `smart-underworld/seestar_alp` issues/PRs around firmware 7.18+ RSA handshake.
2. Reverse-engineer the phone app's pairing handshake (mitmproxy on app→scope traffic).
3. Look for a scope-side pairing action that registers a client public key.

Until then: `get_event_state` + ALPACA capture cover most of what the gated
channel was being used for.
