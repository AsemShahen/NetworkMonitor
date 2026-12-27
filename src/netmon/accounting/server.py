from __future__ import annotations

"""Privileged optional service for UDP/QUIC accounting.

The service is deliberately small and stdlib-only.  It owns two resources:

* an independent cgroup v2 tree ``/sys/fs/cgroup/network-monitor-accounting``
* an independent nftables table ``inet network_monitor_acct``

It never writes to any user directory.  Users talk to it over a Unix socket
and every request is authorised by the kernel-provided ``SO_PEERCRED`` UID.
"""

import argparse
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .protocol import (
    BLOCK_CGROUP_NAME,
    CGROUP_BASE_NAME,
    CGROUP_ROOT,
    CHAIN_IN,
    CHAIN_OUT,
    CHAINS,
    CLIENT_TTL_SECONDS,
    COVERAGE_FULL,
    COVERAGE_NONE,
    COVERAGE_PARTIAL,
    GAP_SECONDS,
    LAYER_L3,
    MAX_REQUEST_BYTES,
    NFT_FAMILY,
    NFT_TABLE,
    PROTOCOL_VERSION,
    SOCKET_ENV,
    SOCKET_PATH,
    AccountingUnavailable,
    cgroup_rel_path,
    comment_for,
    encode_message,
    normalize_apps,
    read_message,
    token_for,
    validate_client_id,
)

# ---------------------------------------------------------------------------
# cgroup v2 management
# ---------------------------------------------------------------------------


def _safe_relative(path: str) -> str:
    parts = [part for part in str(path or "").split("/") if part and part != "."]
    if any(part == ".." for part in parts):
        return ""
    return "/".join(parts)


def _read_int_file(path: Path) -> list[int]:
    try:
        text = path.read_text(encoding="ascii", errors="replace")
    except OSError:
        return []
    values: list[int] = []
    for token in text.split():
        try:
            values.append(int(token))
        except ValueError:
            continue
    return values


class CgroupManager:
    """Small wrapper around the cgroup v2 filesystem."""

    def __init__(self, root: str = CGROUP_ROOT, base_name: str = CGROUP_BASE_NAME) -> None:
        self.root = Path(root)
        self.base_name = base_name
        self.base = self.root / base_name

    def available(self) -> bool:
        return (self.root / "cgroup.controllers").is_file()

    def ensure_base(self) -> None:
        self.base.mkdir(exist_ok=True)

    def ensure_leaf(self, uid: int, token: str) -> Path:
        self.ensure_base()
        uid_dir = self.base / str(int(uid))
        uid_dir.mkdir(exist_ok=True)
        leaf = uid_dir / token
        leaf.mkdir(exist_ok=True)
        return leaf

    def _dir(self, rel_path: str) -> Path | None:
        rel = _safe_relative(rel_path)
        if not rel:
            return None
        candidate = self.root / rel
        try:
            base_resolved = self.base.resolve() if self.base.exists() else self.base
            resolved = candidate.resolve()
            if base_resolved != resolved and base_resolved not in resolved.parents:
                return None
        except OSError:
            return None
        return candidate

    def write_pid(self, pid: int, rel_path: str) -> tuple[bool, str]:
        """Move ``pid`` into the cgroup at ``rel_path`` (relative to root)."""
        rel = _safe_relative(rel_path)
        target_dir = (self.root / rel) if rel else self.root
        try:
            with open(target_dir / "cgroup.procs", "a", encoding="ascii") as f:
                f.write(str(int(pid)))
            return True, ""
        except OSError as exc:
            return False, str(exc)

    def read_pids(self, rel_path: str) -> list[int]:
        leaf = self._dir(rel_path)
        if leaf is None:
            return []
        return _read_int_file(leaf / "cgroup.procs")

    def remove_leaf(self, uid: int, token: str) -> bool:
        leaf = self.base / str(int(uid)) / token
        try:
            leaf.rmdir()
            return True
        except OSError:
            return False

    def remove_stale_leaf(self, leaf: Path) -> bool:
        """Remove a leaf directory left behind by a previous run.

        On a real cgroup v2 mount ``rmdir`` works once the leaf is empty.
        Subclasses used by tests may override this for regular filesystems.
        """
        try:
            leaf.rmdir()
            return True
        except OSError:
            return False

    def cleanup_empty(self, uid: int | None = None) -> None:
        if uid is not None:
            try:
                (self.base / str(int(uid))).rmdir()
            except OSError:
                pass
        try:
            self.base.rmdir()
        except OSError:
            pass

    def pid_cgroup(self, pid: int) -> str:
        try:
            text = Path(f"/proc/{int(pid)}/cgroup").read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            return ""
        for line in text.splitlines():
            if line.startswith("0::"):
                return line[3:].lstrip("/")
        return ""

    def stale_pids(self) -> list[tuple[str, int]]:
        """Return ``(cgroup_rel, pid)`` entries left over from a previous run."""
        result: list[tuple[str, int]] = []
        if not self.base.is_dir():
            return result
        try:
            leaves = list(self.base.glob("*/*"))
        except OSError:
            return result
        for leaf in leaves:
            if not leaf.is_dir():
                continue
            rel = f"{self.base_name}/{leaf.parent.name}/{leaf.name}"
            for pid in _read_int_file(leaf / "cgroup.procs"):
                result.append((rel, pid))
        return result


