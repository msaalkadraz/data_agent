# Macro Data Agent (`macro-report-agent`)

Multi-company, document-taught financial intelligence agent, dynamic website scanner, and corporate `.docx` report generator — jailed inside a single locked `WORKSPACE_ROOT` folder.

Repository: https://github.com/msaalkadraz/data_agent

## Key Capabilities
- **Adaptive Style & Brand Mirroring:** Learns tone, prose rhythm, A4 layout variants (`memo_konu` / `titled_essay`), extracted header logos (`extracted_logo.png`), and corporate/chart color palettes directly from your uploaded `.pdf` / `.docx` sample reports.
- **Grounded Multi-Page Synthesis:** Extracts full institutional articles/tables and produces thorough, multi-page corporate `.docx` reports with source-grounded numerical verification and framed comparison chart panels.
- **1-Click Active AI Switcher:** Top-bar & Dashboard **Active AI** switcher preserving per-provider API keys, OAuth 2.0 PKCE sessions (`Google Gemini`, `OpenAI`), Anthropic Claude, Azure/OpenAI-compatible endpoints, local Ollama, or Offline Preview mode.
- **Strict Single-Folder Security Lock:** All read/write operations are sandboxed inside the user-selected locked workspace folder with SSRF protection and append-only audit logging.

---

## Install Option 1: Standalone Single-File Installers (GitHub Releases — No Python Required)

Download from the [GitHub Releases](https://github.com/msaalkadraz/data_agent/releases) page:
- **Windows 10 / 11 (`.exe`):**
  - **`DataAgentSetup-x64.exe`**: Standalone single-file Windows installer (bundles Python + all libraries + Desktop/Start Menu shortcuts + `data_agent` PATH entry; no separate Python install or internet needed at install time).
  - **`DataAgent-Portable-x64.exe`**: Zero-install portable single-file executable.
- **macOS Apple Silicon & Intel (`.pkg` / `.dmg`):**
  - **`DataAgentSetup-macOS.pkg`**: Standalone macOS installer placing self-contained **`Data Agent.app`** in `/Applications` + `/usr/local/bin/data_agent` CLI (right-click → **Open** if unsigned; no Homebrew/Python required).
  - **`DataAgent-macOS.dmg`**: Drag-and-drop macOS disk image containing **`Data Agent.app`**.

---

## Install Option 2: Directly from GitHub (`pip` / `pipx`)

```bash
# Install directly from GitHub
pip install "git+https://github.com/msaalkadraz/data_agent.git"

# Or in an isolated environment with pipx
pipx install "git+https://github.com/msaalkadraz/data_agent.git"

# Launch onboarding & Web GUI (http://127.0.0.1:8765)
data_agent
```

### Local Source Checkout (Linux / macOS / Windows)

```bash
# Linux / macOS
./install.sh

# Or manual editable install
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
pytest -v
data_agent
```

---

## Deploying to GitHub & Publishing Releases

1. **Push this repository to GitHub:**
   ```bash
   cd data_agent_git
   git remote add origin https://github.com/msaalkadraz/data_agent.git
   git push -u origin main
   ```

2. **Publish Standalone Windows & macOS Release Installers (`.exe`, `.pkg`, `.dmg`):**
   - **Automatic via GitHub Actions (Recommended):** Push a version tag (`v0.1.0`) or manually run the **"Build & Publish Standalone Releases"** workflow in GitHub Actions. [`.github/workflows/release.yml`](.github/workflows/release.yml) compiles self-contained standalone binaries natively on `windows-latest` and `macos-latest` (`DataAgentSetup-x64.exe`, `DataAgent-Portable-x64.exe`, `DataAgentSetup-macOS.pkg`, `DataAgent-macOS.dmg`, plus `SHA256SUMS.txt`) and attaches them automatically to GitHub Releases:
     ```bash
     git tag v0.1.0
     git push origin v0.1.0
     ```
   - **Lightweight Local Bootstrapper Scripts:** You can still build source-bootstrap installers locally on Linux/Windows/macOS using `scripts/build_release_assets.py` (requires Python 3.11+ on target PC) or standalone binaries natively on Windows/macOS via `pip install -e ".[build]" && python packaging/build_standalone.py --mode windows|macos`.
