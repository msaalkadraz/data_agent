#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "========================================================"
echo "  Macro Data Agent - macOS Kurulumu (Apple Silicon/Intel)"
echo "========================================================"
echo ""

PY_BIN=""
for candidate in python3.14 python3.13 python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >/dev/null 2>&1; then
      PY_BIN="$(command -v "$candidate")"
      break
    fi
  fi
done

if [ -z "$PY_BIN" ]; then
  echo "[HATA] Python 3.11 veya uzeri bulunamadi."
  echo "Homebrew ile kurmak icin Terminal'de su komutu calistirin:"
  echo "  brew install python@3.13"
  read -rp "Kapatmak icin Enter'a basin..."
  exit 1
fi

echo "[1/4] Python sanal ortami (.venv) olusturuluyor ($PY_BIN)..."
if [ ! -d ".venv" ]; then
  "$PY_BIN" -m venv .venv
fi

echo "[2/4] Bagimliliklar ve uygulama yukleniyor..."
.venv/bin/python -m pip install --upgrade pip
.venv/bin/pip install -e .

echo ""
echo "[3/4] Tek Kilitli Guvenli Klasor:"
read -rp "Hangi klasoru guvenli calisma klasoru yapmak istersiniz? [Arayuzde secmek icin Enter]: " WORKSPACE_DIR
WORKSPACE_DIR="${WORKSPACE_DIR:-$HOME/DataAgentWorkspace}"

.venv/bin/macro-agent init --workspace "$WORKSPACE_DIR" --pending-onboarding

echo "[4/4] 'data_agent' Terminal komutu ve macOS Uygulama Paketi olusturuluyor..."
mkdir -p "$HOME/.local/bin"
ln -sf "$SCRIPT_DIR/.venv/bin/data_agent" "$HOME/.local/bin/data_agent"
ln -sf "$SCRIPT_DIR/.venv/bin/macro-agent" "$HOME/.local/bin/macro-agent"

for RC in "$HOME/.zshrc" "$HOME/.bash_profile"; do
  touch "$RC"
  if ! grep -Fq 'export PATH="$HOME/.local/bin:$PATH"' "$RC"; then
    printf '\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$RC"
  fi
done

# Create ~/Applications/Data Agent.app bundle for native macOS Spotlight/Launchpad/Dock support
APP_DIR="$HOME/Applications/Data Agent.app"
mkdir -p "$APP_DIR/Contents/MacOS" "$APP_DIR/Contents/Resources"
cat > "$APP_DIR/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key>
  <string>Data Agent</string>
  <key>CFBundleIdentifier</key>
  <string>com.local.macro-data-agent</string>
  <key>CFBundleName</key>
  <string>Data Agent</string>
  <key>CFBundleVersion</key>
  <string>0.1.0</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
</dict>
</plist>
EOF

cat > "$APP_DIR/Contents/MacOS/Data Agent" <<EOF
#!/usr/bin/env bash
exec "$SCRIPT_DIR/.venv/bin/data_agent"
EOF
chmod +x "$APP_DIR/Contents/MacOS/Data Agent"

if [ -d "$HOME/Desktop" ]; then
  DESK_CMD="$HOME/Desktop/Data Agent.command"
  cat > "$DESK_CMD" <<EOF
#!/usr/bin/env bash
"$SCRIPT_DIR/.venv/bin/data_agent"
EOF
  chmod +x "$DESK_CMD"
fi

echo ""
echo "========================================================"
echo "  Kurulum Tamamlandi!"
echo "  - Yeni bir Terminal penceresinde sadece 'data_agent' yazabilirsiniz."
echo "  - Masaustunuzdeki 'Data Agent.command' veya ~/Applications/Data Agent.app'i acabilirsiniz."
echo "  - Acilan ilk ekranda guvenli klasorunuzu onaylayip AI OAuth girisi yapabilirsiniz."
echo "========================================================"
read -rp "Simdi baslatilsin mi? (e/h) [e]: " LAUNCH_NOW
LAUNCH_NOW="${LAUNCH_NOW:-e}"
if [[ "$LAUNCH_NOW" =~ ^[EeYy]$ ]]; then
  exec "$SCRIPT_DIR/.venv/bin/data_agent"
fi
