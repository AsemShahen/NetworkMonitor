# Official publishing channels

This document separates official distribution repositories from app stores,
and records what is ready, what needs an account, and what needs human review.
Do not describe a channel as live until the responsible service accepts it.

## Current status

| Channel | Type | Status | Remaining work |
|---|---|---|---|
| GitHub Releases | direct release | `v1.1.1` published | none |
| GitHub Discussions | community forum | enabled | announcement posted |
| AppImageHub | app catalog | published; 1.1.0 retest passed 2026-12-03 (PR `13001`); 1.1.1 released | optional 1.1.1 retest |
| Signed APT/RPM repository on GitHub Pages | third-party signed repository | live; serves `v1.1.1` | none |
| AUR | community repository | `1.1.1` files ready, not published | no AUR account yet; registration is behind an anti-bot challenge |
| Official Debian | distribution repository | source accepted by Mentors; RFS `1153391` closed without sponsorship; ITP `1155824` open | Revisit after adoption/track record |
| Official Fedora | distribution repository | review bug `2568606` filed; 1.1.1 SRPM attached to the release; `fedora-review?` set | package reviewer and sponsor |
| Snap Store | app store | name `network-monitor-desktop` reserved | choose confinement architecture and pass manual review |
| Flathub | app store | not suitable yet | sandbox redesign and Flathub policy compliance |

## GitHub Discussions

GitHub Discussions is enabled for release announcements and user questions.
The 1.1.0 announcement is posted in the Announcements category (the 1.1.1 release is also published):

<https://github.com/AsemShahen/NetworkMonitor/discussions/2>

## Phase 1: Debian and Fedora

The new source packaging uses distribution-provided Python and Qt libraries
instead of the bundled runtime:

- `debian/` for Debian and Ubuntu.
- `packaging/fedora/network-monitor.spec` for Fedora.
- `/usr/share/network-monitor/distro-managed` tells the in-app updater to send
  users to the package manager instead of replacing a distro package with a
  GitHub package.
- `.github/workflows/distro-packages.yml` builds both packages in Debian and
  Fedora containers.

The `distro-packages` workflow builds both packages in Debian and Fedora
containers. The 1.1.1 main-branch run passed for both jobs after the Debian
container installs `pybuild-plugin-pyproject`, including the AppStream and
desktop-file checks. The tag run was created before that CI fix and failed only
on the missing Debian build dependency.

### Current submission state

The Debian source package was accepted by Debian Mentors:

- Upload: `network-monitor 1.0.9-3`, uploaded 2026-11-08 02:07 UTC.
- Package page: <https://mentors.debian.net/package/network-monitor/>
- The source tree now contains a prepared `1.1.1-1` entry for the next upload.
- Sponsor status: **not sponsored; RFS closed 2026-11-29**.
- The package is not in the Debian archive yet.
- RFS bug: <https://bugs.debian.org/1153391> (closed, not sponsored).
- ITP bug: <https://bugs.debian.org/1155824> (filed 2026-11-29).
- The RFS email was sent from `asemshahen5@gmail.com` to
  `submit@bugs.debian.org` on 2026-11-08. See `docs/DEBIAN_RFS.md` for the
  template; the sent message is preserved in `docs/DEBIAN_RFS.eml`.
- The packaging `Vcs-Git` and `Vcs-Browser` fields now point to the public
  Salsa repository. A status update was posted to the RFS as message #10 on
  2026-11-19, covering the Salsa repository, the prepared `1.1.0-1` package,
  and the 57 passing upstream tests.
- On 2026-11-29 a Debian reviewer asked for the relevance and maturity case.
  The response was posted as message #22, the ITP was filed as `1155824`, and
  the `moreinfo` tag was removed. The reviewer then closed the RFS without
  sponsorship, explaining that the project should first establish a user base
  and a development/use track record. The ITP remains open; revisit Debian
  after that evidence exists. Do not reopen the RFS or re-upload immediately.

The Fedora review request is filed:

- Bug: <https://bugzilla.redhat.com/show_bug.cgi?id=2568606>
- Source RPM:
  <https://github.com/AsemShahen/NetworkMonitor/releases/download/v1.1.1/network-monitor-1.1.1-1.fc45.src.rpm>
- Source RPM SHA-256:
  `02ecebeee1e5937188edfc833a6a58f8a3379efa63a2310aa004b0f00de8b621`
- Status: `NEW`, with `fedora-review?` requested; the bug description and latest
  comment `19295882` still reference the 1.1.0 spec/SRPM URLs. Waiting for a
  Fedora package reviewer and sponsor.
- `fedora-review-service` was triggered with the public source RPM URL.
- The Fedora spec in the source tree is 1.1.1, and the 1.1.1 source RPM is attached to the `v1.1.1` release (the review bug still references the 1.1.0 SRPM). The package remains blocked by
  `FE-NEEDSPONSOR`. The source RPM is a review artifact, not part of
  `SHA256SUMS`, and is ignored by the in-app updater.

### Required user actions

1. Debian RFS `1153391` is closed without sponsorship. Keep ITP `1155824`
   open, build adoption and a public development/use track record, then request
   sponsorship again. Do not reopen the closed RFS now.
2. Monitor Fedora bug `2568606` and answer reviewer comments. A Fedora reviewer
   and sponsor are still required.
3. Salsa re-registration succeeded with username `asemshahen` and email
   `asemshahen5@gmail.com`. Thomas Goirand (zigo) approved the account on
   2026-11-13, and the Debian GitLab confirmation email was completed
   successfully. The account can now sign in at <https://salsa.debian.org>
   with the user's password. Salsa access does not grant Debian package upload
   rights; the RFS was closed without sponsorship. A public packaging mirror is
   available at <https://salsa.debian.org/asemshahen/network-monitor> (branch
   `main`, including `debian/`). It is a review reference, not an official
   upload; the Mentors package remains 1.0.9-3 and neither 1.1.0-1 nor
   1.1.1-1 has been uploaded.
4. AUR registration currently presents an anti-bot challenge. Create an
   account in a browser when available, then upload `packaging/aur/`.

These channels are the closest route to listing inside GNOME Software, KDE
Discover, and Ubuntu App Center because those stores read the distribution
repositories.

Note: the current AppStream ID is `com.networkmonitor.app.desktop`, a
reverse-DNS ID. The desktop file and AppStream metadata pass strict validation
without warnings and are ready for a Flathub submission.

## Phase 2: Snap Store

The full application needs `/proc`, cgroup v2, and nftables access. The nearest
route is `confinement: classic`, which requires manual Snap Store review.

One of these must be resolved first:

- run the blocking helper as a root snap service and communicate over a local
  socket, or
- publish a monitoring-only variant and document the limitation.

The Snap name `network-monitor` is owned by another publisher. The available
name `network-monitor-desktop` was reserved on 2026-11-08 and is now listed
under Snapcraft → My snaps → Registered snap names. Registrations are subject
to manual review, with a target of 30 days.

A `snapcraft` build and a decision on the privileged-helper architecture are
still required before the first upload.

## Phase 3: Flathub

Flathub is the main Linux app store, but the current architecture is not a
direct fit:

- Flatpak isolates processes, so the UI cannot inspect host applications
  through `/proc` in the way per-application monitoring needs.
- cgroup v2 and nftables blocking needs a host helper outside the normal
  sandbox model.
- Flathub policy explicitly prohibits an AI agent from opening the submission
  PR or generating the manifest and review messages.

The user must author and submit the Flatpak themselves, or a separate
monitoring-only variant must be designed and approved.

## Rule

Do not claim a channel is live before it is accepted. Locally prepared
packaging is not a store listing.
