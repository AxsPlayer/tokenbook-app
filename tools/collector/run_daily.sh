#!/bin/bash
# 每日额度采集入口，由 launchd 在 13:00（本机）/ 05:00（北京）调用，也在登录时（RunAtLoad）调用一次。
#
# 为什么经 /bin/bash 而不是直接以 /usr/bin/python3 作为 ProgramArguments：
# macOS TCC 下，launchd 直接启动 /usr/bin/python3 时读不了 ~/Documents；
# 而 /bin/bash 已获「完全磁盘访问权限」，由它启动的 python 可以正常读仓库。
#
# 为什么要有「补跑守门」：
# 开了 RunAtLoad 之后，每次登录都会触发一次。正常日子 13:00 已经采过，
# 再采一遍纯属浪费（每轮要开十几个账户、跑几分钟，还可能触发模型兜底花钱）。
# 所以只在「今天这次该做的采集还没做」时才真跑——断电重启后你登录进来，
# 正好落在这一支，当天数据自然补齐，不用等到第二天 13:00。
#
# 判定交给 should_run.py：它比的是「最近一次完整采集」和「最近一次应触发时刻」，
# 不是「距上次过了几小时」。后者有个洞——前一天晚上跑过一轮，第二天 13:00
# 只隔十来个小时，例行采集就被整轮跳过了。
set -u

REPO="$(cd "$(dirname "$0")/../.." && pwd)" || exit 1
cd "$REPO" || { echo "无法进入仓库：$REPO" >&2; exit 1; }

FORCE="${COLLECT_FORCE:-0}"
ARGS=()
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    *) ARGS+=("$arg") ;;
  esac
done

if [ "$FORCE" != "1" ]; then
  /usr/bin/python3 "$REPO/tools/collector/should_run.py" --repo "$REPO"
  rc=$?
  # 只认「明确该跳过」；判定器自己跑崩了要当场报出来，
  # 不能像以前那样把「根本没跑起来」当成「该跑」或者「跳过」。
  if [ "$rc" -eq 10 ]; then
    exit 0
  elif [ "$rc" -ne 0 ]; then
    echo "[warn] 守门判定失败（rc=$rc），按该跑处理" >&2
  fi
else
  echo "[run] $(date '+%Y-%m-%d %H:%M:%S') 强制采集（已跳过补跑守门）"
fi

# 全量和 6 小时档会在整点附近撞车：先等锁（最多 25 分钟），别撞上就一整天不采。
if [ "${#ARGS[@]}" -gt 0 ]; then
  exec /usr/bin/python3 "$REPO/tools/collector/collect.py" --wait-lock 25 ${ARGS[@]+"${ARGS[@]}"}
fi
exec /usr/bin/python3 "$REPO/tools/collector/collect.py" --wait-lock 25