# ---------------------------------------------------------------------------
# nftables backend
# ---------------------------------------------------------------------------

# Non-root shells on Debian/Ubuntu/Fedora often omit /usr/sbin from PATH, while
# nft(8) lives in /usr/sbin (or /sbin).  Look there explicitly before giving up.
_NFT_CANDIDATES = ("/usr/sbin/nft", "/sbin/nft", "/usr/bin/nft", "/bin/nft")


def _find_nft() -> str | None:
    found = shutil.which("nft")
    if found:
        return found
    for candidate in _NFT_CANDIDATES:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


class NftBackend:
    """Thin nftables wrapper using ``nft -j`` for counter discovery."""

    def __init__(
        self,
        nft_path: str | None = None,
        table: str = NFT_TABLE,
        runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
    ) -> None:
        self.nft = nft_path if nft_path is not None else _find_nft()
        self.table = table
        self._runner = runner
        self.last_error: str | None = None

    def available(self) -> bool:
        return bool(self.nft) or self._runner is not None

    def _default_runner(self, args: list[str]) -> tuple[int, str, str]:
        cmd = [self.nft or "nft", *args]
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return -1, "", str(exc)
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()

    def _call(self, args: list[str]) -> tuple[int, str, str]:
        runner = self._runner or self._default_runner
        try:
            rc, out, err = runner(args)
        except Exception as exc:  # noqa: BLE001
            return -1, "", str(exc)
        return int(rc), str(out or ""), str(err or "")

    def ensure_table(self) -> tuple[bool, str]:
        if not self.available():
            return False, "nft tool is not installed"
        self._call(["add", "table", NFT_FAMILY, self.table])
        for chain, hook in ((CHAIN_OUT, "output"), (CHAIN_IN, "input")):
            self._call(
                [
                    "add", "chain", NFT_FAMILY, self.table, chain,
                    "{", "type", "filter", "hook", hook, "priority", "0",
                    ";", "policy", "accept", ";", "}",
                ]
            )
        rc, _out, err = self._call(["-j", "list", "table", NFT_FAMILY, self.table])
        if rc != 0:
            self.last_error = err or f"nft exited with code {rc}"
            return False, self.last_error
        return True, ""

    def add_rule(
        self,
        chain: str,
        level: int,
        cgroup_rel: str,
        comment: str,
    ) -> tuple[bool, str]:
        if chain not in CHAINS:
            return False, "invalid chain"
        iface = "oifname" if chain == CHAIN_OUT else "iifname"
        args = [
            "add", "rule", NFT_FAMILY, self.table, chain,
            "meta", "l4proto", "udp",
            iface, "!=", '"lo"',
            "socket", "cgroupv2", "level", str(int(level)), f'"{cgroup_rel}"',
            "counter", "comment", f'"{comment}"',
        ]
        rc, _out, err = self._call(args)
        if rc != 0:
            self.last_error = err or f"nft exited with code {rc}"
            return False, self.last_error
        return True, ""

    def delete_rule(self, chain: str, handle: int) -> tuple[bool, str]:
        if chain not in CHAINS or handle is None:
            return False, "invalid rule"
        rc, _out, err = self._call(
            [
                "delete", "rule", NFT_FAMILY, self.table, chain,
                "handle", str(int(handle)),
            ]
        )
        if rc != 0:
            self.last_error = err or f"nft exited with code {rc}"
            return False, self.last_error
        return True, ""

    def delete_table(self) -> None:
        if not self.available():
            return
        self._call(["delete", "table", NFT_FAMILY, self.table])

    def list_rules(self) -> tuple[list[dict] | None, str | None]:
        """Return all accounting rules or ``(None, error)`` when unavailable."""
        rc, out, err = self._call(["-j", "list", "table", NFT_FAMILY, self.table])
        if rc != 0:
            return None, err or f"nft exited with code {rc}"
        try:
            data = json.loads(out)
        except (TypeError, json.JSONDecodeError) as exc:
            return None, f"invalid nft JSON: {exc}"
        if not isinstance(data, dict):
            return None, "invalid nft JSON"
        rules: list[dict] = []
        for item in data.get("nftables") or []:
            if not isinstance(item, dict) or "rule" not in item:
                continue
            raw = item.get("rule")
            if not isinstance(raw, dict):
                continue
            if raw.get("table") != self.table:
                continue
            chain = str(raw.get("chain") or "")
            if chain not in CHAINS:
                continue
            packets = 0
            byte_count = 0
            for expr in raw.get("expr") or []:
                if isinstance(expr, dict) and "counter" in expr:
                    counter = expr.get("counter")
                    if isinstance(counter, dict):
                        try:
                            packets = int(counter.get("packets", 0) or 0)
                            byte_count = int(counter.get("bytes", 0) or 0)
                        except (TypeError, ValueError):
                            packets = byte_count = 0
            handle = raw.get("handle")
            try:
                handle_int = int(handle) if handle is not None else None
            except (TypeError, ValueError):
                handle_int = None
            rules.append(
                {
                    "chain": chain,
                    "handle": handle_int,
                    "comment": str(raw.get("comment") or ""),
                    "bytes": byte_count,
                    "packets": packets,
                }
            )
        return rules, None


