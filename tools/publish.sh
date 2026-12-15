#!/usr/bin/env bash
# 只发布已经通过审查并同步到 origin/main 的提交。
set -euo pipefail
cd "$(dirname "$0")/.."
repo=AxsPlayer/tokenbook-app
if [[ ! ${1:-} =~ ^[0-9]+\.[0-9]+\.[0-9]+$ || $# -gt 2 || ${2:---dry-run} != --dry-run ]]; then
  echo '用法 bash tools/publish.sh 版本号 [--dry-run]' >&2
  exit 2
fi
version=$1
[[ $(git branch --show-current) == main && -z $(git status --porcelain) ]] || { echo '请先在 main 提交并同步审核过的改动。' >&2; exit 1; }
head=$(git rev-parse HEAD)
[[ $(git remote get-url --push --all origin) == "https://github.com/$repo.git" ]] || { echo '请核对 origin 的推送地址。' >&2; exit 1; }
python3 tools/check_privacy.py --identity --history
python3 - "$version" <<'PY'
import re, sys
from pathlib import Path
v = re.search(r'^version = "([0-9.]+)"$', Path('pyproject.toml').read_text(), re.M)
if not v or v[1] != sys.argv[1]:
    sys.exit('请先在 pyproject.toml 中更新版本并独立提交。')
PY
MODEL_DATA_DIR="$PWD/data" bash tools/check.sh
[[ $(git rev-parse HEAD) == "$head" && -z $(git status --porcelain) ]]
if [[ ${2:-} == --dry-run ]]; then
  echo '本地发布检查通过，未创建标签或发布版本。'
  exit 0
fi
[[ $(gh api "repos/$repo/branches/main" --jq .commit.sha) == "$head" ]] || { echo '远端 main 与本地不一致。' >&2; exit 1; }
gh release create "v$version" --repo "$repo" --target "$head" --title "Tokenbook v$version" --notes "Tokenbook $version"
