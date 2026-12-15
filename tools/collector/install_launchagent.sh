#!/bin/bash
# 安装 / 卸载每日额度采集的 launchd 任务。
#
#   ./tools/collector/install_launchagent.sh                  # 安装并注册（默认本机 13:00）
#   ./tools/collector/install_launchagent.sh --at 14:30       # 换钟点重装
#   ./tools/collector/install_launchagent.sh --uninstall
#
# 安装过程只写 ~/Library/LaunchAgents 和 ~/Library/Logs/tokenbook，
# 不会改动仓库里的采集配置。任务本身通过 /bin/bash 启动（需要给 /bin/bash
# 开「完全磁盘访问权限」，否则 launchd 读不了 ~/Documents 下的仓库）。
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
# label 只在 tools/labels.py 里定义；安装一律装新名字。
LABELS_PY="$REPO/tools/labels.py"
LABEL="$(/usr/bin/python3 "$LABELS_PY" collect --new)"
TARGET="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$(/usr/bin/python3 "$LABELS_PY" --log-dir)"
. "$HERE/retire_legacy_label.sh"
EXAMPLE="$HERE/launchd/$LABEL.example.plist"
UID_NUM="$(id -u)"
AT=""

usage() {
  cat <<EOF
用法：$0 [install|--uninstall] [--at HH:MM]

  install       渲染并注册 $LABEL（默认，按模板里的本机 13:00）
  --at HH:MM    指定本机时区的触发钟点（例：--at 13:00）。请改成你自己方便的本机小时，不要照搬示例
  --uninstall   停止并删除已安装的 plist（保留日志）
EOF
}

install_agent() {
  [ -f "$EXAMPLE" ] || { echo "找不到示例 plist：$EXAMPLE" >&2; exit 1; }
  [ -f "$HERE/run_daily.sh" ] || { echo "找不到 run_daily.sh" >&2; exit 1; }

  mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR"
  chmod +x "$HERE/run_daily.sh"

  # sed 的替换串里转义 & 和 #（路径一般不含，但避免意外）。
  local repo_esc="${REPO//&/\\&}"
  repo_esc="${repo_esc//#/\\#}"
  local home_esc="${HOME//&/\\&}"
  home_esc="${home_esc//#/\\#}"

  sed -e "s#/PATH/TO/model-management#$repo_esc#g" \
      -e "s#/Users/YOU#$home_esc#g" \
      "$EXAMPLE" > "$TARGET"

  # 换钟点不要手改 plist：直接改 plist 的话，模板和实例会越走越远，
  # 下次重装又被打回默认值。这里改的是渲染出来的实例，值来自参数。
  if [ -n "$AT" ]; then
    /usr/bin/python3 - "$TARGET" "$AT" <<'PY'
import plistlib, sys
target, raw = sys.argv[1], sys.argv[2].replace("：", ":")
h, _, m = raw.partition(":")
hour, minute = int(h), int(m or 0)
if not (0 <= hour <= 23 and 0 <= minute <= 59):
    sys.exit(f"钟点不合法：{raw}")
p = plistlib.load(open(target, "rb"))
p["StartCalendarInterval"] = {"Hour": hour, "Minute": minute}
plistlib.dump(p, open(target, "wb"))
print(f"触发钟点：本机 {hour:02d}:{minute:02d}")
PY
  fi

  if command -v plutil >/dev/null 2>&1; then
    plutil -lint "$TARGET" >/dev/null
  fi

  # bootout 之后 bootstrap 有可能被 GUI 域权限拦住（会话里跑常见）。
  # 那样会把正在运行的任务卸掉却装不回来——必须回退，否则第二天到点静默不跑。
  retire_legacy_label collect
  launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
  if ! launchctl bootstrap "gui/$UID_NUM" "$TARGET" 2>/dev/null; then
    echo "bootstrap 未成功，回退 launchctl load -w" >&2
    if ! launchctl load -w "$TARGET" 2>/dev/null; then
      echo "注册失败：plist 已写入 $TARGET，但当前未加载。" >&2
      echo "重新登录或重启后会自动生效；也可以手动执行：" >&2
      echo "  launchctl bootstrap gui/$UID_NUM $TARGET" >&2
      exit 1
    fi
  fi

  echo "已安装：$TARGET"
  echo "状态：launchctl print gui/$UID_NUM/$LABEL | head -20"
  echo "立即跑一次：launchctl kickstart -k gui/$UID_NUM/$LABEL"
  echo "日志：$LOG_DIR/collector.log"
}

uninstall_agent() {
  local legacy
  legacy="$(/usr/bin/python3 "$LABELS_PY" collect --legacy)"
  for label in "$LABEL" "$legacy"; do
    launchctl bootout "gui/$UID_NUM/$label" 2>/dev/null || true
    rm -f "$HOME/Library/LaunchAgents/$label.plist"
  done
  echo "已卸载：$TARGET（日志保留在 $LOG_DIR）"
}

ACTION="install"
while [ $# -gt 0 ]; do
  case "$1" in
    install) ACTION="install" ;;
    --uninstall|uninstall) ACTION="uninstall" ;;
    --at) shift; AT="${1:-}"; [ -n "$AT" ] || { echo "--at 需要一个 HH:MM" >&2; exit 2; } ;;
    --at=*) AT="${1#--at=}" ;;
    -h|--help|help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
  shift
done

case "$ACTION" in
  install) install_agent ;;
  uninstall) uninstall_agent ;;
esac
