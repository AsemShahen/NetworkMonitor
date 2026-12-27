# Network Monitor

A light/dark, bilingual (English/Arabic) desktop network monitor for Linux (Debian/Ubuntu and Fedora) that shows accurate per-application download/upload speed using native Netlink counters, keeps monthly and daily usage statistics, and lets you block any application with cgroup v2 + nftables.

## Features
- Native Netlink per-socket counters through `pyroute2`, with an automatic `ss` fallback and a final `/proc/net` discovery mode that clearly says when byte counters are unavailable.
- Live per-process download and upload rates (KB/s–MB/s), active connections, full executable paths, CPU, and RSS.
- Monthly and daily usage per application, with separate Table and Chart tabs, a searchable usage table, and CSV export.
- Optional background collector that keeps monthly and daily usage updated while the app is closed, using a systemd user service with single-writer SQLite coordination.
- Optional UDP/QUIC accounting using cgroup v2 + nftables through a separate, disabled-by-default systemd service (no eBPF required). UDP is measured per application at the IP layer (IP+UDP headers included), kept separate from TCP, and labelled full or partial.
- Optional cgroup grouping for Flatpak, Snap, and AppImage applications so multi-process apps appear as one row.
- Session totals, current-month card, and an interactive time-series chart.
- Search, sortable columns, and hide-idle filter.
- Export visible application names to a text file.
- Real block/unblock via cgroup v2 + nftables with polkit authentication.
- Persistent blocklist with import/export and apply-on-start.
- Diagnostics panel with copy-to-clipboard, showing the active engine, socket attribution, and why counters may be limited.
- Signed in-app updates from Settings for manual `/opt` installs, AppImage, `.deb`, `.rpm`, and Flatpak, with checksum and GPG verification plus backup/rollback for manual installs. Official distribution packages defer to the distribution package manager instead of replacing themselves.
- Security & Threats tab with local heuristics (temporary executable paths, common mining ports, upload spikes), asynchronous AbuseIPDB/VirusTotal IP reputation checks with SQLite caching, on-demand SHA-256 file checks through MalwareBazaar/VirusTotal, and one-click app/IP blocking through the existing cgroup v2 + nftables helper.
- English and Arabic interfaces with instant switching in Settings (English is the default), full RTL support, light/dark themes that follow the system by default, tray icon, optional start-with-system, and desktop integration.

## New in 1.1.1

- Added **optional UDP/QUIC accounting** through a separate `network-monitor-accounting.service` using cgroup v2 + nftables, with no eBPF dependency. The service is installed but **disabled by default**.
- Kept the previous behavior unchanged when UDP accounting is off: every total, chart, and CSV export remains explicitly **TCP-only**, and UDP-only apps show “speed unavailable”.
- Added separate UDP/IP download and upload counters per application, with coverage labelled **full**, **partial**, or **none** and silent polling intervals recorded as gaps instead of being attributed to an app.
- Added an optional **UDP/QUIC accounting** switch in Settings, a service status/diagnostics panel, and `measured_scope` plus separate UDP columns in CSV export.
- Kept the accounting cgroup tree and nftables table separate from the blocking helper, with no administrator password stored by the application.
- Hardened configuration/cache permissions, detached GPG signature verification, manual update archive validation, privileged helper input handling, and plain-text rendering of external text in dialogs and labels.

See [docs/RELEASE_NOTES_v1.1.1.md](docs/RELEASE_NOTES_v1.1.1.md) for details.
Previous release: [docs/RELEASE_NOTES_v1.1.0.md](docs/RELEASE_NOTES_v1.1.0.md).

## A visual tour

These screenshots show the real Network Monitor interface with realistic sample
data. No real user traffic, API keys, or machine identifiers are shown.

