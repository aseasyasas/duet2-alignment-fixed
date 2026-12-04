#!/usr/bin/env bash
set -euo pipefail

SERVICE_FILE="${HOME}/.config/systemd/user/duet2-alignment.service"
DESKTOP_FILE="${HOME}/.local/share/applications/duet2-alignment.desktop"

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user disable --now duet2-alignment.service 2>/dev/null || true
  systemctl --user daemon-reload 2>/dev/null || true
fi

rm -f "${SERVICE_FILE}" "${DESKTOP_FILE}"
echo "Автозапуск и ярлык приложения duet2-alignment удалены."
