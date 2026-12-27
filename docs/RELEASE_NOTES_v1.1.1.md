# Network Monitor 1.1.1

Network Monitor 1.1.1 adds **optional UDP/QUIC accounting** while keeping the
default behavior unchanged and explicitly TCP-only.

## Highlights

- **Optional UDP/QUIC accounting.** A separate system service,
  `network-monitor-accounting.service`, measures UDP (including QUIC) per
  application for IPv4 and IPv6 using cgroup v2 + nftables. It does not use
  eBPF and stores no administrator password in the application.
- **Off by default.** The service unit is installed by the `.deb`, `.rpm`,
  AUR, and source installers, but it is **not enabled or started** by
  installation. Until you enable both the service and the in-app setting, all
  speeds, totals, charts, and CSV exports remain labelled TCP-only.
- **Honest coverage.** UDP is measured at the IP layer (IP and UDP headers are
  included), kept separate from TCP payload counters. Coverage is marked
  `full`, `partial`, or `none`. Sockets opened before a process was moved into
  its accounting cgroup are missed and reported as partial; intervals without
  polling are recorded as gaps and never attributed to an application.
- **No conflict with blocking.** The service uses its own cgroup tree
  (`/sys/fs/cgroup/network-monitor-accounting/<uid>/<leaf>`) and its own
  nftables table (`inet network_monitor_acct`), separate from the blocking
  helper's tree and table.
- **Settings and diagnostics.** Settings includes an optional UDP/QUIC
  accounting switch with service and coverage status; Diagnostics reports the
  reason when the service or `nftables` is unavailable.
- **Structured storage and CSV.** The database adds separate UDP/IP byte
  columns and accounting coverage periods. CSV exports include
  `measured_scope` and separate UDP download/upload columns.
- **Cleaner desktop integration.** The desktop and AppStream metadata now use
  the reverse-DNS ID `com.networkmonitor.app.desktop`, include the `System`
  category, and pass `desktop-file-validate` and `appstreamcli validate`
  strictly without warnings.
- **Readable Security & Threats tables.** Both tables now keep a usable minimum
  height, the tab scrolls when the window is short, and empty results show a
  clear placeholder row instead of a blank table.
- **Security hardening.** Configuration files and the local reputation cache
  are created owner-only (`0600`). The updater requires detached signatures to
  chain to the pinned primary fingerprint, validates release versions and asset
  names, and rejects unsafe manual-update archives (absolute paths, `..`,
  links, devices, setuid/setgid) before requesting privileges. The privileged
  helper locates `nft` in sbin directories, validates bulk apply requests, and
  matches rule comments literally. Dialog and label text from external data is
  rendered as plain text.

## Limits

- Loopback (`lo`), forwarded traffic, tunnel-inner packets, raw sockets, and
  kernel traffic without an application socket are not counted.
- On input, packets that nftables cannot associate with a socket are not
  counted and coverage is reported as partial.
- Real-kernel validation with `nft` and cgroup v2 on Debian, Fedora, and Arch
  still needs to be performed on a system with administrator rights and
  `nftables` installed. On Fedora/RHEL, SELinux may require an allow policy
  before the service can manage nftables and cgroup v2.
- If the service is stopped or unavailable, the application returns to the
  truthful TCP-only presentation and never shows a misleading zero.

## Enabling

```bash
sudo systemctl enable --now network-monitor-accounting.service
sudo systemctl status network-monitor-accounting.service
```

Then enable **Settings → UDP/QUIC accounting (optional)** in the application.
To stop using it:

```bash
sudo systemctl disable --now network-monitor-accounting.service
```

## Assets

- `network-monitor_1.1.1_amd64.deb` — Debian/Ubuntu
- `network-monitor-1.1.1-1.x86_64.rpm` — Fedora/RHEL
- `NetworkMonitor-1.1.1-x86_64.AppImage` — portable
- `NetworkMonitor-1.1.1-x86_64.AppImage.zsync` — AppImageUpdate metadata
- `NetworkMonitor-1.1.1-linux-x86_64.tar.gz` — manual `/opt` updater archive
- `SHA256SUMS` — release file checksums
- `network-monitor-1.1.1-1.fc45.src.rpm` — Fedora review source RPM (not listed in `SHA256SUMS`)

Download: <https://github.com/AsemShahen/NetworkMonitor/releases/tag/v1.1.1>

Verify the download:

```bash
sha256sum -c SHA256SUMS
```

## Notes

- The full automated test suite currently passes with 113 tests.
- Existing databases are migrated safely with new columns; historical values
  are not relabeled as UDP retroactively.
- Documentation: see `docs/UDP_ACCOUNTING_DESIGN_AR.md`,
  `docs/INSTALL.md`, `docs/INSTALL_AR.md`, `README.md`, and `README_AR.md`.

---

# Network Monitor 1.1.1 — بالعربية

