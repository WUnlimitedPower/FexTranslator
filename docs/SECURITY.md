# Fex Translator — Security & Privacy

_Last reviewed: 2026-12-24_

This document is the threat model, operational security guide and incident
response runbook for Fex Translator. It covers the desktop application, the
local SQLite data, and the optional owner-reporting transport through PBridge /
TG Bridge.

## 1. Security goals

1. **Translation stays local.** No cloud AI, no translation text upload, no
   document contents or glossary contents leave the machine. The only optional
   network feature is agent-authored project reporting to the owner.
2. **The bot token is a secret.** It is stored with mode `0600`, never printed,
   logged, committed, returned by status APIs or included in reports.
3. **Telegram traffic is SOCKS5-only.** `socks5h://127.0.0.1:10808` is the
   current endpoint. HTTP proxies are refused and there is no direct fallback.
4. **Reporting is human/agent-authored only.** Automatic command, test, git and
   file-watcher reporting is retired and must not be restored.
5. **Least exposure.** Logs, status files and the queue contain metadata or
   explicitly authored text, never secrets or translation content.

## 2. Assets and trust boundaries

| Asset | Location | Owner |
| --- | --- | --- |
| Bot token | `~/.config/fex-translator/telegram_token` (`0600`) | user (secret) |
| PBridge token link | `data/bridge/token.txt` → secret file | PBridge CLI |
| PBridge settings | `data/bridge/config.json` (`0600`, gitignored) | transport |
| Report queue | `~/.local/share/fex-translator/telegram_outbox.db` (`0600`) | reporter |
| Reporter status/log | `.../reporter_status.json`, `.../logs/reporter.log` (`0600`) | reporter |
| Application DB | `~/.local/share/fex-translator/fex.db` | CLI/GUI/API |
| Settings/config | `~/.config/fex-translator/` (`0700`) | app |
| Local API | `127.0.0.1:8765` (loopback only) | app |

Trust boundaries:

- **User machine / OS user** is trusted. Other local users must not read the
  config directory, token, queue or logs; directory modes are `0700` and file
  modes `0600`.
- **Telegram and the SOCKS5 proxy** are external. The token is sent only to the
  Telegram Bot API through the configured SOCKS5 proxy (DNS resolved by the
  proxy for `socks5h`).
- **Inbound Telegram updates** are untrusted input. PBridge routing only
  delivers owner messages; team-member messages and unknown chats are ignored
  for agent delivery. The reporting path does not use inbound updates at all.
- **Agent-written report text** is forwarded as-is (after redaction and length
  limits). Agents are responsible for not pasting private document contents or
  credentials.

## 3. Threat model

| Threat | Impact | Mitigation |
| --- | --- | --- |
| Token read from source, logs, reports, git history or status APIs | Full bot control | Token never hardcoded; validated and stored at `0600`; PBridge `repr=False`; status returns only a mask; reports are redacted; tracked-file and runtime-log scan tests |
| Token stolen from the file by another local user | Full bot control | Config dir `0700`, token file `0600`, atomic write with `mkstemp` + `fchmod`; `data/`, `.env`, `*.token`, `telegram_token`, `*.pem`, `*.key` gitignored |
| Token leaked via shell/terminal history | Full bot control | Setup uses hidden `getpass`; token is never a CLI argument; `fex telegram configure` also uses `getpass` |
| Traffic intercepted or DNS poisoned | Message disclosure / MITM | SOCKS5 only; default `socks5h` (proxy-side DNS); TLS certificate validation via `ssl.create_default_context` |
| Silent direct connection when proxy is down | IP/location leak, policy violation | `configure_socks_proxy` raises without PySocks; `proxy_reachable` checked before send; `TelegramClient.__init__` calls `configure_socks_proxy`; invalid/unreachable proxy leaves reports queued |
| HTTP proxy accidentally configured | Credentials exposed to wrong proxy | `parse_proxy` accepts only `socks5://`/`socks5h://`; HTTP/HTTPS/SOCKS4 raise `ProxyConfigurationError` before any socket is opened |
| Automatic command/file reporting re-enabled | Private commands, paths, test output sent to Telegram | Wrapper is a pass-through tombstone; `~/.local/bin/bash` is a symlink to `/usr/bin/bash`; daemon only queries `event='report'`; legacy rows ignored/purgeable; tests assert these invariants |
| Report contains a secret | Credential disclosure | Agents must not include secrets; `reporting_common.redact` covers bot-token shape, `TOKEN=...` env vars, `--password` flags, bearer headers, URL credentials, provider keys and PEM keys; daemon redacts again before sending |
| Report contains translation/document content | Privacy breach | Reporting is opt-in and agent-authored; settings default `privacy.telegram_content=false`, `privacy.log_content=false`, `privacy.diagnostics=false`; no content is collected automatically |
| Queue/log tampering or reading | Metadata leak, forged report | Files under the user's private data directory with `0600`; daemon logs only id/agent/category/message_id; report bodies are not logged |
| Malicious inbound Telegram message injects work/commands | Unauthorized actions | PBridge routing delivers only owner messages; non-owner PMs are ignored; group messages from non-owner are ignored. The reporting queue accepts only local agent calls |
| Local API exposed to the network | Local data access / remote translation abuse | API defaults and CLI guard restrict bind to `127.0.0.1`; no wildcard CORS; `fex serve --host` rejects anything else |
| Unauthorized local process reads app data | History/glossary privacy | Data dir `0700`, DB `0600`; API loopback-only; OS user isolation is the primary boundary |

