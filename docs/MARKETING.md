# Network Monitor launch kit

Internal marketing and launch checklist. Update the status lines after the
repository, AUR package, and AppImageHub pull request are actually public.
Do not claim a channel is live before it is.

## Facts

- **Name:** Network Monitor
- **Author:** AL-Asem Software By Asem Shahen And DeepSeek V4.1 Flash Free
- **Email:** <asemshahen5@gmail.com>
- **License:** GPL-3.0-or-later
- **Repository:** <https://github.com/AsemShahen/NetworkMonitor>
- **Release:** <https://github.com/AsemShahen/NetworkMonitor/releases/tag/v1.1.1>
- **Package repository:** <https://asemshahen.github.io/NetworkMonitor/> (live; serves `v1.1.1` signed with the current key)
- **GPG fingerprint:** `D53CB321C38875CCA82128CC77EED1C545319AE8` (previous key `4E32B2E37802A0EBF4F80C4EF75A8C4DDB4B61EE` retired)
- **AUR:** `network-monitor-qt-bin` (`1.1.1` files ready with the CI-built `.deb` SHA-256; no AUR account yet, and registration is behind an anti-bot challenge)
- **GitHub Discussions:** announcements enabled; 1.1.0 announcement post <https://github.com/AsemShahen/NetworkMonitor/discussions/2>
- **AppImageHub:** one-file PR <https://github.com/AppImage/appimage.github.io/pull/10786> merged on 2026-11-02 (test passed on `v1.0.4`; the `v1.1.0` retest passed 2026-12-03 (PR `13001`); the v1.0.3 dark-default and missing-update-information warnings are resolved)
- **Show HN:** <https://news.ycombinator.com/item?id=50268737> was submitted but is now marked `[dead]`; there is no live Hacker News post.
- **News tips:** sent from <asemshahen5@gmail.com> to `news@phoronix.com` and `contact@omgubuntu.co.uk` on 2026-11-09; no reply yet.
- **Reddit:** r/linux post <https://www.reddit.com/r/linux/comments/1xhdqqs/network_monitor_perapp_bandwidth_monitor_with/> was removed by AutoModerator because the account has 1 karma; an r/linuxapps retry hit Reddit's rate limit/error, so there is no live Reddit post yet.

> 1.1.1 adds optional, disabled-by-default UDP/QUIC accounting and security
> hardening. The drafts below are updated for 1.1.1; the earlier 1.1.0
> channel-specific launch kit remains in `docs/LAUNCH_v1.1.0.md` and
> `docs/LAUNCH_v1.1.0_AR.md`.

## One-line pitch

> Network Monitor shows accurate Netlink-based download and upload speeds for
> every Linux application, keeps monthly usage, blocks apps with nftables, and
> adds optional UDP/QUIC accounting plus a Security & Threats tab with local
> heuristics, optional IP/file reputation checks, and confirmed IP blocking.

## Short description

Network Monitor is a light/dark, bilingual (English/Arabic) desktop monitor
for Debian/Ubuntu and Fedora. It uses native Netlink counters for accurate
per-application download/upload rates, with `ss` and `/proc/net` fallbacks. It
shows active connections, executable paths, CPU/RSS, session totals, monthly
and daily usage with separate table and chart tabs plus CSV export, and an
interactive traffic chart. An optional background collector keeps usage
updated while the app is closed, using a systemd user service with single-writer
SQLite coordination. Blocking is
real: a polkit-authenticated helper applies cgroup v2 and nftables rules, with a
persistent blocklist and import/export.

Version 1.1.1 adds optional, disabled-by-default **UDP/QUIC accounting** through a separate systemd service (cgroup v2 + nftables, no eBPF) while keeping TCP-only as the default, and hardens update and helper security. It also includes the **Security & Threats** tab introduced in 1.1.0. Local heuristics highlight
temporary executable paths, common mining ports, and upload spikes. Optional
checks use the user's own API keys for AbuseIPDB/VirusTotal IP reputation and
MalwareBazaar/VirusTotal file hashes, with local SQLite caching and confirmed
IP blocking. Local checks work offline.

