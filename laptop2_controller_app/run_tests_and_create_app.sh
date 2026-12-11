#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_DIR}"

echo "[1/4] Verifying Python syntax..."
.venv/bin/python -m py_compile src/*.py cli/*.py
python3 -m py_compile gui/*.py laptop2_controller_app/*.py

echo "[2/4] Verifying PyQt6 Desktop App initialization..."
QT_QPA_PLATFORM=offscreen python3 -c "
import sys
from PyQt6.QtWidgets import QApplication
from laptop2_controller_app.controller_app import ErrorControllerWindow
app = QApplication(sys.argv)
w = ErrorControllerWindow()
print('GUI_INIT_OK:', w.windowTitle())
"

echo "[3/4] Running System 2 automated tests..."
.venv/bin/pytest -v

echo "[4/4] All tests passed! Creating Desktop App launchers..."
DESKTOP_FILE="${HOME}/Desktop/System2_Error_Controller.desktop"
APP_MENU_FILE="${HOME}/.local/share/applications/system2-error-controller.desktop"
mkdir -p "${HOME}/Desktop" "${HOME}/.local/share/applications"

DESKTOP_CONTENT="[Desktop Entry]
Type=Application
Name=System 2 - Error Controller
Comment=Real-Time 3-Laptop Telecom NOC Error Controller Desktop App
Exec=/usr/bin/bash \"${PROJECT_DIR}/laptop2_controller_app/start_controller_app.sh\"
Path=${PROJECT_DIR}
Icon=network-wired
Terminal=false
Categories=Network;System;"

printf '%s\n' "${DESKTOP_CONTENT}" > "${DESKTOP_FILE}"
printf '%s\n' "${DESKTOP_CONTENT}" > "${APP_MENU_FILE}"
chmod +x "${DESKTOP_FILE}" "${APP_MENU_FILE}"

if command -v gio >/dev/null 2>&1; then
  gio set "${DESKTOP_FILE}" metadata::trusted true 2>/dev/null || true
fi

echo "Created Desktop App icon: ${DESKTOP_FILE}"
echo "Created App Menu entry:   ${APP_MENU_FILE}"
