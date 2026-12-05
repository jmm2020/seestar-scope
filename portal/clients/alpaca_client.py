"""ASCOM ALPACA REST API Client for Seestar S50.

All ALPACA endpoints follow the pattern:
  GET  http://{host}:{port}/api/v1/{device_type}/{device_number}/{property}
  PUT  http://{host}:{port}/api/v1/{device_type}/{device_number}/{action}

GET returns: {"Value": <value>, "ClientTransactionID": N, "ServerTransactionID": N, "ErrorNumber": 0, "ErrorMessage": ""}
PUT accepts: form-encoded body with action parameters + ClientID + ClientTransactionID
PUT returns: {"ClientTransactionID": N, "ServerTransactionID": N, "ErrorNumber": 0, "ErrorMessage": ""}

ErrorNumber > 0 indicates failure. Common errors:
  - 1024: "Not connected" (device not connected yet)
  - 1031: "Property not implemented"
  - 1036: "Invalid value"
"""

import json
import logging
import socket
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import requests

from .seestar_observer import SeestarObserverClient

logger = logging.getLogger(__name__)


@dataclass
class AlpacaResponse:
    """Standard ALPACA API response."""

    value: Any = None
    error_number: int = 0
    error_message: str = ""
    server_transaction_id: int = 0

    @property
    def success(self) -> bool:
        return self.error_number == 0