It is local-first: it reads `/proc` and does not need an account or a cloud
service. The interface defaults to English and switches instantly to Arabic
with full RTL support.

## Show HN

**Submitted (now `[dead]`):** <https://news.ycombinator.com/item?id=50268737>

**Title:** Show HN: Network Monitor – per-app bandwidth and a new security tab for Linux

**Body:**

I built Network Monitor because I wanted to see which Linux application was
using the network, not just the total interface speed.

It shows live per-process download/upload rates, active connections,
executable paths, session totals, and a time-series chart. You can search,
sort, hide idle processes, and export the visible names. Blocking is not a
mock: it uses cgroup v2 and nftables through a polkit-authenticated helper,
with a persistent blocklist and import/export.

Version 1.1.1 adds optional, disabled-by-default UDP/QUIC accounting through a separate systemd service using cgroup v2 and nftables (no eBPF), plus security hardening. It also includes the Security & Threats tab: Local heuristics flag
executables running from temporary paths, connections to common mining ports,
and upload spikes. If you add your own API keys, it can also check remote IPs
through AbuseIPDB/VirusTotal and file hashes through MalwareBazaar/VirusTotal.
Results are cached locally in SQLite, and remote IPs can be blocked after
confirmation. Local checks work offline; there is no telemetry.

The UI is bilingual English/Arabic with full RTL support and defaults to
English. It is GPL-3.0-or-later, local-first, and reads `/proc`; there is no
account or telemetry.

Packages: `.deb`, `.rpm`, and `.AppImage` on GitHub Releases. A signed APT/RPM
repository is available on GitHub Pages. I would especially appreciate
feedback on the security heuristics, packaging, Fedora/RHEL compatibility, and
the blocking helper.

## Reddit

Use the version that fits each community; do not post the same text to every
subreddit at once.

**Attempted in r/linux (removed by AutoModerator: account has 1 karma):**
<https://www.reddit.com/r/linux/comments/1xhdqqs/network_monitor_perapp_bandwidth_monitor_with/>

### r/linux

**Title:** Network Monitor: per-app bandwidth monitor with real nftables blocking

I released Network Monitor 1.1.1, a GPL-3.0-or-later desktop app for Linux. It
uses native Netlink counters to show accurate per-application download/upload
speeds, connections, executable paths, session totals, and monthly/daily usage.
Version 1.1.1 adds optional, disabled-by-default **UDP/QUIC accounting** with a separate `network-monitor-accounting.service` (cgroup v2 + nftables, no eBPF) and security hardening. The **Security & Threats** tab introduced in 1.1.0 provides: local heuristics for temporary
executable paths, common mining ports, and upload spikes; optional
AbuseIPDB/VirusTotal IP checks and MalwareBazaar/VirusTotal SHA-256 checks with
your own API keys; local SQLite caching; and confirmed IP blocking. Local checks
need no API keys. The optional background collector keeps usage updated while
the app is closed, using a systemd user service with single-writer SQLite
coordination. It can block apps with cgroup v2 + nftables via polkit, and the UI
is English/Arabic with RTL support. The in-app updater checks signed GitHub
releases and can update manual, AppImage, deb, rpm, and Flatpak installs.

It is packaged as `.deb`, `.rpm`, and `.AppImage`. The source and release notes
are here: <https://github.com/AsemShahen/NetworkMonitor>

I am looking for feedback on the security heuristics, packaging, and on which
distro/desktop combinations need more testing.

### r/Ubuntu

**Title:** Per-app network monitor with blocking for Ubuntu (deb + signed repo)

I published Network Monitor 1.1.1 for Ubuntu/Debian. It uses native Netlink
counters to show accurate per-app download/upload rates and monthly/daily
usage, and adds a **Security & Threats** tab with local heuristics, optional
AbuseIPDB/VirusTotal IP checks, SHA-256 file checks, and confirmed IP blocking.
It can block selected applications with cgroup v2 + nftables through a polkit
helper. The optional background collector keeps usage updated while the app is
closed, and the in-app updater verifies signed checksums before installing.
There is a `.deb` on GitHub Releases and a signed APT repository on GitHub
Pages.

