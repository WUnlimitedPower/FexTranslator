# Agent-authored owner reporting (TG Bridge)

Fex Translator reports to its owner through the existing PBridge / TG Bridge.
The bridge is **transport only**: agents write their own progress messages and
send them explicitly. Nothing in the application observes terminal commands,
tool calls or workspace changes to generate a report.

> Status: active. Replaces the retired automatic command/file reporting.
> Delivery depends on a reachable local SOCKS5 proxy (default
> `127.0.0.1:10808`); when it is down, reports stay queued and are retried.

## 1. What changed

Removed:

- The DSH bash wrapper that turned every shell command into
  `command_start` / `command_end` events (`~/.local/bin/bash` is now a plain
  symlink to `/usr/bin/bash`).
- The command enqueue script and every command-format message.
- The workspace file watcher and its coalesced "files changed" digests.
- The automatic reporter's generic headers (`Fex command started`, exit codes,
  durations, raw command text).

Kept unchanged:

- Bot configuration and token handling (`~/.config/fex-translator/telegram_token`,
  mode `0600`; never printed).
- Owner ID and group ID are configured locally in the bridge config/settings; they are not published. The public defaults are `0`.
- SOCKS5-only routing (`socks5h://127.0.0.1:10808`) through PySocks; no direct
  fallback.
- PBridge transport (`tgbridge/`, compatibility symlink `PBridge/`) and its
  Telegram API client.
- The durable SQLite queue (`~/.local/share/fex-translator/telegram_outbox.db`,
  mode `0600`) and the reporter daemon used for delivery.

## 2. Flow

```
agent decides to report
        │  writes own message
        ▼
scripts/report_to_owner.py --agent "Agent Name" "…"
        │  validates identity + message, redacts secrets, dedupes
        ▼
SQLite queue  (event='report' only; never command/file events)
        ▼
scripts/fex_report_daemon.py  (transport only, SOCKS5)
        ▼
PBridge TelegramClient  ──►  owner private chat
```

The daemon only queries rows where `event='report'`. Legacy rows (if any remain
on another machine) cannot be sent, even before cleanup. The queue is local and
durable; if Telegram or the proxy is down, the report stays queued and is
retried with exponential backoff.

## 3. Agent interface

### CLI (primary)

```bash
.venv/bin/python scripts/report_to_owner.py \
  --agent "Translation Engine Agent" \
  "سلام! بخش تشخیص لحن اولیه پیاده‌سازی شد. الان دارم با چند نمونه‌ی واقعی تستش می‌کنم."
```

Multiline report via stdin:

```bash
.venv/bin/python scripts/report_to_owner.py --agent "QA Agent" <<'MSG'
تست‌های رگرسیون رو اجرا کردم: ۴۲ تست پاس شد و دو مورد خطای نیم‌فاصله پیدا شد.
دارم هر دو رو بررسی می‌کنم و بعد نتیجه‌ی نهایی رو می‌فرستم.
MSG
```

Options:

| Option | Purpose |
| --- | --- |
| `--agent NAME` | Speaking identity. Required unless `FEX_AGENT_NAME` or a registered session maps to one. |
| `--category LABEL` | Internal grouping only: `start`, `progress`, `milestone`, `result`, `blocker`, `question`, `next`. It is not printed as a machine header. |
| `--stdin` | Read the report from standard input. |
| `--retry-failed` | Move permanently-failed reports back to pending after the delivery problem is fixed. |
| `--no-start` | Do not lazily start the delivery daemon. |
| `--json` | Machine-readable result (`id`, `duplicate`, `agent`, `queued`, `reporter_running`). |

The CLI never prints the message body or credentials. A successful call only
prints the queue id and the resolved agent name. It forwards text; it does not
inspect the shell, the project or any command history.

### Environment identity

```bash
export FEX_AGENT_NAME="Persian Language Agent"
.venv/bin/python scripts/report_to_owner.py "اصلاح نیم‌فاصله انجام شد. الان روی رسمی/محاوره‌ای کار می‌کنم."
```

