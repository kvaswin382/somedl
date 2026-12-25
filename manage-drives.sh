#!/usr/bin/env bash
set -euo pipefail
exec /opt/zedair/venv/bin/python /opt/zedair/drive_control.py "$@"
