from __future__ import annotations

"""Unprivileged client and polling engine for the optional UDP service.

When the feature is disabled (the default) :class:`UdpAccountant` never opens
a socket and returns ``None``.  The rest of the application then behaves
exactly as before: TCP only.
"""

import json
import secrets
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .protocol import (
    COVERAGE_FULL,
    COVERAGE_NONE,
    COVERAGE_PARTIAL,
    LAYER_L3,
    MAX_PIDS_PER_APP,
    SCOPE_PARTIAL,
    SCOPE_TCP_PLUS_UDP,
    SOCKET_PATH,
    AccountingUnavailable,
    request_socket,
    socket_path_from_env,
)


class AccountingClient:
    """Thin JSON-over-Unix-socket client; never raises for service absence."""

    def __init__(self, socket_path: str | None = None, timeout: float = 2.5) -> None:
        self.socket_path = socket_path or socket_path_from_env() or SOCKET_PATH
        self.timeout = float(timeout)
        self.last_error: str | None = None

    def _call(self, payload: dict) -> dict:
        try:
            response = request_socket(
                payload, socket_path=self.socket_path, timeout=self.timeout
            )
            self.last_error = None
            return response
        except AccountingUnavailable as exc:
            self.last_error = str(exc)
            return {
                "ok": False,
                "available": False,
                "unreachable": True,
                "error": self.last_error,
            }

    def status(self) -> dict:
        response = self._call({"op": "status"})
        if not response.get("ok") and "available" not in response:
            response["available"] = False
        return response

    def poll(
        self,
        apps: list[dict],
        client_id: str,
        gap_seconds: float | None = None,
    ) -> dict:
        payload: dict[str, Any] = {
            "op": "poll",
            "client_id": client_id,
            "apps": apps,
        }
        if gap_seconds is not None:
            payload["gap_seconds"] = float(gap_seconds)
        return self._call(payload)

    def sync(self, apps: list[dict], client_id: str) -> dict:
        return self._call(
            {"op": "sync", "client_id": client_id, "apps": apps}
        )

    def sample(self, client_id: str) -> dict:
        return self._call({"op": "sample", "client_id": client_id})

    def release(self, client_id: str) -> dict:
        return self._call({"op": "release", "client_id": client_id})


@dataclass
class UdpPollResult:
    available: bool
    layer: str = LAYER_L3
    gap: bool = False
    degraded: bool = False
    dt: float = 0.0
    since: float = 0.0
    t: float = 0.0
    period_start: float = 0.0
    period_end: float = 0.0
    apps: dict[str, dict] = field(default_factory=dict)
    coverage: str = COVERAGE_NONE
    period_scope: str | None = None
    error: str | None = None

    def app(self, app_key: str) -> dict:
        info = self.apps.get(app_key)
        if info is None:
            return {
                "udp_down": 0,
                "udp_up": 0,
                "udp_down_bps": 0.0,
                "udp_up_bps": 0.0,
                "coverage": COVERAGE_NONE,
            }
        return info