A session can be registered once instead of passing the name each time:

```bash
.venv/bin/python scripts/reporting_common.py register-agent "Backend Developer" --session-id "$DSH_SESSION_ID"
```

The old `scripts/fex_notify.py` is a deprecated alias and still works, but new
reports should use `report_to_owner.py`.

### Python

```python
from scripts.report_to_owner import report_to_owner

report_to_owner(
    "کار این بخش تموم شد. تست‌ها رو اجرا کردم و نتایج خوب بودن.",
    agent="Translation Engine Agent",
    category="result",
)
```

For agents with shell access the CLI is the supported path.

### Identity rules

- There is no anonymous fallback. The CLI exits with guidance when no agent
  identity can be resolved.
- The Lead must not send a report pretending to be another agent. Each agent
  reports its own actual work.
- The message is prefixed in Telegram with a compact sender line:
  `👤 <Agent Name>`, followed by the agent's own text. No command details are
  added.

## 4. When to report

Report when:

- starting an important assigned task;
- completing a meaningful implementation milestone;
- discovering a significant technical problem or blocker;
- an important test or benchmark produces a meaningful result;
- an integration succeeds or fails;
- completing the assigned task;
- switching to another major task;
- the owner needs to make a decision or provide access/credentials.

Do **not** report:

- every command, file edit, dependency install, git operation or small test;
- routine terminal output or raw logs;
- repetitive "still working" messages with no new progress;
- an empty filler message.

For a long task, send occasional meaningful updates rather than a continuous
stream. The owner should be able to read the chat as a small professional team
reporting its work, not as a command log.

## 5. Message style

Write as the developer who did the work, in first person, natural Persian or
English. Concise but informative. A useful shape is:

1. what you were working on;
2. what you accomplished;
3. the actual result;
4. what you are doing next (or what decision you need).

Examples (style reference, not canned text):

- **Start:** «سلام! من الان دارم روی بخش Persian Style Analyzer کار می‌کنم. فعلاً تمرکزم روی تشخیص تفاوت عبارت‌های محاوره‌ای و رسمی هست. می‌خوام ابتدا الگوریتم تشخیص رو پیاده‌سازی کنم و بعد با چند نمونه واقعی تستش کنم.»
- **Progress:** «بخش تشخیص لحن اولیه پیاده‌سازی شد. الان می‌تونه عبارت‌های محاوره‌ای و رسمی رو از هم تفکیک کنه. چند مورد اشتباه در تشخیص نیم‌فاصله پیدا کردم که دارم اصلاحشون می‌کنم.»
- **Result:** «کار این بخش تموم شد. تست‌ها رو اجرا کردم و نتایج خوب بودن. مشکل تشخیص بعضی عبارت‌های رسمی هم برطرف شد. الان دارم خروجی رو برای اتصال به Translation Pipeline آماده می‌کنم.»
- **Blocker:** «به یک مشکل برخوردم. موتور ترجمه فعلی رابط مستقیمی برای فراخوانی از Python ارائه نمی‌ده. دارم روش جایگزین رو بررسی می‌کنم تا بدون استفاده از GUI Automation بتونیم از موتور استفاده کنیم.»
- **Next:** «بخش قبلی تکمیل شد و الان می‌رم سراغ پیاده‌سازی Persian Normalization تا اصلاح نیم‌فاصله و کاراکترهای فارسی رو پوشش بدیم.»

Avoid raw command output unless a short excerpt is genuinely necessary. Do not
send empty messages such as «در حال انجام است» or «دستور اجرا شد». Mention
concrete results, files/modules, tests counts or failures when they matter.

## 6. Reliability and delivery

- **One message per report.** The queue rate-limits delivery to ~1.05 s and the
  daemon never holds up development work.
