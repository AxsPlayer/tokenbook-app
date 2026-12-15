#!/bin/bash
# retire_legacy_label.sh —— 安装时把「改名前的同名任务」清掉。
#
# 为什么必须有：label 从 com.model-management.* 改成 com.tokenbook.* 之后，装新的
# 不会自动卸旧的。两条都在 launchd 里挂着，采集就会一小时跑两遍、账单两遍，
# 页面上看起来还正常——只是浏览器被多开了几次，账本里多出一批重复记录。
#
# 用法（在 install_*.sh 里 source 进来）：
#   . "$HERE/retire_legacy_label.sh"
#   retire_legacy_label collect        # 卸掉旧 label 并把它改名留存
#
# 旧 plist 不删，改名成 *.plist.retired：万一新任务起不来，还能改回去。

retire_legacy_label() {
  local kind="$1"
  local legacy plist uid
  legacy="$(/usr/bin/python3 "$LABELS_PY" "$kind" --legacy)" || return 1
  plist="$HOME/Library/LaunchAgents/$legacy.plist"
  uid="$(id -u)"

  if launchctl print "gui/$uid/$legacy" >/dev/null 2>&1; then
    launchctl bootout "gui/$uid/$legacy" 2>/dev/null || true
    echo "  已卸下改名前的旧任务：$legacy"
  fi
  if [ -f "$plist" ]; then
    mv "$plist" "$plist.retired"
    echo "  旧 plist 改名留存：$plist.retired（确认新任务跑过一轮后可删）"
  fi
}
