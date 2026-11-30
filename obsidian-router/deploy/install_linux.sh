#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICE_NAME="obsidian-router"
CONFIG_FILE="${1:-$PROJECT_DIR/config.yaml}"

if [ ! -f "$CONFIG_FILE" ]; then
    echo "[ERROR] Файл конфигурации не найден: $CONFIG_FILE"
    echo "Использование: ./install_linux.sh /путь/к/config.yaml"
    exit 1
fi

CONFIG_FILE="$(realpath "$CONFIG_FILE")"
VENV_DIR="$PROJECT_DIR/.venv"
SYSTEMD_USER_DIR="$HOME/.config/systemd/user"
UNIT_FILE="$SYSTEMD_USER_DIR/${SERVICE_NAME}.service"

echo "[1/4] Создание виртуального окружения Python..."
python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/pip" install --upgrade pip -q
"$VENV_DIR/bin/pip" install -r "$PROJECT_DIR/requirements.txt" -q

echo "[2/4] Генерация пользовательского systemd-юнита..."
mkdir -p "$SYSTEMD_USER_DIR"

cat << EOF > "$UNIT_FILE"
[Unit]
Description=Obsidian Vault Tag & Date Router ($SERVICE_NAME)
After=network-online.target

[Service]
Type=simple
WorkingDirectory=$PROJECT_DIR
Environment="CONFIG_FILE=$CONFIG_FILE"
Environment="PYTHONUNBUFFERED=1"
ExecStart=$VENV_DIR/bin/python $PROJECT_DIR/app/main.py
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
EOF

echo "[3/4] Включение и запуск сервиса..."
systemctl --user daemon-reload
systemctl --user enable --now "${SERVICE_NAME}.service"

# Разрешаем работу юнита даже до входа в графическую сессию (если доступно)
loginctl enable-linger "$USER" 2>/dev/null || true

echo "[4/4] Готово! Статус сервиса:"
systemctl --user status "${SERVICE_NAME}.service" --no-pager
echo ""
echo "Полезные команды:"
echo "  Логи в реальном времени: journalctl --user -u ${SERVICE_NAME} -f"
echo "  Перезапуск:              systemctl --user restart ${SERVICE_NAME}"
echo "  Остановка и удаление:    systemctl --user disable --now ${SERVICE_NAME}"