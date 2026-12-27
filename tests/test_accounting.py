from __future__ import annotations

import csv
import json
import os
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from netmon.accounting.client import (
    AccountingClient,
    UdpAccountant,
    build_poll_result,
)
from netmon.accounting.integration import (
    apply_poll_result,
    apps_from_rows,
    config_enabled,
    udp_rate_totals,
)
from netmon.accounting.protocol import (
    COVERAGE_FULL,
    COVERAGE_NONE,
    COVERAGE_PARTIAL,
    LAYER_L3,
    MAX_REQUEST_BYTES,
    SCOPE_PARTIAL,
    SCOPE_TCP_ONLY,
    SCOPE_TCP_PLUS_UDP,
    AccountingUnavailable,
    cgroup_rel_path,
    comment_for,
    encode_message,
    normalize_apps,
    parse_comment,
    read_message,
    request_socket,
    token_for,
    validate_client_id,
)
from netmon.accounting.server import (
    AccountingServer,
    AccountingService,
    CgroupManager,
    NftBackend,
)
from netmon.collector import Collector
from netmon.collectors.traffic import NetCounters, SampleResult
from netmon.config import ConfigStore
from netmon.models import ProcInfo
from netmon.usage import (
    USAGE_MEASURED_SCOPE,
    USAGE_SCOPE_PARTIAL,
    USAGE_SCOPE_TCP_PLUS_UDP_L3,
    UsageStore,
)


class FakeCgroups(CgroupManager):
    """CgroupManager writing to a temporary directory with a PID map."""

    def __init__(self, root) -> None:
        super().__init__(str(root))
        self.mapping: dict[int, str] = {}
        (Path(root) / "cgroup.controllers").write_text(
            "cpu io memory pids\n", encoding="ascii"
        )

    def place(self, pid: int, rel: str) -> None:
        rel = rel.strip("/")
        if rel:
            (self.root / rel).mkdir(parents=True, exist_ok=True)
        (self.root / rel / "cgroup.procs").touch(exist_ok=True)
        self.mapping[pid] = rel

    def pid_cgroup(self, pid: int) -> str:
        return self.mapping.get(int(pid), "")

    def write_pid(self, pid: int, rel_path: str) -> tuple[bool, str]:
        rel = (rel_path or "").strip("/")
        if rel:
            (self.root / rel).mkdir(parents=True, exist_ok=True)
        ok, err = super().write_pid(pid, rel)
        if ok:
            self.mapping[int(pid)] = rel
        return ok, err

    def remove_leaf(self, uid: int, token: str) -> bool:
        leaf = self.base / str(int(uid)) / token
        try:
            (leaf / "cgroup.procs").unlink()
        except OSError:
            pass
        return super().remove_leaf(uid, token)

    def remove_stale_leaf(self, leaf: Path) -> bool:
        try:
            (leaf / "cgroup.procs").unlink()
        except OSError:
            pass
        return super().remove_stale_leaf(leaf)


class FakeNft:
    """In-memory nftables counter backend for service tests."""

    def __init__(self) -> None:
        self.nft = "/usr/sbin/nft"
        self.table = "network_monitor_acct"
        self.table_exists = False
        self.rules: list[dict] = []
        self._next_handle = 1
        self.last_error = None

    def available(self) -> bool:
        return True

    def ensure_table(self) -> tuple[bool, str]:
        self.table_exists = True
        return True, ""

    def add_rule(
        self, chain: str, level: int, cgroup_rel: str, comment: str
    ) -> tuple[bool, str]:
        if not self.table_exists:
            return False, "no table"
        self.rules.append(
            {
                "chain": chain,
                "handle": self._next_handle,
                "comment": comment,
                "bytes": 0,
                "packets": 0,
                "level": level,
                "cgroup": cgroup_rel,
            }
        )
        self._next_handle += 1
        return True, ""

    def delete_rule(self, chain: str, handle: int) -> tuple[bool, str]:
        before = len(self.rules)
        self.rules = [
            r
            for r in self.rules
            if not (r["chain"] == chain and int(r["handle"]) == int(handle))
        ]
        return len(self.rules) != before, ""

    def delete_table(self) -> None:
        self.table_exists = False
        self.rules = []
        self._next_handle = 1

    def list_rules(self) -> tuple[list[dict] | None, str | None]:
        if not self.table_exists:
            return None, "No such file or directory"
        return [dict(rule) for rule in self.rules], None

    def set_bytes(self, comment: str, value: int) -> None:
        for rule in self.rules:
            if rule["comment"] == comment:
                rule["bytes"] = int(value)


