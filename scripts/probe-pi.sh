#!/usr/bin/env bash
set -u

failures=0
check() {
  local label=$1
  shift
  if "$@" >/dev/null 2>&1; then
    printf 'OK   %s\n' "${label}"
  else
    printf 'FAIL %s\n' "${label}"
    failures=$((failures + 1))
  fi
}

# shellcheck disable=SC1091
echo "OS: $(. /etc/os-release && printf '%s %s' "${PRETTY_NAME}" "$(uname -m)")"
echo "Kernel: $(uname -r)"
check "Python 3" python3 --version
check "Python >= 3.9" python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))'
check "application import" env PYTHONPATH=/opt/opensquirrel/src python3 -m opensquirrel --help
check "RTSP dependencies" env PYTHONPATH=/opt/opensquirrel/src python3 -c 'from opensquirrel.rtsp import RtspVideoServer; RtspVideoServer(host="127.0.0.1")'
check "configfs USB gadgets" test -d /sys/kernel/config/usb_gadget
check "USB device controller" test -n "$(find /sys/class/udc -mindepth 1 -maxdepth 1 -printf x -quit 2>/dev/null)"
check "Wi-Fi interface" test -d /sys/class/net/wlan0
check "SSH service" systemctl is-enabled ssh
check "SSH running" systemctl is-active ssh
check "receiver enabled" systemctl is-enabled opensquirrel
check "receiver running" systemctl is-active opensquirrel

if command -v vcgencmd >/dev/null 2>&1; then
  vcgencmd get_throttled || true
fi
exit "${failures}"
