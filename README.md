# Macro Data Agent (`macro-report-agent`)

Multi-company, document-taught financial intelligence agent, dynamic website scanner, and corporate `.docx` report generator — jailed inside a single locked `WORKSPACE_ROOT` folder.

Repository: https://github.com/msaalkadraz/data_agent

## Key Capabilities
- **Adaptive Style & Brand Mirroring:** Learns tone, prose rhythm, A4 layout variants (`memo_konu` / `titled_essay`), extracted header logos (`extracted_logo.png`), and corporate/chart color palettes directly from your uploaded `.pdf` / `.docx` sample reports.
- **Grounded Multi-Page Synthesis:** Extracts full institutional articles/tables and produces thorough, multi-page corporate `.docx` reports with source-grounded numerical verification and framed comparison chart panels.
- **1-Click Active AI Switcher:** Top-bar & Dashboard **Active AI** switcher preserving per-provider API keys, OAuth 2.0 PKCE sessions (`Google Gemini`, `OpenAI`), Anthropic Claude, Azure/OpenAI-compatible endpoints, local Ollama, or Offline Preview mode.
- **Strict Single-Folder Security Lock:** All read/write operations are sandboxed inside the user-selected locked workspace folder with SSRF protection and append-only audit logging.

---

## Install Option 1: One-Click Installers (GitHub Releases)

Download from the [GitHub Releases](https://github.com/msaalkadraz/data_agent/releases) page:
- **Windows 10 / 11:** Run **`DataAgentSetup-x64.exe`** (or unzip `DataAgent-Windows-Portable-v0.1.0.zip` and double-click `install_windows.bat`). Installs into `%LOCALAPPDATA%\DataAgentApp\`, creates Desktop & Start Menu shortcuts, and adds the `data_agent` CLI command. Requires Python 3.11+.
- **macOS (Apple Silicon & Intel):** Open **`DataAgentSetup-macOS.pkg`** (right-click → **Open** if unsigned; or unzip `DataAgent-macOS-Portable-v0.1.0.zip` and run `install_macos.command`). Installs `/Applications/MacroDataAgent`, creates `Data Agent.app`, and wires the `data_agent` command. Requires Python 3.11+.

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

2. **Publish Windows & macOS Release Installers (2 ways):**
   - **Automatic via GitHub Actions (Recommended):** Tag a release and push it; [`.github/workflows/release.yml`](.github/workflows/release.yml) automatically runs on `windows-latest` and `macos-latest`, builds native `DataAgentSetup-x64.exe`, `DataAgentSetup-macOS.pkg`, portable ZIPs, and `SHA256SUMS.txt`, and publishes them to GitHub Releases:
     ```bash
     git tag v0.1.0
     git push origin v0.1.0
     ```
   - **Prebuilt Local Upload:** The prebuilt installers in `releases/` (`DataAgentSetup-x64.exe`, `DataAgentSetup-macOS.pkg`, portable ZIPs, `SHA256SUMS.txt`) can also be uploaded directly using GitHub CLI or the GitHub web "Draft a new release" UI:
     ```bash
     gh release create v0.1.0 ./releases/* --title "Macro Data Agent v0.1.0" --notes "Windows & macOS installers"
     ```

3. **Rebuild Release Assets Locally Anytime:**
   ```bash
   python scripts/build_release_assets.py --version 0.1.0 --out-dir releases
   ```
