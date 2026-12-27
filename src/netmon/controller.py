from __future__ import annotations

import os
import time
from datetime import datetime

from .accounting.client import UdpAccountant
from .accounting.integration import (
    apply_poll_result,
    apps_from_rows,
    config_enabled,
    udp_rate_totals,
)
from .collectors.net_conn import app_key_for, pid_cgroup
from .collectors.proc_scanner import ProcScanner
from .collectors.traffic import TrafficEngine
from .config import BlocklistStore, ConfigStore, TotalsStore, slugify
from .i18n import tr
from .models import BlockEntry
from .security.cache import SecurityStore
from .security.heuristics import SecurityEngine
from .usage import UsageStore


class Controller:
    """تنسيق بين ماسح العمليات، محرك الشبكة، الإعدادات وقائمة الحظر."""

    def __init__(self) -> None:
        self.scanner = ProcScanner()
        self.traffic = TrafficEngine()
        self.config = ConfigStore()
        self.blocklist = BlocklistStore()
        self.totals = TotalsStore()
        self.security = SecurityEngine()
        self.security_store = SecurityStore()
        self.usage = UsageStore(
            writer=not bool(self.config.get("background_collector", False))
        )
        self._last_totals_save = time.time()
        self._last_usage_prune = time.time()
        self._recent: dict[str, float] = {}
        self.session_down = 0
        self.session_up = 0
        self.last_error: str | None = None
        self.udp = UdpAccountant(
            enabled=config_enabled(self.config.get("udp_accounting", "off"))
        )
        self._sync_udp_cadence()
        self._prune_usage()

    def _sync_udp_cadence(self) -> None:
        try:
            refresh = int(self.config.get("refresh_ms", 30000)) / 1000.0
        except (TypeError, ValueError):
            refresh = 30.0
        self.udp.set_gap_seconds(max(30.0, refresh * 2.0 + 5.0))

    def _poll_udp(self, rows: list[dict], now_wall: float):
        if not self.udp.enabled:
            return None
        try:
            uid = os.getuid()
        except AttributeError:
            uid = None
        apps = apps_from_rows(rows, uid=uid)
        return self.udp.poll(apps, now=now_wall)

    def _prune_usage(self) -> None:
        if not self.usage.is_writer:
            return
        try:
            months = int(self.config.get("usage_retention_months", 24))
            days = int(self.config.get("usage_retention_days", 90))
        except (TypeError, ValueError):
            months, days = 24, 90
        self.usage.prune(months=months, days=days)

    # ---------- الرصد ----------
    def snapshot(self, include_idle: bool = False) -> tuple[list[dict], dict]:
        now_wall = time.time()
        procs = {p.pid: p for p in self.scanner.scan()}
        sample = self.traffic.poll()
        start_wall = now_wall - sample.dt if sample.dt > 0 else now_wall

        rows: list[dict] = []
        seen: set[int] = set()
        group_cgroups = bool(self.config.get("group_cgroups", True))
        recent_seconds = self._recent_seconds()

        for pid in sample.active_pids:
            p = procs.get(pid)
            nc = sample.counters.get(pid)
            name = nc.name if nc and nc.name else (p.name if p else f"PID {pid}")
            exe = p.exe if p else ""
            cmdline = p.cmdline if p else ""
            cgroup = pid_cgroup(pid) if p else ""
            app_key, app_display = app_key_for(exe, cgroup, cmdline)
            row = self._row(pid, name, exe, cmdline, p, nc, sample, active=True)
            self._decorate(row, app_key, app_display, cgroup, pid, group_cgroups)
            rows.append(row)
            seen.add(pid)

        # Always inspect idle processes so recently-active applications remain
        # visible for a short grace period even when show_idle is off.
        for pid, p in procs.items():
            if pid in seen:
                continue
            if p.uid < 1000 and not p.exe:
                continue
            cgroup = pid_cgroup(pid)
            app_key, app_display = app_key_for(p.exe, cgroup, p.cmdline)
            recent_key = self._recent_key(app_key, pid, group_cgroups)
            if not include_idle and not self._is_recent(recent_key, recent_seconds):
                continue
            row = self._row(pid, p.name, p.exe, p.cmdline, p, None, sample, active=False)
            self._decorate(row, app_key, app_display, cgroup, pid, group_cgroups)
            rows.append(row)

        # Optional UDP/QUIC accounting.  When disabled this never touches a
        # socket and the rest of snapshot() behaves exactly as before.
        keep_usage = bool(self.config.get("keep_usage", True))
        udp_result = self._poll_udp(rows, now_wall)
        if udp_result is not None:
            apply_poll_result(rows, udp_result)
            if keep_usage and udp_result.available and udp_result.period_scope:
                self.usage.record_period(
                    udp_result.period_scope,
                    udp_result.period_start,
                    udp_result.period_end,
                    "gap" if udp_result.gap else ("degraded" if udp_result.degraded else ""),
                )

        # Record usage/totals once per process row, before display grouping.
        for row in rows:
            down = int(row.pop("_down_bytes", 0))
            up = int(row.pop("_up_bytes", 0))
            udp_down = int(row.pop("_udp_down_bytes", 0) or 0)
            udp_up = int(row.pop("_udp_up_bytes", 0) or 0)
            exe = row.get("exe") or ""
            if down or up:
                if keep_usage and row.get("app_key"):
                    self.usage.add_interval(
                        row["app_key"],
                        row.get("name") or "",
                        exe,
                        down,
                        up,
                        start_wall,
                        now_wall,
                    )
                if exe:
                    self.totals.add(exe, down, up)
                self.session_down += down
                self.session_up += up
            if (
                (udp_down or udp_up)
                and keep_usage
                and row.get("app_key")
                and udp_result is not None
                and udp_result.available
            ):
                self.usage.add_interval(
                    row["app_key"],
                    row.get("name") or "",
                    exe,
                    0,
                    0,
                    udp_result.period_start,
                    udp_result.period_end,
                    udp_down=udp_down,
                    udp_up=udp_up,
                    udp_scope=udp_result.period_scope,
                )
            if exe:
                d, u = self.totals.get(exe)
                row["down_total"] = d
                row["up_total"] = u
                row["_exe_totals"] = {exe: (d, u)}
            else:
                row["down_total"] = 0
                row["up_total"] = 0
                row["_exe_totals"] = {}
            if row.get("active"):
                self._recent[row["recent_key"]] = now_wall

        # Keep recent-activity entries bounded.
        if recent_seconds > 0:
            cutoff = now_wall - max(60, recent_seconds * 2)
            for key, ts in list(self._recent.items()):
                if ts < cutoff:
                    del self._recent[key]
        else:
            self._recent.clear()

        if group_cgroups:
            rows = self._group_rows(rows)
        else:
            for row in rows:
                row["pids"] = [row["pid"]]
                row["process_count"] = 1

        if self.config.get("keep_totals", True):
            if time.time() - self._last_totals_save > 30:
                self.totals.save()
                self._last_totals_save = time.time()
        if time.time() - self._last_usage_prune > 86400:
            self._prune_usage()
            self._last_usage_prune = time.time()

        rows.sort(key=lambda r: (r["down_bps"] + r["up_bps"], r["cpu"]), reverse=True)

        security_report = {
            "findings": [],
            "counts": {"critical": 0, "high": 0, "medium": 0, "low": 0, "total": 0},
            "external_ips": [],
        }
        if bool(self.config.get("security_enabled", True)):
            try:
                spike_mbps = float(self.config.get("security_spike_mbps", 5.0))
            except (TypeError, ValueError):
                spike_mbps = 5.0
            try:
                spike_ratio = float(self.config.get("security_spike_ratio", 4.0))
            except (TypeError, ValueError):
                spike_ratio = 4.0
            try:
                retention = int(self.config.get("security_retention_minutes", 15)) * 60.0
            except (TypeError, ValueError):
                retention = 900.0
            security_report = self.security.analyze(
                rows,
                sample.sockets,
                path_check=bool(self.config.get("security_path_check", True)),
                mining_check=bool(self.config.get("security_mining_check", True)),
                upload_check=bool(self.config.get("security_upload_check", True)),
                spike_bps=max(0.1, spike_mbps) * 1024 * 1024,
                spike_ratio=max(1.0, spike_ratio),
                retention_seconds=max(60.0, retention),
            )
        else:
            security_report["external_ips"] = self.security.external_ips(
                rows, sample.sockets
            )

        total_down_bps = sum(r["down_bps"] for r in rows)
        total_up_bps = sum(r["up_bps"] for r in rows)
        udp_down_bps, udp_up_bps = udp_rate_totals(udp_result)
        month_key = datetime.now().strftime("%Y-%m")
        month_down, month_up = self.usage.month_totals(month_key)
        month_udp_down, month_udp_up = self.usage.month_udp_totals(month_key)
        month_scope = self.usage.month_scope(month_key)
        udp_unmeasured = int((sample.diagnostics or {}).get("udp_unmeasured", 0) or 0)
        udp_state = dict(self.udp.state())
        udp_state.update(
            {
                "down_bps": udp_down_bps,
                "up_bps": udp_up_bps,
                "period_scope": udp_result.period_scope if udp_result else None,
                "gap": bool(udp_result.gap) if udp_result else False,
                "degraded": bool(udp_result.degraded) if udp_result else False,
            }
        )
        diagnostics = dict(sample.diagnostics or {})
        diagnostics.update(
            {
                "udp_accounting_enabled": bool(udp_state.get("enabled")),
                "udp_accounting_available": bool(udp_state.get("available")),
                "udp_accounting_coverage": str(udp_state.get("coverage") or "none"),
                "udp_accounting_error": str(udp_state.get("error") or ""),
            }
        )
        summary = {
            "down_bps": total_down_bps,
            "up_bps": total_up_bps,
            "down_total": self.session_down,
            "up_total": self.session_up,
            "count": len(rows),
            "processes": sum(int(r.get("process_count", 1)) for r in rows),
            "active": sum(1 for r in rows if r["active"]),
            "source": self.traffic.describe(),
            "engine_ok": self.traffic.available,
            "error": sample.error,
            "blocked_count": len(self.blocklist.entries),
            "diagnostics": diagnostics,
            "udp_unmeasured": udp_unmeasured,
            "udp_down_bps": udp_down_bps,
            "udp_up_bps": udp_up_bps,
            "udp": udp_state,
            "month_key": month_key,
            "month_down": month_down,
            "month_up": month_up,
            "month_udp_down": month_udp_down,
            "month_udp_up": month_udp_up,
            "month_scope": month_scope,
            "grouped": group_cgroups,
            "security": security_report,
        }
        return rows, summary

    def _recent_seconds(self) -> int:
        try:
            return max(0, int(self.config.get("recent_seconds", 300)))
        except (TypeError, ValueError):
            return 300

    @staticmethod
    def _recent_key(app_key: str, pid: int, group_cgroups: bool) -> str:
        if group_cgroups and app_key.startswith(("flatpak:", "snap:", "appimage:")):
            return app_key
        return f"pid:{pid}"

    def _is_recent(self, key: str, seconds: int) -> bool:
        if seconds <= 0:
            return False
        last = self._recent.get(key)
        return last is not None and (time.time() - last) <= seconds

    @staticmethod
    def _decorate(
        row: dict,
        app_key: str,
        app_display: str,
        cgroup: str,
        pid: int,
        group_cgroups: bool,
    ) -> None:
        generic = {"", "bwrap", "flatpak", "flatpak-session-helper", "xdg-dbus-proxy"}
        if app_display and str(row.get("name") or "").lower() in generic:
            row["name"] = app_display
        row["app_key"] = app_key
        row["app_display"] = app_display
        row["cgroup"] = cgroup
        row["recent_key"] = Controller._recent_key(app_key, pid, group_cgroups)
        row["group_key"] = row["recent_key"]
        row["pids"] = [pid]
        row["process_count"] = 1

    def _row(self, pid, name, exe, cmdline, p, nc, sample, active: bool) -> dict:
        slug = slugify(exe) if exe else ""
        unmeasured = int(nc.unmeasured_udp) if nc else 0
        return {
            "pid": pid,
            "name": name,
            "exe": exe or "",
            "cmdline": cmdline or "",
            "uid": (p.uid if p else -1),
            "state": (p.state if p else "?"),
            "cpu": (p.cpu if p else 0.0),
            "rss": (p.rss if p else 0),
            "down_bps": float(getattr(sample, "down_bps", {}).get(pid, 0.0)),
            "up_bps": float(getattr(sample, "up_bps", {}).get(pid, 0.0)),
            "udp_down_bps": 0.0,
            "udp_up_bps": 0.0,
            "udp_coverage": "none",
            "down_total": 0,
            "up_total": 0,
            "conns": (nc.sockets if nc else 0),
            "tcp_sockets": (nc.tcp_sockets if nc else 0),
            "udp_sockets": (nc.udp_sockets if nc else 0),
            "udp_unmeasured": unmeasured,
            "has_unmeasured": bool(unmeasured),
            "blocked": bool(slug and self.blocklist.has(slug)),
            "active": active,
            "idle": not active,
            "_down_bytes": int(getattr(sample, "down_bytes", {}).get(pid, 0)),
            "_up_bytes": int(getattr(sample, "up_bytes", {}).get(pid, 0)),
            "_udp_down_bytes": 0,
            "_udp_up_bytes": 0,
            "_exe_totals": {},
        }

    def _group_rows(self, rows: list[dict]) -> list[dict]:
        grouped: dict[str, dict] = {}
        for row in rows:
            key = row.get("group_key") or f"pid:{row['pid']}"
            if not key.startswith(("flatpak:", "snap:", "appimage:")):
                grouped[f"pid:{row['pid']}"] = row
                continue
            current = grouped.get(key)
            if current is None:
                grouped[key] = row
                continue
            self._merge_row(current, row)
        return list(grouped.values())

    @staticmethod
    def _merge_row(target: dict, row: dict) -> None:
        target_pids = target.setdefault("pids", [target["pid"]])
        for pid in row.get("pids", [row["pid"]]):
            if pid not in target_pids:
                target_pids.append(pid)
        target["process_count"] = len(target_pids)
        previous_target_rate = target.get("down_bps", 0.0) + target.get("up_bps", 0.0)
        target["down_bps"] += row.get("down_bps", 0.0)
        target["up_bps"] += row.get("up_bps", 0.0)
        target["udp_down_bps"] = float(target.get("udp_down_bps", 0.0) or 0.0) + float(
            row.get("udp_down_bps", 0.0) or 0.0
        )
        target["udp_up_bps"] = float(target.get("udp_up_bps", 0.0) or 0.0) + float(
            row.get("udp_up_bps", 0.0) or 0.0
        )
        target["udp_rate_here"] = bool(
            target.get("udp_rate_here") or row.get("udp_rate_here")
        )
        target_coverage = str(target.get("udp_coverage") or "none")
        row_coverage = str(row.get("udp_coverage") or "none")
        if row_coverage != "none":
            if target_coverage == "none":
                target["udp_coverage"] = row_coverage
            elif row_coverage == "partial":
                target["udp_coverage"] = "partial"
        target["conns"] += int(row.get("conns", 0))
        target["tcp_sockets"] += int(row.get("tcp_sockets", 0))
        target["udp_sockets"] += int(row.get("udp_sockets", 0))
        target["udp_unmeasured"] += int(row.get("udp_unmeasured", 0))
        target["has_unmeasured"] = bool(
            target.get("has_unmeasured") or row.get("has_unmeasured")
        )
        target["active"] = bool(target.get("active") or row.get("active"))
        target["idle"] = not target["active"]
        target["blocked"] = bool(target.get("blocked") or row.get("blocked"))

        # Keep the busiest process as the representative row for blocking and
        # for the executable path shown in the table.
        row_rate = row.get("down_bps", 0.0) + row.get("up_bps", 0.0)
        if row_rate > previous_target_rate:
            for key in ("pid", "name", "exe", "cmdline", "uid", "state", "cpu", "rss"):
                if key in row:
                    target[key] = row[key]

        totals = target.setdefault("_exe_totals", {})
        totals.update(row.get("_exe_totals", {}))
        target["down_total"] = sum(value[0] for value in totals.values())
        target["up_total"] = sum(value[1] for value in totals.values())

    # ---------- الحظر ----------
    def block(self, exe: str, name: str = "") -> tuple[bool, str]:
        if not exe:
            return False, tr("error.no_exe")
        from .firewall.helper_client import HelperClient

        ok, err = HelperClient().block(exe, name)
        if ok:
            entry = BlockEntry(exe=exe, slug=slugify(exe), name=name or os.path.basename(exe), when=time.time())
            self.blocklist.add(entry)
        return ok, err

    def unblock(self, exe: str) -> tuple[bool, str]:
        if not exe:
            return False, tr("error.no_exe_short")
        from .firewall.helper_client import HelperClient

        ok, err = HelperClient().unblock(exe)
        if ok:
            self.blocklist.remove(slugify(exe))
        return ok, err

    def unblock_slug(self, slug: str) -> tuple[bool, str]:
        entry = self.blocklist.entries.get(slug)
        if not entry:
            return False, tr("error.not_in_blocklist")
        return self.unblock(entry.exe)

    def apply_blocklist(self) -> tuple[bool, str]:
        entries = [e.to_dict() for e in self.blocklist.list()]
        if not entries:
            return True, tr("action.blocklist_empty")
        from .firewall.helper_client import HelperClient

        return HelperClient().apply(entries)

    # ---------- حظر عناوين IP ----------
    def block_ip(self, ip: str, reason: str = "") -> tuple[bool, str]:
        if not ip:
            return False, tr("security.error.no_ip")
        from .firewall.helper_client import HelperClient

        ok, err = HelperClient().block_ip(ip)
        if ok:
            self.security_store.add_blocked_ip(ip, reason)
        return ok, err

    def unblock_ip(self, ip: str) -> tuple[bool, str]:
        if not ip:
            return False, tr("security.error.no_ip")
        from .firewall.helper_client import HelperClient

        ok, err = HelperClient().unblock_ip(ip)
        if ok:
            self.security_store.remove_blocked_ip(ip)
        return ok, err

    def clear_security_history(self) -> None:
        self.security.clear()

    # ---------- الإعدادات ----------
    def set_refresh_ms(self, ms: int) -> None:
        self.config.set("refresh_ms", int(ms))
        self._sync_udp_cadence()

    def set_udp_accounting(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self.config.set("udp_accounting", "on" if enabled else "off")
        self._sync_udp_cadence()
        self.udp.set_enabled(enabled)

    def reset_totals(self) -> None:
        self.totals.reset()
        self.session_down = self.session_up = 0
        self._last_totals_save = time.time()

    # ---------- الاستهلاك الشهري ----------
    def usage_months(self) -> list[str]:
        return self.usage.months()

    def usage_month(self, month: str) -> list[dict]:
        return self.usage.monthly(month)

    def usage_daily(self, month: str) -> list[dict]:
        return self.usage.daily(month)

    def usage_totals(self, month: str) -> tuple[int, int]:
        return self.usage.month_totals(month)

    def usage_udp_totals(self, month: str) -> tuple[int, int]:
        return self.usage.month_udp_totals(month)

    def usage_scope(self, month: str) -> str:
        return self.usage.month_scope(month)

    def reset_usage_month(self, month: str) -> None:
        self.usage.reset_month(month)

    def set_usage_writer(self, enabled: bool, timeout: float = 0.0) -> bool:
        """Hand the single usage writer role between the UI and collector."""
        if enabled:
            # The collector may have counted traffic since our last sample.
            # Start a new baseline so the first write after takeover does not
            # double-count the same bytes.
            if not self.usage.is_writer:
                self.traffic.reset_baseline()
            return self.usage.acquire_writer(timeout=timeout)
        self.usage.release_writer()
        return True

    def export_usage(self, path, month: str) -> int:
        return self.usage.export_csv(path, month)

    def shutdown(self) -> None:
        try:
            self.udp.close()
            self.totals.save()
            self.config.save()
            self.usage.close()
            self.security_store.close()
        except Exception:
            pass
