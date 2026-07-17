#!/usr/bin/env bash

set -Eeuo pipefail
IFS=$'\n\t'

readonly APP_NAME="smart-hub"
readonly SERVICE_USER="smart-hub"
readonly INSTALL_DIR="/opt/smart-hub"
readonly DATA_DIR="/var/lib/smart-hub"
readonly CONFIG_DIR="/etc/smart-hub"
readonly HA_CONFIG_DIR="${SMART_HUB_HA_CONFIG_DIR:-/var/lib/home-assistant}"
readonly HA_IMAGE="${SMART_HUB_HA_IMAGE:-ghcr.io/home-assistant/home-assistant:stable}"
readonly DEFAULT_REPOSITORY="https://github.com/atlas-navigate/smart-hub.git"
readonly DEFAULT_BRANCH="main"

repository="${SMART_HUB_REPOSITORY:-$DEFAULT_REPOSITORY}"
branch="${SMART_HUB_BRANCH:-$DEFAULT_BRANCH}"
kiosk_mode="auto"
kiosk_user="${SMART_HUB_KIOSK_USER:-${SUDO_USER:-}}"
home_assistant_enabled="true"

log() {
  printf '[smart-hub installer] %s\n' "$*"
}

fail() {
  printf '[smart-hub installer] ERROR: %s\n' "$*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
Install Smart Hub on 64-bit Raspberry Pi OS or another systemd-based Debian system.

Usage:
  sudo ./install.sh [options]

Options:
  --repo URL           Git repository to install (default: atlas-navigate/smart-hub)
  --branch NAME        Branch followed by the updater (default: main)
  --kiosk-user USER    Install desktop autostart for USER
  --no-kiosk           Do not install Chromium or desktop autostart
  --no-home-assistant  Use an external Home Assistant server instead of hosting one
  -h, --help           Show this help

The repository must be readable without a PAT. For a private repository, use a
read-only deploy key and an SSH repository URL. Never put a PAT in this command,
the Git remote, or a tracked file.
EOF
}