- **Duplicate suppression.** An identical message from the same agent is not
  queued again while still pending, and not again within 15 minutes after it
  was sent. To send a genuinely new update, change the text (new progress).
- **Retries.** Network, proxy and temporary Telegram errors are retried with
  exponential backoff (5 s → up to 300 s). Permanent errors (bad chat, blocked
  bot, invalid token, malformed message) are stored as `failed`.
- **Manual retry.** After fixing the cause, run
  `.venv/bin/python scripts/report_to_owner.py --retry-failed` or
  `.venv/bin/python scripts/reporting_common.py retry-failed`.
- **Lazy daemon start.** An explicit report starts the delivery daemon if it is
  not already running. A command or file change never does. Auto-start can be
  disabled with `--no-start` or `FEX_REPORT_NO_AUTOSTART=1`; reports stay queued
  until `scripts/start_reporting.sh` runs.
- **Delivery failures do not interrupt work.** The queue is durable; the report
  remains pending/retrying. If a report CLI itself fails, continue development
  and report the delivery problem separately.

Useful diagnostics (never print the token or report bodies):

```bash
.venv/bin/python scripts/reporting_common.py stats
.venv/bin/python scripts/reporting_common.py retry-failed
.venv/bin/python scripts/reporting_common.py purge-legacy
scripts/start_reporting.sh
scripts/stop_reporting.sh
.venv/bin/python -m tgbridge.cli status
```

Status file: `~/.local/share/fex-translator/reporter_status.json`. Queue:
`~/.local/share/fex-translator/telegram_outbox.db`. Delivery log
(metadata only): `~/.local/share/fex-translator/logs/reporter.log`.

## 7. Security

- The bot token is read from `~/.config/fex-translator/telegram_token` (mode
  `0600`), never from source code and never printed or logged.
- Telegram traffic is forced through the configured SOCKS5 proxy; there is no
  direct fallback. HTTP proxies are refused.
- Reports pass through redaction for bot tokens, environment secrets,
  `--token`/`--password` style flags, bearer headers, URL credentials, common
  provider API-key shapes and PEM private keys. Redaction is defense in depth,
  not permission to include secrets.
- The daemon logs only report id, agent name, category and Telegram message id;
  it never logs the report body.
- Agents must not send translation documents, private project data or
  credentials. Only the explicit report text is transported.
- Only the configured owner chat receives reports (`owner_id`); the group
  destination is unchanged and is not used by this reporting path.

## 8. Legacy cleanup on another machine

If an older checkout installed the command-reporting wrapper:

```bash
# Make the agent shell transparent again
ln -sfn /usr/bin/bash ~/.local/bin/bash

# Stop the old automatic reporter (the new one uses the same pidfile)
scripts/stop_reporting.sh

# Remove legacy command/file rows from the queue (the new daemon ignores them anyway)
.venv/bin/python scripts/reporting_common.py purge-legacy

# Start transport for agent-authored reports
scripts/start_reporting.sh
```

Do not reinstall `scripts/fex_bash_wrapper.sh`; it is now only a pass-through
tombstone. Starting Fex Translator, AIGuysWorkCompany or any other shell work
does not produce Telegram messages on its own.

## 9. Verification checklist

- [x] `~/.local/bin/bash` resolves to `/usr/bin/bash`; no command wrapper.
- [x] Reporter daemon runs and queue contains only `event='report'`.
- [x] A normal shell command after the change produces **no** new queue rows.
- [x] `report_to_owner.py` rejects an empty message and a missing agent name.
- [x] Identical pending/sent reports are deduplicated; a different agent or a
      changed message is queued.
- [x] Secret-shaped values are redacted before storage.
- [x] The formatted Telegram message contains the agent sender line and the
      agent's own text, with no command/exit-code/category header.
- [x] A real report (message #248) was delivered through SOCKS5 as Telegram
      message 283.
- [x] The daemon never selects legacy `command_start`/`command_end` rows.
- [x] Automated tests: `tests/test_reporting.py`.
