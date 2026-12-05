#!/usr/bin/env bash
set -euo pipefail

# Idempotent installer for Raspberry Pi OS Lite (including Pi 3 Model A+ 512MB)
INSTALL_DIR="/opt/splitflap-middleware"
BOARD_HOST="http://192.168.0.90"
API_TOKEN=""
TIMEZONE="America/Chicago"
PORT="8080"
NON_INTERACTIVE="false"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --board-host)
      BOARD_HOST="$2"
      shift 2
      ;;
    --api-token)
      API_TOKEN="$2"
      shift 2
      ;;
    --timezone)
      TIMEZONE="$2"
      shift 2
      ;;
    --port)
      PORT="$2"
      shift 2
      ;;
    --install-dir)
      INSTALL_DIR="$2"
      shift 2
      ;;
    --non-interactive)
      NON_INTERACTIVE="true"
      shift
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

if [[ "${NON_INTERACTIVE}" != "true" ]]; then
  read -r -p "Master ESP32-C3 URL [${BOARD_HOST}]: " INPUT_HOST
  if [[ -n "${INPUT_HOST}" ]]; then
    BOARD_HOST="${INPUT_HOST}"
  fi

  read -r -p "Optional API Bearer token (leave blank for open LAN): " INPUT_TOKEN
  if [[ -n "${INPUT_TOKEN}" ]]; then
    API_TOKEN="${INPUT_TOKEN}"
  fi

  read -r -p "Timezone [${TIMEZONE}]: " INPUT_TZ
  if [[ -n "${INPUT_TZ}" ]]; then
    TIMEZONE="${INPUT_TZ}"
  fi
fi

BOARD_HOST="${BOARD_HOST#"${BOARD_HOST%%[![:space:]]*}"}"
BOARD_HOST="${BOARD_HOST%"${BOARD_HOST##*[![:space:]]}"}"
BOARD_HOST="${BOARD_HOST%/}"
if [[ -n "${BOARD_HOST}" ]]; then
  case "${BOARD_HOST,,}" in
    http://*|https://*) ;;
    *) BOARD_HOST="http://${BOARD_HOST}" ;;
  esac
fi

if ! python3 -m venv --help >/dev/null 2>&1; then
  echo "Installing python3-venv..."
  sudo apt-get update
  sudo apt-get install -y python3-venv python3-pip
fi

sudo mkdir -p "${INSTALL_DIR}"
sudo chown -R "$(id -un):$(id -gn)" "${INSTALL_DIR}"

if [[ "${REPO_ROOT}" != "${INSTALL_DIR}" ]]; then
  cp -r "${REPO_ROOT}/src" "${INSTALL_DIR}/"
  cp "${REPO_ROOT}/pyproject.toml" "${REPO_ROOT}/requirements.txt" "${INSTALL_DIR}/"
  mkdir -p "${INSTALL_DIR}/deploy"
  cp "${REPO_ROOT}/deploy/splitflap-middleware.service" "${INSTALL_DIR}/deploy/"
fi

if [[ ! -d "${INSTALL_DIR}/.venv" ]]; then
  python3 -m venv "${INSTALL_DIR}/.venv"
fi

"${INSTALL_DIR}/.venv/bin/pip" install --upgrade pip
"${INSTALL_DIR}/.venv/bin/pip" install --no-cache-dir -r "${INSTALL_DIR}/requirements.txt"
"${INSTALL_DIR}/.venv/bin/pip" install --no-cache-dir --no-deps "${INSTALL_DIR}"

mkdir -p "${INSTALL_DIR}/data"

cat > "${INSTALL_DIR}/.env" <<EOF
DEPLOY_MODE=local
BOARD_HOST=${BOARD_HOST}
BOARD_ID=default
API_TOKEN=${API_TOKEN}
DATA_DIR=${INSTALL_DIR}/data
TIMEZONE=${TIMEZONE}
POLL_INTERVAL_SECONDS=60
PORT=${PORT}
EOF

SERVICE_DST="/etc/systemd/system/splitflap-middleware.service"
sed "s|/opt/splitflap-middleware|${INSTALL_DIR}|g" "${INSTALL_DIR}/deploy/splitflap-middleware.service" \
  | sudo tee "${SERVICE_DST}" >/dev/null

sudo systemctl daemon-reload
sudo systemctl enable splitflap-middleware.service
sudo systemctl restart splitflap-middleware.service

sleep 2
echo "Checking health endpoint..."
if command -v curl >/dev/null 2>&1; then
  curl -fsS "http://127.0.0.1:${PORT}/api/v1/health" && echo ""
else
  "${INSTALL_DIR}/.venv/bin/python" -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:${PORT}/api/v1/health').read().decode())"
fi

echo "splitflap-middleware installed and running on port ${PORT}."
