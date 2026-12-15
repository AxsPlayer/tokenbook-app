#!/bin/bash
set -eu
umask 077
root="$(cd "$(dirname "$0")" && pwd)"
for py in /opt/homebrew/bin/python3 /usr/local/bin/python3 "$(command -v python3 || true)" /usr/bin/python3; do
  if [[ -x "$py" ]] && "$py" -c 'import sys; sys.exit(sys.version_info < (3,9))' 2>/dev/null; then
    exec "$py" "$root/tools/start_macos.py" "$@"
  fi
done
echo '请安装 Python 3.9 或更新版本后再双击启动。下载地址 https://www.python.org/downloads/macos/' >&2
exit 1
