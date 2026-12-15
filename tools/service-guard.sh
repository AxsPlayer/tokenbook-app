#!/bin/bash
# 端口守护的常驻入口，由 launchd（com.tokenbook.service-guard）每 3 分钟调用一次。
#
# 和 serve.sh 同一套理由：macOS TCC 下 launchd 直接启动 /usr/bin/python3 时读不了
# ~/Documents，而 /bin/bash 已获「完全磁盘访问权限」，由它启动的 python 才能读到
# 仓库里的 tools/service_guard.py。
set -u

REPO="$(cd "$(dirname "$0")/.." && pwd)" || exit 1
cd "$REPO" || { echo "无法进入仓库：$REPO" >&2; exit 1; }

exec /usr/bin/python3 "$REPO/tools/service_guard.py" "$@"
