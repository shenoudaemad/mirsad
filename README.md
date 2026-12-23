# mirsad · مِرْصاد

**بديل مفتوح لـ Process Explorer بتاعة Sysinternals، بيشتغل على لينكس في التيرمنال — شجرة عمليات لايف، وملفات وsockets كل عملية.**

**An open replacement for Sysinternals Process Explorer that runs on Linux in the terminal: a live process tree, and the files and sockets each process holds.**

بيتنافس مع **Process Explorer** و**Process Monitor** بتاعة مايكروسوفت (Sysinternals): مجانيين لكن مقفولين المصدر وويندوز بس.
*Competes with Microsoft Sysinternals Process Explorer and Process Monitor: free, but closed source and Windows only.*

- **إحنا أحسن في**: بيشتغل على لينكس من غير تثبيت (ملف بايثون واحد، stdlib بس)، سوكيتس كل عملية بتظهر بالـproto والعنوان والپورت وحالة الـTCP، تصدير لقطة JSON تتحلل بيها بسكربت، وأمر `--once` يطبع نفس الجدول في أي سكربت أو CI.
- **إحنا أقل في**: مفيش ويندوز (فمفيش handles ولا ETW)، مفيش تتبّع أحداث زي Procmon، مفيش رسوم بيانية للـCPU على الزمن، ومحتاج root عشان تشوف ملفات عمليات مستخدمين تانيين.
- *Better than them at: running on Linux with no install (one Python file, standard library only), per-process sockets resolved to proto/address/port/state, a JSON snapshot you can script against, and `--once` for scripts and CI.*
- *Behind them at: no Windows (so no handles, no ETW), no event tracing like Procmon, no CPU history graphs, and root is needed to see other users' open files.*

---

## المشكلة · The problem

لما سيرفر بيعمل حاجة غريبة، السؤال الأول دايمًا: مين العملية دي، مين ولّدها، وبتكلّم مين؟ على ويندوز، Process Explorer بيجاوب في ثانية: شجرة، وكل handle مفتوح، وكل اتصال. على لينكس، الإجابة متفرّقة على `/proc/PID/fd` و`/proc/net/tcp` و`ps` و`ss` و`lsof` — أربع أدوات، وأربع لحظات مختلفة.

*When a server misbehaves the first question is always: what is this process, who started it, and who is it talking to? Process Explorer answers that on Windows in one screen. On Linux the answer is spread over `/proc/PID/fd`, `/proc/net/tcp`, `ps`, `ss` and `lsof` - four tools, four different moments.*

## جرّبه في ٣٠ ثانية · Try it in 30 seconds

```bash
git clone https://github.com/shenoudaemad/mirsad
cd mirsad
python3 mirsad.py
```

مفيش `pip install`. بايثون ٣.٨+ وخلاص.
*No install step. Python 3.8+ and nothing else.*

## الشاشات · What you get

| المفتاح · Key | بيعمل إيه · What it does |
| --- | --- |
| `↑` `↓` / `j` `k` | تحريك الاختيار · move the selection |
| `enter` | شاشة العملية: كل fd، وكل socket · details: every fd and socket |
| `/` | فلترة بالاسم أو الـPID أو الأمر · filter by name, pid or command |
| `u` | فلترة بمستخدم · filter by user |
| `t` | شجرة/قايمة · tree or flat list |
| `r` | تصفير الفلاتر · reset filters |
| `k` | قتل العملية (SIGTERM بعد تأكيد) · kill after a confirmation |
| `e` | تصدير لقطة JSON · export a JSON snapshot |
| `q` | خروج · quit |

من غير واجهة:
*Without the UI:*

```bash
python3 mirsad.py --once --filter python        # one snapshot as a table
python3 mirsad.py --json state.json             # the whole state as JSON
python3 mirsad.py --select 811 --details        # open straight on one process
```

## الصور · Screenshots

**١. شجرة العمليات لايف: الأب والابن، CPU%، الرام، المستخدم، وأمر التشغيل الكامل.**

![mirsad live tree](assets/mirsad-tree.png)

**٢. شاشة عملية واحدة: كل file descriptor، والـsockets متحوّلة من الـinode لعنوان وپورت وحالة (LISTEN و ESTABLISHED).**

![mirsad process details with sockets](assets/mirsad-details.png)

**٣. نفس الشاشة مع فلتر `sandbox` — الشجرة بتفضل مبنية والفلتر بيقلّمها.**

![mirsad filtered view](assets/mirsad-filter.png)

## الأرقام · The numbers

`python3 verify.py` بيقارن نفس اللحظة مع `ps` و`ss` و`lsof`، وبيطبع الرقمين مع بعض. النتيجة على ٦٤ عملية:

| الحاجة · Check | mirsad | الأداة التانية · other | الفرق · difference |
| --- | --- | --- | --- |
| عدد العمليات · process count | 64 | `ps` 66 | الاتنين الزيادة أطفال `ps` نفسه اللي بيتولدوا في نفس اللحظة |
| الرام لكل عملية · RSS per process | — | `ps -o rss` | ٦٠ عملية مطابقة بالكيلوبايت، **٠ اختلاف** |
| المستخدم · user | — | `ps -o user` | **٠ اختلاف** |
| أمر التشغيل · command line | — | `ps -o args` | **٠ اختلاف** |
| socket inodes | 2 | `ss` 2 | **٠ اختلاف** |
| الـendpoints اللي بتسمع · listening | 1 | `ss` 1 | نفس الـendpoint؛ `/proc` بيكتب `:::8080` و`ss` بيكتب `*:8080` |
| عدد الـfds · descriptors | — | `/proc/PID/fd` | **٠ اختلاف** على كل عملية نقدر نقراها |
| الـfds مقابل `lsof` | 9 | `lsof` 12 | `lsof` بيحسب الـmemory maps كمان، ودي مش file descriptors |

*`verify.py` runs the comparison live and prints both numbers. Process count differs by the verifier's own `ps` children; RSS, user, command line, socket inodes and descriptor counts match. `lsof` reports more because it also counts memory maps.*

## الحدود الصادقة · Honest limits

- **لينكس بس في v1.0.0.** مفيش ويندوز (فمفيش handles) ومفيش ماك (`libproc` مختلف تمامًا).
- **محتاج root** عشان تشوف الـfds بتاعة عمليات مستخدمين تانيين. من غير root هتشوف عملياتك وعمليات النظام العامة، والباقي هيظهر بـ`0 open files`.
- **مفيش تتبّع أحداث.** مفيش حاجة زي Procmon (open/read/write لحظي)؛ ده محتاج eBPF أو ftrace ووقت لوحده.
- **مفيش رسوم بيانية على الزمن.** الأرقام لحظية (فترة القياس)، مش تاريخ.
- **CPU% بمعنى top** (Irix mode): عملية بتشغل نواتين بتقرا ٢٠٠٪، مش ١٠٠٪.
- **خيوط الكيرنل** مالهاش fds ولا أمر تشغيل، وبتظهر بين قوسين زي `[kworker/0:1]`.
- **القتل بـSIGTERM بس.** مفيش SIGKILL من الواجهة، ومفيش قتل مجموعة عمليات.

*Linux only in v1.0.0, root for other users' descriptors, no event tracing (that is eBPF/ftrace work), instantaneous numbers rather than history, top-style CPU percentages, kernel threads have no fds, SIGTERM only.*

## الرخصة · Licence

MIT.
