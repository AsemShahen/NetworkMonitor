from __future__ import annotations

"""Glue between live process rows / traffic samples and UDP accounting results.

Only the standard library is used so the background collector can import it
without Qt.  Rates/bytes are always kept separate from TCP fields; the UI
decides how to present the combined, clearly-marked value.
"""

import os
from typing import Any, Iterable

from .protocol import COVERAGE_FULL, COVERAGE_NONE, COVERAGE_PARTIAL
from .client import UdpPollResult

_VALID_COVERAGE = (COVERAGE_NONE, COVERAGE_PARTIAL, COVERAGE_FULL)


def config_enabled(value: Any) -> bool:
    """Interpret the ``udp_accounting`` setting (``"off"`` by default)."""
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("on", "true", "1", "yes", "enabled")


def apps_from_rows(rows: Iterable[dict], uid: int | None = None) -> list[dict]:
    """Collect ``(app_key, pids)`` for active processes of our own UID.

    Only rows with at least one socket are sent, so the service does not move
    unrelated processes into accounting cgroups.  The blocking helper's own
    cgroup is protected server-side.
    """
    merged: dict[str, list[int]] = {}
    order: list[str] = []
    for row in rows:
        if not row.get("active"):
            continue
        app_key = str(row.get("app_key") or "")
        if not app_key:
            continue
        try:
            pid = int(row.get("pid"))
        except (TypeError, ValueError):
            continue
        if pid <= 1:
            continue
        if row.get("conns", 0) <= 0:
            continue
        row_uid = row.get("uid")
        if uid is not None and row_uid is not None and int(row_uid) != int(uid):
            continue
        if app_key not in merged:
            merged[app_key] = []
            order.append(app_key)
        if pid not in merged[app_key]:
            merged[app_key].append(pid)
    return [
        {"app_key": key, "pids": sorted(merged[key])}
        for key in order
        if merged[key]
    ]


def apps_from_sample(
    sample,
    procs: dict,
    uid: int | None = None,
) -> tuple[list[dict], dict[str, dict]]:
    """Build accounting apps and local metadata from a traffic sample."""
    from ..collectors.net_conn import app_key_for, pid_cgroup

    if uid is None:
        try:
            uid = os.getuid()
        except AttributeError:
            uid = None
    merged: dict[str, list[int]] = {}
    meta: dict[str, dict] = {}
    order: list[str] = []
    counters = getattr(sample, "counters", {}) or {}
    for pid in sorted(getattr(sample, "active_pids", set()) or set()):
        net = counters.get(pid)
        proc = procs.get(pid)
        if proc is None:
            continue
        proc_uid = int(getattr(proc, "uid", -1) or -1)
        if uid is not None and proc_uid != int(uid):
            continue
        exe = getattr(proc, "exe", "") or ""
        cmdline = getattr(proc, "cmdline", "") or ""
        cgroup = pid_cgroup(pid) if proc is not None else ""
        app_key, display = app_key_for(exe, cgroup, cmdline)
        if not app_key:
            continue
        name = (
            net.name
            if net is not None and getattr(net, "name", "")
            else (getattr(proc, "name", "") or f"PID {pid}")
        )
        generic = {"", "bwrap", "flatpak", "flatpak-session-helper", "xdg-dbus-proxy"}
        if display and str(name).lower() in generic:
            name = display
        if app_key not in merged:
            merged[app_key] = []
            order.append(app_key)
            meta[app_key] = {"name": name or "", "exe": exe}
        else:
            if not meta[app_key].get("exe") and exe:
                meta[app_key]["exe"] = exe
            if not meta[app_key].get("name") and name:
                meta[app_key]["name"] = name
        if pid not in merged[app_key]:
            merged[app_key].append(pid)
    apps = [
        {"app_key": key, "pids": sorted(merged[key])}
        for key in order
        if merged[key]
    ]
    return apps, meta


def apply_poll_result(rows: list[dict], result: UdpPollResult | None) -> None:
    """Attach UDP rates, byte deltas and coverage to per-process rows.

    The service measures a whole application (one per-application cgroup), so
    the per-app numbers are attached to a single representative row per
    ``app_key``.  Every row of the application still receives the coverage
    marker.  This prevents double counting when rows are grouped or written to
    the usage database.
    """
    for row in rows:
        row.setdefault("udp_down_bps", 0.0)
        row.setdefault("udp_up_bps", 0.0)
        row.setdefault("udp_coverage", COVERAGE_NONE)
        row.setdefault("_udp_down_bytes", 0)
        row.setdefault("_udp_up_bytes", 0)
        row.setdefault("udp_rate_here", False)
        row["udp_down_bps"] = 0.0
        row["udp_up_bps"] = 0.0
        row["_udp_down_bytes"] = 0
        row["_udp_up_bytes"] = 0
        row["udp_coverage"] = COVERAGE_NONE
        row["udp_rate_here"] = False

    if result is None or not result.available:
        return

    apps = result.apps if isinstance(result.apps, dict) else {}
    groups: dict[str, list[dict]] = {}
    for row in rows:
        key = str(row.get("app_key") or "")
        if key:
            groups.setdefault(key, []).append(row)

    for key, group in groups.items():
        info = apps.get(key)
        coverage = COVERAGE_NONE
        if isinstance(info, dict):
            candidate = str(info.get("coverage") or COVERAGE_NONE)
            if candidate in _VALID_COVERAGE:
                coverage = candidate
        for row in group:
            row["udp_coverage"] = coverage
        if coverage == COVERAGE_NONE or not isinstance(info, dict):
            continue
        rep = max(
            group,
            key=lambda r: (
                bool(r.get("active")),
                float(r.get("down_bps", 0.0) or 0.0)
                + float(r.get("up_bps", 0.0) or 0.0),
            ),
        )
        rep["udp_down_bps"] = max(0.0, float(info.get("udp_down_bps", 0.0) or 0.0))
        rep["udp_up_bps"] = max(0.0, float(info.get("udp_up_bps", 0.0) or 0.0))
        rep["_udp_down_bytes"] = max(0, int(info.get("udp_down", 0) or 0))
        rep["_udp_up_bytes"] = max(0, int(info.get("udp_up", 0) or 0))
        # Only present the combined TCP+UDP speed when this application has at
        # least one UDP socket; pure-TCP applications must keep their TCP-only
        # presentation even though their cgroup is ready for future UDP.
        if any(int(r.get("udp_sockets", 0) or 0) > 0 for r in group):
            rep["udp_rate_here"] = True


def udp_rate_totals(result: UdpPollResult | None) -> tuple[float, float]:
    if result is None or not result.available:
        return 0.0, 0.0
    down = 0.0
    up = 0.0
    for info in (result.apps or {}).values():
        if not isinstance(info, dict):
            continue
        if str(info.get("coverage") or COVERAGE_NONE) == COVERAGE_NONE:
            continue
        down += max(0.0, float(info.get("udp_down_bps", 0.0) or 0.0))
        up += max(0.0, float(info.get("udp_up_bps", 0.0) or 0.0))
    return down, up
