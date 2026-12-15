#!/bin/bash
# 加载「服务端口守护」（label: com.tokenbook.service-guard）。
#
# 和 load-serve.sh 一样，必须在你自己的终端里跑：launchd 的 bootstrap 只能从
# 用户的 GUI 会话发起，由自动化会话调用会报 Input/output error。
# 加载过一次之后，每次登录 launchd 都会自动带上它，不用再跑。
set -u

UID_NUM="$(id -u)"
LABEL="com.tokenbook.service-guard"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

if [ ! -f "$PLIST" ]; then
  echo "找不到 plist：$PLIST" >&2
  echo "请先把 tools/launchd/$LABEL.example.plist 里的 /PATH/TO/model-management 和 /Users/YOU 换成你的路径，" >&2
  echo "写到上面这个位置，然后再跑本脚本。说明见 docs/operations.md。" >&2
  exit 1
fi
plutil -lint "$PLIST" >/dev/null || { echo "plist 语法有问题：" >&2; plutil -lint "$PLIST" >&2; exit 1; }

echo "== 1. 重新加载 $LABEL =="
launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null && echo "  已卸载旧实例" || true
launchctl bootstrap "gui/$UID_NUM" "$PLIST" 2>&1 || {
  echo "  bootstrap 失败。改用 load -w 重试。" >&2
  launchctl load -w "$PLIST" 2>&1 || exit 1
}

sleep 2
echo "== 2. 任务状态 =="
launchctl print "gui/$UID_NUM/$LABEL" 2>&1 | grep -E "^[[:space:]]+(state|last exit code|run interval)" | head -5

echo "== 3. 立刻探一轮 =="
/usr/bin/python3 "$REPO/tools/service_guard.py"
RC=$?
echo
if [ "$RC" = 0 ]; then
  echo "完成：四个常驻服务都在，之后每 3 分钟自动复查一次。"
else
  echo "任务已装上，但这一轮有服务需要处理（退出码 $RC），上面已列出原因。" >&2
  echo "日志：$HOME/Library/Logs/tokenbook/service-guard.log" >&2
fi
exit 0
