#!/usr/bin/env bash
set -euo pipefail

# Idempotent git-backed installer for Raspberry Pi OS Lite (including Pi 3 Model A+ 512MB)
INSTALL_DIR="/opt/splitflap-middleware"
REPO_URL="https://github.com/rbd3453/splitflap-middleware.git"
BOARD_HOST="http://192.168.0.90"
API_TOKEN=""
TIMEZONE="America/Chicago"
PORT="8080"
NON_INTERACTIVE="false"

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

NEED_APT="false"
if ! command -v git >/dev/null 2>&1 || ! python3 -m venv --help >/dev/null 2>&1; then
  NEED_APT="true"
fi

if [[ "${NEED_APT}" == "true" ]]; then
  echo "Installing system prerequisites (git, python3-venv, python3-pip)..."
  sudo apt-get update
  sudo apt-get install -y git python3-venv python3-pip
fi

INSTALL_PARENT="$(dirname "${INSTALL_DIR}")"
sudo mkdir -p "${INSTALL_PARENT}"

if [[ -d "${INSTALL_DIR}/.git" ]]; then
  echo "Updating existing git checkout in ${INSTALL_DIR}..."
  sudo chown -R "$(id -un):$(id -gn)" "${INSTALL_DIR}"
  git -C "${INSTALL_DIR}" -c "safe.directory=${INSTALL_DIR}" fetch origin --tags
  git -C "${INSTALL_DIR}" -c "safe.directory=${INSTALL_DIR}" pull --ff-only origin main
else
  BACKUP_DIR=""
  if [[ -d "${INSTALL_DIR}" ]]; then
    echo "Migrating existing non-git installation in ${INSTALL_DIR} to git checkout..."
    BACKUP_DIR="$(mktemp -d)"
    if [[ -f "${INSTALL_DIR}/.env" ]]; then
      cp -a "${INSTALL_DIR}/.env" "${BACKUP_DIR}/.env"
    fi
    if [[ -d "${INSTALL_DIR}/data" ]]; then
      cp -a "${INSTALL_DIR}/data" "${BACKUP_DIR}/data"
    fi
    sudo rm -rf "${INSTALL_DIR}"
  fi

  sudo mkdir -p "${INSTALL_DIR}"
  sudo chown -R "$(id -un):$(id -gn)" "${INSTALL_DIR}"
  git clone "${REPO_URL}" "${INSTALL_DIR}"

  if [[ -n "${BACKUP_DIR}" ]]; then
    if [[ -f "${BACKUP_DIR}/.env" ]]; then
      cp -a "${BACKUP_DIR}/.env" "${INSTALL_DIR}/.env"
    fi
    if [[ -d "${BACKUP_DIR}/data" ]]; then
      cp -a "${BACKUP_DIR}/data" "${INSTALL_DIR}/data"
    fi
    rm -rf "${BACKUP_DIR}"
  fi
fi

if ! git config --system --get-all safe.directory 2>/dev/null | grep -Fxq "${INSTALL_DIR}"; then
  sudo git config --system --add safe.directory "${INSTALL_DIR}"
fi

if [[ ! -d "${INSTALL_DIR}/.venv" ]]; then
  python3 -m venv "${INSTALL_DIR}/.venv"
fi

"${INSTALL_DIR}/.venv/bin/pip" install --upgrade pip
"${INSTALL_DIR}/.venv/bin/pip" install --no-cache-dir setuptools -r "${INSTALL_DIR}/requirements.txt"
"${INSTALL_DIR}/.venv/bin/pip" install --no-cache-dir --no-deps --no-build-isolation -e "${INSTALL_DIR}"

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

HOST_LABEL="$(hostname 2>/dev/null || echo 'raspberrypi')"
echo "splitflap-middleware installed and running on port ${PORT}."
echo "Web dashboard: http://${HOST_LABEL}.local:${PORT}/"
