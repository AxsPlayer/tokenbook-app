#!/usr/bin/env bash
# 数据目录由 data_path.py 解析；没有数据时明确跳过数据相关步骤，而不是假装通过。
set -euo pipefail
cd "$(dirname "$0")/.."

export MODEL_DATA_DIR="${MODEL_DATA_DIR:-$PWD/data}"
if [ -e .git ]; then
  python3 tools/check_privacy.py
fi
python3 -m unittest discover -s tests -p test_privacy.py
DATA_OK=0
if python3 - <<'PY'
import sys
sys.path.insert(0, "tools")
from data_path import resolve_data_dir, data_source
info = data_source(resolve_data_dir())
print("数据目录：" + info["dir"] + ("" if info["ok"] else "（不可用：" + (info.get("reason") or "") + "）"))
sys.exit(0 if info["ok"] else 1)
PY
then
  DATA_OK=1
fi

if [ "$DATA_OK" = 1 ]; then
  echo "1/6 canonical 一致性"
  python3 tools/build_canonical.py --check
  echo "2/6 数据校验"
  python3 tools/validate_data.py
else
  echo "1/6 canonical 一致性 —— 跳过（没有找到账本数据）"
  echo "2/6 数据校验 —— 跳过（没有找到账本数据）"
fi

# 抽取规则是最容易静默出错的一层：页面上同一个数字印两遍、换了个措辞、
# 千分位和小数点靠排版拆开，任何一种都会让读数悄无声息地变成另一个数
# （同一个余额印两遍再拼，会变成天文数字）。所以规则测试必须在每次检查里跑。
echo "3/6 抽取规则单元测试"
python3 -m unittest tests.test_rules tests.test_collector_account tests.test_collector_io tests.test_writeback_stale tests.test_setup tests.test_ledger_init tests.test_init_ledger tests.test_check_offers tests.test_schedule_monitor tests.test_job_overdue tests.test_ops tests.test_claim_driver tests.test_webdrive tests.test_login_flow tests.test_service_guard tests.test_install_product_services tests.test_evals tests.test_discover tests.test_local_usage tests.test_first_run

echo "4/6 接口测试"
python3 tools/test_server.py
echo "5/6 界面回归"
node tools/validate_ui.js
echo "6/6 补跑守门"
bash tools/test_run_daily.sh

if [ "$DATA_OK" = 1 ]; then
  echo "全部检查通过。"
else
  echo "代码检查通过（数据相关步骤已跳过：数据目录就绪后重跑即为完整校验）。"
fi