## 4. Token storage and handling

- **Path:** `~/.config/fex-translator/telegram_token` (config directory can be
  overridden with `FEX_CONFIG_DIR` for tests/portable runs). Mode `0600`.
- **Shape:** `<digits>:<secret>`; checked by
  `fex.integrations.pbridge.token_store.validate_token` before any write, RPC or
  test message. Invalid input is rejected with a generic error that never
  includes the value.
- **Write path:** atomic temporary file in the same directory, `fchmod(0600)`,
  `fsync`, `os.replace`, then a final `chmod`. The directory is `0700`.
- **PBridge compatibility:** `data/bridge/token.txt` is a symlink to the secret
  file so the PBridge CLI can find the token. The Fex application and reporter
  daemon read the secret file directly. Updating the token replaces the symlink
  target only after the new secret is safely written.
- **Never:** hardcode, print, log, commit, put on a command line, pass to a
  subprocess argument, include in a report, or return from an API/status call.
  Status output exposes only `mask_token()` (for example `1234…ab`).
- **Environment variables:** `TG_BRIDGE_TOKEN` is still understood by PBridge
  itself for compatibility, but the Fex setup path uses the `0600` file and
  `test_connection` does not put the token in the environment. Prefer not to
  export the token in shell profiles.
- **Setup:** `.venv/bin/python scripts/secure_telegram_setup.py` prompts with
  hidden `getpass`, validates the shape, saves `0600`, updates the PBridge
  symlink(s), and prints only the masked form. `--test` runs
  `scripts/telegram_test.py` in a short-lived subprocess.

Current identifiers (preserved, not secret):

- Owner private chat and project group IDs are configured locally (not published).
  Set them in the local bridge config or the settings database; the public defaults are `0`.
- SOCKS5 endpoint: `socks5h://127.0.0.1:10808`

## 5. SOCKS5 guarantee (no direct fallback)

Implementation: `tgbridge/proxy.py`, `tgbridge/api.py`,
`scripts/telegram_test.py`, `scripts/fex_report_daemon.py`.

- `parse_proxy` accepts **only** `socks5://` and `socks5h://`. `socks5h` resolves
  DNS on the proxy side. HTTP, HTTPS and SOCKS4 URIs raise
  `ProxyConfigurationError`.
- `configure_socks_proxy` installs PySocks' process-wide SOCKS5 socket. This is
  done only in the reporter daemon or the short-lived test subprocess — never in
  the GUI/CLI/API process. If PySocks is missing or configuration fails, an
  exception is raised and no direct request is attempted.
- `proxy_reachable` performs a raw SOCKS5 greeting using a pre-patch socket.
  The reporter checks it before every send; if it fails, the report stays
  queued/retrying.
- `scripts/telegram_test.py` validates the proxy shape first, then performs the
  raw reachability check, and only then builds `TelegramClient` for `getMe` and
  the test message. A failed proxy check returns `proxy_reachable: false` and
  never tries `api.telegram.org` directly.
