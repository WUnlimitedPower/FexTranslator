# Fex Translator — Installation

Fex Translator is a Linux desktop/CLI application. Translation is fully local:
the GUI, CLI, API, documents pipeline and tests work without internet access
when the LocalTranslate Flatpak and its en→fa model are installed. Only the
optional Telegram transport uses the network (through SOCKS5), and FastAPI's
`/docs` page loads Swagger UI assets from a CDN; the API itself and
`/openapi.json` are local.

## Supported platform

| Component | Requirement |
|---|---|
| OS | Linux (developed/tested on Linux Mint 22.3 / XFCE, X11) |
| Python | 3.11+ (3.12 tested); `python3-venv` and `pip` |
| Desktop | X11 session for the PySide6 GUI; PySide6-Essentials |
| Engine | Flatpak + `dev.ters.LocalTranslate` |
| Memory | ~8 GB RAM recommended; no dedicated GPU required |
| Disk | Python venv + Flatpak engine/model (en→fa model is 21.62 MB) |

Wayland is not specifically tested; X11/XFCE is the supported desktop.

## 1. System prerequisites

Install Python venv support and Flatpak if they are not present (Debian/Ubuntu/
Mint names):

```bash
sudo apt update
sudo apt install -y python3-venv python3-pip flatpak
```

If Flatpak has no Flathub remote yet:

```bash
flatpak remote-add --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo
```

Install the primary translation engine (one-time, needs internet):

```bash
flatpak install flathub dev.ters.LocalTranslate
```

Verify the official CLI works before using Fex:

```bash
echo 'Hello, how are you?' | flatpak run --command=localtranslate dev.ters.LocalTranslate --from en --to fa
```

Fex calls exactly this official CLI; it never automates the GUI or uses private
interfaces.

## 2. Get the source and install Python dependencies

```bash
git clone https://github.com/WUnlimitedPower/FexTranslator.git
cd FexTranslator
scripts/install_deps.sh
```

