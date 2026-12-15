#!/bin/bash
# 分钟级采集入口：hourly（额度）/ slow（账单、订阅），由 launchd 的 StartInterval 触发。
#
#   ./tools/collector/run_interval.sh hourly
#   ./tools/collector/run_interval.sh slow
#   ./tools/collector/run_interval.sh hourly --force
#
# 为什么分档，不把每日那一轮直接改成每小时：
#   - 账单/订阅只有「买东西」那天才变，每小时跑没有信息量，只是多打页面；
#   - 桌面 App（Grok Bot / YouNavi / 剪映 / ChatGPT）要抢前台窗口，绝不能小时级；
#   - 模型兜底只在每日那一轮做。这里用 --rules-only：读不到就空着，
#     不会因为一条规则坏了就变成一天 24 次 agent 会话。
#   - 不截图、不弹登录窗：一轮 5MB 里 94% 是 png，登录提醒一小时一次会烦死人。
set -u

TIER="${1:-hourly}"
shift || true

REPO="$(cd "$(dirname "$0")/../.." && pwd)" || exit 1
cd "$REPO" || { echo "无法进入仓库：$REPO" >&2; exit 1; }

case "$TIER" in
  hourly)
    WINDOW=60
    CHANNELS="web,cli"
    ;;
  slow)
    WINDOW=360
    CHANNELS="bills,subscriptions"
    ;;
  *)
    echo "未知档位：$TIER（可选 hourly / slow）" >&2
    exit 2
    ;;
esac

FORCE=0
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    *) echo "未知参数：$arg" >&2; exit 2 ;;
  esac
done

if [ "$FORCE" != "1" ]; then
  /usr/bin/python3 "$REPO/tools/collector/should_run.py" \
    --repo "$REPO" --tier "$TIER" --window "$WINDOW"
  rc=$?
  # 10 = 明确该跳过；其它非零是判定器自己崩了，宁可跑一轮也不要静默断档
  if [ "$rc" -eq 10 ]; then
    exit 0
  elif [ "$rc" -ne 0 ]; then
    echo "[warn] 守门判定失败（rc=$rc），按该跑处理" >&2
  fi
else
  echo "[run] $(date '+%Y-%m-%d %H:%M:%S') 强制采集（$TIER 档）"
fi

exec /usr/bin/python3 "$REPO/tools/collector/collect.py" \
  --channels "$CHANNELS" \
  --tier "$TIER" \
  --rules-only \
  --no-shot \
  --no-login-prompt
