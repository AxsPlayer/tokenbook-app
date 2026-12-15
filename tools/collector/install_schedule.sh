#!/bin/bash
# 安装 / 卸载分钟级采集任务（hourly + slow）。
#
#   ./tools/collector/install_schedule.sh              # 安装两个间隔任务
#   ./tools/collector/install_schedule.sh --uninstall  # 卸载（每日任务不动）
#   ./tools/collector/install_schedule.sh --status     # 只看状态
#
# 每日那一轮仍由 install_launchagent.sh 管（13:00，含模型兜底 + 截图）。
# 这里只装两个 StartInterval 任务：
#   com.tokenbook.collect-hourly  60 分钟   额度（web + cli）
#   com.tokenbook.collect-slow   360 分钟   账单 + 订阅
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
UID_NUM="$(id -u)"
LABELS_PY="$REPO/tools/labels.py"
KINDS=(collect-hourly collect-slow)
LABELS=()
for kind in "${KINDS[@]}"; do
  LABELS+=("$(/usr/bin/python3 "$LABELS_PY" "$kind" --new)")
done
LOG_DIR="$(/usr/bin/python3 "$LABELS_PY" --log-dir)"
. "$HERE/retire_legacy_label.sh"

usage() {
  cat <<EOF
用法：$0 [install|--uninstall|--status]

  install       渲染并注册小时档（60 分钟）与慢变档（6 小时）
  --uninstall   停止并删除这两个 plist（保留日志；每日任务不动）
  --status      打印 launchd 状态，不改动任何东西
EOF
}

render() {
  local label="$1"
  local template="$HERE/launchd/$label.plist"
  local target="$HOME/Library/LaunchAgents/$label.plist"
  [ -f "$template" ] || { echo "找不到模板：$template" >&2; exit 1; }
  local repo_esc="${REPO//&/\\&}" home_esc="${HOME//&/\\&}"
  repo_esc="${repo_esc//#/\\#}"
  home_esc="${home_esc//#/\\#}"
  sed -e "s#/PATH/TO/model-management#$repo_esc#g" \
      -e "s#/Users/YOU#$home_esc#g" \
      "$template" > "$target"
  plutil -lint "$target" >/dev/null 2>&1 || { echo "plist 不合法：$target" >&2; exit 1; }
  echo "$target"
}

install_agents() {
  mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR"
  chmod +x "$HERE/run_interval.sh"
  for i in "${!LABELS[@]}"; do
    label="${LABELS[$i]}"
    target="$(render "$label")"
    retire_legacy_label "${KINDS[$i]}"
    launchctl bootout "gui/$UID_NUM/$label" 2>/dev/null || true
    if ! launchctl bootstrap "gui/$UID_NUM" "$target" 2>/dev/null; then
      echo "bootstrap 未成功，回退 launchctl load -w（$label）" >&2
      if ! launchctl load -w "$target" 2>/dev/null; then
        echo "注册失败：$target 已写入，但当前未加载。重新登录后会自动生效。" >&2
        exit 1
      fi
    fi
    echo "已安装：$target"
  done
  echo "立即跑一次小时档：launchctl kickstart -k gui/$UID_NUM/${LABELS[0]}"
  echo "日志：$LOG_DIR/collector.log"
}

uninstall_agents() {
  for i in "${!LABELS[@]}"; do
    # 新旧名字都清：只卸新名字的话，改名前的旧任务还会继续跑，用户以为停了。
    for label in "${LABELS[$i]}" "$(/usr/bin/python3 "$LABELS_PY" "${KINDS[$i]}" --legacy)"; do
      launchctl bootout "gui/$UID_NUM/$label" 2>/dev/null || true
      rm -f "$HOME/Library/LaunchAgents/$label.plist"
      echo "已卸载：$label"
    done
  done
}

status_agents() {
  for label in "${LABELS[@]}"; do
    echo "== $label"
    if launchctl print "gui/$UID_NUM/$label" 2>/dev/null | grep -qE "^\s+state"; then
      launchctl print "gui/$UID_NUM/$label" 2>/dev/null \
        | grep -E "^\s+(state|pid|last exit code|runs)" || true
      launchctl print "gui/$UID_NUM/$label" 2>/dev/null | grep -E "StartInterval|program = " | head -3 || true
    else
      echo "未注册"
    fi
  done
}

ACTION="install"
while [ $# -gt 0 ]; do
  case "$1" in
    install) ACTION="install" ;;
    --uninstall|uninstall) ACTION="uninstall" ;;
    --status) ACTION="status" ;;
    -h|--help|help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
  shift
done

case "$ACTION" in
  install) install_agents ;;
  uninstall) uninstall_agents ;;
  status) status_agents ;;
esac