| Screenshot | What it shows |
| --- | --- |
| ![Live per-application activity](docs/screenshots/live-english.png) | **Live activity — see who is using your connection.** The top cards summarize current download/upload, session totals, active apps, and the month. Each row is an app with its PID, executable path, live rates, totals, and connection count; the chart underneath turns the last two minutes into a story. |
| ![Live connections sorted by socket count](docs/screenshots/live-connections.png) | **Connections at a glance.** Sort by the Connections column to find the app opening the most sockets. Steam leads with 35, followed by Firefox and Brave. Select a row to use **Block selected**, **Unblock**, or **Export names**. |
| ![Interactive traffic chart](docs/screenshots/chart.png) | **Traffic chart — the shape of your network.** Download (blue) and upload (green) are plotted in KB/s on a real time axis. The legend, grid, and moving window make spikes and quiet periods obvious. |
| ![Monthly usage table](docs/screenshots/usage.png) | **Monthly usage — who really consumed the data.** This month's totals sit above a searchable table. Every app shows download, upload, total, share of the month, and last-seen time; **Export CSV** turns the view into a spreadsheet. |
| ![Daily usage chart](docs/screenshots/usage-chart.png) | **Daily usage chart — spot the heavy days.** The chart compares daily download and upload totals for the selected month, so a backup, game update, or video binge is easy to identify. |
| ![Security and threats findings](docs/screenshots/security.png) | **Security & Threats — local signals first.** The cards count high/medium alerts, recent alerts, and external IPs. The table links severity, time, finding type, app, PID, remote endpoint, and executable path; selecting a row opens the evidence panel and the IP reputation table below. |
| ![Security and threats in Arabic](docs/screenshots/security-ar.png) | **The same security view in Arabic.** Tables, filters, tooltips, and the details panel switch to RTL without losing the column meaning or the severity colors. |
| ![Blocked applications](docs/screenshots/blocked-apps.png) | **Blocked apps — the list and the controls.** Every blocked application shows its executable path, when it was added, and its stable ID. **Apply now** re-creates the cgroup/nftables rules; **Unblock selected**, **Export list**, and **Import list** keep the list portable. |
| ![Settings](docs/screenshots/settings.png) | **Settings that fit your workflow.** Choose language, light/dark theme, refresh interval, idle-process visibility, session totals, usage retention, cgroup grouping, start-with-system, tray behavior, and the optional background collector. |
| ![Security settings](docs/screenshots/settings-security.png) | **Security controls in one place.** Enable or tune local heuristics, set the upload-spike threshold, choose optional automatic IP checks, pick AbuseIPDB/VirusTotal, and enter your own API keys. The hint reminds you that only the selected IP or SHA-256 leaves the device. |
| ![Updates, diagnostics, and About](docs/screenshots/about.png) | **Updates, diagnostics, and About.** The updater verifies signed checksums before installing; Diagnostics explains the active engine, socket attribution, and fallbacks; About shows the installed version and local paths. |
| ![Live activity in Arabic](docs/screenshots/live-ar.png) | **Live activity in Arabic.** The entire window flips to RTL: cards, table headers, rates, paths, and the status bar keep their meaning while the layout reads naturally from right to left. |
| ![Usage in Arabic](docs/screenshots/usage-ar.png) | **Usage in Arabic.** Monthly cards, the search field, table columns, CSV export, and the reset action are all localized; numbers and dates stay readable inside the RTL layout. |

## Download
Prebuilt packages are published on **GitHub Releases**:

<https://github.com/AsemShahen/NetworkMonitor/releases>

- **Debian/Ubuntu:** `network-monitor_<version>_amd64.deb`
- **Fedora/RHEL:** `network-monitor-<version>-1.x86_64.rpm`
- **Manual `/opt` updates:** `NetworkMonitor-<version>-linux-x86_64.tar.gz`
- **Portable:** `NetworkMonitor-<version>-x86_64.AppImage`
- **AppImage updates:** `NetworkMonitor-<version>-x86_64.AppImage.zsync`
- **Checksums:** `SHA256SUMS` and its detached signature `SHA256SUMS.asc`

The `.deb` and `.rpm` packages install the privileged helper and the polkit policy. The AppImage contains the helper, but blocking still requires host `pkexec`, `python3`, `nftables`, and cgroup v2. The AppImage embeds `gh-releases-zsync` update information, so AppImageUpdate can use the published `.zsync` file for delta updates.

## Install from the signed package repository

The signed repository is available at <https://asemshahen.github.io/NetworkMonitor/>. Install and update Network Monitor with your package manager. The repository is signed with GPG; the public key and fingerprint are published there.

### Debian / Ubuntu
```bash
sudo install -d -m 0755 /etc/apt/keyrings
curl -fsSL https://asemshahen.github.io/NetworkMonitor/keys/network-monitor.asc \
  | sudo gpg --dearmor --yes -o /etc/apt/keyrings/network-monitor.gpg
echo "deb [signed-by=/etc/apt/keyrings/network-monitor.gpg] https://asemshahen.github.io/NetworkMonitor/apt stable main" \
  | sudo tee /etc/apt/sources.list.d/network-monitor.list
sudo apt update
sudo apt install network-monitor
```

### Fedora / RHEL
```bash
sudo curl -fsSL https://asemshahen.github.io/NetworkMonitor/rpm/network-monitor.repo \
  -o /etc/yum.repos.d/network-monitor.repo
sudo dnf install network-monitor
```

Maintainers can find the repository setup in [docs/REPOSITORIES.md](docs/REPOSITORIES.md).

## Quick start
```bash
./network-monitor
```