- There is no fallback path in PBridge routing or reporting for a missing
  proxy. The default is the current SOCKS5 endpoint, not a direct connection.

Keeping the proxy on localhost: run the local SOCKS5 client (for example a
proxy/VPN client listening on `127.0.0.1:10808`) before enabling delivery. The
proxy process itself is outside Fex Translator and should be configured to use
encrypted upstream transport where available.

## 6. Reporting rules and privacy

Automatic command/file reporting is **retired**. Do not restore it, do not
install a bash wrapper, and do not add a file watcher. `~/.local/bin/bash` is a
plain symlink to `/usr/bin/bash`; `scripts/fex_bash_wrapper.sh` is a
pass-through tombstone (`exec /usr/bin/bash "$@"`).

The only report path is explicit, agent-authored text:

```bash
.venv/bin/python scripts/report_to_owner.py --agent "Agent 6 — Telegram, Security & QA" "…"
```

- The queue accepts `event='report'` rows only. The daemon's query includes
  `WHERE event='report'`; legacy `command_start` / `command_end` / `file_*`
  rows are never selected and can be removed with
  `reporting_common.py purge-legacy`.
- One message per report; the daemon rate-limits (~1.05 s) and retries with
  exponential backoff. Permanent errors are stored as `failed` for explicit
  requeue.
- The daemon formats `👤 <agent>\n\n<message>` and redacts again. It logs only
  report id, agent, category and Telegram message id; report bodies are not
  logged and the status file contains metadata only.
- Agents must never send translation text, documents, source files, glossary
  contents, passwords, API keys, bot tokens or private logs. Redaction is
  defense in depth, not permission to include secrets.
- Privacy settings default to `privacy.diagnostics=false`,
  `privacy.log_content=false`, `privacy.telegram_content=false`. Translation
  content is never sent to Telegram. Settings and history stay in the local
  SQLite database.
- The owner chat is the destination of the reporting path. The project group
  is configured for PBridge routing but is not used by agent reports.

## 7. Verification and tests

Run with the project virtualenv:

```bash
.venv/bin/python -m pytest
```

Agent 6 security/offline suites:

- `tests/test_telegram_service.py` — service never constructs a Telegram client
  in-process, token validation/storage/masking, symlink updates, queue report
  rows, mocked connection test, reporter control, no network.
- `tests/test_telegram_scripts.py` — hidden setup prompt, invalid token
  rejection, `0600` save, masked output, HTTP proxy rejection, no direct
  fallback on unreachable proxy, missing-token handling, redacted errors.
- `tests/test_security_telegram.py` — redaction coverage, queue permissions and
  report-only daemon, legacy-row ignore, HTTP/SOCKS4 refusal, missing PySocks,
  embedded proxy credentials, gitignore, tracked-source/runtime-log token scan,
  tombstone wrapper/bash symlink, real-profile modes, privacy defaults.
- `tests/test_offline.py` — parent-process network disabled for Telegram queue,
  history/retention, CLI wiring, loopback API, plus real LocalTranslate inside
  `bwrap --unshare-net`; a real offline CLI test runs once the Persian language
  subsystem is present.

Manual verification (never prints token):

```bash
.venv/bin/python scripts/telegram_test.py --json
.venv/bin/python scripts/secure_telegram_setup.py --test
.venv/bin/python -m tgbridge.cli status
.venv/bin/python scripts/reporting_common.py stats
```

The transport is healthy only when `proxy_reachable`, `getMe` and the test
message all succeed through the SOCKS5 endpoint. Do not send repeated test
messages; one user-initiated test is enough.

## 8. Revocation and incident response

### 8.1 Routine token replacement (token still believed safe)

1. In Telegram, talk to **@BotFather** and send `/revoke` (or `/token`), choose
   the bot, and obtain a new token. The old token is invalidated immediately.
2. Store the new token with the hidden prompt:
   `.venv/bin/python scripts/secure_telegram_setup.py --test`
3. Restart delivery if needed: `.venv/bin/python scripts/telegram_test.py --json`
   and verify a queued report is delivered; the daemon normally picks up the
   new file without a restart, but a restart is safe:
   `scripts/stop_reporting.sh && scripts/start_reporting.sh`.
