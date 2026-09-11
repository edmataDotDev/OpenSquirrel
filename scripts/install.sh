#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
  echo "Run: sudo bash scripts/install.sh" >&2
  exit 1
fi

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
destination=/opt/opensquirrel

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is required but was not found." >&2
  exit 1
fi

python3 -c 'import sys; sys.exit("Python 3.9 or newer is required") if sys.version_info < (3, 9) else None'
PYTHONPATH="${root}/src" python3 -m opensquirrel --help >/dev/null
apt-get update
apt-get install -y --no-install-recommends python3-gi gir1.2-gst-rtsp-server-1.0 \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad
PYTHONPATH="${root}/src" python3 -c 'from opensquirrel.rtsp import RtspVideoServer; RtspVideoServer(host="127.0.0.1")'
bash "${root}/scripts/configure-boot.sh"

install -d -m 0755 "${destination}/src/opensquirrel"
install -m 0644 "${root}/src/opensquirrel/"*.py "${destination}/src/opensquirrel/"
install -m 0644 "${root}/config/opensquirrel.service" /etc/systemd/system/opensquirrel.service
if [[ ! -f /etc/default/opensquirrel ]]; then
  install -m 0644 "${root}/config/opensquirrel.env.example" /etc/default/opensquirrel
fi

systemctl daemon-reload
systemctl enable opensquirrel.service

echo "Installed OpenSquirrel. Reboot; the receiver will start automatically."
echo "After reboot: sudo systemctl status opensquirrel"
