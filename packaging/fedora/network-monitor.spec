%global _description %{expand:
Network Monitor shows live download and upload speeds for each application
using native Linux Netlink counters, with automatic fallbacks when Netlink is
unavailable. It lists active connections, executable paths, session totals,
and monthly and daily usage with CSV export.

Selected applications can be blocked with cgroup v2 and nftables through a
small PolicyKit-authenticated helper. The Security & Threats tab adds local
heuristics, optional IP and file reputation checks, and confirmed IP blocking.
The interface is available in English and Arabic and supports right-to-left
layouts.}

Name:           network-monitor
Version:        1.1.1
Release:        1%{?dist}
Summary:        Per-application network monitor with usage tracking and blocking
License:        GPL-3.0-or-later
URL:            https://github.com/AsemShahen/NetworkMonitor
Source0:        %{url}/archive/refs/tags/v%{version}.tar.gz#/%{name}-%{version}.tar.gz
BuildArch:      noarch

BuildRequires:  python3-devel
BuildRequires:  pyproject-rpm-macros
BuildRequires:  python3dist(setuptools)
BuildRequires:  python3dist(wheel)
BuildRequires:  desktop-file-utils
BuildRequires:  appstream
BuildRequires:  libappstream-glib

Requires:       python3-pyside6
Requires:       python3-pyqtgraph
Requires:       python3-pyroute2
Requires:       python3-numpy
Requires:       nftables
Requires:       iproute
Requires:       polkit

%description
%{_description}

%prep
%autosetup -n NetworkMonitor-%{version}

%generate_buildrequires
%pyproject_buildrequires -r

%build
%pyproject_wheel

%install
%pyproject_install
%pyproject_save_files netmon

install -Dm755 bin/network-monitor-helper \
    %{buildroot}%{_libexecdir}/network-monitor/network-monitor-helper
install -Dm644 data/org.networkmonitor.helper.policy \
    %{buildroot}%{_datadir}/polkit-1/actions/org.networkmonitor.helper.policy
install -Dm644 data/com.networkmonitor.app.desktop \
    %{buildroot}%{_datadir}/applications/com.networkmonitor.app.desktop
install -Dm644 data/network-monitor-accounting.service \
    %{buildroot}%{_unitdir}/network-monitor-accounting.service
install -Dm644 data/com.networkmonitor.app.metainfo.xml \
    %{buildroot}%{_datadir}/metainfo/com.networkmonitor.app.metainfo.xml
install -Dm644 data/network-monitor.1 \
    %{buildroot}%{_mandir}/man1/network-monitor.1
install -Dm644 data/network-monitor.svg \
    %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/network-monitor.svg
for size in 64 128 256 512; do
    install -Dm644 "data/network-monitor-${size}.png" \
        "%{buildroot}%{_datadir}/icons/hicolor/${size}x${size}/apps/network-monitor.png"
done
install -Dm644 /dev/null \
    %{buildroot}%{_datadir}/network-monitor/distro-managed

%check
%pyproject_check_import netmon
desktop-file-validate %{buildroot}%{_datadir}/applications/com.networkmonitor.app.desktop
appstreamcli validate --no-net %{buildroot}%{_datadir}/metainfo/com.networkmonitor.app.metainfo.xml

%post
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database %{_datadir}/applications >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q %{_datadir}/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v systemctl >/dev/null 2>&1; then
    systemctl daemon-reload >/dev/null 2>&1 || true
fi

%postun
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database %{_datadir}/applications >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q %{_datadir}/icons/hicolor >/dev/null 2>&1 || true
fi

%files -f %{pyproject_files}
%license LICENSE
%doc README.md README_AR.md docs/SECURITY_TAB.md
%{_bindir}/network-monitor
%{_libexecdir}/network-monitor/network-monitor-helper
%{_datadir}/applications/com.networkmonitor.app.desktop
%{_unitdir}/network-monitor-accounting.service
%{_datadir}/metainfo/com.networkmonitor.app.metainfo.xml
%{_datadir}/polkit-1/actions/org.networkmonitor.helper.policy
%{_datadir}/icons/hicolor/64x64/apps/network-monitor.png
%{_datadir}/icons/hicolor/128x128/apps/network-monitor.png
%{_datadir}/icons/hicolor/256x256/apps/network-monitor.png
%{_datadir}/icons/hicolor/512x512/apps/network-monitor.png
%{_datadir}/icons/hicolor/scalable/apps/network-monitor.svg
%{_datadir}/network-monitor/distro-managed
%{_mandir}/man1/network-monitor.1*

%changelog
* Sun Dec 27 2026 Asem Shahen <asemshahen5@gmail.com> - 1.1.1-1
- Update to the upstream 1.1.1 release
- Add optional UDP/QUIC accounting service using cgroup v2 and nftables (no eBPF)
- Install the accounting systemd unit disabled by default
* Mon Nov 09 2026 Asem Shahen <asemshahen5@gmail.com> - 1.1.0-1
- Update to the upstream 1.1.0 release
- Add the Security & Threats tab with local and reputation-based checks
- Keep using distribution-provided Python and Qt dependencies
* Sat Nov 07 2026 Asem Shahen <asemshahen5@gmail.com> - 1.0.9-1
- Update to the upstream 1.0.9 release
- Defer in-app updates to the Fedora package manager
- Use distribution-provided Python and Qt dependencies
* Sat Nov 07 2026 Asem Shahen <asemshahen5@gmail.com> - 1.0.8-1
- Initial Fedora package from the upstream 1.0.8 release
- Use distribution-provided Python and Qt dependencies
- Install the PolicyKit helper and mark the package as distro-managed