class AccountingProtocolTests(unittest.TestCase):
    def test_tokens_and_comments_are_opaque_and_parseable(self) -> None:
        token = token_for("exe:/usr/bin/firefox")
        self.assertEqual(len(token), 20)
        self.assertEqual(token, token_for("exe:/usr/bin/firefox"))
        self.assertNotEqual(token, token_for("exe:/usr/bin/chrome"))
        self.assertRegex(token, r"^[0-9a-f]{20}$")
        self.assertEqual(
            cgroup_rel_path(1000, token),
            f"network-monitor-accounting/1000/{token}",
        )
        comment = comment_for(1000, token, "output")
        self.assertEqual(comment, f"nm-acct:1000:{token}:output")
        self.assertEqual(parse_comment(comment), (1000, token, "output"))
        self.assertIsNone(parse_comment("bad comment"))
        self.assertIsNone(parse_comment("nm-acct:1000:short:output"))

    def test_normalize_apps_merges_sorts_and_rejects_invalid(self) -> None:
        apps, err = normalize_apps(
            [
                {"app_key": "exe:/app", "pids": [30, 20, 30]},
                {"app_key": "exe:/app", "pids": [10]},
                {"app_key": "flatpak:org.example.App", "pids": [40]},
            ]
        )
        self.assertIsNone(err)
        self.assertEqual(
            apps,
            [
                {"app_key": "exe:/app", "pids": [10, 20, 30]},
                {"app_key": "flatpak:org.example.App", "pids": [40]},
            ],
        )
        self.assertEqual(normalize_apps(None), ([], None))
        for bad in (
            "not-a-list",
            [{"app_key": "", "pids": [10]}],
            [{"app_key": "x", "pids": [1]}],
            [{"app_key": "x", "pids": [True]}],
            [{"app_key": "x", "pids": ["10"]}],
            [{"app_key": "x\ny", "pids": [10]}],
            [{"app_key": "x", "pids": None}],
        ):
            normalized, error = normalize_apps(bad)
            self.assertIsNone(normalized, bad)
            self.assertIsNotNone(error)

    def test_client_id_validation(self) -> None:
        self.assertEqual(validate_client_id(None), "default")
        self.assertEqual(validate_client_id(""), "default")
        self.assertEqual(validate_client_id("abcd1234"), "abcd1234")
        self.assertEqual(validate_client_id("0123456789abcdef0123456789abcdef"), "0123456789abcdef0123456789abcdef")
        self.assertIsNone(validate_client_id("short"))
        self.assertIsNone(validate_client_id("ABCD1234"))
        self.assertIsNone(validate_client_id("../../etc"))
        self.assertIsNone(validate_client_id(1234))

    def test_read_message_enforces_size_limit(self) -> None:
        left, right = socket.socketpair()
        try:
            right.sendall(b"x" * 200 + b"\n")
            self.assertEqual(len(encode_message({"a": 1})), len(b'{"a":1}\n'))
            with self.assertRaises(ValueError):
                read_message(left, limit=50)
        finally:
            left.close()
            right.close()

    def test_request_socket_returns_error_when_unavailable(self) -> None:
        with self.assertRaises(AccountingUnavailable):
            request_socket(
                {"op": "ping"},
                socket_path="/tmp/network-monitor-does-not-exist.sock",
                timeout=0.5,
            )