# ---------------------------------------------------------------------------
# Service state
# ---------------------------------------------------------------------------


@dataclass
class AppAccount:
    app_key: str
    token: str
    cgroup_rel: str
    created_at: float
    handles: dict[str, int] = field(default_factory=dict)
    moved_pids: dict[int, str] = field(default_factory=dict)
    clean_pids: set[int] = field(default_factory=set)
    pids: list[int] = field(default_factory=list)
    rule_ok: bool = False
    last_error: str = ""


@dataclass
class ClientState:
    client_id: str
    apps_pids: dict[str, list[int]] = field(default_factory=dict)
    baselines: dict[str, dict[str, int]] = field(default_factory=dict)
    last_contact: float | None = None
    last_sample: float | None = None
    gap_seconds: float | None = None


@dataclass
class UidAccount:
    uid: int
    apps: dict[str, AppAccount] = field(default_factory=dict)
    clients: dict[str, ClientState] = field(default_factory=dict)


def _proc_uid(pid: int) -> int:
    try:
        with open(f"/proc/{int(pid)}/status", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("Uid:"):
                    parts = line.split()
                    if len(parts) > 1:
                        return int(parts[1])
    except (OSError, ValueError):
        pass
    return -1


def _overall_coverage(apps: dict[str, dict]) -> str:
    if not apps:
        return COVERAGE_NONE
    values = [str(info.get("coverage") or COVERAGE_NONE) for info in apps.values()]
    if all(value == COVERAGE_FULL for value in values):
        return COVERAGE_FULL
    if any(value in (COVERAGE_FULL, COVERAGE_PARTIAL) for value in values):
        return COVERAGE_PARTIAL
    return COVERAGE_NONE


class AccountingService:
    """Thread-safe request handler used by the Unix socket server."""

    def __init__(
        self,
        cgroups: CgroupManager | None = None,
        nft: NftBackend | None = None,
        gap_seconds: float = GAP_SECONDS,
        client_ttl: float = CLIENT_TTL_SECONDS,
        clock: Callable[[], float] = time.time,
        pid_uid_fn: Callable[[int], int] | None = None,
        pid_cgroup_fn: Callable[[int], str] | None = None,
    ) -> None:
        self.cgroups = cgroups or CgroupManager()
        self.nft = nft or NftBackend()
        self.gap_seconds = max(1.0, float(gap_seconds))
        self.client_ttl = max(self.gap_seconds, float(client_ttl))
        self.clock = clock
        self._pid_uid = pid_uid_fn or _proc_uid
        self._pid_cgroup = pid_cgroup_fn or self.cgroups.pid_cgroup
        self.lock = threading.RLock()
        self._states: dict[int, UidAccount] = {}
        self.last_error: str | None = None

    # ------------------------------------------------------------ capabilities
    def capabilities(self) -> dict:
        selinux = "disabled"
        enforce = Path("/sys/fs/selinux/enforce")
        if enforce.exists():
            try:
                selinux = "enforcing" if enforce.read_text().strip() == "1" else "permissive"
            except OSError:
                selinux = "unknown"
        return {
            "cgroup2": self.cgroups.available(),
            "nft": self.nft.available(),
            "nft_path": getattr(self.nft, "nft", None),
            "table": getattr(self.nft, "table", NFT_TABLE),
            "selinux": selinux,
            "layer": LAYER_L3,
            "protocol": PROTOCOL_VERSION,
        }

    def _unavailable_reason(self) -> str:
        if not self.cgroups.available():
            return "cgroup v2 is not available on this system"
        if not self.nft.available():
            return "nft tool is not installed"
        return ""

    def _get_rules(self) -> tuple[list[dict] | None, str | None]:
        rules, err = self.nft.list_rules()
        if rules is not None:
            return rules, None
        ok, table_err = self.nft.ensure_table()
        if not ok:
            return None, table_err or err or "could not create nftables table"
        rules, err = self.nft.list_rules()
        if rules is None:
            return None, err or "could not read nftables counters"
        return rules, None

    def _reset_table(self) -> None:
        self.nft.delete_table()
        self.nft.ensure_table()

    # ---------------------------------------------------------------- state
    def _state(self, uid: int) -> UidAccount:
        state = self._states.get(uid)
        if state is None:
            state = UidAccount(uid=uid)
            self._states[uid] = state
        return state

    @staticmethod
    def _client(state: UidAccount, client_id: str) -> ClientState:
        client = state.clients.get(client_id)
        if client is None:
            client = ClientState(client_id=client_id)
            state.clients[client_id] = client
        return client

    def _touch(
        self,
        client: ClientState,
        now: float,
        gap_seconds: float | None = None,
    ) -> bool:
        if gap_seconds is not None:
            client.gap_seconds = min(3600.0, max(5.0, float(gap_seconds)))
        threshold = client.gap_seconds or self.gap_seconds
        gap = False
        if client.last_contact is not None and now - client.last_contact > threshold:
            gap = True
        client.last_contact = now
        return gap

    def _prune_clients(self, state: UidAccount, now: float, keep: str) -> None:
        stale = [
            cid
            for cid, client in state.clients.items()
            if cid != keep
            and client.last_contact is not None
            and now - client.last_contact
            > max(self.client_ttl, (client.gap_seconds or self.gap_seconds) * 2.0)
        ]
        if not stale:
            return
        for cid in stale:
            state.clients.pop(cid, None)
        self._remove_unwanted_apps(state)

    def prune_idle(self, now: float | None = None) -> None:
        """Drop clients that stopped polling, even if no new request arrives.

        Called periodically by the socket loop so crashed GUI processes do not
        keep rules and moved PIDs alive forever.
        """
        now_value = float(self.clock() if now is None else now)
        with self.lock:
            changed = False
            for uid, state in list(self._states.items()):
                stale = [
                    cid
                    for cid, client in state.clients.items()
                    if client.last_contact is not None
                    and now_value - client.last_contact
                    > max(
                        self.client_ttl,
                        (client.gap_seconds or self.gap_seconds) * 2.0,
                    )
                ]
                if not stale:
                    continue
                changed = True
                for cid in stale:
                    state.clients.pop(cid, None)
                self._remove_unwanted_apps(state)
                if not state.clients and not state.apps:
                    self._states.pop(uid, None)
            if changed:
                self.cgroups.cleanup_empty()

    def _remove_unwanted_apps(self, state: UidAccount) -> None:
        wanted: set[str] = set()
        for client in state.clients.values():
            wanted.update(client.apps_pids)
        rules, _err = self.nft.list_rules()
        by_comment = self._index_rules(rules or [])
        for key in list(state.apps):
            if key not in wanted:
                self._remove_app(state, key, by_comment)
        if not state.apps:
            self.cgroups.cleanup_empty(state.uid)

    @staticmethod
    def _coverage(app: AppAccount | None, missing: bool = False) -> str:
        if app is None or missing or not app.rule_ok or not app.pids:
            return COVERAGE_NONE
        if all(pid in app.clean_pids for pid in app.pids):
            return COVERAGE_FULL
        return COVERAGE_PARTIAL

    @staticmethod
    def _rule_bytes(by_comment: dict[str, dict], uid: int, token: str, chain: str) -> int:
        rule = by_comment.get(comment_for(uid, token, chain))
        if not rule:
            return 0
        try:
            return int(rule.get("bytes", 0) or 0)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _index_rules(rules: list[dict]) -> dict[str, dict]:
        index: dict[str, dict] = {}
        for rule in rules or []:
            comment = str(rule.get("comment") or "")
            if comment:
                index[comment] = rule
        return index

    def _restore_pid(self, app: AppAccount, pid: int, original: str) -> None:
        if self._pid_cgroup(pid) != app.cgroup_rel:
            return
        destination = _safe_relative(original)
        if destination.startswith(CGROUP_BASE_NAME + "/") or destination.startswith(
            BLOCK_CGROUP_NAME + "/"
        ):
            destination = ""
        try:
            self.cgroups.write_pid(pid, destination)
        except Exception:  # noqa: BLE001
            pass

    def _remove_app(
        self,
        state: UidAccount,
        key: str,
        by_comment: dict[str, dict] | None = None,
    ) -> None:
        app = state.apps.pop(key, None)
        if app is None:
            return
        if by_comment is None:
            rules, _err = self.nft.list_rules()
            by_comment = self._index_rules(rules or [])
        for chain in CHAINS:
            rule = by_comment.get(comment_for(state.uid, app.token, chain))
            if rule and rule.get("handle") is not None:
                self.nft.delete_rule(chain, int(rule["handle"]))
        for pid, original in list(app.moved_pids.items()):
            self._restore_pid(app, pid, original)
        app.moved_pids.clear()
        try:
            uid = int(app.cgroup_rel.split("/")[-2])
        except (ValueError, IndexError):
            uid = state.uid
        self.cgroups.remove_leaf(uid, app.token)

    # ---------------------------------------------------------------- sample
    def _sample(
        self,
        state: UidAccount,
        client: ClientState,
        rules_before: list[dict],
        now: float,
        gap: bool,
    ) -> dict:
        uid = state.uid
        by_comment = self._index_rules(rules_before)
        if gap:
            for key in list(client.apps_pids):
                app = state.apps.get(key)
                if app is None:
                    continue
                client.baselines[key] = {
                    chain: self._rule_bytes(by_comment, uid, app.token, chain)
                    for chain in CHAINS
                }
            client.last_sample = now
            return {
                "t": now,
                "dt": 0.0,
                "since": now,
                "gap": True,
                "apps": {},
                "degraded": False,
                "layer": LAYER_L3,
            }

        previous = client.last_sample
        dt = max(0.0, now - previous) if previous is not None else 0.0
        since = previous if previous is not None else now
        apps_out: dict[str, dict] = {}
        degraded = False
        for key in list(client.apps_pids):
            app = state.apps.get(key)
            if app is None:
                continue
            bucket = client.baselines.setdefault(key, {})
            udp_down = 0
            udp_up = 0
            missing = False
            reset = False
            for chain in CHAINS:
                rule = by_comment.get(comment_for(uid, app.token, chain))
                if rule is None:
                    missing = True
                    bucket.pop(chain, None)
                    continue
                try:
                    current = int(rule.get("bytes", 0) or 0)
                except (TypeError, ValueError):
                    current = 0
                previous_bytes = bucket.get(chain)
                if previous_bytes is None:
                    delta = 0
                elif current >= previous_bytes:
                    delta = current - previous_bytes
                else:
                    delta = 0
                    reset = True
                bucket[chain] = current
                if chain == CHAIN_IN:
                    udp_down += delta
                else:
                    udp_up += delta
            if missing:
                client.baselines.pop(key, None)
            coverage = self._coverage(app, missing=missing)
            apps_out[key] = {
                "udp_down": udp_down,
                "udp_up": udp_up,
                "coverage": coverage,
                "missing_rule": missing,
            }
            degraded = degraded or missing or reset
        client.last_sample = now
        return {
            "t": now,
            "dt": dt,
            "since": since,
            "gap": False,
            "apps": apps_out,
            "degraded": degraded,
            "layer": LAYER_L3,
        }

    # ------------------------------------------------------------------ sync
    def _sync(
        self,
        state: UidAccount,
        client: ClientState,
        apps: list[dict],
        rules_before: list[dict],
        now: float,
        gap: bool,
    ) -> dict:
        uid = state.uid
        client.apps_pids = {item["app_key"]: list(item["pids"]) for item in apps}
        wanted_order: list[str] = []
        wanted_pids: dict[str, list[int]] = {}
        for cid, other in state.clients.items():
            for key, pids in other.apps_pids.items():
                if key not in wanted_pids:
                    wanted_order.append(key)
                    wanted_pids[key] = []
                wanted_pids[key].extend(pids)
        for key in wanted_pids:
            wanted_pids[key] = sorted(set(wanted_pids[key]))

        by_before = self._index_rules(rules_before)
        skipped_total = {"blocked": 0, "uid": 0, "other": 0, "move": 0, "missing": 0}
        app_skipped: dict[str, dict[str, int]] = {}

        for key in wanted_order:
            app = state.apps.get(key)
            if app is None:
                token = token_for(key)
                cgroup_rel = cgroup_rel_path(uid, token)
                app = AppAccount(
                    app_key=key,
                    token=token,
                    cgroup_rel=cgroup_rel,
                    created_at=now,
                )
                state.apps[key] = app
            try:
                self.cgroups.ensure_leaf(uid, app.token)
                app.last_error = ""
            except OSError as exc:
                app.last_error = str(exc)
            for chain in CHAINS:
                comment = comment_for(uid, app.token, chain)
                if comment in by_before:
                    continue
                ok, err = self.nft.add_rule(chain, 3, app.cgroup_rel, comment)
                if not ok:
                    app.last_error = err

        rules_after, err = self._get_rules()
        by_after = self._index_rules(rules_after or [])

        skipped = dict(skipped_total)
        for key in wanted_order:
            app = state.apps.get(key)
            if app is None:
                continue
            app.handles = {}
            rule_ok = True
            for chain in CHAINS:
                comment = comment_for(uid, app.token, chain)
                rule = by_after.get(comment)
                if rule is None:
                    rule_ok = False
                elif rule.get("handle") is not None:
                    app.handles[chain] = int(rule["handle"])
            app.rule_ok = rule_ok

            counts = {"blocked": 0, "uid": 0, "other": 0, "move": 0, "missing": 0}
            kept: list[int] = []
            union = wanted_pids.get(key, [])
            if not app.rule_ok:
                # Never move processes into an accounting cgroup when the
                # matching nftables rules could not be verified.  Restore any
                # PIDs moved earlier so an nftables failure cannot trap them.
                for pid, original in list(app.moved_pids.items()):
                    self._restore_pid(app, pid, original)
                app.moved_pids.clear()
                app.clean_pids.clear()
                app.pids = []
                counts["missing"] = len(union)
                app_skipped[key] = counts
                skipped["missing"] = skipped.get("missing", 0) + len(union)
                continue
            for pid in union:
                if self._pid_uid(pid) != uid:
                    counts["uid"] += 1
                    continue
                current = self._pid_cgroup(pid)
                if not current:
                    counts["missing"] += 1
                    continue
                if current == BLOCK_CGROUP_NAME or current.startswith(
                    BLOCK_CGROUP_NAME + "/"
                ):
                    # Never move a process out of the blocking helper's cgroup.
                    counts["blocked"] += 1
                    app.moved_pids.pop(pid, None)
                    app.clean_pids.discard(pid)
                    continue
                if current == app.cgroup_rel:
                    kept.append(pid)
                    if pid not in app.moved_pids:
                        app.clean_pids.add(pid)
                    continue
                if current.startswith(CGROUP_BASE_NAME + "/"):
                    counts["other"] += 1
                    app.moved_pids.pop(pid, None)
                    app.clean_pids.discard(pid)
                    continue
                ok, move_err = self.cgroups.write_pid(pid, app.cgroup_rel)
                if ok:
                    app.moved_pids[pid] = current
                    app.clean_pids.discard(pid)
                    kept.append(pid)
                else:
                    counts["move"] += 1
                    app.last_error = move_err

            kept_set = set(kept)
            for pid in list(app.moved_pids):
                if pid in kept_set:
                    continue
                if pid not in union:
                    self._restore_pid(app, pid, app.moved_pids[pid])
                app.moved_pids.pop(pid, None)
            app.clean_pids &= kept_set
            app.pids = kept
            app_skipped[key] = counts
            for name, value in counts.items():
                skipped[name] = skipped.get(name, 0) + value

        # Remove rules for applications that no client needs any more.
        for key in list(state.apps):
            if key not in wanted_pids:
                self._remove_app(state, key, by_after)

        # Initialise / reset this client's per-rule baselines.
        previous_keys = set(client.baselines)
        for key in client.apps_pids:
            app = state.apps.get(key)
            if app is None:
                continue
            bucket = client.baselines.setdefault(key, {})
            for chain in CHAINS:
                rule = by_after.get(comment_for(uid, app.token, chain))
                if rule is None:
                    bucket.pop(chain, None)
                    continue
                if gap or key not in previous_keys or chain not in bucket:
                    try:
                        bucket[chain] = int(rule.get("bytes", 0) or 0)
                    except (TypeError, ValueError):
                        bucket[chain] = 0
        for key in list(client.baselines):
            if key not in client.apps_pids:
                client.baselines.pop(key, None)

        apps_info: dict[str, dict] = {}
        for key in client.apps_pids:
            app = state.apps.get(key)
            if app is None:
                apps_info[key] = {
                    "coverage": COVERAGE_NONE,
                    "cgroup": "",
                    "pids": [],
                    "skipped": app_skipped.get(key, {}),
                    "layer": LAYER_L3,
                }
                continue
            apps_info[key] = {
                "coverage": self._coverage(app),
                "cgroup": app.cgroup_rel,
                "pids": list(app.pids),
                "skipped": app_skipped.get(key, {}),
                "error": app.last_error or "",
                "layer": LAYER_L3,
            }
        if not state.apps:
            self.cgroups.cleanup_empty(uid)
        return {
            "t": now,
            "gap": bool(gap),
            "apps": apps_info,
            "coverage": _overall_coverage(apps_info),
            "skipped": skipped,
            "layer": LAYER_L3,
        }

    # ------------------------------------------------------------- requests
    def status(self, uid: int) -> dict:
        caps = self.capabilities()
        reason = self._unavailable_reason()
        state = self._states.get(uid)
        return {
            "ok": True,
            "service": "network-monitor-accounting",
            "version": PROTOCOL_VERSION,
            "uid": uid,
            "available": not reason,
            "reason": reason,
            "clients": len(state.clients) if state else 0,
            "apps": len(state.apps) if state else 0,
            "layer": LAYER_L3,
            **caps,
        }

    def _unavailable(self, uid: int, now: float, reason: str, gap: bool = False) -> dict:
        return {
            "ok": True,
            "available": False,
            "uid": uid,
            "t": now,
            "gap": gap,
            "error": reason,
            "apps": {},
            "coverage": COVERAGE_NONE,
            "layer": LAYER_L3,
            "sample": {
                "t": now,
                "dt": 0.0,
                "since": now,
                "gap": gap,
                "apps": {},
                "degraded": False,
                "layer": LAYER_L3,
            },
            "sync": {
                "t": now,
                "gap": gap,
                "apps": {},
                "coverage": COVERAGE_NONE,
                "skipped": {},
                "layer": LAYER_L3,
            },
        }

    def _op_poll(
        self,
        state: UidAccount,
        client: ClientState,
        apps: list[dict],
        now: float,
        gap: bool,
    ) -> dict:
        reason = self._unavailable_reason()
        if reason:
            self.last_error = reason
            return self._unavailable(state.uid, now, reason, gap)
        rules_before, err = self._get_rules()
        if rules_before is None:
            self.last_error = err or "nftables is unavailable"
            return self._unavailable(state.uid, now, self.last_error, gap)
        sample = self._sample(state, client, rules_before, now, gap)
        sync = self._sync(state, client, apps, rules_before, now, gap)
        response = {
            "ok": True,
            "available": True,
            "uid": state.uid,
            "t": now,
            "gap": bool(gap or sample.get("gap") or sync.get("gap")),
            "error": None,
            "layer": LAYER_L3,
            "sample": sample,
            "sync": sync,
            "apps": sync["apps"],
            "coverage": sync["coverage"],
        }
        return response

    def handle_request(self, uid: int, request: dict) -> dict:
        if not isinstance(request, dict):
            return {"ok": False, "error": "request must be an object"}
        if isinstance(uid, bool) or not isinstance(uid, int) or uid < 0:
            return {"ok": False, "error": "invalid peer credentials"}
        op = str(request.get("op") or "")
        now = float(self.clock())
        try:
            with self.lock:
                if op == "ping":
                    return {
                        "ok": True,
                        "service": "network-monitor-accounting",
                        "version": PROTOCOL_VERSION,
                    }
                if op == "status":
                    return self.status(uid)
                if op == "release":
                    client_id = validate_client_id(request.get("client_id"))
                    if client_id is None:
                        return {"ok": False, "error": "invalid client id"}
                    state = self._states.get(uid)
                    removed = False
                    if state is not None and state.clients.pop(client_id, None) is not None:
                        removed = True
                        self._remove_unwanted_apps(state)
                    return {"ok": True, "released": removed, "t": now}
                if op not in ("sync", "sample", "poll"):
                    return {"ok": False, "error": "unknown operation"}
                client_id = validate_client_id(request.get("client_id"))
                if client_id is None:
                    return {"ok": False, "error": "invalid client id"}
                apps: list[dict] = []
                if op in ("sync", "poll"):
                    apps_raw = request.get("apps")
                    normalized, err = normalize_apps(apps_raw)
                    if normalized is None:
                        return {"ok": False, "error": err or "invalid applications"}
                    apps = normalized

                gap_override: float | None = None
                requested_gap = request.get("gap_seconds")
                if isinstance(requested_gap, (int, float)) and not isinstance(
                    requested_gap, bool
                ):
                    gap_override = float(requested_gap)
                state = self._state(uid)
                self._prune_clients(state, now, client_id)
                client = self._client(state, client_id)
                gap = self._touch(client, now, gap_override)

                if op == "poll":
                    return self._op_poll(state, client, apps, now, gap)

                if op == "sample":
                    reason = self._unavailable_reason()
                    if reason:
                        return self._unavailable(uid, now, reason, gap)
                    rules_before, err = self._get_rules()
                    if rules_before is None:
                        return self._unavailable(
                            uid, now, err or "nftables is unavailable", gap
                        )
                    sample = self._sample(state, client, rules_before, now, gap)
                    apps_cov = {
                        key: {"coverage": info["coverage"]}
                        for key, info in sample.get("apps", {}).items()
                    }
                    return {
                        "ok": True,
                        "available": True,
                        "uid": uid,
                        "t": now,
                        "gap": bool(sample.get("gap")),
                        "error": None,
                        "dt": sample["dt"],
                        "since": sample["since"],
                        "apps": sample["apps"],
                        "coverage": _overall_coverage(apps_cov),
                        "degraded": sample.get("degraded", False),
                        "layer": LAYER_L3,
                        "sample": sample,
                    }

                # op == "sync"
                reason = self._unavailable_reason()
                if reason:
                    return self._unavailable(uid, now, reason, gap)
                rules_before, err = self._get_rules()
                if rules_before is None:
                    return self._unavailable(
                        uid, now, err or "nftables is unavailable", gap
                    )
                sync = self._sync(state, client, apps, rules_before, now, gap)
                return {
                    "ok": True,
                    "available": True,
                    "uid": uid,
                    "t": now,
                    "gap": bool(sync.get("gap")),
                    "error": None,
                    "apps": sync["apps"],
                    "coverage": sync["coverage"],
                    "skipped": sync.get("skipped", {}),
                    "layer": LAYER_L3,
                    "sync": sync,
                }
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            return {"ok": False, "error": f"internal error: {exc}"}

    # -------------------------------------------------------------- cleanup
    def cleanup(self) -> None:
        with self.lock:
            for state in list(self._states.values()):
                rules, _err = self.nft.list_rules()
                by_comment = self._index_rules(rules or [])
                for key in list(state.apps):
                    self._remove_app(state, key, by_comment)
                self.cgroups.cleanup_empty(state.uid)
            self._states.clear()
            self.nft.delete_table()
        self.cgroups.cleanup_empty()

    def cleanup_stale(self) -> None:
        """Best-effort cleanup of leftovers from an unclean service shutdown."""
        with self.lock:
            for _rel, pid in self.cgroups.stale_pids():
                try:
                    self.cgroups.write_pid(pid, "")
                except Exception:  # noqa: BLE001
                    pass
            if self.cgroups.base.is_dir():
                for uid_dir in list(self.cgroups.base.iterdir()):
                    if not uid_dir.is_dir():
                        continue
                    for leaf in list(uid_dir.iterdir()):
                        if leaf.is_dir():
                            self.cgroups.remove_stale_leaf(leaf)
            self._reset_table()
            self.cgroups.cleanup_empty()


# ---------------------------------------------------------------------------
# Unix socket server
# ---------------------------------------------------------------------------


class AccountingServer:
    """Single-process Unix socket server enforcing SO_PEERCRED."""

    def __init__(
        self,
        service: AccountingService,
        socket_path: str | None = None,
    ) -> None:
        self.service = service
        self.socket_path = socket_path or os.environ.get(SOCKET_ENV) or SOCKET_PATH
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def bind(self) -> None:
        path = Path(self.socket_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() or path.is_socket():
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                probe.settimeout(0.2)
                probe.connect(self.socket_path)
            except OSError:
                try:
                    path.unlink()
                except OSError as exc:
                    raise AccountingUnavailable(f"cannot remove stale socket: {exc}") from exc
            else:
                raise AccountingUnavailable("another accounting service is already running")
            finally:
                probe.close()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.bind(self.socket_path)
        except OSError as exc:
            sock.close()
            raise AccountingUnavailable(f"cannot bind socket: {exc}") from exc
        sock.listen(16)
        sock.settimeout(0.5)
        try:
            os.chmod(self.socket_path, 0o666)
        except OSError:
            pass
        self._sock = sock

    @staticmethod
    def _peer_uid(conn: socket.socket) -> int:
        creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", creds)
        return int(uid)

    def handle_client(self, conn: socket.socket) -> None:
        try:
            with conn:
                conn.settimeout(2.0)
                try:
                    uid = self._peer_uid(conn)
                except OSError:
                    return
                try:
                    raw = read_message(conn, limit=MAX_REQUEST_BYTES)
                except (OSError, ValueError):
                    self._send(conn, {"ok": False, "error": "invalid request"})
                    return
                if not raw.strip():
                    return
                try:
                    request = json.loads(raw.decode("utf-8", "replace"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._send(conn, {"ok": False, "error": "invalid JSON"})
                    return
                response = self.service.handle_request(uid, request)
                self._send(conn, response)
        except OSError:
            pass

    @staticmethod
    def _send(conn: socket.socket, payload: dict) -> None:
        try:
            conn.sendall(encode_message(payload))
        except OSError:
            pass

    def serve_forever(self, stop: threading.Event | None = None) -> None:
        stop = stop or self._stop
        if self._sock is None:
            self.bind()
        assert self._sock is not None
        self._sock.settimeout(0.5)
        last_prune = time.time()
        try:
            while not stop.is_set():
                if time.time() - last_prune >= 30.0:
                    last_prune = time.time()
                    try:
                        self.service.prune_idle()
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    conn, _addr = self._sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    if stop.is_set():
                        break
                    continue
                thread = threading.Thread(
                    target=self.handle_client,
                    args=(conn,),
                    daemon=True,
                )
                thread.start()
                self._threads = [t for t in self._threads if t.is_alive()]
                self._threads.append(thread)
        finally:
            self.close()

    def close(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        try:
            Path(self.socket_path).unlink()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Network Monitor optional UDP/QUIC accounting service"
    )
    parser.add_argument("--socket", default=None, help="Unix socket path")
    parser.add_argument(
        "--cgroup-root",
        default=CGROUP_ROOT,
        help="cgroup v2 mount point (default: /sys/fs/cgroup)",
    )
    parser.add_argument("--nft", default=None, help="path to the nft binary")
    parser.add_argument(
        "--gap-seconds",
        type=float,
        default=GAP_SECONDS,
        help="client silence before counters are rebased (default: 30)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="print capability diagnostics as JSON and exit",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args, _unknown = parser.parse_known_args(argv)
    nft_path = args.nft
    if nft_path is None:
        nft_path = os.environ.get("NETWORK_MONITOR_NFT") or _find_nft()
    service = AccountingService(
        cgroups=CgroupManager(args.cgroup_root),
        nft=NftBackend(nft_path=nft_path),
        gap_seconds=args.gap_seconds,
    )
    if args.check:
        payload = service.status(int(os.geteuid()))
        payload.pop("uid", None)
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0 if payload.get("available") else 1
    if os.geteuid() != 0:
        sys.stderr.write(
            "network-monitor-accounting: must run as root (systemd service)\n"
        )
        return 1
    socket_path = args.socket or os.environ.get(SOCKET_ENV) or SOCKET_PATH
    server = AccountingServer(service, socket_path=socket_path)
    try:
        server.bind()
    except AccountingUnavailable as exc:
        sys.stderr.write(f"network-monitor-accounting: {exc}\n")
        return 1
    stop = threading.Event()

    def handle_signal(*_args) -> None:
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        try:
            signal.signal(sig, handle_signal)
        except (ValueError, OSError):
            pass
    try:
        service.cleanup_stale()
        server.serve_forever(stop)
    finally:
        server.close()
        service.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