`scripts/install_deps.sh` creates `.venv`, upgrades packaging tools and installs
the editable project with the `dev` extra (pytest, HTTP test client, pytest-qt).
It also reports whether LocalTranslate is installed. To do it manually:

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
```

Installing the project creates console commands in `.venv/bin`: `fex`,
`fex-gui`, `fex-api`. The source-checkout wrappers `./fex` and `./run.sh` work
without activating the venv.

### Optional: Argos Translate adapter

Argos is **not installed or selected by default** and is not required. If you
want the optional adapter (for an en→fa Argos package you install yourself):

```bash
.venv/bin/pip install -e '.[argos]'
# then install an English→Persian Argos package, e.g. via argospm
```

The engine is selected with `translation.engine` / `--engine`; explicit
unavailable engines are rejected without silent fallback in the API. Argos
latency/quality is not benchmarked by this project. See
[ENGINE_RESEARCH.md](ENGINE_RESEARCH.md).

## 3. Run the application

```bash
./run.sh                    # GUI
./fex --help                # CLI
./fex doctor                # environment/engine/database checks
./fex serve --port 8765     # local API (127.0.0.1 only)
```

`./run.sh` uses `.venv/bin/python -m fex.gui.app`. The GUI is also available as
`fex-gui` after installation. The API is loopback-only; see
[API.md](API.md).

### Install a desktop/menu launcher

```bash
scripts/install_desktop.sh --source
```

This installs:

- `~/.local/share/applications/fex-translator.desktop` (XFCE application menu)
- PNG icons in `~/.local/share/icons/hicolor/{16,24,32,48,64,128,256,512}x.../apps/fex-translator.png`
  and a scalable wrapper in `scalable/apps/fex-translator.svg`
- `~/Desktop/Fex Translator.desktop` (when the Desktop directory exists; marked
  executable/trusted where `gio` supports it)

After installation, search **Fex** in the XFCE menu or double-click **Fex
Translator** on the Desktop. If the menu entry does not appear immediately, log
out/in or run `xfce4-panel --restart`. The launcher records the absolute path of
this checkout; moving the checkout requires re-running the script.

`--bundle` installs a launcher for a built `dist/FexTranslator/FexTranslator`
bundle instead of `./run.sh`.

### Optional: CLI on PATH

```bash
scripts/install_cli.sh
# adds ~/.local/bin/fex (ensure ~/.local/bin is on PATH)
```

### Optional: self-contained Linux bundle

```bash
scripts/build_app.sh
```

This installs PyInstaller into `.venv` if missing and builds
`dist/FexTranslator/` plus `dist/fex-translator-1.0.0-linux-x64.tar.gz` (one-dir
PyInstaller, no QtWebEngine). The LocalTranslate Flatpak remains an external
system dependency. The bundle is optional; the source checkout is the primary
distribution in this repository.

## 4. Data and configuration locations

| What | Default location |
|---|---|
| Application data (SQLite DB, cache, jobs, reports queue) | `~/.local/share/fex-translator/` |
| Settings + optional Telegram token | `~/.config/fex-translator/` (`0700`; token `0600`) |
| Cache (when overridden) | see `FEX_CACHE_DIR` |
| Flatpak engine/model | `/var/lib/flatpak/app/dev.ters.LocalTranslate/.../files/share/localtranslate/models/firefox/` |
| Launcher assets | `~/.local/share/applications/`, `~/.local/share/icons/hicolor/`, `~/Desktop/` |

Override paths with environment variables (see `.env.example`):

```bash
export FEX_DATA_DIR="$HOME/fex-data"
export FEX_CONFIG_DIR="$HOME/fex-config"
export FEX_CACHE_DIR="$HOME/fex-cache"
```

Fex does **not** automatically load `.env`. Export variables before launching,
for example:

```bash
cp .env.example .env
# edit .env, then:
set -a; . ./.env; set +a
./run.sh
```

Never put real secrets in `.env`/`data/` and commit them; both are gitignored.

### Optional Telegram setup

Telegram delivery is disabled by default and is not needed for translation.
Enabling it requires a bot token and a local SOCKS5 proxy; no direct fallback is
implemented. Use the hidden-input setup helper:

```bash
.venv/bin/python scripts/secure_telegram_setup.py
```

See [SECURITY.md](SECURITY.md) and [REPORTING.md](REPORTING.md). Owner/group IDs
are local configuration and are not published in the repository.

## 5. Troubleshooting

| Symptom | Check |
|---|---|
| `LocalTranslate ... not found` / engine unavailable | `flatpak info dev.ters.LocalTranslate`; install from Flathub; run `./fex doctor` |
| Flatpak error `Unable to allocate instance id` in a restricted sandbox/container | Use a writable runtime directory: `mkdir -p .runtime && chmod 700 .runtime && XDG_RUNTIME_DIR="$PWD/.runtime" ./run.sh` (or export it before running tests) |
| GUI does not start | `./run.sh` in a terminal for the error; ensure `DISPLAY` is set and PySide6 is installed in `.venv` |
| Translation is slow | The CLI engine starts per batch (short call median ~2.5 s here); keep batch size reasonable, enable cache; see [PERFORMANCE.md](PERFORMANCE.md) |
| Menu entry missing | `update-desktop-database ~/.local/share/applications; gtk-update-icon-cache -f -t ~/.local/share/icons/hicolor; xfce4-panel --restart` or log out/in |
| `/docs` blank offline | Swagger UI assets come from a CDN; use `docs/API.md` and `/openapi.json` offline |
| Port 8765 busy | `./fex serve --port 8766` or change `api.port` in settings |
| Tests fail to start the real engine in a sandbox | Set `XDG_RUNTIME_DIR` to a writable directory as above, or run `-m "not integration"` |

## 6. Uninstall

- Stop the app/reporter; remove the checkout directory.
- Remove launchers/icons: `~/.local/share/applications/fex-translator.desktop`,
  `~/.local/share/icons/hicolor/*/apps/fex-translator.*`, and
  `~/Desktop/Fex Translator.desktop`.
- Remove app data/config only if you no longer want history/glossary/settings:
  `~/.local/share/fex-translator/` and `~/.config/fex-translator/`.
- Remove the engine independently with `flatpak uninstall dev.ters.LocalTranslate`.

Back up history/glossary first with `./fex backup` if needed.