4. Do not paste the token into chat, a report, a commit, an issue or a shell
   command. Do not add it to `.env` files in the repository.

### 8.2 Token exposed or suspected compromised

1. **Revoke first:** BotFather → `/revoke` for the bot. Treat the old token as
   public.
2. Stop the reporter so nothing retries with the old credential:
   `.venv/bin/python scripts/reporting_common.py stats` (note pending rows) and
   `scripts/stop_reporting.sh`.
3. Inspect the **metadata** logs and queue without printing message bodies or
   credentials:
   - `~/.local/share/fex-translator/logs/reporter.log`
   - `~/.local/share/fex-translator/reporter_status.json`
   - `~/.local/share/fex-translator/telegram_outbox.db` (`event='report'`
     counts; remove anything suspicious with operator approval)
4. Check tracked files and local history for the old token (use a secret scan;
   never paste the token into a terminal command that is logged). If a commit
   is affected, rotate and consider history rewrite with the owner's approval.
5. Check Telegram Bot API `getUpdates`/BotFather settings for unexpected
   commands or webhooks. PBridge is long-polling; `deleteWebhook` is not part of
   the reporting path.
6. Generate a new token, store it via the setup script, verify with
   `scripts/telegram_test.py --json`, then resume the reporter.
7. Record what happened, when the token was revoked and whether any queued
   report bodies need review. Do not put secrets in the incident note.

### 8.3 If reporting is being discontinued

1. Revoke the bot token with BotFather (`/revoke`). Revocation is required even
   if the bot is later deleted; a leaked old token must not remain valid.
2. Stop and disable delivery: `scripts/stop_reporting.sh` and remove any
   autostart entry for `scripts/start_reporting.sh`.
3. Remove the local secret when no longer needed:
   `~/.config/fex-translator/telegram_token` and the
   `data/bridge/token.txt` symlink (never commit the deletion of a custom
   token-containing file).
4. Optionally purge the report queue (`reporting_common.py purge-legacy`) and
   remove the bot from the owner chat/group. Keep `docs/SECURITY.md` and
   `docs/REPORTING.md` updated if the transport is retired.

### 8.4 Proxy compromise or outage

- If the SOCKS5 proxy is down or untrusted, reports stay queued; the daemon does
  not fall back to a direct connection. Fix or replace the proxy, then verify
  with `scripts/telegram_test.py --json`.
- Do not configure an HTTP proxy as a workaround. The client refuses it by
  design.
- If proxy credentials were embedded in a URI, rotate them at the proxy and do
  not store them in `data/bridge/config.json`; `status()` masks userinfo, but
  configuration files should still avoid credentials.

## 9. Reminder: rotate development/dev bot tokens

Any bot token used while developing or sharing this checkout
(`~/.config/fex-translator/telegram_token`, `0600`) should be **revoked with
BotFather and replaced** if the checkout, the owner chat or any backup was ever
shared. Revocation is the only remedy that invalidates a leaked token; deleting
files or stopping the daemon does not. Continuous reporting is optional — if it
is no longer wanted, revoke the token and leave the reporter stopped.

An internal token is never required to run Fex Translator; the repository and
its tests use synthetic token-shaped placeholders only.

## 10. Out of scope / residual risk

- A compromised OS account or root access can read any local file, including
  the token and translation history. Full-disk encryption and OS account
  hygiene are required.
- Telegram itself and the owner's Telegram account are external trust anchors.
  Protect the owner account with 2FA and review active sessions.
- The optional Flatpak LocalTranslate engine and its models are local; Fex
  Translator uses only its official CLI and does not open network sockets for
  translation. Flatpak installation/update is outside this application's
  control.
- Third-party dependencies (PySocks, FastAPI/uvicorn, PySide6, etc.) should be
  kept updated; report suspected vulnerabilities to the owner and avoid
  shipping debug builds with verbose logging.
- The optional two-way PBridge daemon keeps `data/bridge/state.json`,
  `inbox.jsonl` and `outbox.jsonl` under the checkout's gitignored `data/`
  directory. They are not part of the agent-report path and contain no bot
  token, but if that daemon is enabled their file modes should be restricted to
  the OS user (`0700` directory / `0600` files); do not commit or share `data/`.
