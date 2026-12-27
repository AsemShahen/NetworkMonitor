from __future__ import annotations

import os
import re
import time

from .i18n import tr


def fmt_rate(bps: float, unit_auto: bool = True) -> str:
    """تحويل سرعة بالبايت/ثانية إلى نص مقروء (B/s, KB/s, MB/s, GB/s)."""
    try:
        v = max(0.0, float(bps))
    except (TypeError, ValueError):
        return "—"
    if v < 1024:
        return f"{v:0.0f} B/s"
    if v < 1024 ** 2:
        return f"{v / 1024:0.1f} KB/s"
    if v < 1024 ** 3:
        return f"{v / 1024 ** 2:0.2f} MB/s"
    return f"{v / 1024 ** 3:0.2f} GB/s"


TCP_ONLY_MARKER = "*"


def speed_text(row: dict, key: str) -> str:
    """Format a live speed row without presenting unmeasured UDP as zero.

    * With a verified optional UDP accounting coverage (``full``/``partial``)
      the cell shows TCP plus UDP/QUIC at the IP layer, tagged with a short
      marker so headers-included bytes are never confused with TCP payload
      counters.  Partial coverage is explicitly labelled.
    * Without UDP accounting, a pure-UDP application has no measured speed
      at all and shows "speed unavailable"; a mixed TCP+UDP application shows
      its measured TCP speed marked with ``*``.
    """
    coverage = str(row.get("udp_coverage") or "none")
    if coverage in ("full", "partial") and row.get("udp_rate_here"):
        udp_key = "udp_down_bps" if key == "down_bps" else "udp_up_bps"
        total = float(row.get(key, 0.0) or 0.0) + float(row.get(udp_key, 0.0) or 0.0)
        marker = tr(
            "speed.udp_full_marker"
            if coverage == "full"
            else "speed.udp_partial_marker"
        )
        return f"{fmt_rate(total)} {marker}"
    if row.get("has_unmeasured") and not row.get("tcp_sockets"):
        return tr("status.speed_unavailable")
    text = fmt_rate(row.get(key, 0))
    if row.get("has_unmeasured"):
        return f"{text} {TCP_ONLY_MARKER}"
    return text


def fmt_bytes(n: int | float) -> str:
    """تحويل حجم بالبايت إلى نص مقروء."""
    try:
        v = max(0.0, float(n))
    except (TypeError, ValueError):
        return "—"
    if v < 1024:
        return f"{v:0.0f} B"
    if v < 1024 ** 2:
        return f"{v / 1024:0.1f} KB"
    if v < 1024 ** 3:
        return f"{v / 1024 ** 2:0.1f} MB"
    return f"{v / 1024 ** 3:0.2f} GB"


def fmt_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return tr("duration.hm", h=h, m=m)
    if m:
        return tr("duration.ms", m=m, s=s)
    return tr("duration.s", s=s)


def fmt_time(ts: float) -> str:
    try:
        return time.strftime("%H:%M:%S", time.localtime(ts))
    except Exception:
        return "—"


def short_path(path: str, max_len: int = 64) -> str:
    if not path:
        return ""
    if len(path) <= max_len:
        return path
    return "…" + path[-(max_len - 1):]


KNOWN_NAMES = {
    "waterfox": "Waterfox",
    "librewolf": "LibreWolf",
    "firefox": "Firefox",
    "google-chrome": "Google Chrome",
    "chromium": "Chromium",
    "chrome": "Chrome",
    "opera": "Opera",
    "brave": "Brave",
    "thunderbird": "Thunderbird",
    "telegram": "Telegram",
    "discord": "Discord",
    "spotify": "Spotify",
    "steam": "Steam",
    "lm-studio": "LM Studio",
    "lmstudio": "LM Studio",
    "networkmanager": "NetworkManager",
    "apt": "APT",
    "dnf": "DNF",
    "pacman": "Pacman",
    "curl": "curl",
    "wget": "wget",
    "ssh": "SSH",
}


def pretty_name(comm: str, exe: str, cmdline: str = "") -> str:
    """اسم عرض واضح للعملية مع مطابقة كلمات كاملة لتفادي الالتباس."""
    base = os.path.basename(exe) if exe else ""
    haystacks = [comm or "", base, cmdline or ""]
    lowered = [h.lower() for h in haystacks]
    for key in sorted(KNOWN_NAMES, key=len, reverse=True):
        pattern = re.compile(r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])")
        if any(pattern.search(h) for h in lowered):
            return KNOWN_NAMES[key]
    return comm or base or "—"