## Install system-wide
```bash
./install.sh
network-monitor
```
See [docs/INSTALL.md](docs/INSTALL.md) for all package and source install
methods, and `docs/INSTALL_AR.md` and `docs/FIRST_RUN_AR.md` (Arabic).

## Build packages
The release workflow builds all three formats on every `v*` tag. To build locally:

```bash
./packaging/build-runtime.sh
./packaging/build-deb.sh
./packaging/build-rpm.sh
./packaging/build-appimage.sh
```

Output is written to `build/`. See `packaging/README_AR.md` for details and required tools.

## Requirements
- Linux with cgroup v2 and glibc 2.34 or newer (the bundled Qt/PySide6 runtime requires it).
- `pyroute2` for native Netlink counters. It is bundled in the release packages; source installs need `python3 -m pip install pyroute2`.
- `iproute2` (`ss`) is an optional fallback and is recommended. Without Netlink or `ss`, the app still discovers connections from `/proc/net` but cannot show byte counters.
- `nftables` + `polkit` (`pkexec`) for blocking.
- The app runtime (Python, PySide6, pyqtgraph, numpy, pyroute2) is bundled in the release packages; the privileged helper uses the system `python3`.
- Monthly usage is counted while Network Monitor is running, or continuously when the optional background collector is enabled.
- **Default behavior (UDP accounting off):** UDP/QUIC sockets have no reliable kernel byte counters, so UDP-only apps are shown as “speed unavailable” instead of a misleading `0 B/s`. Aggregate speeds, session and monthly totals, charts, and CSV exports are **TCP-only**; mixed TCP+UDP rows mark their measured TCP speed with `*`, and CSV exports include `measured_scope=tcp_only`.
- **Optional UDP/QUIC accounting (off by default):** requires the separate `network-monitor-accounting.service` and the `nftables` package. Packages install the unit but do not enable it; see [Optional UDP/QUIC accounting](#optional-udpquic-accounting). See [docs/UDP_ACCOUNTING_DESIGN_AR.md](docs/UDP_ACCOUNTING_DESIGN_AR.md) for the design and limits.

## Optional UDP/QUIC accounting
This module is **disabled by default**. When it is off, the application behaves exactly as before and every total is explicitly TCP-only.

The `.deb`, `.rpm`, and source installations include a system service unit, but installing the package does **not** enable or start it. Enable it once with administrator rights (no password is stored by the application):

```bash
sudo systemctl enable --now network-monitor-accounting.service
sudo systemctl status network-monitor-accounting.service
```

Then enable **Settings → UDP/QUIC accounting (optional)** in the application. The service runs as root with a reduced capability set, listens on `/run/network-monitor/accounting.sock`, verifies each caller UID through `SO_PEERCRED`, and never writes to your home directory or usage database. It uses its own cgroup tree (`/sys/fs/cgroup/network-monitor-accounting/<uid>/<leaf>`) and its own nftables table (`inet network_monitor_acct`), so it does not conflict with the blocking helper's cgroup tree or table.

What is measured and what is labelled:

- UDP (including QUIC) per application, IPv4 and IPv6, at the **IP layer**; IP and UDP headers are included, unlike TCP payload byte counters.
- Loopback (`lo`) traffic is excluded. Forwarded, tunnel-encapsulated, raw-socket, or kernel traffic without an application socket is not counted.
- Only sockets associated with the application's accounting cgroup are counted. A process moved into that cgroup keeps sockets it opened earlier outside the measurement, so coverage for such an application is marked **partial**, and the UI/CSV say so. Applications already inside the accounting cgroup (for example child processes) can be **full**.
- On the input path nftables needs to associate the packet with a socket; packets it cannot associate (for example some fragmented or untracked flows) are not counted, which is reported as partial coverage.
- If the application stops polling (closed, suspended, or crashed), the service rebases its counters. The silent interval is not attributed to any application and is marked as a gap; the next interval starts fresh as partial.
- If the service is unavailable, the application falls back to the honest TCP-only presentation and shows the reason in Settings and Diagnostics.
- Incoming UDP counters come from nftables `input` counters for packets delivered to the local socket; outgoing counters come from `output`.

Disable the feature in Settings and stop the service at any time:

```bash
sudo systemctl disable --now network-monitor-accounting.service
```

On Fedora/RHEL, SELinux may need an allow policy for the service to manage nftables and cgroup v2; until then the service reports unavailable and the application stays TCP-only.

## Tests
```bash
./packaging/build-runtime.sh
PYTHONPATH=src build/runtime/bin/python3 -m unittest discover -s tests -v
```

## Author
**Author:** AL-Asem Software By Asem Shahen And DeepSeek V4.1 Flash Free

**Email:** <asemshahen5@gmail.com>

## License
GPL-3.0-or-later. See [LICENSE](LICENSE).
