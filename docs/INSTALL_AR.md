# دليل التثبيت على جهاز جديد

## طرق التثبيت السريعة

### Debian / Ubuntu من مستودع APT الموقّع

```bash
sudo install -d -m 0755 /etc/apt/keyrings
curl -fsSL https://asemshahen.github.io/NetworkMonitor/keys/network-monitor.asc \
  | sudo gpg --dearmor --yes -o /etc/apt/keyrings/network-monitor.gpg
echo "deb [signed-by=/etc/apt/keyrings/network-monitor.gpg] https://asemshahen.github.io/NetworkMonitor/apt stable main" \
  | sudo tee /etc/apt/sources.list.d/network-monitor.list
sudo apt update
sudo apt install network-monitor
```

### Fedora / RHEL من مستودع RPM الموقّع

```bash
sudo curl -fsSL https://asemshahen.github.io/NetworkMonitor/rpm/network-monitor.repo \
  -o /etc/yum.repos.d/network-monitor.repo
sudo dnf install network-monitor
```

بصمة مفتاح التوقيع:
`D53CB321C38875CCA82128CC77EED1C545319AE8`.

> إذا أضفت المستودع قبل 2026-10-28، فأعد استيراد المفتاح العام بالأوامر
> أعلاه. أُعيد نشر المستودع بمفتاح توقيع جديد بعد فقدان المفتاح السابق.

### AppImage

```bash
chmod +x NetworkMonitor-<version>-x86_64.AppImage
./NetworkMonitor-<version>-x86_64.AppImage
```

### التحديثات

يملك الإصدار 1.0.6 وما بعده زر **الإعدادات ← تحديثات التطبيق ← التحقق من
التحديثات**. يدعم المحدّث التثبيت اليدوي في `/opt/network-monitor` وAppImage
و`.deb` و`.rpm` وFlatpak، ويتحقق من `SHA256SUMS` و`SHA256SUMS.asc` قبل
التثبيت، ويستخدم `pkexec` لتثبيتات النظام.

إذا كان لديك تثبيت يدوي في `/opt` من 1.0.5 أو أقدم، فثبّت 1.1.1 مرة واحدة:

```bash
tar -xzf NetworkMonitor-1.1.1-linux-x86_64.tar.gz
sudo ./network-monitor/install.sh
```

بعد ذلك يمكن تثبيت الإصدارات اللاحقة من زر التحديث. يحتفظ المحدّث بنسخة
احتياطية مؤرخة في `/opt` ويسترجعها تلقائياً إذا فشل التثبيت اليدوي.

### الجمع في الخلفية (اختياري)

يضيف الإصدار 1.0.7 خيار **الإعدادات ← الجمع في الخلفية ← جمع الاستهلاك
الشهري أثناء إغلاق Network Monitor**. يثبّت الخيار خدمة مستخدم في systemd
ويفعّلها في `~/.config/systemd/user/network-monitor-collector.service`، ولا
يحتاج صلاحيات الجذر.

تستخدم الخدمة قاعدة البيانات نفسها
`~/.local/share/network-monitor/usage.db`. يمنع قفل `flock` لكاتب واحد على
`usage.db.lock` الواجهة والجامع من الكتابة في الوقت نفسه. تسلّم الواجهة دور
الكتابة إلى الجامع عند بدء الخدمة وتستعيده عند تعطيلها.

تُكتب الحالة في `~/.local/share/network-monitor/collector.json`. يمكن تفعيل
الجمع أو تعطيله من الخيار نفسه في الإعدادات؛ وعند تعطيله يعود حساب
الاستهلاك إلى الواجهة أثناء تشغيلها فقط.

يحتاج الخيار إلى جلسة مستخدم systemd عاملة. وإذا لم تكن systemd متاحة
يُعطَّل الخيار ويستمر التطبيق في الحساب أثناء فتحه.

### Arch Linux (AUR)

اسم الحزمة `network-monitor-qt-bin` (بانتظار القبول في AUR):

```bash
yay -S network-monitor-qt-bin
# أو
paru -S network-monitor-qt-bin
```

> الاسم `network-monitor-bin` في AUR يخص مشروعًا آخر (Rust/GTK4).

### التثبيت من المصدر

```bash
git clone https://github.com/AsemShahen/NetworkMonitor.git
cd NetworkMonitor
./install.sh
network-monitor
```

