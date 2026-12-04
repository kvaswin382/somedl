#!/usr/bin/env bash
# One entry point for a fresh Ubuntu/Debian installation. Never formats a drive.
set -euo pipefail
if [ "$(id -u)" -ne 0 ]; then exec sudo bash "$0" "$@"; fi
if [ -f /etc/zedair/config.json ]; then
  echo 'Zedair is already installed. Use sudo bash upgrade.sh from your checkout.'
  exit 1
fi
. /etc/os-release
case "$ID" in ubuntu|debian) ;; *) echo 'Ubuntu 24.04+ or Debian 12+ is required.'; exit 1;; esac
[ "$(uname -m)" = x86_64 ] || { echo 'This installer currently supports x86_64.'; exit 1; }
apt-get update
apt-get install -y ca-certificates git python3 python3-venv
python3 -c 'import sys; assert sys.version_info >= (3,11), "Python 3.11+ is required (Ubuntu 24.04+ / Debian 12+)"'
setup_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
if [ ! -f "$setup_dir/MANIFEST.sha256" ]; then
  setup_dir="$(mktemp -d /tmp/zedair-setup.XXXXXXXX)"
  trap 'rm -rf -- "$setup_dir"' EXIT
  git clone --depth 1 --branch main https://github.com/kvaswin382/somedl.git "$setup_dir"
fi
cd -- "$setup_dir"
sha256sum -c MANIFEST.sha256
bash install.sh
bash /opt/zedair/install-browser.sh
bash /opt/zedair/setup-local.sh
printf '\nSetup complete. Create your account at the LAN address printed above.\n'
