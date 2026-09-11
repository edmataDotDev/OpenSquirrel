#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
  echo "Run this script as root." >&2
  exit 1
fi

config=/boot/firmware/config.txt
if [[ ! -f ${config} ]]; then
  config=/boot/config.txt
fi
if [[ ! -f ${config} ]]; then
  echo "Could not find the Raspberry Pi config.txt." >&2
  exit 1
fi

python3 - "${config}" <<'PY'
import re
import shutil
import sys
from pathlib import Path

config = Path(sys.argv[1])
original = config.read_text()
lines = original.splitlines()
# Remove prior active dwc2 declarations, including ones under a model filter.
# Append in [all] so the Zero 2 W actually receives the setting.
lines = [line for line in lines if not re.match(r'^\s*dtoverlay\s*=\s*dwc2(?:\s*,|\s*(?:#.*)?$)', line)]
marker = '# OpenSquirrel: USB data port in peripheral mode'
lines = [line for line in lines if line != marker]
while lines and not lines[-1].strip():
    lines.pop()
if not lines or lines[-1].strip() != '[all]':
    lines.extend(['', '[all]'])
lines.extend([marker, 'dtoverlay=dwc2,dr_mode=peripheral'])
updated = '\n'.join(lines) + '\n'
if updated != original:
    backup = config.with_name('config.txt.before-opensquirrel')
    if not backup.exists():
        shutil.copy2(config, backup)
    config.write_text(updated)
PY

echo "Configured dwc2 peripheral mode in ${config}; reboot is required."