def build_poll_result(
    response: dict,
    now: float,
    previous_poll_end: float | None = None,
    force_gap: bool = False,
) -> UdpPollResult:
    """Convert a ``poll`` response into rates, coverage and a period scope."""
    if not isinstance(response, dict) or not response.get("ok") or not response.get("available"):
        error = str((response or {}).get("error") or "UDP accounting service is unavailable")
        return UdpPollResult(
            available=False,
            dt=0.0,
            since=now,
            t=now,
            period_start=now,
            period_end=now,
            period_scope=None,
            error=error,
        )
    sample = response.get("sample") or {}
    sync = response.get("sync") or {}
    gap = bool(
        force_gap
        or response.get("gap")
        or sample.get("gap")
        or sync.get("gap")
    )
    degraded = bool(sample.get("degraded"))
    t = float(response.get("t") or sample.get("t") or sync.get("t") or now)
    dt = 0.0 if gap else max(0.0, float(sample.get("dt") or 0.0))
    since_raw = float(sample.get("since") or t)
    if gap:
        since = t
    else:
        since = min(since_raw, t) if t > 0 else since_raw

    apps_out: dict[str, dict] = {}
    sync_apps = sync.get("apps") if isinstance(sync.get("apps"), dict) else {}
    sample_apps = sample.get("apps") if isinstance(sample.get("apps"), dict) else {}
    keys = list(sync_apps.keys()) + [k for k in sample_apps if k not in sync_apps]
    for key in keys:
        meta = sync_apps.get(key) or {}
        sampled = sample_apps.get(key) or {}
        coverage = str(
            meta.get("coverage") or sampled.get("coverage") or COVERAGE_NONE
        )
        if coverage not in (COVERAGE_NONE, COVERAGE_PARTIAL, COVERAGE_FULL):
            coverage = COVERAGE_NONE
        udp_down = 0 if gap else max(0, int(sampled.get("udp_down") or 0))
        udp_up = 0 if gap else max(0, int(sampled.get("udp_up") or 0))
        if gap:
            udp_down = udp_up = 0
        apps_out[key] = {
            "udp_down": udp_down,
            "udp_up": udp_up,
            "udp_down_bps": (udp_down / dt) if dt > 0 else 0.0,
            "udp_up_bps": (udp_up / dt) if dt > 0 else 0.0,
            "coverage": coverage,
            "cgroup": str(meta.get("cgroup") or ""),
            "pids": list(meta.get("pids") or []),
            "skipped": dict(meta.get("skipped") or {}),
            "missing_rule": bool(sampled.get("missing_rule")),
            "error": str(meta.get("error") or ""),
        }

    coverage = str(response.get("coverage") or sync.get("coverage") or COVERAGE_NONE)
    if coverage not in (COVERAGE_NONE, COVERAGE_PARTIAL, COVERAGE_FULL):
        coverage = COVERAGE_NONE

    any_partial = any(
        info.get("coverage") != COVERAGE_FULL for info in apps_out.values()
    )
    # Only a non-empty set of fully covered applications can claim full
    # UDP/IP coverage.  With no covered applications at all, any period is
    # reported as partial rather than pretending UDP was complete.
    if (
        gap
        or degraded
        or not apps_out
        or coverage != COVERAGE_FULL
        or any_partial
    ):
        period_scope = SCOPE_PARTIAL
    else:
        period_scope = SCOPE_TCP_PLUS_UDP

    if gap:
        period_start = previous_poll_end if previous_poll_end is not None else since
        if period_start > t:
            period_start = t
        # Keep a non-zero interval so the gap is recorded as partial coverage.
        if previous_poll_end is None:
            period_start = max(0.0, t - 0.001)
    else:
        period_start = since if since > 0 else t
        if period_start > t:
            period_start = t
    return UdpPollResult(
        available=True,
        layer=str(response.get("layer") or LAYER_L3),
        gap=gap,
        degraded=degraded,
        dt=dt,
        since=since,
        t=t,
        period_start=period_start,
        period_end=t,
        apps=apps_out,
        coverage=coverage,
        period_scope=period_scope,
        error=None,
    )


def normalize_client_apps(apps: Any) -> list[dict]:
    """Accept ``{app_key: [pids]}`` or a list of ``{"app_key", "pids"}``."""
    items: list[tuple[str, Iterable[Any]]] = []
    if isinstance(apps, dict):
        for key, pids in apps.items():
            items.append((str(key), pids or []))
    elif isinstance(apps, (list, tuple)):
        for item in apps:
            if isinstance(item, dict) and item.get("app_key"):
                items.append((str(item["app_key"]), item.get("pids") or []))
    merged: dict[str, list[int]] = {}
    order: list[str] = []
    for key, pids in items:
        if not key or len(key) > 512:
            continue
        if key not in merged:
            merged[key] = []
            order.append(key)
        seen = set(merged[key])
        for value in pids:
            try:
                pid = int(value)
            except (TypeError, ValueError):
                continue
            if pid <= 1:
                continue
            if pid not in seen:
                seen.add(pid)
                merged[key].append(pid)
                if len(merged[key]) >= MAX_PIDS_PER_APP:
                    break
    return [
        {"app_key": key, "pids": sorted(merged[key])}
        for key in order
        if merged[key]
    ]