يضيف الإصدار 1.1.1 **محاسبة UDP/QUIC اختيارية** مع إبقاء السلوك الافتراضي كما
هو وموسومًا صراحةً بأنه TCP فقط.

## أبرز التغييرات

- **محاسبة UDP/QUIC اختيارية.** خدمة نظامية منفصلة
  `network-monitor-accounting.service` تقيس UDP (بما فيها QUIC) لكل تطبيق على
  IPv4 وIPv6 عبر cgroup v2 + nftables، بدون eBPF ودون تخزين كلمة مرور المدير.
- **معطّلة افتراضيًا.** تثبّت الحزم `.deb` و`.rpm` وAUR والتثبيت من المصدر وحدة
  الخدمة لكنها **لا تفعّلها ولا تشغّلها**. إلى أن يفعّل المستخدم الخدمة والإعداد
  في التطبيق تبقى كل السرعات والإجماليات والمخططات وتصدير CSV موسومة TCP فقط.
- **تغطية صادقة.** تُقاس UDP عند طبقة IP (مع رؤوس IP وUDP) وتبقى منفصلة عن
  عدّادات حمولة TCP، وتُوسم التغطية `full` أو `partial` أو `none`. المقابس
  المفتوحة قبل نقل العملية إلى cgroup المحاسبة لا تُحتسب وتُوسم جزئية، وفترات
  الصمت تُسجَّل كفجوات ولا تُنسب إلى أي تطبيق.
- **دون تعارض مع الحظر.** تستخدم الخدمة شجرة cgroup خاصة
  (`/sys/fs/cgroup/network-monitor-accounting/<uid>/<leaf>`) وجدول nftables
  خاصًا (`inet network_monitor_acct`) منفصلين عن مساعد الحظر.
- **الإعدادات والتشخيص.** مفتاح اختياري لحالة الخدمة والتغطية في الإعدادات،
  وسبب التعذر في التشخيص عند غياب الخدمة أو `nftables`.
- **قاعدة البيانات وCSV.** أعمدة منفصلة لبايتات UDP/IP وفترات تغطية، وعمود
  `measured_scope` مع أعمدة UDP منفصلة في CSV.
- **تكامل أنظف مع سطح المكتب.** تستخدم ملفات سطح المكتب وAppStream الآن
  المعرّف العكسي `com.networkmonitor.app.desktop` وتضم التصنيف `System`،
  وتجتاز `desktop-file-validate` و`appstreamcli validate` بصرامة ودون تحذيرات.
- **جداول الأمان والتهديدات أوضح.** يحتفظ الجدولان بارتفاع أدنى مناسب، ويصبح
  التبويب قابلًا للتمرير عند قصر النافذة، وتعرض النتائج الفارغة رسالة واضحة
  بدل جدول فارغ.
- **تقوية أمنية.** تُنشأ ملفات الإعدادات وذاكرة السمعة المحلية بأذونات المالك فقط
  (`0600`). يشترط المحدّث أن ترتبط التوقيعات المنفصلة بالبصمة الأساسية المثبّتة،
  ويتحقق من أرقام الإصدار وأسماء الأصول، ويرفض أرشيفات التحديث اليدوي غير
  الآمنة (المسارات المطلقة و`..` والروابط والأجهزة وsetuid/setgid) قبل طلب
  الصلاحيات. يعثر المساعد المميز على `nft` في مجلدات sbin ويتحقق من طلبات
  التطبيق الجماعي ويطابق تعليقات القواعد حرفيًا. وتُعرض النصوص القادمة من بيانات
  خارجية كنص عادي في النوافذ والتسميات.

## الحدود

- لا تُحتسب حركة loopback، ولا الحركة المُمرَّرة أو داخل الأنفاق أو مقابس raw
  أو حركة النواة بلا مقبس تطبيق.
- في مسار الإدخال لا تُحتسب الحزم التي لا يستطيع nftables ربطها بمقبس وتُوسم
  التغطية جزئية.
- ما زال التحقق الميداني على أنظمة فعلية مع `nft` وcgroup v2 وصلاحيات المدير
  مطلوبًا على Debian وFedora وArch. على Fedora/RHEL قد تحتاج SELinux سياسة سماح.
- عند توقف الخدمة أو تعذرها يعود التطبيق إلى عرض TCP فقط بصدق دون صفر مضلل.

## التفعيل

```bash
sudo systemctl enable --now network-monitor-accounting.service
sudo systemctl status network-monitor-accounting.service
```

ثم فعّل **الإعدادات ← محاسبة UDP/QUIC (اختيارية)**. للإيقاف:

```bash
sudo systemctl disable --now network-monitor-accounting.service
```

## الملاحظات

- اجتازت الاختبارات الآلية الحالية 113 اختبارًا.
- تُرحَّل قواعد البيانات الحالية بأمان دون إعادة وسم القيم التاريخية كـUDP.
