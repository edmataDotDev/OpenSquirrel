#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
  echo "Run this script as root." >&2
  exit 1
fi

systemctl disable --now opensquirrel.service 2>/dev/null || true
rm -f /etc/systemd/system/opensquirrel.service /etc/default/opensquirrel
rm -rf /opt/opensquirrel
systemctl daemon-reload
echo "Removed application and service. The dwc2 config.txt line was left in place deliberately."
