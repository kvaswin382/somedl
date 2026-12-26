#!/usr/bin/env bash
# Single-step installer for fresh ZDL setups on x86_64 Ubuntu 24.04+ / Debian 12+.
# Never formats or repartitions any drive.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  exec sudo bash "$0" "$@"
fi

if [ -f /etc/zedair/config.json ]; then
  echo 'ZDL is already installed. Run: sudo bash upgrade.sh from your Git checkout.'
  exit 1
fi

REPO_URL="${ZDL_REPO:-https://github.com/kvaswin382/somedl.git}"
BRANCH="${ZDL_BRANCH:-v3.2}"
WITH_BROWSER=1
WITH_LOCAL=1
WITH_SPEEDTEST=0
INSTALL_ARGS=()

while [ "$#" -gt 0 ]; do
  case "$1" in
    --branch)
      [ "$#" -ge 2 ] || { echo 'Missing value for --branch'; exit 1; }
      BRANCH="$2"; shift 2 ;;
    --no-browser)
      WITH_BROWSER=0; shift ;;
    --no-local)
      WITH_LOCAL=0; shift ;;
    --with-speedtest)
      WITH_SPEEDTEST=1; shift ;;
    --yes|-y|--disk)
      if [ "$1" = --disk ]; then
        [ "$#" -ge 2 ] || { echo 'Missing value for --disk'; exit 1; }
        INSTALL_ARGS+=("$1" "$2"); shift 2
      else
        INSTALL_ARGS+=("$1"); shift
      fi ;;
    *)
      echo "Unknown option: $1"; exit 1 ;;
  esac
done

. /etc/os-release
case "${ID:-}" in
  ubuntu|debian) ;;
  *) echo 'Ubuntu 24.04+ or Debian 12+ is required.'; exit 1 ;;
esac
[ "$(uname -m)" = x86_64 ] || { echo 'This installer requires x86_64.'; exit 1; }

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates git python3 python3-venv
python3 -c 'import sys; assert sys.version_info >= (3, 11), "Python 3.11+ is required."'

setup_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
if [ ! -f "$setup_dir/MANIFEST.sha256" ]; then
  setup_dir="$(mktemp -d /tmp/zedair-setup.XXXXXXXX)"
  trap 'rm -rf -- "$setup_dir"' EXIT
  git clone --depth 1 --branch "$BRANCH" "$REPO_URL" "$setup_dir"
fi

cd -- "$setup_dir"
sha256sum -c MANIFEST.sha256
python3 install.py "${INSTALL_ARGS[@]}"

if [ "$WITH_BROWSER" -eq 1 ]; then
  bash /opt/zedair/install-browser.sh
fi
if [ "$WITH_LOCAL" -eq 1 ]; then
  bash /opt/zedair/setup-local.sh
fi
if [ "$WITH_SPEEDTEST" -eq 1 ]; then
  bash /opt/zedair/install-speedtest.sh
fi

printf '\nZDL setup complete. Open the LAN URL or http://zed.local to create your administrator account.\n'
