# AGENTS.md — Fex Translator

This file is loaded by the DSH harness for agents working in this repository.
It covers **owner reporting** only; architecture and task ownership live in
`docs/ARCHITECTURE.md` and the current task assignment.

## Owner reporting (TG Bridge)

Automatic command reporting is **removed**. Do not restore it and do not
install a bash wrapper. Terminal commands, test runs, git operations, file
edits and file-watcher digests are never sent to Telegram.

You — the agent doing the work — decide when the owner needs an update, write
the update in your own voice, and send it explicitly:

```bash
.venv/bin/python scripts/report_to_owner.py --agent "Translation Engine Agent" \
  "سلام! بخش تشخیص لحن اولیه پیاده‌سازی شد و الان با چند نمونه‌ی واقعی تستش می‌کنم."
```

Longer reports can be piped through stdin:

```bash
.venv/bin/python scripts/report_to_owner.py --agent "Persian Language Agent" <<'MSG'
اصلاحات نیم‌فاصله انجام شد. چند مورد رسمی/محاوره‌ای هنوز اشتباه تشخیص داده می‌شود
که دارم الگوریتم را دقیق‌تر می‌کنم.
MSG
```

Rules:

- **Identify yourself.** Pass `--agent` or set `FEX_AGENT_NAME`. Never send a
  report as another agent and never ask the Lead to invent progress for you.
  Allowed and expected names are your assigned team identity (for example
  `Lead (Fex Architect)`, `Agent 2 — Translation Engine`,
  `Agent 3 — Persian Language`, `Agent 4 — Desktop UI/UX`,
  `Agent 5 — CLI, API & Data`, `Agent 6 — Telegram, Security & QA`,
  `Agent 7 — Documents`, or the role name you were given).
- **Report meaningful progress only:** starting an important task, finishing a
  milestone, a significant discovery/blocker, an important test result, an
  integration succeeding or failing, finishing a task, switching focus, or
  asking the owner for a decision. Do not report each file edit, each command
  or each small operation.
- **Write like a developer talking to the owner:** first person, natural
  Persian or English, concise but informative. Say what you were working on,
  what you accomplished, the actual result, and what is next. Short technical
  details are welcome; raw logs are not.
- **Own your work:** only describe work you actually did and results you
  actually observed. If something failed, say so and say what you are trying.
  Do not send empty filler such as «در حال انجام است» or «دستور اجرا شد».
- **Never include secrets** (bot tokens, API keys, passwords, private keys) or
  private document contents. The reporting layer redacts secret-shaped values,
  but do not rely on it.
- **Reporting is best-effort for development:** if the report CLI fails, keep
  working and mention the delivery problem; do not abort the task. Reports are
  queued locally and retried. Use `--retry-failed` only when you know the
  delivery problem has been fixed.
- Identical repeated messages from the same agent are suppressed automatically
  for 15 minutes (and while still pending), so do not resend the same text.

The bridge (`tgbridge/`) and `scripts/fex_report_daemon.py` are **transport
only**. They never observe tools, infer progress or generate messages. See
`docs/REPORTING.md` for the full protocol and troubleshooting.

## Working notes

- Run tests with `.venv/bin/python -m pytest`.
- Do not print, log, commit or send the Telegram token.
- Keep changes scoped to your assigned ownership; coordinate edits through the
  Lead.
