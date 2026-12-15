#!/bin/bash
# 补跑守门（run_daily.sh + should_run.py）的回归测试。
#
# 不碰真实数据：搭一个假仓库，collect.py 只打印一行。否则一次「该跑」的用例
# 就会真的去开十几个账户、跑几分钟。
# 时钟和调度时刻都用环境变量固定，用例才不依赖跑测试的时间。
set -u

REAL="$(cd "$(dirname "$0")/.." && pwd)"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "$SANDBOX"' EXIT

mkdir -p "$SANDBOX/tools/collector" "$SANDBOX/scratch/collect"
# 复制失败必须当场停下：否则后面每次调用都只是 "No such file or directory"，
# 而「没有 [skip] 就算真跑」的断言会把它误判成通过。
cp "$REAL/tools/collector/run_daily.sh" "$SANDBOX/tools/collector/" || {
  echo "无法复制 run_daily.sh（REAL=$REAL）" >&2
  exit 1
}
cp "$REAL/tools/collector/should_run.py" "$SANDBOX/tools/collector/" || {
  echo "无法复制 should_run.py（REAL=$REAL）" >&2
  exit 1
}
# should_run.py 要从 tools/ 导入 labels（label 与 plist 路径的唯一出处），沙箱得跟着给。
cp "$REAL/tools/labels.py" "$SANDBOX/tools/" || {
  echo "无法复制 labels.py（REAL=$REAL）" >&2
  exit 1
}
printf 'print("FAKE COLLECT RAN")\n' > "$SANDBOX/tools/collector/collect.py"

pass=0
fail=0
mark() { mkdir -p "$SANDBOX/scratch/collect/$1"; printf '{\n  "complete": true\n}\n' > "$SANDBOX/scratch/collect/$1/run-complete.json"; }
markpartial() { mkdir -p "$SANDBOX/scratch/collect/$1"; printf '{\n  "complete": false,\n  "accounts": 2\n}\n' > "$SANDBOX/scratch/collect/$1/run-complete.json"; }
clean() { rm -rf "$SANDBOX/scratch/collect"; mkdir -p "$SANDBOX/scratch/collect"; }

check() {  # check <描述> <期望: skip|run> <命令...>
  local desc="$1" want="$2"; shift 2
  local out; out="$("$@" 2>&1)"
  local got="?"
  # 只认脚本自己打的两个标记。跑崩了（路径错、语法错）就是 ?，不能算通过。
  if printf '%s' "$out" | /usr/bin/grep -q '^\[skip\]'; then
    got="skip"
  elif printf '%s' "$out" | /usr/bin/grep -q '^\[run\]'; then
    got="run"
  fi
  if [ "$got" = "$want" ]; then
    echo "  ✓ ${desc}"
    pass=$((pass + 1))
  else
    echo "  ✗ ${desc}（期望 ${want}，实际 ${got}）"
    printf '%s\n' "$out" | /usr/bin/sed 's/^/      /'
    fail=$((fail + 1))
  fi
}

SCRIPT="$SANDBOX/tools/collector/run_daily.sh"
at() {  # at <"YYYY-MM-DD HH:MM"> <cmd...>
  local when="$1"; shift
  env COLLECT_NOW="$when" COLLECT_SCHEDULE="9:0" "$@"
}
at13() {  # 同一套判据换成 13:00（北京 05:00）的调度
  local when="$1"; shift
  env COLLECT_NOW="$when" COLLECT_SCHEDULE="13:0" "$@"
}

echo "补跑守门："
# —— 核心回归：前一天晚上跑过，第二天 09:00 必须照样跑。
# 旧逻辑用「20 小时内不重复」，这里只隔 11.9 小时，会把整天的例行采集跳掉。
clean; mark "20261121-210716"
check "昨晚 21:07 完整采过 → 今天 09:00 照样跑" run at "2026-11-22 09:00" bash "$SCRIPT"

