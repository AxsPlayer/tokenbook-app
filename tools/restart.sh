#!/bin/bash
# 重启常驻服务（launchd: com.tokenbook.serve，旧机器上可能还是改名前的 label）。
#
# 为什么需要它：server.py 由 launchd 常驻，改完代码不会自动生效。
# 忘了重启就会出现「界面明明改了却没变」——前端读到的还是旧接口。
# 每次改完 server.py，跑一次这个。
set -u

REPO="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="$(/usr/bin/python3 "$REPO/tools/labels.py" serve)"
PORT="${1:-8770}"
URL="http://127.0.0.1:${PORT}/api/costs"

if ! launchctl print "gui/$(id -u)/${LABEL}" >/dev/null 2>&1; then
  echo "未找到 launchd 任务 ${LABEL}" >&2
  exit 1
fi

launchctl kickstart -k "gui/$(id -u)/${LABEL}" || exit 1

for _ in $(seq 1 30); do
  sleep 0.3
  body="$(curl -s --max-time 2 "$URL" 2>/dev/null)" || continue
  if printf '%s' "$body" | grep -q '"ok": *true'; then
    printf '%s' "$body" | python3 -c '
import json, sys
d = json.load(sys.stdin)
s = d.get("server") or {}
print("已重启 · 汇率", d.get("usd_to_cny"))
print("  进程启动", s.get("booted_at"), "· 代码", s.get("code_mtime"))
print("  代码新鲜" if not s.get("stale") else "  仍然落后于代码，请检查")
sys.exit(1 if s.get("stale") else 0)
' || exit 1
    exit 0
  fi
done

echo "重启后 ${URL} 未就绪，检查日志：$(/usr/bin/python3 "$REPO/tools/labels.py" --log-dir)" >&2
exit 1
