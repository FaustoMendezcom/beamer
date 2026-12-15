# Beamer (fork) — notes for Claude

One keyboard and mouse across Macs, Windows PCs and Linux machines on one network. This is a fork of
kalkman-code/beamer (upstream 1.5.x) with its own 1.6.x versions. Machine-specific details (hosts,
accounts, SSH, signing identity) are in `CLAUDE.local.md`, which is git-ignored: this repo is public,
so keep personal or network details out of this file and out of commits.

## Branches and versions

- `feature/secure-desktop` — the fork's main line of work (Windows app + core + Mac app).
- `feature/mac-files` — the Mac's file copy and paste (commit 1e11b72) merged with
  `feature/secure-desktop`; this is what the installed Mac app is built from. Merge
  `feature/secure-desktop` into it after each release so the Mac build carries the same core.
- `main` tracks upstream's `main` (remote `upstream`); merge upstream into the feature branch, not the
  other way.
- `VERSION` at the repo root is bumped for **every build installed on a machine**, one commit per
  version, titled `Beamer 1.6.N: <what changed, in the user's terms>`, with a body explaining the cause.
  Update checks point at this fork's releases.

## Layout

- `core/` — everything both apps share: `protocol.py` and `link.py` (wire version 6, see
  [WIRE.md](WIRE.md)), `pairing.py` ([PAIRING.md](PAIRING.md)), `receiver.py`, `ways.py` and
  `crossing_state.py` (the picture/layout, tiles, edges, zones), `shared_monitors.py` (DDC monitors
  shared between two PCs), `file_transfer.py` / `file_share.py` (copy-paste of files), `mac_shortcuts.py`
  (Command-C/V/X as Ctrl on a PC), `keytable.py` (modifier names across platforms: semantic/positional).
  `core/tests` runs inside each app's suite.
- `win_app/` — the Windows (and Linux, Qt) app. Entry `kvm_bridge_win.py`; `sender.py` captures and
  sends; `input_injector.py` injects; `secure_setup.py` + `Install-SecureDesktop.ps1` install the
  SYSTEM service for UAC/lock screen input ([docs/secure-desktop.md](docs/secure-desktop.md));
  `Update-Beamer.ps1` updates a standard-account PC from a folder; `Collect-BeamerDiagnostics.ps1`
  gathers logs.
- `mac_app/` — the Mac app (PyObjC, py2app). Entry `kvm_bridge_app.py`; `bridge.py` holds the event tap,
  `QuartzEventTranslator` (CGEvent → wire messages) and `KVMController._for_peer` (names a key for the
  peer's platform); `device_remaps.py` undoes a device's macOS Modifier Keys remap for keys sent to a PC.
- `locales/` — `beamer.pot` + `.po` files, regenerated with `python3 tools/i18n_extract.py` whenever a
  `tr()` string changes (`--check` verifies).

## Building and testing

Windows (this repo's venv is `win_app/.venv`):

```sh
# core suite, from the repo root (takes ~10 min; run it in full before committing core/ changes)
win_app/.venv/Scripts/python.exe -m unittest discover -s core/tests -t .
# Windows app tests
cd win_app && PYTHONPATH="..;tests" .venv/Scripts/python.exe -m unittest discover -s tests
# build: run PyInstaller directly; build_win_app.ps1 stops on the known failures below
cd win_app && .venv/Scripts/python.exe -m PyInstaller --clean --noconfirm --distpath dist --workpath build build.spec
```

Mac (on the Mac, `mac_app/.venv`, python.org 3.13 universal2):

```sh
cd mac_app && .venv/bin/python -m unittest discover -s tests   # ~20 min
BEAMER_SIGN_IDENTITY="<Apple Development identity>" ./build_dmg.sh
```

A Mac build over SSH cannot reach the login keychain and falls back to an **ad-hoc** signature; an
ad-hoc build loses Beamer's Accessibility / Input Monitoring grants. Never install one: build from
Terminal on the Mac (see `CLAUDE.local.md` for the script).

### Known failures (environmental, not regressions)

- core: `test_profiles_migration` (2 errors) and `test_tile_resize` (2 errors) need upstream revisions
  the fork's history lacks; `test_settings_sync` WordsTests (2) expect British "colour".
- win_app: `test_crossing_ledger`, `test_part_edge_corners_qt`, `test_dormant_rows`,
  `test_pc_three_machines`, `test_pairing_window`, autostart/admin_mode tests that read the PC's
  RunAsAdministrator value; `test_inject_portal` is Linux-only.
- mac_app: `test_click_focus`, `test_glow_falloff` (needs pytest), `test_machines_panel` ("canceled").

Anything else failing is real.

## Debugging

- Logs: `%LOCALAPPDATA%\Beamer\Beamer.log` (Windows), `~/Library/Logs/Beamer/Beamer.log` (Mac),
  `C:\Program Files\Beamer\logs\` (secure desktop service, helper, sign-in screen receiver). They
  rotate at ~1 MB, which is a few hours of use: read them soon after a reported problem.
  `grep -v "link timing"` removes the per-minute timing lines.
- Settings: `%LOCALAPPDATA%\Beamer\settings.json`, `~/Library/Application Support/Beamer/settings.json`.
  The `layout` (tiles and displays), `peers[].side` and `shared_monitors.kept` explain most crossing
  problems; `ways.compile_layout(settings, settings["layout"], platform=...)` reproduces what a machine
  decides (a tile in state `overlap` gets no edges).
- "Arrived by its shortcut" on the PC with no edge arrivals means the driving machine has no edge to it.

## Pitfalls learned the hard way

- On a PC driven from another machine, a **UAC prompt can only be answered through the secure desktop
  service**. Never open one (Start-Process -Verb RunAs) while that service is stopped or being
  replaced: the user cannot click it and loses control until it times out. An elevated Beamer's
  Overview switch ("Sign-in screen, UAC prompts and administrator windows") runs the installer with
  no prompt.
- Start-Process -Wait hangs on an install script that starts Beamer; watch a log for a DONE line.
- A shared-monitor peer's picture can arrive after the monitors come home and lay its tile over them;
  `shared_monitors_moved` parks it again (1.6.14).
- macOS per-device modifier remaps happen below the event tap; the HID service is CGEvent field 87.