Install instructions and the refreshed screenshot gallery:
<https://github.com/AsemShahen/NetworkMonitor#a-visual-tour>

### r/Fedora

**Title:** Network Monitor 1.1.1 RPM: per-app bandwidth, security findings, and nftables blocking

I published a Fedora/RHEL RPM for Network Monitor, a per-application bandwidth
monitor with real blocking through cgroup v2 + nftables and polkit. Version
1.1.1 adds optional, disabled-by-default **UDP/QUIC accounting** through a
separate systemd service using cgroup v2 + nftables (no eBPF) and security
hardening. It also includes the **Security & Threats** tab with local
heuristics, optional AbuseIPDB/VirusTotal IP checks, SHA-256 file checks, local
SQLite caching, and confirmed IP blocking. The UI is English/Arabic with RTL
support; the optional
background collector keeps usage updated while the app is closed, and the
in-app updater verifies signed release checksums before installing. The Fedora
package-review source RPM is attached to the release for bug `2568606`.

RPM: <https://github.com/AsemShahen/NetworkMonitor/releases/tag/v1.1.1>
Source RPM: <https://github.com/AsemShahen/NetworkMonitor/releases/download/v1.1.1/network-monitor-1.1.1-1.fc45.src.rpm>
Signed RPM repository: <https://asemshahen.github.io/NetworkMonitor/>

Feedback on Fedora packaging and SELinux/nftables behavior is welcome.

### r/archlinux

**Title:** network-monitor-qt-bin: per-app bandwidth monitor with blocking

I prepared an AUR package, `network-monitor-qt-bin`, for Network Monitor. It
unpacks the official `.deb` release and installs the app, helper, polkit
policy, icons, and desktop file.

Upstream: <https://github.com/AsemShahen/NetworkMonitor>
AUR: `yay -S network-monitor-qt-bin` (once accepted)

The name is different from the existing `network-monitor-bin`, which belongs
to another project.

### r/ArabicLinux / Arabic communities

**Title:** مراقب الشبكة: راقب استهلاك كل تطبيق واحظره على لينكس

أصدرت Network Monitor 1.1.1، تطبيقًا مفتوح المصدر (GPL-3.0-or-later)
لمراقبة سرعة التنزيل والرفع لكل تطبيق على لينكس، مع حظر فعلي عبر cgroup v2
وnftables ومصادقة polkit. يضيف الإصدار 1.1.1 محاسبة UDP/QUIC اختيارية ومعطّلة افتراضيًا عبر خدمة systemd منفصلة (cgroup v2 + nftables بدون eBPF) وتقوية أمنية، مع تبويب **الأمان والتهديدات**:
فحص محلي للمسارات المؤقتة ومنافذ التعدين وارتفاعات الرفع، وفحص اختياري لسمعة
عناوين IP عبر AbuseIPDB/VirusTotal وبصمات SHA-256 عبر MalwareBazaar/VirusTotal
بمفاتيح API الخاصة بك، وذاكرة SQLite محلية، وحظر مؤكد لعناوين IP. الفحوص
المحلية تعمل دون مفاتيح. الواجهة إنجليزية وعربية مع دعم كامل للاتجاه من
اليمين إلى اليسار، والافتراضي إنجليزي. يتحقق المحدّث الداخلي من البصمات
الموقّعة قبل تثبيت تحديثات /opt وAppImage وdeb وrpm وFlatpak.

الحزم: `.deb` و`.rpm` و`.AppImage`، ومستودع APT/RPM موقّع.
المصدر والتنزيل:
<https://github.com/AsemShahen/NetworkMonitor/releases/tag/v1.1.1>

يسعدني اختباركم على توزيعاتكم، خصوصًا Fedora وArch وopenSUSE.

## Linux news tips

Send a short, factual note with a link and a screenshot to:

- Phoronix: <https://www.phoronix.com/contact>
- OMG! Ubuntu: <https://www.omgubuntu.co.uk/contact>
- It's FOSS: <https://itsfoss.com/contact/>
- Linux Uprising: <https://www.linuxuprising.com/p/contact.html>
- Fedora Magazine: <https://fedoramagazine.org/contribute/>
- Ubuntu Discourse (community news): <https://discourse.ubuntu.com/>

