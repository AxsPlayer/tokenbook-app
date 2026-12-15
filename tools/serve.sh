#!/bin/bash
# 常驻入口，由 launchd（com.tokenbook.serve）调用。
#
# 为什么经 /bin/bash 而不是直接以 /usr/bin/python3 启动：
# macOS TCC 下 launchd 直接启动 /usr/bin/python3 时读不了 ~/Documents，
# 而 /bin/bash 已获「完全磁盘访问权限」，由它启动的 python 才能读仓库里的 web/。
set -u

REPO="$(cd "$(dirname "$0")/.." && pwd)" || exit 1
cd "$REPO" || { echo "无法进入仓库：$REPO" >&2; exit 1; }

exec /usr/bin/python3 "$REPO/server.py" "$@"
