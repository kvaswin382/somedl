#!/usr/bin/env bash
# Single-step upgrader for existing ZDL installations on Ubuntu / Debian.
# Preserves External Storage, /etc/fstab, queue DB, cookies, and Python engines,
# and creates an automatic rollback backup under /var/backups/zedair/.
set -euo pipefail

REPO_URL="${ZDL_REPO:-https://github.com/kvaswin382/somedl.git}"
BRANCH="${ZDL_BRANCH:-main}"
ROLLBACK=""
RAW_ARGS=("$@")
PASS_ARGS=()

while [ "$#" -gt 0 ]; do
  case "$1" in
    --branch)
      [ "$#" -ge 2 ] || { echo 'Missing value for --branch' >&2; exit 1; }
      BRANCH="$2"; shift 2 ;;
    --rollback)
      [ "$#" -ge 2 ] || { echo 'Missing value for --rollback' >&2; exit 1; }
      ROLLBACK="$2"; PASS_ARGS+=("$1" "$2"); shift 2 ;;
    --rollback=*)
      ROLLBACK="${1#--rollback=}"; PASS_ARGS+=("$1"); shift ;;
    *)
      PASS_ARGS+=("$1"); shift ;;
  esac
done

SCRIPT_PATH="${BASH_SOURCE[0]:-}"
if [ "$(id -u)" -ne 0 ]; then
  if [ -n "$SCRIPT_PATH" ] && [ -f "$SCRIPT_PATH" ]; then
    exec sudo bash "$SCRIPT_PATH" ${RAW_ARGS[@]+"${RAW_ARGS[@]}"}
  fi
  echo 'Run as root: curl -fsSL https://raw.githubusercontent.com/kvaswin382/somedl/main/upgrade.sh | sudo bash' >&2
  exit 1
fi

SCRIPT_DIR=""
if [ -n "$SCRIPT_PATH" ] && [ -f "$SCRIPT_PATH" ]; then
  SCRIPT_DIR="$(cd -- "$(dirname -- "$SCRIPT_PATH")" && pwd)"
fi

if [ -n "$ROLLBACK" ]; then
  if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/upgrade.py" ]; then
    cd -- "$SCRIPT_DIR"
    exec python3 "$SCRIPT_DIR/upgrade.py" ${PASS_ARGS[@]+"${PASS_ARGS[@]}"}
  elif [ -f /opt/zedair/upgrade.py ]; then
    exec python3 /opt/zedair/upgrade.py ${PASS_ARGS[@]+"${PASS_ARGS[@]}"}
  fi
  echo 'upgrade.py not found for rollback.' >&2
  exit 1
fi

if [ -n "$SCRIPT_DIR" ] && [ "$SCRIPT_DIR" != "/opt/zedair" ] && [ -f "$SCRIPT_DIR/upgrade.py" ] && [ -f "$SCRIPT_DIR/MANIFEST.sha256" ]; then
  cd -- "$SCRIPT_DIR"
  sha256sum -c MANIFEST.sha256
  exec python3 "$SCRIPT_DIR/upgrade.py" ${PASS_ARGS[@]+"${PASS_ARGS[@]}"}
fi

if [ ! -f /etc/zedair/config.json ] || [ ! -x /opt/zedair/venv/bin/python ]; then
  echo 'No existing ZDL installation found. Run setup.sh first.' >&2
  exit 1
fi

if ! command -v git >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y ca-certificates git
fi

TMP_DIR="$(mktemp -d /tmp/zedair-upgrade.XXXXXXXX)"
trap 'rm -rf -- "$TMP_DIR"' EXIT
git clone --depth 1 --branch "$BRANCH" "$REPO_URL" "$TMP_DIR"
cd -- "$TMP_DIR"
sha256sum -c MANIFEST.sha256
python3 "$TMP_DIR/upgrade.py" ${PASS_ARGS[@]+"${PASS_ARGS[@]}"}