Suggested subject: `Network Monitor 1.1.1: per-app bandwidth, security findings, and nftables blocking for Linux`

Suggested body:

> Network Monitor 1.1.1 is a GPL-3.0-or-later desktop app for Linux that uses
> native Netlink counters for accurate per-application download/upload speeds,
> stores monthly/daily usage, and can block selected apps with cgroup v2 +
> nftables through a polkit helper. The new Security & Threats tab adds local
> heuristics for temporary executable paths, mining ports, and upload spikes,
> plus optional AbuseIPDB/VirusTotal IP checks, SHA-256 file checks through
> MalwareBazaar/VirusTotal, local SQLite caching, and confirmed IP blocking. It
> ships as `.deb`, `.rpm`, and `.AppImage`, has a signed APT/RPM repository, and
> a bilingual English/Arabic UI with RTL support. The refreshed screenshots and
> release notes:
> https://github.com/AsemShahen/NetworkMonitor/releases/tag/v1.1.1

## SEO

**Title:** Network Monitor — per-application bandwidth monitor and blocker for Linux

**Meta description:** See live download and upload speeds for every Linux
application, inspect connections, and block apps with cgroup v2 + nftables.
English/Arabic UI, deb/rpm/AppImage, GPL-3.0-or-later.

**Keywords:** Linux network monitor, per-app bandwidth monitor, per-process
network usage, nftables app blocker, cgroup v2 network blocking, Arabic Linux
app, RTL network monitor, Ubuntu network monitor, Fedora network monitor,
AppImage network monitor, open source bandwidth monitor.

Use the GitHub repository description and topics:

`linux`, `network-monitor`, `bandwidth-monitor`, `nftables`, `cgroup-v2`,
`pyside6`, `qt6`, `arabic`, `rtl`, `appimage`, `debian`, `fedora`, `gpl-3-0`.

## Demo video (30–45 seconds)

1. Open on the Live tab. Show two or three applications with changing rates.
2. Switch to Chart and let the graph move.
3. Search for an app, then select it and press **Block selected**.
4. Authenticate with polkit. Show the app in **Blocked apps**.
5. Open **Settings → Language** and switch to Arabic; show the RTL layout.
6. End on the About card with the author and email, then the release URL.

Record at 1366×738 or 1920×1080, 30 fps, no notifications. Use the screenshots
in `docs/screenshots/` as thumbnails.

## Launch checklist

- [x] `gh-pages` branch pushed and Pages enabled.
- [x] `https://asemshahen.github.io/NetworkMonitor/` returns the repository page.
- [x] `apt/dists/stable/InRelease` verifies with the published key.
- [x] `rpm/x86_64/repodata/repomd.xml.asc` verifies with the published key.
- [ ] AUR `network-monitor-qt-bin` pushed and visible (blocked: no AUR account yet; registration presents an anti-bot challenge).
- [x] AppImageHub PR opened (one file only), test passed, and merged on 2026-11-02.
- [x] AppImageHub test passes on `v1.0.4` (v1.0.1 missed `libxkbcommon-x11`; v1.0.2 referenced glibc 2.38; v1.0.3 was built on Ubuntu 22.04; v1.0.4 resolves the dark default and adds `.zsync` update information).
- [x] AppImageHub retest passed on `v1.1.0` (2026-12-03, PR `13001`).
- [ ] Re-test the `v1.1.1` AppImage on AppImageHub after the UDP accounting and security changes.
- [x] README screenshots render on GitHub.
- [x] Release notes mention the signed repository, AUR, and AppImageHub status.
- [x] Post Show HN: <https://news.ycombinator.com/item?id=50268737>
- [x] Attempt r/linux: <https://www.reddit.com/r/linux/comments/1xhdqqs/network_monitor_perapp_bandwidth_monitor_with/> (removed by AutoModerator; account has 1 karma)
- [ ] Post one subreddit: r/linuxapps retry hit Reddit's rate limit/error; wait or build account history.
- [ ] Wait for feedback before cross-posting.
- [ ] Send three Linux news tips with a screenshot.
- [x] Add the repository URL to the GitHub repository homepage field.