clean; mark "20261121-231500"
check "昨晚 23:15 完整采过 → 今天 09:00 照样跑" run at "2026-11-22 09:00" bash "$SCRIPT"

# —— 当天该做的已经做了，登录触发的补采要省掉。
clean; mark "20261122-090405"
check "今天 09:04 采过 → 10:00 登录不重复跑" skip at "2026-11-22 10:00" bash "$SCRIPT"
check "今天 09:04 采过 → 21:00 登录不重复跑" skip at "2026-11-22 21:00" bash "$SCRIPT"
check "今天 09:04 采过 → 第二天 09:00 要跑" run at "2026-11-23 09:00" bash "$SCRIPT"

# —— 09:00 之前登录不抢跑：抢跑一次、9 点还得再跑一次，纯属重复开十几个账户。
#    数据最多等到 9 点（这台机器常开，那一轮已验证会按点触发）。
clean; mark "20261121-090405"
check "昨天 09:04 采过 → 今天 08:30 登录不抢跑（等 9 点）" skip at "2026-11-22 08:30" bash "$SCRIPT"
check "今天 09:00 到点、昨天采过 → 要跑" run at "2026-11-22 09:00" bash "$SCRIPT"
check "今天 09:30（9 点漏了才登录）→ 要补跑" run at "2026-11-22 09:30" bash "$SCRIPT"

# —— 残缺轮次不能顶掉一整天的采集。
clean; markpartial "20261122-090405"
check "最近一轮只采到 2 个账户 → 要跑" run at "2026-11-22 10:00" bash "$SCRIPT"
clean; markpartial "20261122-090405"; mark "20261121-090405"
check "残缺轮次不算完整 → 仍按昨天那轮判定，要跑" run at "2026-11-22 10:00" bash "$SCRIPT"
check "残缺轮次不算完整 → 当天已完整采过则跳过" skip at "2026-11-21 15:00" bash "$SCRIPT"

# —— 没有任何完成证据。
clean
check "没有任何完成标记 → 要跑" run at "2026-11-22 10:00" bash "$SCRIPT"
clean; mkdir -p "$SANDBOX/scratch/collect/20261122-090405"; printf '[]' > "$SANDBOX/scratch/collect/20261122-090405/capture-summary.json"
check "只有 capture-summary.json 不算完成 → 要跑" run at "2026-11-22 10:00" bash "$SCRIPT"

# —— 换钟点后判据必须跟着走：现在装的是本机 13:00（北京 05:00）。
#    守门读的是 plist 里的 Hour/Minute，不是写死的 9——这组用例就钉这件事，
#    免得哪天改钟点，判据还按 9 点算，导致 13 点那轮被当成「今天已经采过」。
clean; mark "20261122-130405"
check "13:00 调度：今天 13:04 采过 → 当晚 22:00 登录不重复跑" skip at13 "2026-11-22 22:00" bash "$SCRIPT"
clean; mark "20261121-130405"
check "13:00 调度：昨天 13:04 采过 → 今天 12:30 登录不抢跑" skip at13 "2026-11-22 12:30" bash "$SCRIPT"
check "13:00 调度：昨天 13:04 采过 → 今天 13:00 到点要跑" run at13 "2026-11-22 13:00" bash "$SCRIPT"
clean; mark "20261121-210716"
check "13:00 调度：昨晚 21:07 采过 → 今天 13:00 照样跑" run at13 "2026-11-22 13:00" bash "$SCRIPT"

# —— 强制。
clean; mark "20261122-090405"
check "--force 无视守门 → 要跑" run bash "$SCRIPT" --force
check "COLLECT_FORCE=1 → 要跑" run env COLLECT_FORCE=1 bash "$SCRIPT"

echo "----"
if [ "$fail" -eq 0 ]; then
  echo "补跑守门 $pass/$pass 通过"
else
  echo "补跑守门 $pass 通过，$fail 失败"
  exit 1
fi