while (($#)); do
  case "$1" in
    --repo)
      (($# >= 2)) || fail "--repo requires a value"
      repository="$2"
      shift 2
      ;;
    --branch)
      (($# >= 2)) || fail "--branch requires a value"
      branch="$2"
      shift 2
      ;;
    --kiosk-user)
      (($# >= 2)) || fail "--kiosk-user requires a value"
      kiosk_mode="enabled"
      kiosk_user="$2"
      shift 2
      ;;
    --no-kiosk)
      kiosk_mode="disabled"
      shift
      ;;
    --no-home-assistant)
      home_assistant_enabled="false"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      fail "Unknown option: $1"
      ;;
  esac
done

if ((EUID != 0)); then
  fail "Run this installer as root: sudo ./install.sh"
fi

[[ "$branch" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]] || fail "Invalid branch name"
[[ "$branch" != *..* ]] || fail "Invalid branch name"
case "$repository" in
  *ghp_*|*github_pat_*|*://*@*)
    fail "Do not include credentials in the repository URL; use the public URL or a deploy key"
    ;;
esac
if [[ ! "$repository" =~ ^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(\.git)?$ \
  && ! "$repository" =~ ^git@github\.com:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(\.git)?$ ]]; then
  fail "--repo must be a credential-free GitHub HTTPS or SSH repository URL"
fi

command -v apt-get >/dev/null || fail "This installer requires Raspberry Pi OS or Debian"
command -v systemctl >/dev/null || fail "This installer requires systemd"
[[ "$HA_CONFIG_DIR" = /* && "$HA_CONFIG_DIR" != "/" ]] \
  || fail "SMART_HUB_HA_CONFIG_DIR must be a specific absolute path"

if [[ "$kiosk_mode" == "auto" ]]; then
  if [[ -n "$kiosk_user" && "$kiosk_user" != "root" ]]; then
    kiosk_mode="enabled"
  else
    kiosk_mode="disabled"
  fi
fi

if [[ "$kiosk_mode" == "enabled" ]]; then
  getent passwd "$kiosk_user" >/dev/null || fail "Kiosk user does not exist: $kiosk_user"
fi

exec 9>/run/lock/smart-hub-install.lock
flock -n 9 || fail "Another Smart Hub installation is already running"

export DEBIAN_FRONTEND=noninteractive
export GIT_TERMINAL_PROMPT=0
export PIP_DISABLE_PIP_VERSION_CHECK=1
export PIP_NO_INPUT=1

apt_retry() {
  local attempt
  for attempt in 1 2 3; do
    if apt-get -o DPkg::Lock::Timeout=120 -o Acquire::Retries=3 "$@"; then
      return 0
    fi
    if ((attempt < 3)); then
      log "Package operation failed; retrying ($attempt/3)"
      sleep $((attempt * 3))
    fi
  done
  return 1
}

network_retry() {
  local description="$1"
  shift
  local attempt
  for attempt in 1 2 3; do
    if "$@"; then
      return 0
    fi
    if ((attempt < 3)); then
      log "$description failed; retrying ($attempt/3)"
      sleep $((attempt * 3))
    fi
  done
  return 1
}

ensure_docker_engine() {
  if command -v docker >/dev/null; then
    systemctl enable --now docker.service
    local existing_version
    existing_version="$(docker version --format '{{.Server.Version}}')" \
      || fail "Docker is installed but its service is unavailable"
    local existing_major="${existing_version%%.*}"
    [[ "$existing_major" =~ ^[0-9]+$ ]] || fail "Could not parse Docker version"
    ((existing_major >= 23)) \
      || fail "Home Assistant requires Docker Engine 23 or newer (found $existing_version)"
    docker compose version >/dev/null \
      || fail "Home Assistant requires the Docker Compose plugin"
    log "Using Docker Engine $existing_version"
    return
  fi

  local distribution_id version_codename repository_family architecture
  distribution_id="$(. /etc/os-release && printf '%s' "$ID")"
  version_codename="$(. /etc/os-release && printf '%s' "$VERSION_CODENAME")"
  architecture="$(dpkg --print-architecture)"
  case "$distribution_id" in
    ubuntu)
      repository_family="ubuntu"
      ;;
    debian|raspbian)
      repository_family="debian"
      ;;
    *)
      fail "Automatic Docker installation supports Ubuntu, Debian, and 64-bit Raspberry Pi OS"
      ;;
  esac

  log "Installing Docker Engine from Docker's signed $repository_family repository"
  install -d -o root -g root -m 0755 /etc/apt/keyrings
  local key_temp sources_temp
  key_temp="$(mktemp)"
  network_retry "Docker signing-key download" curl --fail --silent --show-error --location \
    "https://download.docker.com/linux/$repository_family/gpg" --output "$key_temp"
  install -o root -g root -m 0644 "$key_temp" /etc/apt/keyrings/docker.asc
  rm -f "$key_temp"

  sources_temp="$(mktemp)"
  printf '%s\n' \
    'Types: deb' \
    "URIs: https://download.docker.com/linux/$repository_family" \
    "Suites: $version_codename" \
    'Components: stable' \
    "Architectures: $architecture" \
    'Signed-By: /etc/apt/keyrings/docker.asc' \
    >"$sources_temp"
  install -o root -g root -m 0644 "$sources_temp" /etc/apt/sources.list.d/docker.sources
  rm -f "$sources_temp"

  apt_retry update
  apt_retry install -y --no-install-recommends \
    containerd.io \
    docker-buildx-plugin \
    docker-ce \
    docker-ce-cli \
    docker-compose-plugin
  systemctl enable --now docker.service

  local installed_version installed_major
  installed_version="$(docker version --format '{{.Server.Version}}')" \
    || fail "Docker Engine did not start"
  installed_major="${installed_version%%.*}"
  [[ "$installed_major" =~ ^[0-9]+$ ]] && ((installed_major >= 23)) \
    || fail "Home Assistant requires Docker Engine 23 or newer"
  docker compose version >/dev/null || fail "The Docker Compose plugin did not install"
}

log "Installing operating-system dependencies"
apt_retry update
apt_retry install -y --no-install-recommends \
  avahi-daemon \
  avahi-utils \
  build-essential \
  ca-certificates \
  curl \
  git \
  iproute2 \
  libffi-dev \
  libnss-mdns \
  openssh-client \
  python3 \
  python3-dev \
  python3-pip \
  python3-venv

if [[ "$home_assistant_enabled" == "true" ]]; then
  ensure_docker_engine
fi

if [[ "$kiosk_mode" == "enabled" ]]; then
  if ! command -v chromium >/dev/null && ! command -v chromium-browser >/dev/null; then
    if apt-cache show chromium >/dev/null 2>&1; then
      apt_retry install -y chromium
    elif apt-cache show chromium-browser >/dev/null 2>&1; then
      apt_retry install -y chromium-browser
    else
      fail "Chromium is unavailable from the configured apt repositories"
    fi
  fi
  apt_retry install -y --no-install-recommends x11-xserver-utils
fi

python3 - <<'PY'
import sys

if sys.version_info < (3, 10):
    raise SystemExit("Smart Hub requires Python 3.10 or newer")
PY

if ! getent group "$SERVICE_USER" >/dev/null; then
  groupadd --system "$SERVICE_USER"
fi
if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  useradd \
    --system \
    --gid "$SERVICE_USER" \
    --home-dir "$DATA_DIR" \
    --no-create-home \
    --shell /usr/sbin/nologin \
    "$SERVICE_USER"
fi

install -d -o root -g root -m 0755 "$INSTALL_DIR" "$CONFIG_DIR"
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0750 "$DATA_DIR"
chown -R "$SERVICE_USER:$SERVICE_USER" "$DATA_DIR"
if [[ "$home_assistant_enabled" == "true" ]]; then
  install -d -o root -g root -m 0750 "$HA_CONFIG_DIR"
fi

log "Downloading $repository ($branch)"
if [[ -d "$INSTALL_DIR/.git" ]]; then
  if [[ -n "$(git -C "$INSTALL_DIR" status --porcelain --untracked-files=no)" ]]; then
    fail "$INSTALL_DIR contains local tracked changes; preserve or remove them before reinstalling"
  fi
  git -C "$INSTALL_DIR" remote set-url origin "$repository"
  network_retry "Git fetch" git -c credential.helper= -C "$INSTALL_DIR" fetch --prune \
    origin "refs/heads/$branch:refs/remotes/origin/$branch"
  current_commit="$(git -C "$INSTALL_DIR" rev-parse HEAD)"
  target_commit="$(git -C "$INSTALL_DIR" rev-parse "refs/remotes/origin/$branch")"
  git -C "$INSTALL_DIR" merge-base --is-ancestor "$current_commit" "$target_commit" \
    || fail "The remote branch is not a fast-forward update; refusing to overwrite the installation"
  git -C "$INSTALL_DIR" checkout --quiet "$branch"
  git -C "$INSTALL_DIR" merge --quiet --ff-only "$target_commit"
elif [[ -n "$(find "$INSTALL_DIR" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
  fail "$INSTALL_DIR exists but is not a Git checkout"
else
  rmdir "$INSTALL_DIR"
  network_retry "Git clone" git -c credential.helper= clone --branch "$branch" \
    --single-branch "$repository" "$INSTALL_DIR"
fi

git -C "$INSTALL_DIR" config pull.ff only
chown -R root:root "$INSTALL_DIR"
installed_commit="$(git -C "$INSTALL_DIR" rev-parse HEAD)"

log "Creating the Python environment"
if [[ ! -x "$INSTALL_DIR/.venv/bin/python" ]]; then
  python3 -m venv "$INSTALL_DIR/.venv"
fi
network_retry "Python tool installation" "$INSTALL_DIR/.venv/bin/python" -m pip install \
  --no-cache-dir --upgrade pip setuptools wheel
network_retry "Smart Hub dependency installation" "$INSTALL_DIR/.venv/bin/python" -m pip \
  install --no-cache-dir --upgrade "$INSTALL_DIR"
"$INSTALL_DIR/.venv/bin/python" -m pip check
"$INSTALL_DIR/.venv/bin/python" -m compileall -q "$INSTALL_DIR/smart_hub"
SMART_HUB_DATA_DIR="$DATA_DIR" "$INSTALL_DIR/.venv/bin/python" -c \
  'from smart_hub.main import create_app; assert create_app().title == "Smart Hub"'

if [[ ! -f "$CONFIG_DIR/smart-hub.env" ]]; then
  config_temp="$(mktemp)"
  printf '%s\n' \
    "SMART_HUB_DATA_DIR=$DATA_DIR" \
    'SMART_HUB_HOST=0.0.0.0' \
    'SMART_HUB_PORT=8080' \
    'SMART_HUB_LOG_LEVEL=info' \
    'SMART_HUB_UPDATE_ENABLED=1' \
    >"$config_temp"
  install -o root -g "$SERVICE_USER" -m 0640 "$config_temp" "$CONFIG_DIR/smart-hub.env"
  rm -f "$config_temp"
fi
chown root:"$SERVICE_USER" "$CONFIG_DIR/smart-hub.env"
chmod 0640 "$CONFIG_DIR/smart-hub.env"

status_temp="$(mktemp)"
printf '{"state":"current","message":"Smart Hub installation is current","checked_at":"%s","current_commit":"%s","available_commit":"%s"}\n' \
  "$(date --iso-8601=seconds)" "$installed_commit" "$installed_commit" >"$status_temp"
install -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0644 \
  "$status_temp" "$DATA_DIR/update-status.json"
rm -f "$status_temp"

updater_temp="$(mktemp)"
printf '%s\n' \
  "SMART_HUB_REPOSITORY=$repository" \
  "SMART_HUB_BRANCH=$branch" \
  "SMART_HUB_INSTALL_DIR=$INSTALL_DIR" \
  "SMART_HUB_DATA_DIR=$DATA_DIR" \
  'SMART_HUB_HEALTH_URL=http://127.0.0.1:8080/api/health' \
  >"$updater_temp"
install -o root -g root -m 0640 "$updater_temp" "$CONFIG_DIR/updater.env"
rm -f "$updater_temp"

if [[ "$home_assistant_enabled" == "true" ]]; then
  host_timezone="$(sed -n '1p' /etc/timezone 2>/dev/null || true)"
  host_timezone="${host_timezone:-UTC}"
  [[ "$host_timezone" =~ ^[A-Za-z0-9._+-]+(/[A-Za-z0-9._+-]+)*$ ]] \
    || fail "The host timezone is not a valid IANA timezone"
  home_assistant_env_temp="$(mktemp)"
  printf '%s\n' \
    "SMART_HUB_HA_CONFIG_DIR=$HA_CONFIG_DIR" \
    "SMART_HUB_HA_IMAGE=$HA_IMAGE" \
    "SMART_HUB_TIMEZONE=$host_timezone" \
    >"$home_assistant_env_temp"
  install -o root -g root -m 0640 \
    "$home_assistant_env_temp" "$CONFIG_DIR/home-assistant.env"
  rm -f "$home_assistant_env_temp"
  network_retry "Home Assistant image download" docker compose \
    --env-file "$CONFIG_DIR/home-assistant.env" \
    -f "$INSTALL_DIR/deploy/home-assistant/compose.yaml" pull
fi

log "Installing appliance services and the 15-minute Smart Hub updater"
bash -n "$INSTALL_DIR/deploy/update/smart-hub-update"
bash -n "$INSTALL_DIR/deploy/kiosk/start-smart-hub-kiosk"
bash -n "$INSTALL_DIR/deploy/home-assistant/manage"
install -o root -g root -m 0755 \
  "$INSTALL_DIR/deploy/update/smart-hub-update" /usr/local/sbin/smart-hub-update
install -o root -g root -m 0755 \
  "$INSTALL_DIR/deploy/kiosk/start-smart-hub-kiosk" /usr/local/bin/smart-hub-kiosk
units=(
  smart-hub.service
  smart-hub-mdns.service
  smart-hub-update.service
  smart-hub-update.timer
  smart-hub-update.path
)
if [[ "$home_assistant_enabled" == "true" ]]; then
  units+=(
    smart-hub-home-assistant.service
    smart-hub-home-assistant-mdns.service
  )
fi
for unit in "${units[@]}"; do
  install -o root -g root -m 0644 \
    "$INSTALL_DIR/deploy/systemd/$unit" "/etc/systemd/system/$unit"
done

unit_paths=()
for unit in "${units[@]}"; do
  unit_paths+=("/etc/systemd/system/$unit")
done
systemd-analyze verify "${unit_paths[@]}"

if [[ "$kiosk_mode" == "enabled" ]]; then
  kiosk_home="$(getent passwd "$kiosk_user" | cut -d: -f6)"
  kiosk_group="$(id -gn "$kiosk_user")"
  install -d -o "$kiosk_user" -g "$kiosk_group" -m 0755 "$kiosk_home/.config/autostart"
  install -o "$kiosk_user" -g "$kiosk_group" -m 0644 \
    "$INSTALL_DIR/deploy/kiosk/smart-hub-kiosk.desktop" \
    "$kiosk_home/.config/autostart/smart-hub-kiosk.desktop"
  log "Kiosk autostart installed for $kiosk_user"
fi

systemctl daemon-reload
systemctl enable --now avahi-daemon.service
systemctl enable smart-hub.service smart-hub-mdns.service \
  smart-hub-update.timer smart-hub-update.path
if [[ "$home_assistant_enabled" == "true" ]]; then
  systemctl enable smart-hub-home-assistant.service smart-hub-home-assistant-mdns.service
fi
systemctl restart smart-hub.service
systemctl restart smart-hub-mdns.service
if [[ "$home_assistant_enabled" == "true" ]]; then
  log "Downloading and starting Home Assistant"
  systemctl restart smart-hub-home-assistant.service
  systemctl restart smart-hub-home-assistant-mdns.service
fi
systemctl start smart-hub-update.timer smart-hub-update.path

log "Waiting for Smart Hub to become healthy"
healthy="false"
for _attempt in $(seq 1 60); do
  if curl --noproxy '*' --fail --silent --show-error \
    http://127.0.0.1:8080/api/health >/dev/null; then
    healthy="true"
    break
  fi
  sleep 1
done

if [[ "$healthy" != "true" ]]; then
  journalctl -u smart-hub.service -n 80 --no-pager >&2 || true
  fail "The service did not pass its health check"
fi

if [[ "$home_assistant_enabled" == "true" ]]; then
  log "Waiting for Home Assistant to become healthy"
  home_assistant_healthy="false"
  for _attempt in $(seq 1 180); do
    if curl --noproxy '*' --fail --silent --show-error \
      http://127.0.0.1:8123/manifest.json >/dev/null; then
      home_assistant_healthy="true"
      break
    fi
    sleep 1
  done
  if [[ "$home_assistant_healthy" != "true" ]]; then
    journalctl -u smart-hub-home-assistant.service -n 80 --no-pager >&2 || true
    docker compose --env-file "$CONFIG_DIR/home-assistant.env" \
      -f "$INSTALL_DIR/deploy/home-assistant/compose.yaml" logs --tail 80 >&2 || true
    fail "Home Assistant did not pass its health check"
  fi
fi

log "Installation complete"
log "Dashboard: http://smart-hub.local:8080"
if [[ "$home_assistant_enabled" == "true" ]]; then
  log "Home Assistant: http://homeassistant.local:8123"
  log "Complete Home Assistant onboarding promptly, then pair Voice Preview Edition"
fi
log "Automatic updates: every 15 minutes from $branch"
log "Manual update: Settings -> Software, or sudo systemctl start smart-hub-update.service"
