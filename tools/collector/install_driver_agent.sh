#!/bin/bash
# 安装 / 卸载 cua-driver 的 launchd 常驻任务。
#
#   ./tools/collector/install_driver_agent.sh              # 安装并立刻启动
#   ./tools/collector/install_driver_agent.sh --uninstall  # 卸载（驱动随之停止）
#   ./tools/collector/install_driver_agent.sh --status     # 只看状态，不动系统
#
# 桌面通道（Grok Bot / 剪映 / YouNavi）靠 cua-driver 读本机 App 窗口。驱动没起时，
# 采集器只能把这三个账户报成「app not running」，而 App 其实是开着的——这一天就白采了。
# 装上这个任务，登录即起、崩溃自愈，不用每次手动 serve。
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
LABELS_PY="$REPO/tools/labels.py"
LABEL="$(/usr/bin/python3 "$LABELS_PY" cuadriver --new)"
TARGET="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$(/usr/bin/python3 "$LABELS_PY" --log-dir)"
. "$HERE/retire_legacy_label.sh"
TEMPLATE="$HERE/launchd/$LABEL.plist"
DRIVER="${CUA_DRIVER:-$HOME/.local/bin/cua-driver}"
UID_NUM="$(id -u)"

usage() {
  cat <<EOF
用法：$0 [install|--uninstall|--status]

  install       渲染并注册 $LABEL，然后立刻起一次
  --uninstall   停止并删除已安装的 plist（保留日志）
  --status      打印 launchctl 与 cua-driver 的状态，不改动任何东西
EOF
}

status() {
  echo "plist：$TARGET $([ -f "$TARGET" ] && echo '（已安装）' || echo '（未安装）')"
  launchctl print "gui/$UID_NUM/$LABEL" 2>/dev/null | grep -E "^\s+(state|pid|last exit code)" || echo "launchd：未注册"
  if [ -x "$DRIVER" ]; then
    "$DRIVER" status 2>&1 | head -3 || true
  else
    echo "驱动：找不到 $DRIVER"
  fi
}

install_agent() {
  [ -f "$TEMPLATE" ] || { echo "找不到模板：$TEMPLATE" >&2; exit 1; }
  [ -x "$DRIVER" ] || { echo "找不到可执行的 cua-driver：$DRIVER" >&2; echo "先确认它装在哪，或用 CUA_DRIVER 指定路径。" >&2; exit 1; }

  mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR"
  sed -e "s#/Users/YOU#$HOME#g" "$TEMPLATE" > "$TARGET"

  if command -v plutil >/dev/null 2>&1; then
    plutil -lint "$TARGET" >/dev/null
  fi

  # 同一个 socket 上只能有一个 daemon。先卸掉 launchd 任务，再把残留实例停掉，
  # 否则新实例启动时会撞上「already running」并以 1 退出，KeepAlive 又会反复重启它。
  # 顺序不能反：先 stop 的话，launchd 会立刻把它再拉起来。
  retire_legacy_label cuadriver
  launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
  if "$DRIVER" status 2>/dev/null | grep -q "daemon is running"; then
    echo "停掉正在运行的驱动实例…"
    "$DRIVER" stop >/dev/null 2>&1 || true
    for _ in $(seq 1 50); do
      "$DRIVER" status 2>/dev/null | grep -q "daemon is running" || break
      sleep 0.3
    done
    if "$DRIVER" status 2>/dev/null | grep -q "daemon is running"; then
      echo "驱动 15 秒内没停下，先手动执行 cua-driver stop 再重装。" >&2
      exit 1
    fi
  fi

  if ! launchctl bootstrap "gui/$UID_NUM" "$TARGET" 2>/dev/null; then
    echo "bootstrap 未成功，回退 launchctl load -w" >&2
    if ! launchctl load -w "$TARGET" 2>/dev/null; then
      echo "注册失败：plist 已写入 $TARGET，但当前未加载。" >&2
      echo "重新登录或重启后会自动生效；也可以手动执行：" >&2
      echo "  launchctl bootstrap gui/$UID_NUM $TARGET" >&2
      exit 1
    fi
  fi

  # 起来要一点时间：socket 建好比进程存在晚，status 头几秒可能还答不上来。
  # 等 15 秒；就算 status 一直不响应，只要 launchd 那边是 running 也算装成了。
  for _ in $(seq 1 30); do
    if "$DRIVER" status 2>/dev/null | grep -q "daemon is running"; then
      echo "已安装并运行：$TARGET"
      "$DRIVER" status 2>&1 | head -3
      echo "日志：$LOG_DIR/cuadriver.log"
      return 0
    fi
    sleep 0.5
  done
  if launchctl print "gui/$UID_NUM/$LABEL" 2>/dev/null | grep -q "state = running"; then
    echo "已安装并在运行（status 暂未响应，稍等即可）：$TARGET"
    echo "日志：$LOG_DIR/cuadriver.log"
    return 0
  fi
  echo "已安装，但驱动 15 秒内没起来。看日志：$LOG_DIR/cuadriver.log" >&2
  echo "常见原因：辅助功能 / 屏幕录制权限没给到 CuaDriver。" >&2
  exit 1
}

uninstall_agent() {
  local legacy
  legacy="$(/usr/bin/python3 "$LABELS_PY" cuadriver --legacy)"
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
    --status|status) ACTION="status" ;;
    -h|--help|help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
  shift
done

case "$ACTION" in
  install) install_agent ;;
  uninstall) uninstall_agent ;;
  status) status ;;
esac
