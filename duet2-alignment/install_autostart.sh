#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ -x "${APP_DIR}/.venv/bin/python" ]]; then
  PYTHON_BIN="${APP_DIR}/.venv/bin/python"
else
  PYTHON_BIN="$(command -v python3)"
fi

HOST_PORT="$("${PYTHON_BIN}" -c '
import json, os, sys
cfg_path = os.path.join(sys.argv[1], "config.json")
host, port = "127.0.0.1", 5000
if os.path.exists(cfg_path):
    with open(cfg_path, "r", encoding="utf-8") as f:
        board = json.load(f).get("board", {})
        host = board.get("bind_host", host)
        port = board.get("port", port)
if host in ("0.0.0.0", "::"):
    host = "127.0.0.1"
print(f"{host}:{port}")
' "${APP_DIR}")"

URL="http://${HOST_PORT}/"
SYSTEMD_DIR="${HOME}/.config/systemd/user"
DESKTOP_DIR="${HOME}/.local/share/applications"
SERVICE_FILE="${SYSTEMD_DIR}/duet2-alignment.service"
DESKTOP_FILE="${DESKTOP_DIR}/duet2-alignment.desktop"
BOOKMARK_FILE="${APP_DIR}/bookmark_duet2.html"

mkdir -p "${SYSTEMD_DIR}" "${DESKTOP_DIR}"

cat > "${SERVICE_FILE}" <<EOF
[Unit]
Description=Юстировка оптики (Duet 2 WiFi)
After=network.target

[Service]
Type=simple
WorkingDirectory=${APP_DIR}
Environment=PYTHONUNBUFFERED=1
ExecStart="${PYTHON_BIN}" "${APP_DIR}/app.py"
Restart=on-failure
RestartSec=2

[Install]
WantedBy=default.target
EOF

cat > "${DESKTOP_FILE}" <<EOF
[Desktop Entry]
Type=Application
Name=Юстировка оптики
Comment=Управление осями Duet 2 WiFi
Exec=xdg-open ${URL}
Icon=${APP_DIR}/static/icon.svg
Terminal=false
Categories=Utility;Science;
EOF

cat > "${BOOKMARK_FILE}" <<EOF
<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>Закладка — Юстировка оптики</TITLE>
<H1>Закладки</H1>
<DL><p>
    <DT><A HREF="${URL}">Юстировка оптики</A>
</DL><p>
EOF

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user daemon-reload
  systemctl --user enable --now duet2-alignment.service
  if systemctl --user is-active --quiet duet2-alignment.service; then
    echo ""
    echo "Сервис duet2-alignment.service активен и добавлен в автозапуск."
  else
    echo ""
    echo "ВНИМАНИЕ: сервис установлен, но не перешёл в активное состояние."
    echo "Проверьте журнал: journalctl --user -u duet2-alignment.service -n 30"
  fi
else
  echo ""
  echo "ВНИМАНИЕ: systemctl не найден — файлы сервиса созданы, но не активированы."
fi

echo "Файл сервиса: ${SERVICE_FILE}"
echo "Ярлык в меню приложений: ${DESKTOP_FILE}"
echo "Файл закладки: ${BOOKMARK_FILE}"
echo ""
echo "Чтобы запускать программу со стартовой страницы браузера или из закладок:"
echo "  1. Откройте ${URL} и нажмите Ctrl+D (или перетащите ярлык «Юстировка оптики» из вкладки «Инструменты и модули» на панель закладок)."
echo "  2. Либо импортируйте файл ${BOOKMARK_FILE} в закладки браузера."
echo "  3. Чтобы добавить кнопку на стартовую страницу браузера (Новая вкладка), укажите URL ${URL}."