class UdpAccountant:
    """Polling engine used by the GUI controller and background collector."""

    def __init__(
        self,
        client: AccountingClient | None = None,
        enabled: bool = False,
        client_id: str | None = None,
        retry_seconds: float = 15.0,
        clock: Callable[[], float] = time.time,
        gap_seconds: float = 60.0,
    ) -> None:
        self.client = client or AccountingClient()
        self.enabled = bool(enabled)
        self.client_id = client_id or secrets.token_hex(8)
        self.retry_seconds = max(1.0, float(retry_seconds))
        self.gap_seconds = min(3600.0, max(5.0, float(gap_seconds)))
        self.clock = clock
        self._retry_after = 0.0
        self._last_poll_end: float | None = None
        self.last_error: str | None = None
        self.last_result: UdpPollResult | None = None

    def set_gap_seconds(self, seconds: float) -> None:
        """Match the server's client-silence threshold to the polling cadence."""
        try:
            value = float(seconds)
        except (TypeError, ValueError):
            value = 60.0
        self.gap_seconds = min(3600.0, max(5.0, value))

    def set_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self.enabled:
            return
        if not enabled:
            # Ask the service to drop our rules/cgroups immediately; if it is
            # unreachable the TTL cleanup still handles it later.
            self.close()
        self.enabled = enabled
        self._retry_after = 0.0
        self._last_poll_end = None
        self.last_result = None
        self.last_error = None
        if not enabled:
            # Forget server-side client membership on the next enable.
            self.client_id = secrets.token_hex(8)

    def status(self) -> dict:
        return self.client.status()

    def poll(
        self,
        apps: Any,
        now: float | None = None,
        force: bool = False,
    ) -> UdpPollResult | None:
        if not self.enabled:
            return None
        now = float(self.clock() if now is None else now)
        if not force and now < self._retry_after:
            error = self.last_error or "UDP accounting service is unavailable"
            result = UdpPollResult(
                available=False,
                since=now,
                t=now,
                period_start=now,
                period_end=now,
                period_scope=None,
                error=error,
            )
            self.last_result = result
            return result
        payload = normalize_client_apps(apps)
        response = self.client.poll(payload, self.client_id, self.gap_seconds)
        if not response.get("ok") and not response.get("available"):
            if response.get("unreachable") or not response.get("error"):
                self.last_error = str(
                    response.get("error")
                    or self.client.last_error
                    or "UDP accounting service is unavailable"
                )
                self._retry_after = now + self.retry_seconds
            elif not response.get("ok"):
                self.last_error = str(response.get("error"))
        stale = (
            self._last_poll_end is not None
            and now - self._last_poll_end > self.gap_seconds
        )
        result = build_poll_result(
            response,
            now,
            self._last_poll_end,
            force_gap=bool(stale),
        )
        if not result.available:
            self.last_error = result.error or self.last_error
            if response.get("unreachable") or not response.get("ok"):
                self._retry_after = now + self.retry_seconds
        else:
            self.last_error = None
            self._retry_after = 0.0
            # A forced gap still marks the range from the previous poll as
            # partial; the next period begins at this response time.
            self._last_poll_end = result.t
        self.last_result = result
        return result

    def close(self) -> None:
        """Release server-side tracking for this client when going away."""
        if self.last_result is not None or self._last_poll_end is not None:
            try:
                self.client.release(self.client_id)
            except Exception:  # noqa: BLE001
                pass
        self._last_poll_end = None
        self.last_result = None

    def state(self) -> dict:
        """Current availability snapshot for diagnostics and the settings UI."""
        result = self.last_result
        if not self.enabled:
            return {
                "enabled": False,
                "available": False,
                "coverage": COVERAGE_NONE,
                "error": None,
                "layer": LAYER_L3,
                "gap": False,
            }
        if result is None:
            return {
                "enabled": True,
                "available": False,
                "coverage": COVERAGE_NONE,
                "error": "not contacted yet",
                "layer": LAYER_L3,
                "gap": False,
            }
        return {
            "enabled": True,
            "available": bool(result.available),
            "coverage": result.coverage if result.available else COVERAGE_NONE,
            "error": result.error,
            "layer": result.layer,
            "gap": bool(result.gap),
            "degraded": bool(result.degraded),
        }


def cli_status() -> int:
    client = AccountingClient()
    response = client.status()
    sys.stdout.write(json.dumps(response, ensure_ascii=False, indent=2) + "\n")
    return 0 if response.get("ok") and response.get("available") else 1


if __name__ == "__main__":
    raise SystemExit(cli_status())
