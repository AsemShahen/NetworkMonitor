"""Optional UDP/QUIC accounting through nftables counters and cgroup v2.

The application and its background collector stay TCP-only unless the user
explicitly enables the optional system service.  This package contains the
stdlib-only protocol, the privileged service and the unprivileged client.
All numbers produced here are IP-layer bytes (IPv4/IPv6 + UDP headers are
included), so they are reported separately from TCP sock_diag byte counters.
"""

from .protocol import (  # noqa: F401
    COVERAGE_FULL,
    COVERAGE_NONE,
    COVERAGE_PARTIAL,
    LAYER_L3,
    SCOPE_PARTIAL,
    SCOPE_TCP_ONLY,
    SCOPE_TCP_PLUS_UDP,
)

__all__ = [
    "COVERAGE_FULL",
    "COVERAGE_NONE",
    "COVERAGE_PARTIAL",
    "LAYER_L3",
    "SCOPE_PARTIAL",
    "SCOPE_TCP_ONLY",
    "SCOPE_TCP_PLUS_UDP",
]