## 1. المتطلبات
- نظام ديبيان/أوبونتو أو فيدورا بنواة حديثة تدعم **cgroup v2**.
- سطح مكتب Wayland أو X11.
- `pyroute2` لعدّادات Netlink. مرفق داخل حزم الإصدار؛ وعند التثبيت من المصدر ثبّته بالأمر `python3 -m pip install pyroute2`.
- `iproute2` (`ss`) رجوع اختياري ويُوصى به.
- `nftables` و`polkit` للحظر.
- عند غياب Netlink و`ss` يكتشف البرنامج الاتصالات من `/proc/net` فقط دون عدّادات بايت. التطبيقات ذات UDP/QUIC فقط تظهر «السرعة غير متاحة» لعدم توفر عدّادات UDP موثوقة عبر sock_diag. السرعات الإجمالية وإجماليات الجلسة والشهر والمخططات وتصدير CSV هي TCP فقط؛ الصفوف المختلطة TCP+UDP تعرض سرعة TCP مع علامة `*`، ويتضمن CSV العمود `measured_scope=tcp_only`.
- محاسبة UDP/QUIC الاختيارية (معطّلة افتراضيًا) تحتاج `nftables` وcgroup v2 ووحدة الخدمة النظامية المنفصلة `network-monitor-accounting.service`؛ راجع القسم أدناه.

حزم النظام التالية (للقياس الاحتياطي والحظر):

**ديبيان/أوبونتو:**
```bash
sudo apt update
sudo apt install -y iproute2 nftables polkitd pkexec libxcb-cursor0
```

**فيدورا:**
```bash
sudo dnf install -y iproute nftables polkit libxcb
```

> ملاحظة: حزم الإصدار `.deb` و`.rpm` وAppImage تحوي وقت تشغيل مرفقاً (Python وPySide6 وpyqtgraph وnumpy وpyroute2)، فلا يلزم تثبيتها. إذا وُجد `build/runtime` ينسخه `install.sh` إلى `/opt/network-monitor/runtime`؛ وإلا يستخدم التثبيت من المصدر Python النظام.
>
> للحصول على وقت التشغيل المرفق نفسه، نفّذ قبل التثبيت:
>
> ```bash
> ./packaging/build-runtime.sh
> ./install.sh
> ```
>
> وإن لم يتوفر وقت تشغيل مرفق، ثبّت المتطلبات في Python النظام:
>
> ```bash
> python3 -m pip install --user PySide6 pyqtgraph numpy pyroute2
> ```
>
> المساعد المميز يستخدم `python3` النظام (متوفر عادةً في التوزيعات المدعومة).

## 2. نسخ المجلد
انسخ مجلد `Network Monitor` بالكامل إلى الجهاز المستهدف (مثلاً إلى مجلد المنزل).

## 3. التثبيت باستخدام السكريبت
داخل المجلد:
```bash
chmod +x install.sh
./install.sh
```

لا يحتاج السكريبت إلى `sudo` مسبق؛ سيطلبه بنفسه. يقوم بـ:
- نسخ المشروع إلى `/opt/network-monitor`.
- إنشاء مشغّل في `/usr/local/bin/network-monitor` يشير إلى `/opt/network-monitor`.
- تثبيت المساعد المميز في `/usr/libexec/network-monitor/network-monitor-helper`.
- إضافة ملف `.desktop` إلى قائمة التطبيقات.
- تثبيت الأيقونات بعدة أحجام.
- إضافة ملف polkit لطلب الصلاحيات عند الحظر.
- تثبيت وحدة الخدمة النظامية الاختيارية `/usr/lib/systemd/system/network-monitor-accounting.service` لمحاسبة UDP/QUIC (لا تُفعَّل ولا تُشغَّل تلقائيًا).

## 4. التثبيت اليدوي (بديل)
```bash
sudo rm -rf /opt/network-monitor
sudo mkdir -p /opt/network-monitor
sudo cp -r python3 src bin data docs network-monitor /opt/network-monitor/
sudo chmod +x /opt/network-monitor/network-monitor /opt/network-monitor/bin/network-monitor-helper
printf '#!/bin/sh\nexec /opt/network-monitor/network-monitor "$@"\n' | sudo tee /usr/local/bin/network-monitor >/dev/null
sudo chmod +x /usr/local/bin/network-monitor
sudo install -Dm755 /opt/network-monitor/bin/network-monitor-helper /usr/libexec/network-monitor/network-monitor-helper
sudo install -Dm644 /opt/network-monitor/data/com.networkmonitor.app.desktop /usr/share/applications/com.networkmonitor.app.desktop
sudo install -Dm644 /opt/network-monitor/data/com.networkmonitor.app.metainfo.xml /usr/share/metainfo/com.networkmonitor.app.metainfo.xml
sudo cp /opt/network-monitor/data/network-monitor-256.png /usr/share/icons/hicolor/256x256/apps/network-monitor.png
sudo cp /opt/network-monitor/data/org.networkmonitor.helper.policy /usr/share/polkit-1/actions/
sudo install -Dm644 /opt/network-monitor/data/network-monitor-accounting.service /usr/lib/systemd/system/network-monitor-accounting.service
sudo sed -i 's|/usr/bin/network-monitor|/usr/local/bin/network-monitor|' /usr/lib/systemd/system/network-monitor-accounting.service
sudo systemctl daemon-reload
```