class NftBackendTests(unittest.TestCase):
    def test_list_rules_parses_json_counters_and_comment(self) -> None:
        payload = {
            "nftables": [
                {"metainfo": {"version": "1.0.9"}},
                {"table": {"family": "inet", "name": "network_monitor_acct"}},
                {
                    "rule": {
                        "family": "inet",
                        "table": "network_monitor_acct",
                        "chain": "output",
                        "handle": 7,
                        "comment": "nm-acct:1000:0123456789abcdef0123:output",
                        "expr": [
                            {"meta": {"key": "l4proto", "protocol": "udp"}},
                            {"counter": {"packets": 3, "bytes": 1500}},
                        ],
                    }
                },
                {
                    "rule": {
                        "family": "inet",
                        "table": "other_table",
                        "chain": "output",
                        "handle": 9,
                        "expr": [{"counter": {"packets": 1, "bytes": 99}}],
                    }
                },
            ]
        }

        def runner(args):
            if args[:3] == ["-j", "list", "table"]:
                return 0, json.dumps(payload), ""
            return 0, "", ""

        backend = NftBackend(runner=runner)
        rules, err = backend.list_rules()
        self.assertIsNone(err)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["chain"], "output")
        self.assertEqual(rules[0]["handle"], 7)
        self.assertEqual(rules[0]["bytes"], 1500)
        self.assertEqual(rules[0]["packets"], 3)
        self.assertEqual(
            rules[0]["comment"], "nm-acct:1000:0123456789abcdef0123:output"
        )

    def test_add_rule_uses_udp_cgroupv2_level3_and_lo_exclusion(self) -> None:
        calls: list[list[str]] = []

        def runner(args):
            calls.append(args)
            return 0, "", ""

        backend = NftBackend(runner=runner)
        ok, err = backend.add_rule(
            "output", 3, "network-monitor-accounting/1000/token", "nm-acct:1000:token:output"
        )
        self.assertTrue(ok, err)
        args = calls[0]
        joined = " ".join(args)
        self.assertIn("add rule inet network_monitor_acct output", joined)
        self.assertIn("meta l4proto udp", joined)
        self.assertIn("oifname != \"lo\"", joined)
        self.assertIn("socket cgroupv2 level 3", joined)
        self.assertIn("network-monitor-accounting/1000/token", joined)
        self.assertIn("counter", joined)
        self.assertIn("comment", joined)

    def test_invalid_json_is_reported(self) -> None:
        backend = NftBackend(runner=lambda args: (0, "not-json", ""))
        rules, err = backend.list_rules()
        self.assertIsNone(rules)
        self.assertIn("invalid nft JSON", err)

    def test_nft_lookup_falls_back_to_sbin_when_path_omits_it(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "nft"
            exe.write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
            exe.chmod(0o755)
            with mock.patch("netmon.accounting.server.shutil.which", return_value=None), mock.patch(
                "netmon.accounting.server._NFT_CANDIDATES", (str(exe),)
            ):
                backend = NftBackend()
                self.assertEqual(backend.nft, str(exe))
                self.assertTrue(backend.available())

    def test_missing_nft_binary_without_runner_is_unavailable(self) -> None:
        with mock.patch("netmon.accounting.server._find_nft", return_value=None):
            backend = NftBackend(nft_path=None)
            self.assertFalse(backend.available())
            with_runner = NftBackend(nft_path=None, runner=lambda args: (0, "", ""))
            self.assertTrue(with_runner.available())


class AccountingServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cgroups = FakeCgroups(self.root)
        self.nft = FakeNft()
        self.now = [1000.0]
        self.uid = 1000
        self.app = "exe:/usr/bin/app"
        self.cgroups.place(123, "session/app")
        self.service = AccountingService(
            cgroups=self.cgroups,
            nft=self.nft,
            gap_seconds=30.0,
            clock=lambda: self.now[0],
            pid_uid_fn=lambda pid: self.uid,
            pid_cgroup_fn=self.cgroups.pid_cgroup,
        )

    def tearDown(self) -> None:
        try:
            self.service.cleanup()
        except Exception:
            pass
        self.tmp.cleanup()

    def _poll(self, apps=None, client_id="abcd1234"):
        if apps is None:
            apps = [{"app_key": self.app, "pids": [123]}]
        return self.service.handle_request(
            self.uid,
            {"op": "poll", "client_id": client_id, "apps": apps},
        )

    def test_poll_moves_pid_sets_partial_coverage_and_counts_bytes(self) -> None:
        first = self._poll()
        self.assertTrue(first["ok"])
        self.assertTrue(first["available"])
        info = first["sync"]["apps"][self.app]
        self.assertEqual(info["coverage"], COVERAGE_PARTIAL)
        self.assertEqual(info["pids"], [123])
        self.assertTrue(info["cgroup"].startswith("network-monitor-accounting/1000/"))
        self.assertEqual(self.cgroups.mapping[123], info["cgroup"])
        self.assertEqual(len(self.nft.rules), 2)
        self.assertEqual(
            {rule["chain"] for rule in self.nft.rules}, {"output", "input"}
        )

        token = token_for(self.app)
        self.nft.set_bytes(comment_for(self.uid, token, "input"), 600)
        self.nft.set_bytes(comment_for(self.uid, token, "output"), 300)
        self.now[0] = 1010.0
        second = self._poll()
        sample = second["sample"]
        self.assertEqual(sample["dt"], 10.0)
        self.assertEqual(sample["since"], 1000.0)
        self.assertFalse(sample["gap"])
        apps = sample["apps"][self.app]
        self.assertEqual(apps["udp_down"], 600)
        self.assertEqual(apps["udp_up"], 300)
        self.assertEqual(apps["coverage"], COVERAGE_PARTIAL)
        self.assertFalse(apps["degraded"] if "degraded" in apps else False)

        # Only new bytes are counted on the next sample.
        self.now[0] = 1020.0
        third = self._poll()
        self.assertEqual(third["sample"]["apps"][self.app]["udp_down"], 0)
        self.assertEqual(third["sample"]["apps"][self.app]["udp_up"], 0)

    def test_gap_rebases_baselines_and_returns_no_attributed_bytes(self) -> None:
        self._poll()
        token = token_for(self.app)
        self.nft.set_bytes(comment_for(self.uid, token, "input"), 500)
        self.now[0] = 1010.0
        self._poll()
        # During the silence more bytes were counted; they must not be
        # attributed as if they belonged to the previous measured interval.
        self.nft.set_bytes(comment_for(self.uid, token, "input"), 9000)
        self.now[0] = 1100.0
        gap = self._poll()
        self.assertTrue(gap["gap"])
        self.assertTrue(gap["sample"]["gap"])
        self.assertEqual(gap["sample"]["apps"], {})
        self.assertEqual(self.cgroups.mapping[123].split("/")[0], "network-monitor-accounting")
        self.now[0] = 1110.0
        after = self._poll()
        self.assertFalse(after["gap"])
        self.assertEqual(after["sample"]["apps"][self.app]["udp_down"], 0)
        self.nft.set_bytes(comment_for(self.uid, token, "input"), 9500)
        self.now[0] = 1120.0
        counted = self._poll()
        self.assertEqual(counted["sample"]["apps"][self.app]["udp_down"], 500)

    def test_blocked_cgroup_pids_are_never_moved(self) -> None:
        self.cgroups.place(456, "network-monitor/firefox")
        response = self._poll(
            [{"app_key": "exe:/usr/bin/firefox", "pids": [456]}]
        )
        info = response["sync"]["apps"]["exe:/usr/bin/firefox"]
        self.assertEqual(info["coverage"], COVERAGE_NONE)
        self.assertEqual(info["pids"], [])
        self.assertEqual(info["skipped"]["blocked"], 1)
        self.assertEqual(self.cgroups.mapping[456], "network-monitor/firefox")

    def test_foreign_uid_and_other_accounting_tree_are_skipped(self) -> None:
        self.cgroups.place(789, "session/other")
        self.cgroups.place(790, "network-monitor-accounting/2000/abcdef0123456789abcd")
        self.service._pid_uid = lambda pid: 2000 if pid == 789 else self.uid
        response = self._poll(
            [
                {
                    "app_key": self.app,
                    "pids": [789, 790],
                }
            ]
        )
        info = response["sync"]["apps"][self.app]
        self.assertEqual(info["skipped"]["uid"], 1)
        self.assertEqual(info["skipped"]["other"], 1)
        self.assertEqual(info["pids"], [])
        self.assertEqual(info["coverage"], COVERAGE_NONE)
        self.assertEqual(self.cgroups.mapping[789], "session/other")
        self.assertEqual(
            self.cgroups.mapping[790], "network-monitor-accounting/2000/abcdef0123456789abcd"
        )

    def test_existing_leaf_pid_is_full_coverage(self) -> None:
        token = token_for(self.app)
        leaf = cgroup_rel_path(self.uid, token)
        self.cgroups.place(555, leaf)
        self.service._pid_uid = lambda pid: self.uid
        response = self._poll([{"app_key": self.app, "pids": [555]}])
        info = response["sync"]["apps"][self.app]
        self.assertEqual(info["coverage"], COVERAGE_FULL)
        self.assertEqual(info["pids"], [555])
        self.assertEqual(self.cgroups.mapping[555], leaf)

    def test_release_removes_rules_restores_pids_and_service_cleanup(self) -> None:
        self._poll()
        cgroup = self.cgroups.mapping[123]
        self.assertTrue(cgroup.startswith("network-monitor-accounting/"))
        released = self.service.handle_request(
            self.uid, {"op": "release", "client_id": "abcd1234"}
        )
        self.assertTrue(released["ok"])
        self.assertTrue(released["released"])
        self.assertEqual(self.cgroups.mapping[123], "session/app")
        self.assertEqual(self.nft.rules, [])
        self.assertFalse((self.root / cgroup).exists())

        self._poll()
        self.service.cleanup()
        self.assertEqual(self.cgroups.mapping[123], "session/app")
        self.assertFalse(self.nft.table_exists)

    def test_unavailable_without_cgroup2_returns_none_coverage(self) -> None:
        (self.root / "cgroup.controllers").unlink()
        response = self._poll()
        self.assertTrue(response["ok"])
        self.assertFalse(response["available"])
        self.assertIn("cgroup v2", response["error"])
        self.assertEqual(response["coverage"], COVERAGE_NONE)
        self.assertEqual(response["sync"]["apps"], {})

    def test_invalid_operations_return_errors(self) -> None:
        self.assertFalse(self.service.handle_request(self.uid, {})["ok"])
        self.assertFalse(
            self.service.handle_request(self.uid, {"op": "unknown"})["ok"]
        )
        self.assertFalse(
            self.service.handle_request(
                self.uid, {"op": "sync", "client_id": "abcd1234", "apps": [{"x": 1}]}
            )["ok"]
        )
        self.assertEqual(self.service.handle_request(-1, {"op": "ping"})["ok"], False)

    def test_rule_failure_never_traps_or_moves_pids_in_accounting_cgroup(self) -> None:
        first = self._poll()
        self.assertTrue(first["ok"])
        self.assertEqual(self.cgroups.mapping[123].split("/")[0], "network-monitor-accounting")
        # Simulate nftables losing the rules and rejecting any new ones.
        self.nft.rules = []
        self.nft.add_rule = lambda *args, **kwargs: (False, "permission denied")
        second = self._poll()
        self.assertTrue(second["ok"])
        info = second["sync"]["apps"][self.app]
        self.assertEqual(info["coverage"], COVERAGE_NONE)
        self.assertEqual(info["pids"], [])
        self.assertEqual(self.cgroups.mapping[123], "session/app")
        self.assertEqual(info["skipped"]["missing"], 1)
        # A fresh poll with working nftables moves the PID again.
        self.nft.rules = []
        self.nft.add_rule = FakeNft.add_rule.__get__(self.nft, FakeNft)
        third = self._poll()
        self.assertEqual(third["sync"]["apps"][self.app]["pids"], [123])
        self.assertTrue(self.cgroups.mapping[123].startswith("network-monitor-accounting/"))

    def test_prune_idle_releases_clients_without_any_new_request(self) -> None:
        self._poll()
        self.assertEqual(self.cgroups.mapping[123].split("/")[0], "network-monitor-accounting")
        self.now[0] = 1000.0 + 601.0
        self.service.prune_idle()
        self.assertEqual(self.cgroups.mapping[123], "session/app")
        self.assertEqual(self.nft.rules, [])

    def test_cleanup_stale_restores_leaked_pids_and_resets_table(self) -> None:
        self.cgroups.place(777, "session/leaked")
        leaf = cgroup_rel_path(self.uid, token_for("exe:/old"))
        self.cgroups.place(777, leaf)
        (self.root / leaf / "cgroup.procs").write_text("777\n", encoding="ascii")
        self.nft.table_exists = True
        self.nft.rules.append(
            {"chain": "output", "handle": 1, "comment": "stale", "bytes": 1, "packets": 1}
        )
        self.service.cleanup_stale()
        self.assertEqual(self.cgroups.mapping[777], "")
        self.assertTrue(self.nft.table_exists)
        self.assertEqual(self.nft.rules, [])
        self.assertFalse((self.root / leaf).exists())


class AccountingSocketIntegrationTests(unittest.TestCase):
    def test_poll_round_trip_over_unix_socket_with_peercred(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cgroups = FakeCgroups(root)
            uid = os.getuid()
            cgroups.place(321, "session/browser")
            nft = FakeNft()
            now = [2000.0]
            service = AccountingService(
                cgroups=cgroups,
                nft=nft,
                gap_seconds=30.0,
                clock=lambda: now[0],
                pid_uid_fn=lambda pid: uid,
                pid_cgroup_fn=cgroups.pid_cgroup,
            )
            sock_path = str(root / "run" / "accounting.sock")
            server = AccountingServer(service, socket_path=sock_path)
            server.bind()
            stop = threading.Event()
            thread = threading.Thread(
                target=server.serve_forever, kwargs={"stop": stop}, daemon=True
            )
            thread.start()
            try:
                client = AccountingClient(socket_path=sock_path, timeout=2.0)
                accountant = UdpAccountant(
                    client=client,
                    enabled=True,
                    client_id="abcd1234",
                    clock=lambda: now[0],
                    gap_seconds=30.0,
                )
                first = accountant.poll(
                    [{"app_key": "exe:/usr/bin/browser", "pids": [321]}]
                )
                self.assertIsNotNone(first)
                self.assertTrue(first.available)
                self.assertEqual(first.apps["exe:/usr/bin/browser"]["coverage"], COVERAGE_PARTIAL)
                self.assertEqual(first.dt, 0.0)
                token = token_for("exe:/usr/bin/browser")
                nft.set_bytes(comment_for(uid, token, "input"), 1200)
                nft.set_bytes(comment_for(uid, token, "output"), 400)
                now[0] = 2010.0
                second = accountant.poll(
                    [{"app_key": "exe:/usr/bin/browser", "pids": [321]}]
                )
                self.assertTrue(second.available)
                info = second.apps["exe:/usr/bin/browser"]
                self.assertEqual(info["udp_down"], 1200)
                self.assertEqual(info["udp_up"], 400)
                self.assertAlmostEqual(info["udp_down_bps"], 120.0)
                self.assertAlmostEqual(info["udp_up_bps"], 40.0)
                self.assertEqual(second.period_scope, SCOPE_PARTIAL)
                self.assertEqual(second.period_start, 2000.0)
                self.assertEqual(second.period_end, 2010.0)

                # Silence longer than the threshold returns gap=true and a
                # partial period covering the unmeasured interval.
                now[0] = 2100.0
                gapped = accountant.poll(
                    [{"app_key": "exe:/usr/bin/browser", "pids": [321]}]
                )
                self.assertTrue(gapped.gap)
                self.assertEqual(gapped.period_scope, SCOPE_PARTIAL)
                self.assertEqual(gapped.period_start, 2010.0)
                self.assertEqual(gapped.period_end, 2100.0)
                self.assertEqual(gapped.apps["exe:/usr/bin/browser"]["udp_down"], 0)

                accountant.close()
                deadline = time.time() + 2.0
                while cgroups.mapping.get(321) != "session/browser" and time.time() < deadline:
                    time.sleep(0.02)
                self.assertEqual(cgroups.mapping[321], "session/browser")
                self.assertEqual(nft.rules, [])
            finally:
                stop.set()
                thread.join(timeout=3.0)
                server.close()
                service.cleanup()

    def test_capabilities_status_reports_protocol_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cgroups = FakeCgroups(root)
            service = AccountingService(
                cgroups=cgroups,
                nft=FakeNft(),
                clock=lambda: 100.0,
                pid_uid_fn=lambda pid: 1000,
            )
            status = service.handle_request(1000, {"op": "status"})
            self.assertTrue(status["ok"])
            self.assertTrue(status["available"])
            self.assertEqual(status["layer"], LAYER_L3)
            self.assertEqual(status["table"], "network_monitor_acct")
            self.assertEqual(status["uid"], 1000)
            ping = service.handle_request(1000, {"op": "ping"})
            self.assertEqual(ping["service"], "network-monitor-accounting")


class ClientResultTests(unittest.TestCase):
    def test_build_poll_result_rates_and_scope(self) -> None:
        response = {
            "ok": True,
            "available": True,
            "t": 110.0,
            "layer": "l3",
            "sample": {
                "t": 110.0,
                "dt": 10.0,
                "since": 100.0,
                "gap": False,
                "degraded": False,
                "apps": {
                    "exe:/a": {
                        "udp_down": 200,
                        "udp_up": 100,
                        "coverage": "full",
                        "missing_rule": False,
                    }
                },
            },
            "sync": {
                "t": 110.0,
                "apps": {"exe:/a": {"coverage": "full", "cgroup": "c"}},
                "coverage": "full",
            },
            "coverage": "full",
        }
        result = build_poll_result(response, 110.0, previous_poll_end=100.0)
        self.assertTrue(result.available)
        self.assertEqual(result.period_scope, SCOPE_TCP_PLUS_UDP)
        self.assertEqual(result.period_start, 100.0)
        self.assertAlmostEqual(result.apps["exe:/a"]["udp_down_bps"], 20.0)
        self.assertAlmostEqual(result.apps["exe:/a"]["udp_up_bps"], 10.0)
        self.assertEqual(udp_rate_totals(result), (20.0, 10.0))

        partial_response = json.loads(json.dumps(response))
        partial_response["sync"]["apps"]["exe:/a"]["coverage"] = "partial"
        partial_response["coverage"] = "partial"
        partial = build_poll_result(partial_response, 110.0, previous_poll_end=100.0)
        self.assertEqual(partial.period_scope, SCOPE_PARTIAL)

        forced = build_poll_result(
            response, 200.0, previous_poll_end=100.0, force_gap=True
        )
        self.assertTrue(forced.gap)
        self.assertEqual(forced.period_scope, SCOPE_PARTIAL)
        self.assertEqual(forced.period_start, 100.0)
        self.assertEqual(forced.apps["exe:/a"]["udp_down"], 0)
        self.assertAlmostEqual(forced.apps["exe:/a"]["udp_down_bps"], 0.0)

    def test_empty_application_set_never_claims_full_udp_scope(self) -> None:
        response = {
            "ok": True,
            "available": True,
            "t": 110.0,
            "gap": False,
            "coverage": COVERAGE_FULL,
            "sample": {"t": 110.0, "dt": 10.0, "since": 100.0, "apps": {}},
            "sync": {"t": 110.0, "apps": {}, "coverage": COVERAGE_FULL},
        }
        result = build_poll_result(response, 110.0, previous_poll_end=100.0)
        self.assertTrue(result.available)
        self.assertEqual(result.period_scope, SCOPE_PARTIAL)

        response["apps"] = {"exe:/a": {"coverage": COVERAGE_NONE}}
        response["sync"]["apps"] = {"exe:/a": {"coverage": COVERAGE_NONE}}
        result = build_poll_result(response, 110.0, previous_poll_end=100.0)
        self.assertEqual(result.period_scope, SCOPE_PARTIAL)

    def test_unavailable_and_unreachable_results(self) -> None:
        unavailable = build_poll_result(
            {"ok": True, "available": False, "error": "cgroup v2 unavailable"},
            50.0,
        )
        self.assertFalse(unavailable.available)
        self.assertIsNone(unavailable.period_scope)
        self.assertIn("cgroup", unavailable.error)

        bad = build_poll_result({"ok": False, "available": False, "error": "bad"}, 50.0)
        self.assertFalse(bad.available)

    def test_accountant_disabled_never_calls_client(self) -> None:
        client = mock.Mock()
        accountant = UdpAccountant(client=client, enabled=False)
        self.assertIsNone(accountant.poll([{"app_key": "x", "pids": [10]}]))
        client.poll.assert_not_called()
        self.assertFalse(accountant.state()["enabled"])

    def test_unreachable_client_backs_off_and_reports_error(self) -> None:
        class DownClient:
            last_error = "no socket"

            def __init__(self) -> None:
                self.calls = 0

            def poll(self, apps, client_id, gap_seconds=None):
                self.calls += 1
                return {"ok": False, "available": False, "unreachable": True, "error": "no socket"}

        down = DownClient()
        clock = [100.0]
        accountant = UdpAccountant(
            client=down, enabled=True, retry_seconds=15.0, clock=lambda: clock[0]
        )
        first = accountant.poll([{"app_key": "x", "pids": [10]}])
        self.assertFalse(first.available)
        self.assertEqual(down.calls, 1)
        clock[0] = 105.0
        second = accountant.poll([{"app_key": "x", "pids": [10]}])
        self.assertFalse(second.available)
        self.assertEqual(down.calls, 1)
        clock[0] = 116.0
        accountant.poll([{"app_key": "x", "pids": [10]}])
        self.assertEqual(down.calls, 2)

    def test_normalize_client_apps_filters_bad_pids(self) -> None:
        apps = UdpAccountant(
            client=mock.Mock(), enabled=False
        )
        from netmon.accounting.client import normalize_client_apps

        normalized = normalize_client_apps(
            {"exe:/a": [10, 10, 1, "bad", 20], "": [5]}
        )
        self.assertEqual(normalized, [{"app_key": "exe:/a", "pids": [10, 20]}])
        self.assertEqual(apps.client_id == apps.client_id, True)


class IntegrationHelperTests(unittest.TestCase):
    def test_config_enabled(self) -> None:
        self.assertFalse(config_enabled("off"))
        self.assertFalse(config_enabled(None))
        self.assertTrue(config_enabled("on"))
        self.assertTrue(config_enabled(True))
        self.assertTrue(config_enabled("true"))

    def test_apps_from_rows_filters_uid_active_and_sockets(self) -> None:
        rows = [
            {"pid": 10, "active": True, "app_key": "exe:/a", "conns": 1, "uid": 1000},
            {"pid": 11, "active": True, "app_key": "exe:/a", "conns": 2, "uid": 1000},
            {"pid": 12, "active": True, "app_key": "exe:/a", "conns": 0, "uid": 1000},
            {"pid": 13, "active": False, "app_key": "exe:/b", "conns": 1, "uid": 1000},
            {"pid": 14, "active": True, "app_key": "exe:/c", "conns": 1, "uid": 0},
        ]
        self.assertEqual(
            apps_from_rows(rows, uid=1000),
            [{"app_key": "exe:/a", "pids": [10, 11]}],
        )

    def test_apply_poll_result_assigns_once_per_app_and_marks_all_rows(self) -> None:
        rows = [
            {
                "pid": 1,
                "active": True,
                "app_key": "exe:/a",
                "down_bps": 100.0,
                "up_bps": 10.0,
                "udp_sockets": 0,
            },
            {
                "pid": 2,
                "active": True,
                "app_key": "exe:/a",
                "down_bps": 20.0,
                "up_bps": 5.0,
                "udp_sockets": 1,
            },
            {
                "pid": 3,
                "active": True,
                "app_key": "exe:/b",
                "down_bps": 1.0,
                "up_bps": 1.0,
                "udp_sockets": 1,
            },
        ]
        result = build_poll_result(
            {
                "ok": True,
                "available": True,
                "t": 10.0,
                "sample": {
                    "dt": 5.0,
                    "since": 5.0,
                    "gap": False,
                    "degraded": False,
                    "apps": {
                        "exe:/a": {
                            "udp_down": 300,
                            "udp_up": 60,
                            "coverage": "partial",
                            "missing_rule": False,
                        }
                    },
                },
                "sync": {
                    "apps": {
                        "exe:/a": {"coverage": "partial"},
                        "exe:/b": {"coverage": "none"},
                    },
                    "coverage": "partial",
                },
                "coverage": "partial",
            },
            10.0,
            previous_poll_end=5.0,
        )
        apply_poll_result(rows, result)
        self.assertEqual(rows[0]["udp_coverage"], "partial")
        self.assertEqual(rows[1]["udp_coverage"], "partial")
        self.assertEqual(rows[0]["_udp_down_bytes"], 300)
        self.assertEqual(rows[0]["_udp_up_bytes"], 60)
        self.assertEqual(rows[1]["_udp_down_bytes"], 0)
        self.assertAlmostEqual(rows[0]["udp_down_bps"], 60.0)
        self.assertAlmostEqual(rows[1]["udp_down_bps"], 0.0)
        self.assertEqual(rows[2]["udp_coverage"], "none")
        self.assertEqual(rows[2]["udp_down_bps"], 0.0)
        # The representative row shows the app-level UDP total even if that
        # particular process owns no UDP socket, as long as the application
        # has at least one UDP socket; the other process row stays TCP-only.
        self.assertTrue(rows[0]["udp_rate_here"])
        self.assertFalse(rows[1]["udp_rate_here"])
        self.assertFalse(rows[2]["udp_rate_here"])
        from netmon.util import speed_text

        self.assertIn("partial", speed_text(rows[0], "down_bps"))
        self.assertEqual(speed_text(rows[1], "down_bps"), "20 B/s")  # TCP only


class UsageAccountingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.path = self.root / "usage.db"
        self.store = UsageStore(self.path)

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    @staticmethod
    def _ts(*args) -> float:
        return datetime(*args).timestamp()

    def test_legacy_database_is_migrated_without_rewriting_history(self) -> None:
        legacy = self.root / "legacy.db"
        conn = sqlite3.connect(legacy)
        conn.executescript(
            """
            CREATE TABLE apps (
                app_key TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '',
                exe TEXT NOT NULL DEFAULT '', first_seen REAL NOT NULL DEFAULT 0,
                last_seen REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE monthly (
                month TEXT NOT NULL, app_key TEXT NOT NULL,
                down INTEGER NOT NULL DEFAULT 0, up INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (month, app_key)
            );
            CREATE TABLE daily (
                day TEXT NOT NULL, app_key TEXT NOT NULL,
                down INTEGER NOT NULL DEFAULT 0, up INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (day, app_key)
            );
            INSERT INTO apps VALUES ('exe:/old', 'Old', '/old', 1, 2);
            INSERT INTO monthly VALUES ('2024-01', 'exe:/old', 500, 100);
            INSERT INTO daily VALUES ('2024-01-10', 'exe:/old', 500, 100);
            """
        )
        conn.commit()
        conn.close()
        store = UsageStore(legacy)
        try:
            self.assertEqual(store.month_totals("2024-01"), (500, 100))
            self.assertEqual(store.month_udp_totals("2024-01"), (0, 0))
            rows = store.monthly("2024-01")
            self.assertEqual(rows[0]["udp_down"], 0)
            self.assertEqual(rows[0]["udp_up"], 0)
            self.assertEqual(rows[0]["total"], 600)
            self.assertEqual(store.month_scope("2024-01"), USAGE_MEASURED_SCOPE)
            start = self._ts(2024, 1, 10, 0, 0, 0)
            store.add_interval(
                "exe:/old",
                "Old",
                "/old",
                0,
                0,
                start,
                start + 5,
                udp_down=300,
                udp_up=40,
            )
            self.assertEqual(store.month_udp_totals("2024-01"), (300, 40))
            self.assertEqual(store.month_totals("2024-01"), (500, 100))
            rows = store.monthly("2024-01")
            self.assertEqual(rows[0]["total"], 940)
            daily = {row["day"]: row for row in store.daily("2024-01")}
            self.assertEqual(daily["2024-01-10"]["udp_down"], 300)
            self.assertEqual(daily["2024-01-10"]["udp_up"], 40)
        finally:
            store.close()

    def test_only_udp_bytes_are_stored(self) -> None:
        start = self._ts(2024, 2, 1, 12, 0, 0)
        self.store.add_interval(
            "exe:/quic", "Quic", "/quic", 0, 0, start, start + 10, udp_down=900, udp_up=100
        )
        self.assertEqual(self.store.month_totals("2024-02"), (0, 0))
        self.assertEqual(self.store.month_udp_totals("2024-02"), (900, 100))
        rows = self.store.monthly("2024-02")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["total"], 1000)

    def test_coverage_scope_derivation(self) -> None:
        jan_start = self._ts(2024, 1, 1, 0, 0, 0)
        feb_start = self._ts(2024, 2, 1, 0, 0, 0)
        mar_start = self._ts(2024, 3, 1, 0, 0, 0)
        apr_start = self._ts(2024, 4, 1, 0, 0, 0)
        self.assertEqual(self.store.month_scope("2024-01"), SCOPE_TCP_ONLY)
        self.store.record_period(SCOPE_TCP_PLUS_UDP, jan_start, feb_start)
        self.assertEqual(self.store.month_scope("2024-01"), SCOPE_TCP_PLUS_UDP)
        # Contiguous full periods coalesce and keep full scope.
        self.store.record_period(
            SCOPE_TCP_PLUS_UDP, feb_start, mar_start
        )
        self.assertEqual(self.store.month_scope("2024-02"), SCOPE_TCP_PLUS_UDP)
        self.store.record_period(SCOPE_PARTIAL, mar_start, apr_start)
        self.assertEqual(self.store.month_scope("2024-03"), SCOPE_PARTIAL)
        conn = sqlite3.connect(self.path)
        count = conn.execute("SELECT COUNT(*) FROM accounting_periods").fetchone()[0]
        conn.close()
        # Contiguous periods with identical scope coalesce into one row.
        self.assertEqual(count, 2)

    def test_gap_in_periods_marks_month_partial(self) -> None:
        jan = self._ts(2024, 5, 1, 0, 0, 0)
        self.store.record_period(
            SCOPE_TCP_PLUS_UDP, jan, self._ts(2024, 5, 10, 0, 0, 0)
        )
        self.store.record_period(
            SCOPE_TCP_PLUS_UDP, self._ts(2024, 5, 20, 0, 0, 0), self._ts(2024, 6, 1, 0, 0, 0)
        )
        self.assertEqual(self.store.month_scope("2024-05"), SCOPE_PARTIAL)

    def test_csv_keeps_tcp_and_udp_columns_separate(self) -> None:
        start = self._ts(2024, 4, 1, 10, 0, 0)
        self.store.add_interval(
            "exe:/app",
            "App",
            "/app",
            1000,
            200,
            start,
            start + 5,
            udp_down=300,
            udp_up=40,
        )
        self.store.record_period(
            SCOPE_TCP_PLUS_UDP,
            self._ts(2024, 4, 1, 0, 0, 0),
            self._ts(2024, 5, 1, 0, 0, 0),
        )
        out = self.root / "usage.csv"
        self.assertEqual(self.store.export_csv(out, "2024-04"), 1)
        with open(out, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 2)
        first = rows[0]
        self.assertEqual(first["download_bytes"], "1000")
        self.assertEqual(first["upload_bytes"], "200")
        self.assertEqual(first["udp_download_bytes"], "300")
        self.assertEqual(first["udp_upload_bytes"], "40")
        self.assertEqual(first["total_bytes"], "1540")
        self.assertEqual(first["measured_scope"], SCOPE_TCP_PLUS_UDP)
        total = rows[1]
        self.assertEqual(total["month"], "TOTAL")
        self.assertEqual(total["total_bytes"], "1540")
        self.assertEqual(total["measured_scope"], SCOPE_TCP_PLUS_UDP)

    def test_csv_defaults_to_tcp_only_scope(self) -> None:
        start = self._ts(2024, 6, 1, 10, 0, 0)
        self.store.add_interval("exe:/a", "A", "/a", 10, 5, start, start + 5)
        out = self.root / "tcp.csv"
        self.store.export_csv(out, "2024-06")
        with open(out, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows[0]["measured_scope"], USAGE_MEASURED_SCOPE)
        self.assertEqual(rows[0]["udp_download_bytes"], "0")

    def test_reset_month_removes_periods_and_udp_totals(self) -> None:
        start = self._ts(2024, 7, 1, 10, 0, 0)
        self.store.add_interval(
            "exe:/a", "A", "/a", 10, 5, start, start + 5, udp_down=70, udp_up=7
        )
        self.store.record_period(
            SCOPE_PARTIAL,
            self._ts(2024, 7, 1, 0, 0, 0),
            self._ts(2024, 8, 1, 0, 0, 0),
        )
        self.assertEqual(self.store.month_scope("2024-07"), SCOPE_PARTIAL)
        self.store.reset_month("2024-07")
        self.assertEqual(self.store.month_scope("2024-07"), SCOPE_TCP_ONLY)
        self.assertEqual(self.store.month_udp_totals("2024-07"), (0, 0))


class CollectorUdpTests(unittest.TestCase):
    def test_collect_once_writes_tcp_and_udp_separately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = UsageStore(Path(tmp) / "usage.db")
            now = [time.time()]
            response = {
                "ok": True,
                "available": True,
                "t": now[0],
                "sample": {
                    "t": now[0],
                    "dt": 5.0,
                    "since": now[0] - 5.0,
                    "gap": False,
                    "degraded": False,
                    "apps": {
                        "exe:/usr/bin/quic": {
                            "udp_down": 400,
                            "udp_up": 40,
                            "coverage": "partial",
                            "missing_rule": False,
                        }
                    },
                },
                "sync": {
                    "apps": {"exe:/usr/bin/quic": {"coverage": "partial"}},
                    "coverage": "partial",
                },
                "coverage": "partial",
            }

            class FakeClient:
                last_error = None

                def poll(self, apps, client_id, gap_seconds=None):
                    return response

                def release(self, client_id):
                    return {"ok": True}

            try:
                collector = Collector(store, interval_ms=1000)
                collector.config = ConfigStore(Path(tmp) / "config.json")
                collector.config.data["udp_accounting"] = "on"
                collector.udp = UdpAccountant(
                    client=FakeClient(), enabled=False, clock=lambda: now[0]
                )
                sample = SampleResult(
                    counters={
                        990002: NetCounters(
                            pid=990002,
                            name="quic",
                            tcp_sockets=1,
                            udp_sockets=1,
                            sockets=2,
                        )
                    },
                    down_bytes={990002: 300},
                    up_bytes={990002: 30},
                    active_pids={990002},
                    dt=5.0,
                    source="netlink",
                )
                collector.traffic = mock.Mock()
                collector.traffic.poll.return_value = sample
                collector.traffic.describe.return_value = "test"
                collector.scanner = mock.Mock()
                collector.scanner.scan.return_value = [
                    ProcInfo(
                        pid=990002,
                        name="quic",
                        exe="/usr/bin/quic",
                        uid=os.getuid(),
                    )
                ]
                details = collector.collect_once()
                month = datetime.now().strftime("%Y-%m")
                self.assertTrue(details["udp_available"])
                self.assertEqual(details["udp_coverage"], "partial")
                self.assertEqual(details["written"], 1)
                self.assertEqual(store.month_totals(month), (300, 30))
                self.assertEqual(store.month_udp_totals(month), (400, 40))
                self.assertEqual(store.month_scope(month), SCOPE_PARTIAL)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