class AlpacaClient:
    """Client for ASCOM ALPACA telescope control API."""

    DEVICES = ["telescope", "camera", "focuser", "filterwheel", "switch"]

    def __init__(
        self,
        host: str = "192.168.0.132",
        port: int = 32323,
        client_id: int = 1,
        timeout: int = 30,
        alp_host: str = None,
        alp_port: int = 5555,
        img_port: int = 7556,
        observer_port: int = 4701,
        probe_timeout: float = 1.5,
        circuit_cooldown: float = 20.0,
    ):
        self.host = host
        self.port = port
        self.base_url = f"http://{host}:{port}/api/v1"
        # seestar_alp bridge — hosts extended actions (method_sync, method_async)
        self._alp_host = alp_host or host
        self._img_port = img_port
        self.alp_base_url = f"http://{self._alp_host}:{alp_port}/api/v1"
        self.client_id = client_id
        self.timeout = timeout
        self._probe_timeout = probe_timeout
        self._circuit_cooldown = circuit_cooldown
        # Epoch seconds until which the scope is assumed unreachable. Without
        # this, every ALPACA call blocks for the full `timeout` while the scope
        # is powered off, and a page load stalls for minutes.
        self._circuit_open_until = 0.0
        self._transaction_id = 0
        self.session = requests.Session()
        self.connected_devices: Dict[str, bool] = {}
        # Guest-mode JSON-RPC channel direct to the scope (bypasses bridge).
        # Bridge :4700 method_sync hangs 10s on firmware 7.34 for get_view_state
        # and get_setting; the scope's :4701 guest port answers in ~30ms.
        self._observer_host = host
        self._observer_port = observer_port
        self._observer: Optional[SeestarObserverClient] = None

    # --- Reachability / circuit breaker ---

    def _probe(self) -> bool:
        """TCP-connect to the scope's ALPACA port and record the result."""
        try:
            sock = socket.create_connection((self.host, self.port), timeout=self._probe_timeout)
        except OSError as e:
            self._open_circuit()
            logger.warning("Scope probe failed (%s:%s): %s", self.host, self.port, e)
            return False
        sock.close()
        self._circuit_open_until = 0.0
        return True

    def is_scope_reachable(self) -> bool:
        """Cached reachability. Re-probes only once the cooldown has expired."""
        if time.monotonic() < self._circuit_open_until:
            return False
        return self._probe()

    def reset_circuit(self) -> None:
        """Forget a previous failure so the next attempt really retries."""
        self._circuit_open_until = 0.0

    def _circuit_is_open(self) -> bool:
        return time.monotonic() < self._circuit_open_until

    def _open_circuit(self) -> None:
        self._circuit_open_until = time.monotonic() + self._circuit_cooldown
        logger.warning(
            "Scope %s:%s unreachable — ALPACA calls will fast-fail for %.0fs",
            self.host,
            self.port,
            self._circuit_cooldown,
        )

    def _unreachable(self, device: str = "") -> AlpacaResponse:
        return AlpacaResponse(
            error_number=-1,
            error_message=f"Scope {self.host}:{self.port} is offline (device: {device or 'any'})",
        )

    @property
    def observer(self) -> SeestarObserverClient:
        if self._observer is None:
            self._observer = SeestarObserverClient(
                self._observer_host, self._observer_port, timeout=3.0
            )
        return self._observer

    def _next_transaction_id(self) -> int:
        self._transaction_id += 1
        return self._transaction_id

    def _get(self, device: str, number: int, prop: str, **params) -> AlpacaResponse:
        """GET a device property."""
        if self._circuit_is_open():
            return self._unreachable(device)
        url = f"{self.base_url}/{device}/{number}/{prop}"
        try:
            resp = self.session.get(url, params=params or None, timeout=self.timeout)
            data = resp.json()
            return AlpacaResponse(
                value=data.get("Value"),
                error_number=data.get("ErrorNumber", 0),
                error_message=data.get("ErrorMessage", ""),
                server_transaction_id=data.get("ServerTransactionID", 0),
            )
        except requests.exceptions.ConnectionError as e:
            self._open_circuit()
            logger.warning(f"ALPACA GET {url} connection failed: {e}")
            return AlpacaResponse(error_number=-1, error_message=str(e))
        except requests.exceptions.RequestException as e:
            logger.error(f"ALPACA GET {url} failed: {e}")
            return AlpacaResponse(error_number=-1, error_message=str(e))

    def _put(self, device: str, number: int, action: str, **params) -> AlpacaResponse:
        """PUT a device action with parameters."""
        if self._circuit_is_open():
            return self._unreachable(device)
        url = f"{self.base_url}/{device}/{number}/{action}"
        form_data = {
            "ClientID": self.client_id,
            "ClientTransactionID": self._next_transaction_id(),
            **params,
        }
        try:
            resp = self.session.put(url, data=form_data, timeout=self.timeout)
            data = resp.json()
            return AlpacaResponse(
                error_number=data.get("ErrorNumber", 0),
                error_message=data.get("ErrorMessage", ""),
                server_transaction_id=data.get("ServerTransactionID", 0),
            )
        except requests.exceptions.ConnectionError as e:
            self._open_circuit()
            logger.warning(f"ALPACA PUT {url} connection failed: {e}")
            return AlpacaResponse(error_number=-1, error_message=str(e))
        except requests.exceptions.RequestException as e:
            logger.error(f"ALPACA PUT {url} failed: {e}")
            return AlpacaResponse(error_number=-1, error_message=str(e))

    # --- Connection Management ---

    def connect_all(self) -> Dict[str, bool]:
        """Connect to all 5 ALPACA devices.

        Probes the scope once first: when it is powered off this returns in
        ~1.5s instead of blocking on five sequential 30s HTTP timeouts.
        """
        self.reset_circuit()
        if not self._probe():
            results = dict.fromkeys(self.DEVICES, False)
            self.connected_devices.update(results)
            return results

        results = {}
        for device in self.DEVICES:
            resp = self._put(device, 0, "connected", Connected="true")
            results[device] = resp.success
            self.connected_devices[device] = resp.success
            if resp.success:
                logger.info(f"Connected: {device}")
            else:
                logger.error(f"Failed to connect {device}: {resp.error_message}")
        return results

    def disconnect_all(self):
        """Disconnect all devices."""
        for device in self.DEVICES:
            self._put(device, 0, "connected", Connected="false")
            self.connected_devices[device] = False

    # --- Telescope ---

    def get_telescope_status(self) -> dict:
        """Get complete telescope status."""
        return {
            "ra": self._get("telescope", 0, "rightascension").value,
            "dec": self._get("telescope", 0, "declination").value,
            # Altitude/Azimuth are ALPACA 1.1 Telescope properties and are
            # served by seestar_alp (verified against :5555 — unknown names
            # return 404, these return ErrorNumber 1031 while disconnected).
            "altitude": self._get("telescope", 0, "altitude").value,
            "azimuth": self._get("telescope", 0, "azimuth").value,
            "tracking": self._get("telescope", 0, "tracking").value,
            "slewing": self._get("telescope", 0, "slewing").value,
            "at_home": self._get("telescope", 0, "athome").value,
            "at_park": self._get("telescope", 0, "atpark").value,
            "site_lat": self._get("telescope", 0, "sitelatitude").value,
            "site_long": self._get("telescope", 0, "sitelongitude").value,
        }

    def slew_to(self, ra_hours: float, dec_degrees: float) -> AlpacaResponse:
        """Slew telescope to RA/Dec (async). RA in hours, Dec in degrees."""
        return self._put(
            "telescope",
            0,
            "slewtocoordinatesasync",
            RightAscension=str(ra_hours),
            Declination=str(dec_degrees),
        )

    def set_tracking(self, enabled: bool) -> AlpacaResponse:
        return self._put("telescope", 0, "tracking", Tracking=str(enabled).lower())

    def park(self) -> AlpacaResponse:
        return self._put("telescope", 0, "park")

    def unpark(self) -> AlpacaResponse:
        return self._put("telescope", 0, "unpark")

    def find_home(self) -> AlpacaResponse:
        return self._put("telescope", 0, "findhome")

    def pulse_guide(self, direction: int, duration_ms: int) -> AlpacaResponse:
        """Pulse guide. Direction: 0=N, 1=S, 2=E, 3=W."""
        return self._put(
            "telescope", 0, "pulseguide", Direction=str(direction), Duration=str(duration_ms)
        )

    # --- Camera ---

    def get_camera_status(self) -> dict:
        STATES = {0: "Idle", 1: "Waiting", 2: "Exposing", 3: "Reading", 4: "Download", 5: "Error"}
        state = self._get("camera", 0, "camerastate").value
        return {
            "state": STATES.get(state, f"Unknown({state})"),
            "state_code": state,
            "gain": self._get("camera", 0, "gain").value,
            # Standard ALPACA Camera properties. Whether the Seestar firmware
            # implements them is unverified while the scope is offline; _get
            # returns value=None on 404/1031, so the UI shows N/A rather than
            # inventing a value.
            "temperature": self._get("camera", 0, "temperature").value,
            "cooler_on": self._get("camera", 0, "cooleron").value,
        }

    def start_exposure(self, duration_seconds: float, light: bool = True) -> AlpacaResponse:
        """Start camera exposure. Duration in seconds, Light=True for light frames."""
        return self._put(
            "camera", 0, "startexposure", Duration=str(duration_seconds), Light=str(light).lower()
        )

    def abort_exposure(self) -> AlpacaResponse:
        return self._put("camera", 0, "abortexposure")

    def is_image_ready(self) -> bool:
        return self._get("camera", 0, "imageready").value is True

    def get_image_array(self) -> Optional[list]:
        """Get captured image as array. Only call when is_image_ready() is True."""
        resp = self._get("camera", 0, "imagearray")
        return resp.value if resp.success else None

    def set_gain(self, gain: int) -> AlpacaResponse:
        """Set camera gain (0-400)."""
        return self._put("camera", 0, "gain", Gain=str(gain))

    # --- Focuser ---

    def get_focuser_status(self) -> dict:
        return {
            "position": self._get("focuser", 0, "position").value,
            "temperature": self._get("focuser", 0, "temperature").value,
            "maxstep": self._get("focuser", 0, "maxstep").value,
        }

    def move_focuser(self, position: int) -> AlpacaResponse:
        return self._put("focuser", 0, "move", Position=str(position))

    # --- Filter Wheel ---

    def get_filter_names(self) -> List[str]:
        return self._get("filterwheel", 0, "names").value or []

    def get_filter_position(self) -> int:
        return self._get("filterwheel", 0, "position").value

    def set_filter(self, position: int) -> AlpacaResponse:
        """Set filter: 0=Dark, 1=IR, 2=LP."""
        return self._put("filterwheel", 0, "position", Position=str(position))

    # --- Switch (Dew Heater) ---

    def get_dew_heater(self) -> bool:
        return bool(self._get("switch", 0, "getswitchvalue", Id=0).value)

    def set_dew_heater(self, on: bool) -> AlpacaResponse:
        return self._put("switch", 0, "setswitchvalue", Id="0", Value="1" if on else "0")

    # --- Seestar Native (via action endpoint) ---

    def seestar_action(
        self,
        method: str,
        params: dict = None,
        sync: bool = True,
        timeout: Optional[int] = None,
    ) -> Optional[dict]:
        """Send a native Seestar JSON-RPC command via seestar_alp's action endpoint.

        Uses method_sync (waits for response) or method_async (fire-and-forget).
        Returns the parsed Value from the response, or None on error.

        `timeout` overrides the client default for this call only. Use a short
        override for methods that hang on firmware 7.34's PEM-gated :4700 channel.
        """
        payload = {"method": method}
        if params:
            payload["params"] = params
        action = "method_sync" if sync else "method_async"
        url = f"{self.alp_base_url}/telescope/0/action"
        form_data = {
            "Action": action,
            "Parameters": json.dumps(payload),
            "ClientID": str(self.client_id),
            "ClientTransactionID": str(self._next_transaction_id()),
        }
        effective_timeout = timeout if timeout is not None else self.timeout
        try:
            resp = self.session.put(url, data=form_data, timeout=effective_timeout)
            data = resp.json()
            if data.get("ErrorNumber", 0) != 0:
                logger.warning(f"seestar_action({method}) error: {data.get('ErrorMessage')}")
                return None
            value = data.get("Value")
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except (json.JSONDecodeError, TypeError):
                    # ALP timeout returns a plain-text string; callers expect None on failure.
                    logger.warning(
                        f"seestar_action({method}) returned non-JSON string: {value[:100]!r}"
                    )
                    return None
            if not isinstance(value, dict):
                logger.warning(
                    f"seestar_action({method}) returned unexpected value type "
                    f"{type(value).__name__!r}: {repr(value)[:100]}"
                )
                return None
            # seestar_alp wraps per-device replies as {"<device_number>": {"result": ...}}.
            # This used to look up a hardcoded "1", written back when the portal
            # addressed telescope/1; everything moved to device 0, so the lookup
            # never matched and callers received the raw wrapper as if it were
            # the payload. Unwrap whatever single key the bridge used.
            inner = value.get("1", value.get(1))
            if inner is None and len(value) == 1:
                inner = next(iter(value.values()))
            if isinstance(inner, dict) and "result" in inner:
                result = inner["result"]
                # The bridge answers ErrorNumber 0 even when the scope never
                # replied; the failure is only visible as an "Error: ..." string
                # inside result. Treat it as a failed read, not as data.
                if isinstance(result, str) and result.startswith("Error:"):
                    logger.warning(
                        f"seestar_action({method}) failed inside a successful "
                        f"envelope: {result[:120]}"
                    )
                    return None
                return result
            return value
        except requests.exceptions.Timeout as e:
            logger.warning(f"seestar_action({method}) timed out after {effective_timeout}s: {e}")
            return None
        except requests.exceptions.RequestException as e:
            logger.error(f"seestar_action({method}) failed: {e}")
            return None

    def is_alp_available(self, timeout: int = 6) -> bool:
        """Return True if the seestar_alp bridge's Alpaca API is actually responding.

        Probes `/management/apiversions` — a cheap Alpaca management endpoint
        that returns deterministically without touching the telescope (so it
        won't hang on a slow `method_sync` to the scope). A 200 with the
        Alpaca response shape (`ErrorNumber` field) means the bridge process
        is up and serving Alpaca traffic.

        Retries once on Timeout or ConnectionError because seestar_alp's
        first request after an idle period or its own restart can take 2-3s
        (observed live), and a stale keep-alive socket in our requests.Session
        can fail with ConnectionError before urllib3 transparently re-dials.
        """
        # alp_base_url already includes /api/v1; strip it for the /management probe.
        root = self.alp_base_url.rsplit("/api/v1", 1)[0]
        probe_url = f"{root}/management/apiversions"
        params = {"ClientID": 1, "ClientTransactionID": 1}
        for attempt in (1, 2):
            try:
                r = self.session.get(probe_url, params=params, timeout=timeout)
                return r.status_code == 200 and "ErrorNumber" in r.text
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                if attempt == 1:
                    logger.debug(f"is_alp_available probe retry after {type(e).__name__}: {e}")
                    continue
                logger.debug(f"is_alp_available probe failed ({probe_url}) after retry: {e}")
                return False
            except requests.exceptions.RequestException as e:
                logger.debug(f"is_alp_available probe failed ({probe_url}): {e}")
                return False
        return False

    # --- Live View & Stacking ---

    @property
    def img_stream_port(self) -> int:
        """Port the seestar_alp imaging server listens on (browser-facing)."""
        return self._img_port

    @property
    def img_stream_path(self) -> str:
        """Path portion of the MJPEG live view stream (device 0). Browser
        composes the full URL by prepending its own location.hostname, so the
        stream is reachable wherever the portal is reachable (LAN IP, tunnel,
        localhost) without hard-coding a host."""
        return "0/vid"

    @property
    def img_stream_url(self) -> str:
        """MJPEG live view URL using the configured ALP host. Note: this only
        works from inside the docker network — for browser embedding use
        img_stream_port + img_stream_path with window.location.hostname."""
        return f"http://{self._alp_host}:{self._img_port}/0/vid"

    def start_view(self, mode: str = "star") -> Optional[dict]:
        """Start live view mode (prerequisite for stacking)."""
        return self.seestar_action("iscope_start_view", {"mode": mode}, sync=False)

    def start_stack(self, restart: bool = True, gain: int = 80) -> Optional[dict]:
        """Start stacking with optional gain setting."""
        result = self.seestar_action("iscope_start_stack", {"restart": restart}, sync=True)
        if result is not None:
            self.seestar_action("set_control_value", ["gain", gain], sync=True)
        return result

    def stop_stack(self) -> Optional[dict]:
        """Stop the current stacking session."""
        return self.seestar_action("iscope_stop_view", {"stage": "Stack"}, sync=True)

    def set_stack_gain(self, gain: int) -> Optional[dict]:
        """Set gain during stacking."""
        return self.seestar_action("set_control_value", ["gain", gain], sync=True)

    def set_stack_setting(self, key: str, value) -> Optional[dict]:
        """Set a stack processing option (dbe, star_correction, etc.)."""
        return self.seestar_action("set_setting", {"stack": {key: value}}, sync=True)

    def set_stack_lp_filter(self, enabled: bool) -> Optional[dict]:
        """Toggle light pollution filter during stacking."""
        return self.seestar_action("set_setting", {"stack_lenhance": enabled}, sync=True)

    def set_stack_dither(self, enable: bool, pix: int = 100, interval: int = 5) -> Optional[dict]:
        """Configure dither settings."""
        return self.seestar_action(
            "set_setting",
            {"stack_dither": {"enable": enable, "pix": pix, "interval": interval}},
            sync=True,
        )

    def get_device_state(self) -> Optional[dict]:
        """Get native Seestar device state — battery, WiFi, storage, sensors, firmware, etc.

        Uses a short 5s timeout because the scope accepts :4700 but never
        answers a request on it (the PEM/signed-verify gate), so the bridge
        would otherwise hold the request open for its own 10s. Verified live on
        ALPACA 1.3.4: alpyca.log reports "Failed to wait for message response.
        10.0s" while one-way PiStatus events keep arriving. The scope DOES
        answer standard ALPACA reads, and get_event_state() returns real data.
        """
        return self.seestar_action("get_device_state", timeout=5)

    def get_event_state(self, timeout: int = 8) -> Optional[dict]:
        """Read seestar_alp's accumulated event buffer — the one native data
        source that works without the :4700 request channel answering.

        Unlike the other helpers this is a DIRECT ALPACA action
        (``Action=get_event_state``), not ``method_sync``: the bridge answers it
        from state it has already collected from the scope's one-way event
        stream, so it returns even though ``get_device_state`` and
        ``get_view_state`` time out. Verified live on ALPACA 1.3.4.

        Keys observed: scheduler, PiStatus, ScopeTrack, ScopeGoto, ScopeHome,
        Imaging, Exposure, Annotate, PlateSolve, mount.
        """
        url = f"{self.alp_base_url}/telescope/0/action"
        form_data = {
            "Action": "get_event_state",
            "Parameters": "{}",
            "ClientID": str(self.client_id),
            "ClientTransactionID": str(self._next_transaction_id()),
        }
        try:
            resp = self.session.put(url, data=form_data, timeout=timeout)
            data = resp.json()
            if data.get("ErrorNumber", 0) != 0:
                logger.warning(
                    f"get_event_state error: {data.get('ErrorMessage', '')[:120]}"
                )
                return None
            value = data.get("Value")
            if not isinstance(value, dict):
                return None
            inner = value.get("1", value.get(1))
            if inner is None and len(value) == 1:
                inner = next(iter(value.values()))
            if isinstance(inner, dict) and "result" in inner:
                result = inner["result"]
                if isinstance(result, str) and result.startswith("Error:"):
                    return None
                return result if isinstance(result, dict) else None
            return value if any(
                k in value for k in ("PiStatus", "ScopeTrack", "mount", "scheduler")
            ) else None
        except (requests.RequestException, ValueError) as e:
            logger.warning(f"get_event_state failed: {e}")
            return None


    def get_view_state(self) -> Optional[dict]:
        """Get current view state — mode (star/moon), stage, target name.

        Goes to the scope's :4701 guest channel directly; the bridge's
        method_sync path hangs 10s on firmware 7.34 for this method.

        Returns the bare {"View": {...}} payload — same shape that
        seestar_action() yields after its own envelope unwrap — so callers
        can do view_data.get("View") uniformly across both paths.
        """
        try:
            return self.observer.get_view_state()
        except Exception as exc:
            # Not just SeestarObserverError: the guest channel is a raw TCP
            # socket, so socket.timeout / ConnectionResetError / struct errors
            # escape as unrelated types. Catching only the one class let them
            # propagate out of get_view_state() and into the page render.
            logger.warning(f"observer get_view_state failed, falling back to bridge: {exc}")
            return self.seestar_action("get_view_state")
