#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "=== Macro Report Agent Kurulumu (Linux/macOS) ==="
read -rp "Tek kilitli çalışma klasörü yolu [varsayılan: $HOME/macro_agent_workspace]: " WORKSPACE_DIR
WORKSPACE_DIR="${WORKSPACE_DIR:-$HOME/macro_agent_workspace}"

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -e .

.venv/bin/macro-agent init --workspace "$WORKSPACE_DIR"

mkdir -p "$HOME/.local/bin"
ln -sf "$SCRIPT_DIR/.venv/bin/data_agent" "$HOME/.local/bin/data_agent"
ln -sf "$SCRIPT_DIR/.venv/bin/macro-agent" "$HOME/.local/bin/macro-agent"

# Masaüstü / uygulama başlatıcısı oluştur
OS_NAME="$(uname -s)"
if [ "$OS_NAME" = "Linux" ]; then
  APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  mkdir -p "$APPS_DIR"
  DESKTOP_FILE="$APPS_DIR/macro-report-agent.desktop"
  cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=Macro Report Agent
Comment=Kurumsal Finansal İstihbarat ve Rapor Ajanı
Exec="$SCRIPT_DIR/.venv/bin/macro-agent" gui --workspace "$WORKSPACE_DIR"
Terminal=true
Categories=Office;Finance;
EOF
  chmod +x "$DESKTOP_FILE"
  if [ -d "$HOME/Desktop" ]; then
    cp "$DESKTOP_FILE" "$HOME/Desktop/macro-report-agent.desktop"
    chmod +x "$HOME/Desktop/macro-report-agent.desktop"
  fi
  echo "Masaüstü başlatıcısı oluşturuldu: $DESKTOP_FILE"
elif [ "$OS_NAME" = "Darwin" ] && [ -d "$HOME/Desktop" ]; then
  CMD_FILE="$HOME/Desktop/Macro Report Agent.command"
  cat > "$CMD_FILE" <<EOF
#!/usr/bin/env bash
"$SCRIPT_DIR/.venv/bin/macro-agent" gui --workspace "$WORKSPACE_DIR"
EOF
  chmod +x "$CMD_FILE"
  echo "Masaüstü başlatıcısı oluşturuldu: $CMD_FILE"
fi

echo ""
echo "Kurulum tamamlandı!"
echo "Kilitli Çalışma Klasörü: $WORKSPACE_DIR"
echo "Web Arayüzünü başlatmak için: $SCRIPT_DIR/.venv/bin/macro-agent gui"
