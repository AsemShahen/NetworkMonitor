from __future__ import annotations

"""SQLite storage for monthly and daily per-application usage.

The GUI and the background collector read the same database.  WAL mode lets
readers run while a writer is active, and an advisory file lock elects exactly
one process to perform usage writes.  The lock is held for the lifetime of the
elected writer so two copies of the UI, or the UI and the collector, can never
double-count the same traffic.
"""

import calendar
import csv
import fcntl
import os
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from .config import USAGE_DB

# Usage counters are populated from TCP sock_diag/ss byte counters and,
# optionally, from the nftables + cgroup v2 UDP accounting service (IP-layer
# bytes including IP/UDP headers).  Without recorded UDP accounting periods
# every stored/exported total is explicitly marked as TCP-only.
USAGE_MEASURED_SCOPE = "tcp_only"
USAGE_SCOPE_PARTIAL = "partial"
USAGE_SCOPE_TCP_PLUS_UDP_L3 = "tcp_plus_udp_l3"
UDP_USAGE_SCOPES = (USAGE_SCOPE_PARTIAL, USAGE_SCOPE_TCP_PLUS_UDP_L3)

_SCOPE_EDGE_TOLERANCE = 120.0
_SCOPE_GAP_TOLERANCE = 5.0


class UsageStore:
    def __init__(self, path: Path = USAGE_DB, writer: bool = True):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.last_error: str | None = None
        self._conn: sqlite3.Connection | None = None
        self._lock_path = self.path.with_name(self.path.name + ".lock")
        self._lock_fd: int | None = None
        self._initialized = False
        self.is_writer = False
        self.writer_desired = bool(writer)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.last_error = str(exc)
            return
        if self.writer_desired:
            self.acquire_writer(timeout=0.0)
        self._connect()
        self._initialized = True

    def acquire_writer(self, timeout: float = 0.0) -> bool:
        """Try to become the single usage writer.

        The lock is a non-blocking ``flock`` on ``usage.db.lock``.  It is held
        until :meth:`release_writer` or :meth:`close`, so the GUI can hand the
        writer role to the background collector without either process writing
        at the same time.
        """
        with self._lock:
            self.writer_desired = True
            if self.is_writer:
                return True
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            try:
                fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o600)
            except OSError as exc:
                self.last_error = str(exc)
                return False
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                if time.monotonic() >= deadline:
                    return False
                time.sleep(0.1)
                continue
            except OSError as exc:
                os.close(fd)
                self.last_error = str(exc)
                return False
            # Publish the writer role while holding the in-process lock.  A
            # worker thread may be inside add_interval(), and it must never see
            # is_writer=True before query_only has been turned off.
            with self._lock:
                self._lock_fd = fd
                # A reader connection is opened with query_only=ON.  Turn
                # writes back on only after this process has won the file lock.
                if self._initialized and not self._enable_write():
                    self.release_writer(relinquish=False)
                    return False
                self.is_writer = True
            return True

    def release_writer(self, relinquish: bool = True) -> None:
        """Release the writer lock so another process can take over."""
        # Wait for an in-flight transaction before handing the file lock to
        # the collector.  add_interval() re-checks is_writer under this lock.
        with self._lock:
            fd = self._lock_fd
            self._lock_fd = None
            self.is_writer = False
            if relinquish:
                self.writer_desired = False
            if self._conn is not None:
                try:
                    self._conn.execute("PRAGMA query_only=ON")
                except sqlite3.Error:
                    pass
            if fd is None:
                return
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass

    def _ensure_writer(self, timeout: float = 0.0) -> bool:
        if self.is_writer:
            return True
        if not self.writer_desired:
            return False
        return self.acquire_writer(timeout=timeout)

    def _init_schema(self) -> None:
        assert self._conn is not None
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS apps (
                app_key TEXT PRIMARY KEY,
                name TEXT NOT NULL DEFAULT '',
                exe TEXT NOT NULL DEFAULT '',
                first_seen REAL NOT NULL DEFAULT 0,
                last_seen REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS monthly (
                month TEXT NOT NULL,
                app_key TEXT NOT NULL,
                down INTEGER NOT NULL DEFAULT 0,
                up INTEGER NOT NULL DEFAULT 0,
                udp_down INTEGER NOT NULL DEFAULT 0,
                udp_up INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (month, app_key)
            );
            CREATE TABLE IF NOT EXISTS daily (
                day TEXT NOT NULL,
                app_key TEXT NOT NULL,
                down INTEGER NOT NULL DEFAULT 0,
                up INTEGER NOT NULL DEFAULT 0,
                udp_down INTEGER NOT NULL DEFAULT 0,
                udp_up INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (day, app_key)
            );
            CREATE TABLE IF NOT EXISTS accounting_periods (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope TEXT NOT NULL,
                started_at REAL NOT NULL,
                ended_at REAL NOT NULL,
                reason TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_monthly_month ON monthly(month);
            CREATE INDEX IF NOT EXISTS idx_daily_day ON daily(day);
            CREATE INDEX IF NOT EXISTS idx_accounting_periods_time
                ON accounting_periods(started_at, ended_at);
            """
        )
        self._migrate_schema()
        self._conn.commit()

    def _table_columns(self, table: str) -> set[str]:
        if self._conn is None:
            return set()
        if table not in ("monthly", "daily", "accounting_periods", "apps"):
            return set()
        try:
            rows = self._conn.execute(f"PRAGMA table_info({table})").fetchall()
        except sqlite3.Error:
            return set()
        return {str(row["name"]) for row in rows}

    def _has_table(self, table: str) -> bool:
        if self._conn is None:
            return False
        try:
            row = self._conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?",
                (table,),
            ).fetchone()
        except sqlite3.Error:
            return False
        return row is not None

    def _migrate_schema(self) -> None:
        """Safely upgrade databases created before UDP accounting existed."""
        if self._conn is None:
            return
        for table in ("monthly", "daily"):
            columns = self._table_columns(table)
            if not columns:
                continue
            if "udp_down" not in columns:
                self._conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN udp_down INTEGER NOT NULL DEFAULT 0"
                )
            if "udp_up" not in columns:
                self._conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN udp_up INTEGER NOT NULL DEFAULT 0"
                )

    def _connect(self) -> None:
        try:
            conn = sqlite3.connect(
                str(self.path),
                timeout=5.0,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            self._conn = conn
            with self._lock:
                conn.execute("PRAGMA busy_timeout=5000")
                if self.is_writer:
                    self._init_schema()
                else:
                    # Do not run DDL at startup while another process owns the
                    # writer role.  Only bootstrap a brand-new database, then
                    # make this connection read-only.
                    try:
                        needs_schema = self.path.stat().st_size == 0
                    except OSError:
                        needs_schema = True
                    if needs_schema:
                        self._init_schema()
                    conn.execute("PRAGMA query_only=ON")
        except (OSError, sqlite3.Error) as exc:
            self.last_error = str(exc)
            self._conn = None

    def _enable_write(self) -> bool:
        """Re-enable writes after this process acquires the writer lock."""
        if self._conn is None:
            self._connect()
            if self._conn is None:
                return False
        try:
            with self._lock:
                self._conn.execute("PRAGMA query_only=OFF")
                self._init_schema()
            return True
        except (OSError, sqlite3.Error) as exc:
            self.last_error = str(exc)
            return False

    @staticmethod
    def _segments(start: float, end: float) -> list[tuple[float, float]]:
        """Split an interval at local midnight and month boundaries."""
        if end <= start:
            return [(end, 1.0)]
        # A very long interval usually means suspend/resume.  Attributing it to
        # the current bucket is safer than spreading it across past months.
        if end - start > 3600:
            return [(end, 1.0)]
        span = end - start
        segments: list[tuple[float, float]] = []
        cursor = start
        guard = 0
        while cursor < end and guard < 400:
            guard += 1
            dt = datetime.fromtimestamp(cursor)
            day_end = datetime(dt.year, dt.month, dt.day) + timedelta(days=1)
            if dt.month == 12:
                month_end = datetime(dt.year + 1, 1, 1)
            else:
                month_end = datetime(dt.year, dt.month + 1, 1)
            segment_end = min(end, day_end.timestamp(), month_end.timestamp())
            if segment_end <= cursor:
                segment_end = min(end, cursor + 1.0)
            fraction = max(0.0, (segment_end - cursor) / span)
            segments.append((cursor, fraction))
            cursor = segment_end
        if not segments:
            return [(end, 1.0)]
        total = sum(fraction for _, fraction in segments)
        if total > 0 and abs(total - 1.0) > 0.0001:
            segments[-1] = (segments[-1][0], segments[-1][1] + (1.0 - total))
        return segments

    def add_interval(
        self,
        app_key: str,
        name: str,
        exe: str,
        down: int,
        up: int,
        start: float,
        end: float,
        udp_down: int = 0,
        udp_up: int = 0,
        udp_scope: str | None = None,
    ) -> None:
        down = max(0, int(down or 0))
        up = max(0, int(up or 0))
        udp_down = max(0, int(udp_down or 0))
        udp_up = max(0, int(udp_up or 0))
        if not app_key or (down <= 0 and up <= 0 and udp_down <= 0 and udp_up <= 0):
            return
        if not self._ensure_writer():
            return
        if self._conn is None:
            return
        try:
            self._migrate_schema()
        except sqlite3.Error:
            pass
        segments = self._segments(start, end)
        daily: dict[str, list[int]] = {}
        monthly: dict[str, list[int]] = {}
        allocated = [0, 0, 0, 0]
        totals = [down, up, udp_down, udp_up]
        for index, (ts, fraction) in enumerate(segments):
            moment = datetime.fromtimestamp(ts)
            day_key = moment.strftime("%Y-%m-%d")
            month_key = moment.strftime("%Y-%m")
            if index == len(segments) - 1:
                values = [max(0, totals[i] - allocated[i]) for i in range(4)]
            else:
                values = [int(totals[i] * fraction) for i in range(4)]
            for i in range(4):
                allocated[i] += values[i]
            daily.setdefault(day_key, [0, 0, 0, 0])
            monthly.setdefault(month_key, [0, 0, 0, 0])
            for i in range(4):
                daily[day_key][i] += values[i]
                monthly[month_key][i] += values[i]
        try:
            with self._lock, self._conn:
                # The UI may have released the writer role while this sample
                # was being attributed.  Never write after the collector has
                # taken over.
                if not self.is_writer:
                    return
                now = max(start, end) or time.time()
                self._conn.execute(
                    """
                    INSERT INTO apps(app_key, name, exe, first_seen, last_seen)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(app_key) DO UPDATE SET
                        name = CASE WHEN excluded.name <> '' THEN excluded.name ELSE apps.name END,
                        exe = CASE WHEN excluded.exe <> '' THEN excluded.exe ELSE apps.exe END,
                        first_seen = CASE WHEN apps.first_seen = 0 THEN excluded.first_seen ELSE apps.first_seen END,
                        last_seen = MAX(apps.last_seen, excluded.last_seen)
                    """,
                    (app_key, name or "", exe or "", min(start, end) or now, now),
                )
                for day_key, values in daily.items():
                    self._conn.execute(
                        """
                        INSERT INTO daily(day, app_key, down, up, udp_down, udp_up)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(day, app_key) DO UPDATE SET
                            down = daily.down + excluded.down,
                            up = daily.up + excluded.up,
                            udp_down = daily.udp_down + excluded.udp_down,
                            udp_up = daily.udp_up + excluded.udp_up
                        """,
                        (
                            day_key,
                            app_key,
                            values[0],
                            values[1],
                            values[2],
                            values[3],
                        ),
                    )
                for month_key, values in monthly.items():
                    self._conn.execute(
                        """
                        INSERT INTO monthly(month, app_key, down, up, udp_down, udp_up)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(month, app_key) DO UPDATE SET
                            down = monthly.down + excluded.down,
                            up = monthly.up + excluded.up,
                            udp_down = monthly.udp_down + excluded.udp_down,
                            udp_up = monthly.udp_up + excluded.udp_up
                        """,
                        (
                            month_key,
                            app_key,
                            values[0],
                            values[1],
                            values[2],
                            values[3],
                        ),
                    )
        except sqlite3.Error as exc:
            self.last_error = str(exc)

    def record_period(
        self,
        scope: str,
        started_at: float,
        ended_at: float,
        reason: str = "",
    ) -> None:
        """Record a time range in which UDP accounting had this scope."""
        if scope not in UDP_USAGE_SCOPES:
            return
        if not self._ensure_writer():
            return
        if self._conn is None:
            return
        start = float(started_at)
        end = float(ended_at)
        if end < start:
            start, end = end, start
        if end <= start:
            end = start + 0.001
        reason_text = str(reason or "")[:64]
        try:
            with self._lock, self._conn:
                if not self.is_writer:
                    return
                last = self._conn.execute(
                    "SELECT id, scope, ended_at, reason FROM accounting_periods "
                    "ORDER BY id DESC LIMIT 1"
                ).fetchone()
                if (
                    last is not None
                    and str(last["scope"]) == scope
                    and str(last["reason"] or "") == reason_text
                    and start <= float(last["ended_at"]) + 30.0
                    and end >= float(last["ended_at"])
                ):
                    self._conn.execute(
                        "UPDATE accounting_periods SET ended_at = MAX(ended_at, ?) "
                        "WHERE id = ?",
                        (end, int(last["id"])),
                    )
                else:
                    self._conn.execute(
                        "INSERT INTO accounting_periods(scope, started_at, ended_at, reason) "
                        "VALUES (?, ?, ?, ?)",
                        (scope, start, end, reason_text),
                    )
        except sqlite3.Error as exc:
            self.last_error = str(exc)

    def _periods(self, start: float, end: float) -> list[tuple[str, float, float]]:
        if self._conn is None or not self._has_table("accounting_periods"):
            return []
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT scope, started_at, ended_at FROM accounting_periods "
                    "WHERE ended_at > ? AND started_at < ? ORDER BY started_at, id",
                    (float(start), float(end)),
                ).fetchall()
        except sqlite3.Error as exc:
            self.last_error = str(exc)
            return []
        return [
            (str(row["scope"]), float(row["started_at"]), float(row["ended_at"]))
            for row in rows
        ]

    def coverage_scope(self, start_ts: float, end_ts: float) -> str:
        """Derive tcp_only / partial / tcp_plus_udp_l3 for a time range."""
        start = float(start_ts)
        end = float(end_ts)
        if end <= start:
            return USAGE_MEASURED_SCOPE
        periods = self._periods(start, end)
        if not periods:
            return USAGE_MEASURED_SCOPE
        if any(scope != USAGE_SCOPE_TCP_PLUS_UDP_L3 for scope, _, _ in periods):
            return USAGE_SCOPE_PARTIAL
        cursor = start
        for _scope, p_start, p_end in periods:
            begin = max(p_start, start)
            finish = min(p_end, end)
            if finish <= begin:
                continue
            allowed = (
                _SCOPE_EDGE_TOLERANCE if cursor == start else _SCOPE_GAP_TOLERANCE
            )
            if begin - cursor > allowed:
                return USAGE_SCOPE_PARTIAL
            if finish > cursor:
                cursor = finish
        if end - cursor > _SCOPE_EDGE_TOLERANCE:
            return USAGE_SCOPE_PARTIAL
        return USAGE_SCOPE_TCP_PLUS_UDP_L3

    @staticmethod
    def _month_bounds(month: str) -> tuple[float, float] | None:
        try:
            year_str, month_str = str(month).split("-", 1)
            year, month_number = int(year_str), int(month_str)
            start = datetime(year, month_number, 1).timestamp()
            if month_number == 12:
                next_start = datetime(year + 1, 1, 1).timestamp()
            else:
                next_start = datetime(year, month_number + 1, 1).timestamp()
        except (ValueError, TypeError):
            return None
        return start, min(next_start, time.time())

    def month_scope(self, month: str) -> str:
        bounds = self._month_bounds(month)
        if bounds is None:
            return USAGE_MEASURED_SCOPE
        return self.coverage_scope(*bounds)

    def month_totals(self, month: str) -> tuple[int, int]:
        """TCP payload totals for a month (unchanged legacy contract)."""
        if self._conn is None:
            return 0, 0
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT COALESCE(SUM(down),0) AS d, COALESCE(SUM(up),0) AS u "
                    "FROM monthly WHERE month = ?",
                    (month,),
                ).fetchone()
            return int(row["d"] or 0), int(row["u"] or 0)
        except sqlite3.Error as exc:
            self.last_error = str(exc)
            return 0, 0

    def month_udp_totals(self, month: str) -> tuple[int, int]:
        """UDP IP-layer totals for a month (0, 0 on databases predating UDP)."""
        if self._conn is None:
            return 0, 0
        columns = self._table_columns("monthly")
        if "udp_down" not in columns or "udp_up" not in columns:
            return 0, 0
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT COALESCE(SUM(udp_down),0) AS d, COALESCE(SUM(udp_up),0) AS u "
                    "FROM monthly WHERE month = ?",
                    (month,),
                ).fetchone()
            return int(row["d"] or 0), int(row["u"] or 0)
        except sqlite3.Error as exc:
            self.last_error = str(exc)
            return 0, 0

    def monthly(self, month: str) -> list[dict]:
        if self._conn is None:
            return []
        columns = self._table_columns("monthly")
        has_udp = "udp_down" in columns and "udp_up" in columns
        udp_select = (
            "m.udp_down, m.udp_up" if has_udp else "0 AS udp_down, 0 AS udp_up"
        )
        order_select = (
            "(m.down + m.up + m.udp_down + m.udp_up)" if has_udp else "(m.down + m.up)"
        )
        try:
            with self._lock:
                rows = self._conn.execute(
                    f"""
                    SELECT m.app_key, COALESCE(a.name, '') AS name,
                           COALESCE(a.exe, '') AS exe, m.down, m.up,
                           {udp_select},
                           COALESCE(a.last_seen, 0) AS last_seen
                    FROM monthly m
                    LEFT JOIN apps a ON a.app_key = m.app_key
                    WHERE m.month = ?
                    ORDER BY {order_select} DESC, name COLLATE NOCASE
                    """,
                    (month,),
                ).fetchall()
        except sqlite3.Error as exc:
            self.last_error = str(exc)
            return []
        scope = self.month_scope(month)
        result = []
        for row in rows:
            down = int(row["down"] or 0)
            up = int(row["up"] or 0)
            udp_down = int(row["udp_down"] or 0)
            udp_up = int(row["udp_up"] or 0)
            result.append(
                {
                    "app_key": row["app_key"],
                    "name": row["name"] or row["app_key"],
                    "exe": row["exe"] or "",
                    "down": down,
                    "up": up,
                    "udp_down": udp_down,
                    "udp_up": udp_up,
                    "total": down + up + udp_down + udp_up,
                    "tcp_total": down + up,
                    "measured_scope": scope,
                    "last_seen": float(row["last_seen"] or 0),
                }
            )
        return result

    def daily(self, month: str) -> list[dict]:
        """Return one row for every day in the month, including empty days."""
        try:
            year, month_number = (int(part) for part in month.split("-", 1))
            days_in_month = calendar.monthrange(year, month_number)[1]
        except (ValueError, TypeError):
            return []
        if self._conn is None:
            return []
        columns = self._table_columns("daily")
        has_udp = "udp_down" in columns and "udp_up" in columns
        udp_select = (
            "COALESCE(SUM(udp_down),0) AS ud, COALESCE(SUM(udp_up),0) AS uu"
            if has_udp
            else "0 AS ud, 0 AS uu"
        )
        try:
            with self._lock:
                rows = self._conn.execute(
                    f"""
                    SELECT day, COALESCE(SUM(down),0) AS d, COALESCE(SUM(up),0) AS u,
                           {udp_select}
                    FROM daily
                    WHERE day LIKE ?
                    GROUP BY day
                    """,
                    (f"{month}-%",),
                ).fetchall()
        except sqlite3.Error as exc:
            self.last_error = str(exc)
            return []
        by_day = {
            row["day"]: (
                int(row["d"] or 0),
                int(row["u"] or 0),
                int(row["ud"] or 0),
                int(row["uu"] or 0),
            )
            for row in rows
        }
        result = []
        for day_number in range(1, days_in_month + 1):
            day_key = f"{month}-{day_number:02d}"
            down, up, udp_down, udp_up = by_day.get(day_key, (0, 0, 0, 0))
            result.append(
                {
                    "day": day_key,
                    "down": down,
                    "up": up,
                    "udp_down": udp_down,
                    "udp_up": udp_up,
                    "total": down + up,
                }
            )
        return result

    def months(self) -> list[str]:
        current = datetime.now().strftime("%Y-%m")
        if self._conn is None:
            return [current]
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT DISTINCT month FROM monthly ORDER BY month DESC"
                ).fetchall()
        except sqlite3.Error as exc:
            self.last_error = str(exc)
            return [current]
        values = [row["month"] for row in rows]
        if current not in values:
            values.insert(0, current)
        return values

    def reset_month(self, month: str) -> None:
        if not self._ensure_writer():
            return
        if self._conn is None:
            return
        try:
            with self._lock, self._conn:
                if not self.is_writer:
                    return
                self._conn.execute("DELETE FROM monthly WHERE month = ?", (month,))
                self._conn.execute("DELETE FROM daily WHERE day LIKE ?", (f"{month}-%",))
                bounds = self._month_bounds(month)
                if bounds is not None and self._has_table("accounting_periods"):
                    self._conn.execute(
                        "DELETE FROM accounting_periods "
                        "WHERE ended_at > ? AND started_at < ?",
                        (bounds[0], bounds[1]),
                    )
        except sqlite3.Error as exc:
            self.last_error = str(exc)

    def prune(self, months: int = 24, days: int = 90) -> None:
        if not self._ensure_writer():
            return
        if self._conn is None:
            return
        today = date.today()
        month_index = today.year * 12 + (today.month - 1) - max(1, months)
        cutoff_month = f"{month_index // 12:04d}-{month_index % 12 + 1:02d}"
        cutoff_day = (today - timedelta(days=max(1, days))).isoformat()
        try:
            with self._lock, self._conn:
                if not self.is_writer:
                    return
                self._conn.execute("DELETE FROM monthly WHERE month < ?", (cutoff_month,))
                self._conn.execute("DELETE FROM daily WHERE day < ?", (cutoff_day,))
                if self._has_table("accounting_periods"):
                    try:
                        year, mon = (int(part) for part in cutoff_month.split("-", 1))
                        cutoff_ts = datetime(year, mon, 1).timestamp()
                    except (ValueError, TypeError):
                        cutoff_ts = time.time() - max(1, months) * 31 * 86400
                    self._conn.execute(
                        "DELETE FROM accounting_periods WHERE ended_at < ?",
                        (cutoff_ts,),
                    )
        except sqlite3.Error as exc:
            self.last_error = str(exc)

    def export_csv(self, path: Path, month: str) -> int:
        rows = self.monthly(month)
        scope = self.month_scope(month)
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "month",
                    "app_key",
                    "application",
                    "executable",
                    "download_bytes",
                    "upload_bytes",
                    "udp_download_bytes",
                    "udp_upload_bytes",
                    "total_bytes",
                    "last_seen",
                    "measured_scope",
                ]
            )
            for row in rows:
                last_seen = ""
                if row["last_seen"]:
                    last_seen = datetime.fromtimestamp(row["last_seen"]).isoformat(timespec="seconds")
                writer.writerow(
                    [
                        month,
                        row["app_key"],
                        row["name"],
                        row["exe"],
                        row["down"],
                        row["up"],
                        row.get("udp_down", 0),
                        row.get("udp_up", 0),
                        row["total"],
                        last_seen,
                        row.get("measured_scope", scope),
                    ]
                )
            total_down = sum(row["down"] for row in rows)
            total_up = sum(row["up"] for row in rows)
            total_udp_down = sum(int(row.get("udp_down", 0)) for row in rows)
            total_udp_up = sum(int(row.get("udp_up", 0)) for row in rows)
            writer.writerow(
                [
                    "TOTAL",
                    "",
                    "",
                    "",
                    total_down,
                    total_up,
                    total_udp_down,
                    total_udp_up,
                    total_down + total_up + total_udp_down + total_udp_up,
                    "",
                    scope,
                ]
            )
        return len(rows)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None
        self.release_writer(relinquish=False)