> وحدة خدمة محاسبة UDP/QUIC اختيارية ومعطّلة افتراضيًا؛ لا تحتاج إلى تثبيتها إن كنت تريد وضع TCP فقط.

## 5. التحقق
```bash
network-monitor
```
افتح **الإعدادات ← التشخيص**. الإعداد السليم يعرض:

```text
المحرك: netlink — دقيق
Netlink: متوفر
```

إن ظهر أن Netlink غير متوفر، ثبّت `pyroute2` أو أبقِ `iproute2` مثبتاً ليعمل الرجوع إلى `ss`. أما وضع `/proc/net` الأخير فيعرض الاتصالات فقط مع رسالة أن العدّادات غير متوفرة.

تُخزَّن إحصاءات الاستهلاك الشهرية واليومية في
`~/.local/share/network-monitor/usage.db`، وتُحسب فقط أثناء تشغيل
Network Monitor.

### محاسبة UDP/QUIC الاختيارية

محاسبة UDP/QUIC **معطّلة افتراضيًا** ولا تستخدم eBPF. عند تعطيلها يعمل التطبيق بوضعه الحالي تمامًا (TCP فقط). تثبّت الحزم و`install.sh` وحدة `network-monitor-accounting.service` لكنها لا تفعّلها ولا تشغّلها. لتفعيلها مرة واحدة بصلاحيات إدارية:

```bash
sudo systemctl enable --now network-monitor-accounting.service
sudo systemctl status network-monitor-accounting.service
```

ثم فعّل **الإعدادات ← محاسبة UDP/QUIC (اختيارية)** داخل التطبيق. لا يخزّن التطبيق كلمة مرور المدير. تقوم الخدمة بما يلي:

- الاستماع على `/run/network-monitor/accounting.sock` والتحقق من UID كل عميل عبر `SO_PEERCRED`.
- إنشاء شجرة cgroup v2 خاصة بها في `/sys/fs/cgroup/network-monitor-accounting/<uid>/<leaf>` وجدول nftables خاص بها `inet network_monitor_acct` (منفصلان عن شجرة وجدول مساعد الحظر).
- عدم الكتابة أبدًا في مجلد منزلك أو في `usage.db`؛ الواجهة أو جامع الخلفية هما من يخزّن العدّادات.
- حساب UDP (بما فيها QUIC) لكل تطبيق على IPv4 وIPv6 عند **طبقة IP**؛ تُحتسب رؤوس IP وUDP بعكس عدّادات حمولة TCP.

تُعرض الحدود بصدق في الواجهة وتصدير CSV:

- لا تُحتسب حركة loopback (`lo`) ولا الحركة المُمرَّرة (forwarded) ولا حركة الأنفاق الداخلية ولا مقابس raw ولا حركة النواة بلا مقبس تطبيق.
- تُحتسب فقط المقابس التابعة لـcgroup المحاسبة الخاص بالتطبيق. المقابس التي فُتحت قبل نقل العملية إلى cgroup لا تُحتسب، لذا تكون تغطية التطبيقات المنقولة **جزئية**؛ ولا تكون التغطية **كاملة** إلا إذا كانت عمليات التطبيق أصلًا داخل leaf.
- في مسار الإدخال يجب أن يربط nftables الحزمة بمقبس؛ الحزم التي لا يمكن ربطها (مثل بعض الحزم المجزّأة أو غير المتتبعة) لا تُحتسب وتُوسم التغطية جزئية.
- عند توقف التطبيق (أو جامع الخلفية) عن الاستطلاع تعيد الخدمة ضبط نقاط الأساس بعد الفجوة؛ لا تُنسب الفترة الصامتة إلى أي تطبيق وتُوسم كفجوة، وتبقى الفترات اللاحقة جزئية.
- إذا لم تكن الخدمة عاملة أو لم تكن الصلاحيات متاحة (مثل SELinux على Fedora/RHEL قبل إضافة سياسة مناسبة) أو غاب `nftables`، يعرض التطبيق محاسبة UDP كغير متاحة ويبقي قيم TCP فقط مع وسومها الصادقة.

لإيقاف الميزة:

```bash
# أزل أيضًا علامة الإعدادات ← محاسبة UDP/QUIC
sudo systemctl disable --now network-monitor-accounting.service
```

إذا أُوقفت الخدمة والميزة مفعّلة، يعرضها التطبيق كغير متاحة ولا يعرض أبدًا صفرًا مضللًا.

## 6. إلغاء التثبيت
```bash
sudo ./uninstall.sh
```
تُحذف ملفات البرنامج فقط، وتبقى إعداداتك وقائمة الحظر في:
- `~/.config/network-monitor/`
- `~/.local/share/network-monitor/`
