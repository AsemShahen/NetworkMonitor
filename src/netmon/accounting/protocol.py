from __future__ import annotations

"""Wire protocol and validation helpers shared by the service and client."""

import hashlib
import json
import os
import re
import socket
from typing import Any

PROTOCOL_VERSION = 1

SOCKET_PATH = "/run/network-monitor/accounting.sock"
SOCKET_ENV = "NETWORK_MONITOR_ACCOUNTING_SOCKET"
CGROUP_ROOT = "/sys/fs/cgroup"
CGROUP_BASE_NAME = "network-monitor-accounting"
BLOCK_CGROUP_NAME = "network-monitor"
NFT_TABLE = "network_monitor_acct"
NFT_FAMILY = "inet"
CHAIN_OUT = "output"
CHAIN_IN = "input"
CHAINS = (CHAIN_OUT, CHAIN_IN)

# Bytes are counted at the IP layer: IPv4/IPv6 and UDP headers are included.
LAYER_L3 = "l3"

GAP_SECONDS = 30.0
CLIENT_TTL_SECONDS = 600.0
MAX_REQUEST_BYTES = 1024 * 1024
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_APPS = 1024
MAX_PIDS_PER_APP = 512
MAX_PID = 4_194_304
MAX_APP_KEY_LENGTH = 512

COVERAGE_NONE = "none"
COVERAGE_PARTIAL = "partial"
COVERAGE_FULL = "full"

SCOPE_TCP_ONLY = "tcp_only"
SCOPE_PARTIAL = "partial"
SCOPE_TCP_PLUS_UDP = "tcp_plus_udp_l3"

_TOKEN_RE = re.compile(r"^[0-9a-f]{20}$")
_CLIENT_RE = re.compile(r"^[0-9a-f]{8,32}$")
_COMMENT_RE = re.compile(r"^nm-acct:(\d+):([0-9a-f]{20}):(output|input)$")


class AccountingUnavailable(RuntimeError):
    """Raised when the optional accounting service cannot be reached."""


def socket_path_from_env() -> str:
    return os.environ.get(SOCKET_ENV) or SOCKET_PATH


def token_for(app_key: str) -> str:
    """Opaque, path-safe identifier derived from the application key."""
    return hashlib.sha256(app_key.encode("utf-8", "replace")).hexdigest()[:20]


def cgroup_rel_path(uid: int, token: str) -> str:
    """Path relative to the cgroup v2 mount point."""
    return f"{CGROUP_BASE_NAME}/{int(uid)}/{token}"


def comment_for(uid: int, token: str, chain: str) -> str:
    return f"nm-acct:{int(uid)}:{token}:{chain}"


def parse_comment(comment: str) -> tuple[int, str, str] | None:
    match = _COMMENT_RE.match(str(comment or ""))
    if not match:
        return None
    return int(match.group(1)), match.group(2), match.group(3)


def validate_app_key(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    if not value or len(value) > MAX_APP_KEY_LENGTH:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return None
    return value


def validate_client_id(value: Any) -> str | None:
    if value is None or value == "":
        return "default"
    if not isinstance(value, str):
        return None
    if not _CLIENT_RE.match(value):
        return None
    return value


def _normalize_pid(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value <= 1 or value > MAX_PID:
        return None
    return value


def normalize_apps(raw: Any) -> tuple[list[dict] | None, str | None]:
    """Validate a client application list without trusting any path/name.

    The payload only carries the opaque application key and PIDs.  Names,
    executables and cgroup paths are never accepted from the client.
    """
    if raw is None:
        return [], None
    if not isinstance(raw, list):
        return None, "apps must be a list"
    if len(raw) > MAX_APPS:
        return None, "too many applications"
    merged: dict[str, list[int]] = {}
    order: list[str] = []
    for item in raw:
        if not isinstance(item, dict):
            return None, "each application must be an object"
        app_key = validate_app_key(item.get("app_key"))
        if app_key is None:
            return None, "invalid application key"
        pids_raw = item.get("pids")
        if not isinstance(pids_raw, list) or len(pids_raw) > MAX_PIDS_PER_APP:
            return None, "invalid pid list"
        if app_key not in merged:
            merged[app_key] = []
            order.append(app_key)
        seen = set(merged[app_key])
        for value in pids_raw:
            pid = _normalize_pid(value)
            if pid is None:
                return None, "invalid pid"
            if pid not in seen:
                seen.add(pid)
                merged[app_key].append(pid)
    return (
        [{"app_key": key, "pids": sorted(merged[key])} for key in order],
        None,
    )


def encode_message(payload: dict) -> bytes:
    return (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        + b"\n"
    )


def read_message(sock: socket.socket, limit: int = MAX_REQUEST_BYTES) -> bytes:
    """Read one newline-terminated JSON message, enforcing a hard size limit."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = sock.recv(65536)
        if not chunk:
            break
        newline = chunk.find(b"\n")
        if newline >= 0:
            chunk = chunk[: newline + 1]
        total += len(chunk)
        if total > limit:
            raise ValueError("message too large")
        chunks.append(chunk)
        if newline >= 0:
            break
    return b"".join(chunks)


def request_socket(
    request: dict,
    socket_path: str | None = None,
    timeout: float = 3.0,
) -> dict:
    """Send one request to the optional service and return its JSON response."""
    path = socket_path or socket_path_from_env()
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        try:
            sock.connect(path)
        except OSError as exc:
            raise AccountingUnavailable(str(exc)) from exc
        sock.sendall(encode_message(request))
        try:
            raw = read_message(sock, limit=MAX_RESPONSE_BYTES)
        except (OSError, ValueError) as exc:
            raise AccountingUnavailable(str(exc)) from exc
    finally:
        try:
            sock.close()
        except OSError:
            pass
    if not raw.strip():
        raise AccountingUnavailable("empty response")
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AccountingUnavailable("invalid response") from exc
    if not isinstance(data, dict):
        raise AccountingUnavailable("unexpected response")
    return data
