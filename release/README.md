# Installable builds

Two installable apps, one source tree. The app itself lives in `desktop/`
(Tauri v2 shell + the frozen FastAPI backend serving the same React UI); this
folder is only the **build front door** — it runs that pipeline and collects
the results here so the repository root stays clean.

| Platform | Output | Build with |
| --- | --- | --- |
| Linux (Fedora, Ubuntu, …) | `release/linux/Research Scout_<ver>_amd64.AppImage` (+ `.deb`, `.rpm` when the tooling exists) | `release/build-linux.sh` |
| Windows 10/11 | `release/windows/Research Scout_<ver>_x64_en-US.msi` and `…_x64-setup.exe` | `release/build-windows.ps1` (on Windows) |

Both scripts do a **full rebuild every time** — frontend (desktop mode) →
PyInstaller backend → Tauri bundle — so any feature upgrade in `frontend/` or
`backend/` is inside the artifact the next time you run them. Nothing is
cached between runs.

## Linux

```bash
release/build-linux.sh          # AppImage (+ deb/rpm if available)
release/build-linux.sh --debug  # quick un-bundled binary for smoke testing
```

Requirements: Node 20+, Rust (`rustup`), `uv` (or the backend venv), and the
Tauri 2 system libraries:

- Fedora: `sudo dnf install webkit2gtk4.1-devel openssl-devel libappindicator-gtk3-devel librsvg2-devel patchelf rpm-build`
- Ubuntu/Debian: `sudo apt install libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev patchelf`

The AppImage is distro-agnostic: `chmod +x` the file and run it, on Fedora or
Ubuntu alike. It does not need the repo, Python or Node — the backend and UI
are bundled, and state lives in `~/.local/share/research-scout`
(`%APPDATA%\ResearchScout` on Windows).

## Windows

```powershell
.\release\build-windows.ps1
```

Run it **on Windows** (or let CI do it): Tauri cannot cross-build an MSI/NSIS
installer from Linux. Requires Node 20+, Rust, `uv`, and the WebView2 runtime
(already present on Windows 10/11).

The setup `.exe` in `release\windows\` is the installer. After installing, launch
**Research Scout** from the Start menu. To create a desktop icon, right-click its
Start menu entry, choose **Open file location**, then right-click the app shortcut
and choose **Send to → Desktop (create shortcut)**. The installed app and shortcut
use the project icon configured at `desktop\src-tauri\icons\icon.ico`.

## Automatic rebuilds on feature updates

`.github/workflows/desktop.yml` builds both platforms on every push and on
`v*` tags; the artifacts are attached to the workflow run (and to the GitHub
Release for tags). To install one, open the run in the Actions tab and
download `research-scout-linux-x86_64` or `research-scout-windows-x86_64`.

Locally, re-run the build script after changing features — that is the whole
update loop.
