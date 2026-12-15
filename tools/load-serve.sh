#!/bin/bash
# 加载 Tokenbook 常驻服务（label 见 tools/labels.py，当前是 com.tokenbook.serve）。
#
# 为什么需要你手动跑一次：launchd 的 bootstrap 必须从用户自己的 GUI 会话
# 发起。由其他进程（含自动化会话）调用会报 `Bootstrap failed: 5:
# Input/output error`，即使最小 plist 也一样——这是域限制，不是 plist 写错。
# 加载过一次之后，登录时 launchd 会自动带上它，以后不用再跑。
set -u

UID_NUM="$(id -u)"
PORT=8770
REPO="$(cd "$(dirname "$0")/.." && pwd)"
# label 只从 tools/labels.py 取。已经装着旧名字的机器，这里拿到的就是旧名字，
# 卸载/重载才不会在两个名字之间来回打架。
LABEL="$(/usr/bin/python3 "$REPO/tools/labels.py" serve)"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

if [ ! -f "$PLIST" ]; then
  echo "找不到 plist：$PLIST" >&2
  echo "请先把 tools/launchd/$LABEL.example.plist 里的 /PATH/TO/model-management 和 /Users/YOU 换成你的路径，写到上面这个位置，然后再跑本脚本。说明见 docs/operations.md。" >&2
  exit 1
fi
if ! plutil -lint "$PLIST" >/dev/null; then
  echo "plist 语法有问题，先修好再加载：" >&2
  plutil -lint "$PLIST" >&2
  exit 1
fi

# 1. 腾出端口。只杀本仓库的 server.py，别误伤别人占的 8770。
echo "== 1. 检查 $PORT 端口 =="
HOLDERS="$(lsof -nP -iTCP:$PORT -sTCP:LISTEN -t 2>/dev/null || true)"
if [ -n "$HOLDERS" ]; then
  for pid in $HOLDERS; do
    cmd="$(ps -o command= -p "$pid" 2>/dev/null || true)"
    case "$cmd" in
      *"$REPO/server.py"*|*server.py*"$PORT"*|*"$REPO/tools/serve.sh"*)
        echo "  停掉本仓库的临时实例 pid=$pid"
        kill "$pid" 2>/dev/null || true
        ;;
      *)
        echo "  $PORT 被其他程序占用：pid=$pid  $cmd" >&2
        echo "  先停掉它再跑本脚本。端口是固定的：占着就起不来，不会退到 8771。" >&2
        exit 1
        ;;
    esac
  done
  for _ in 1 2 3 4 5 6; do
    sleep 0.4
    lsof -nP -iTCP:$PORT -sTCP:LISTEN >/dev/null 2>&1 || break
  done
  if lsof -nP -iTCP:$PORT -sTCP:LISTEN >/dev/null 2>&1; then
    echo "  $PORT 仍被占用，中止。" >&2
    exit 1
  fi
else
  echo "  $PORT 空闲"
fi

# 2. 重新加载。
echo "== 2. 加载 $LABEL =="
launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null && echo "  已卸载旧实例" || true
if launchctl bootstrap "gui/$UID_NUM" "$PLIST" 2>&1; then
  echo "  bootstrap 成功"
else
  echo "  bootstrap 失败，回退到 load -w"
  launchctl load -w "$PLIST" 2>&1 || {
    echo "  两种方式都失败。改用临时后台进程，先把界面撑起来。" >&2
    MODE=temp
    nohup /bin/bash "$REPO/tools/serve.sh" >/dev/null 2>&1 &
    disown 2>/dev/null || true
  }
fi
MODE="${MODE:-launchd}"

# 3. 等它就绪，而不是立刻断言成功。
echo "== 3. 等待就绪 =="
CODE=""
for i in $(seq 1 20); do
  sleep 0.5
  CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 "http://127.0.0.1:$PORT/" 2>/dev/null || true)"
  if [ "$CODE" = "200" ]; then
    echo "  第 $i 次探测：HTTP $CODE"
    break
  fi
done

echo "== 4. 任务状态 =="
launchctl print "gui/$UID_NUM/$LABEL" 2>&1 | grep -E "^[[:space:]]+(state|pid|runs|last exit code)" | head -6

echo "== 5. 端口 =="
lsof -nP -iTCP:$PORT -sTCP:LISTEN 2>/dev/null | tail -2

echo "== 6. 数据源 =="
curl -s --max-time 4 "http://127.0.0.1:$PORT/api/meta" 2>/dev/null \
  | /usr/bin/python3 -c "import json,sys;d=json.load(sys.stdin);s=d['data_source'];print('  数据目录 ok:',s.get('ok'),'|',s.get('dir'));print('  校验 ok:',d['validation']['ok'],'| 错误:',d['validation']['error_count'])" \
  2>/dev/null || echo "  接口暂不可读（服务未就绪时可忽略）"

echo
if [ "$CODE" = "200" ] && [ "$MODE" = "launchd" ]; then
  echo "完成：http://127.0.0.1:$PORT/ 已在 launchd 下常驻，崩溃会自动拉起，登录时自动启动。"
elif [ "$CODE" = "200" ]; then
  echo "部分完成：界面已可用，但走的是临时后台进程，不是 launchd。"
  echo "原因见上面的 bootstrap / load 报错。下次登录会由 launchd 自动带起，"
  echo "想立刻重试：launchctl bootstrap gui/$(id -u) \"$PLIST\""
else
  echo "服务未就绪，日志在 $(/usr/bin/python3 "$REPO/tools/labels.py" --log-dir)/server.log" >&2
  exit 1
fi
