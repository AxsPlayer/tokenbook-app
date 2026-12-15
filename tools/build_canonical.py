#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Derive display identities from the raw snapshot; never mutate the raw ledger.

识别规则按「名称语义」而不是行号：
- 目录 / 产品入口 / 型号待核验 / 平台能力条目 → reference（不当作独立型号）
- 明确写出的系列 → 按官方 ID 拆成成员
- 个别来源包装名 → 用 NAME_FIXES 显式归一
这样快照重排不会静默归错。
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from data_path import resolve_data_dir  # noqa: E402

DATA = resolve_data_dir()
SNAPSHOT = DATA / "snapshot.json"
OUTPUT = DATA / "canonical.json"

# 不是独立型号：目录、产品入口、未核验型号、平台能力条目。
REFERENCE_PATTERNS = (
    "目录",
    "产品入口",
    "待核验",
    "其他图像能力",
    "及其他视频能力",
    "豆包音乐大模型",
)

# 系列记录里明确列出的官方成员；不同版本/后缀不合并。
MANUAL_FAMILIES = {
    "Seedance 2.0/1.0 系列": [
        ("Seedance 2.0", "doubao-seedance-2-0-260128"),
        ("Seedance 2.0 Fast", "doubao-seedance-2-0-fast-260128"),
        ("Seedance 2.0 Mini", "doubao-seedance-2-0-mini-260615"),
        ("Seedance 1.0 Pro", "doubao-seedance-1-0-pro-250528"),
        ("Seedance 1.0 Pro Fast", "doubao-seedance-1-0-pro-fast-251015"),
    ],
    "Seedream 5.0/4.x 系列": [
        ("Seedream 5.0 Pro", "doubao-seedream-5-0-pro-260628"),
        ("Seedream 5.0 Flash", "doubao-seedream-5-0-flash-260915"),
        ("Seedream 5.0", "doubao-seedream-5-0-260128"),
        ("Seedream 5.0 Lite", "doubao-seedream-5-0-lite-260128"),
        ("Seedream 4.5", "doubao-seedream-4-5-251128"),
        ("Seedream 4.0", "doubao-seedream-4-0-250828"),
    ],
}

# 来源包装名 → 展示名；只处理已核验的差异，不推断新别名。
NAME_FIXES = {
    "Mureka V9.5（歌曲参考音色）": "Mureka V9.5（参考音色）",
    "标准生成（qwen_tts）": "Qwen TTS（版本未核验）",
    "图片生成4.0": "图片生成 4.0",
    "图片生成4.6": "图片生成 4.6",
    "文生图3.1": "文生图 3.1",
    "Qwen-Image 2.1 mflux Q4": "Qwen-Image 2.1 Q4",
}

POOL_BY_PROVIDER = {
    "LibTV": "libtv-vip",
    "即梦短剧 CLI": "jimeng-vip",
    "即梦视觉 API": "jimeng-ark-api",
    "火山方舟": "jimeng-ark-api",
    "火山引擎": "jimeng-ark-api",
    "Devin": "devin-pro",
    "DeepSeek 官方": "deepseek-api",
    "本地 MLX": "local-mlx",
}

UNCERTAIN_ALIASES = [
    {
        "a": "Seedream 4.6",
        "b": "图片生成 4.6",
        "reason": "视觉 API 文档写基于 Seedream4.0 训练，不能仅凭 4.6 数字认定与包装来源为同一型号。未合并。",
    },
    {
        "a": "Qwen TTS（版本未核验）",
        "b": None,
        "reason": "qwen_tts 是来源 ID，缺少具体版本；不与其他 Qwen 语音模型合并。",
    },
    {
        "a": "Seedream 5.0 Flash",
        "b": None,
        "reason": "来源标示型号一致，官方构建号仅方舟披露；归于标示版本，来源构建等价未核验。",
    },
]

IDENTITY_POLICY = (
    "按明确型号/版本归一；来源包装 ID 不等同官方 ID。构建号未披露的来源标为未确认；"
    "不同量化、版本、运行档位保留独立。目录、产品入口、工作流不计入独立模型。"
)


def provider(model):
    name = model["name"]
    if name.startswith("LibTV"):
        return "LibTV"
    if name.startswith("即梦短剧"):
        return "即梦短剧 CLI"
    if name.startswith("即梦AI视觉"):
        return "即梦视觉 API"
    if name.startswith("火山方舟"):
        return "火山方舟"
    if name.startswith("火山引擎"):
        return "火山引擎"
    if name.startswith("DeepSeek"):
        return "DeepSeek 官方"
    if name.startswith("Claude"):
        return "Devin"
    return "本地 MLX" if model["source"] == "本地权重" else "待核验"


def is_reference(name):
    return any(pattern in name for pattern in REFERENCE_PATTERNS)


def family_key(name):
    for key in MANUAL_FAMILIES:
        if key in name:
            return key
    return None


def display_name(name):
    name = re.sub(r"^(?:LibTV|即梦短剧 CLI|即梦AI视觉API|火山方舟|火山引擎)\s*·\s*", "", name)
    name = re.sub(r"^Doubao\s+", "", name)
    name = name.replace("（jimeng-4.6）", "")
    return NAME_FIXES.get(name, name)


def identity_certainty(name, record_name):
    if name.startswith(("Seedance", "Seedream 5.5")):
        return "标示名称/版本一致；包装来源未披露上游构建号，不推定服务能力或 ID 相同"
    return "只按此明确名称登记"


def build() -> dict:
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    rows = snapshot["models"]
    channels = snapshot["channels"]
    models = {}
    references = []
    covered = {}

    def add(model, name, model_id=None, note=None):
        key = "model-" + hashlib.sha256(name.encode()).hexdigest()[:14]
        if key not in models:
            models[key] = {
                "id": key,
                "name": name,
                "capabilities": model["capabilities"],
                "offerings": [],
                "identity_note": note
                or "按账本明确命名与版本登记；来源 ID 各自保留，不推断可互换。",
            }
        source = provider(model)
        explicit_id = model_id
        if not model_id:
            match = re.search(
                r"(?:modelId/modelKey|modelId|模型ID|req_key|官方 Model ID)[：:\s]+([^；。\s]+)",
                model.get("config", ""),
                re.I,
            )
            model_id = match.group(1) if match else None
        models[key]["offerings"].append(
            {
                "id": model["id"] + (":" + explicit_id if explicit_id else ""),
                "record_id": model["id"],
                "provider": source,
                "model_id": model_id,
                "channel_ids": model["channel_ids"],
                "pool_id": POOL_BY_PROVIDER.get(source),
                "status": model["bucket"],
                "policy": model["policy"],
                "run_status": model["run_status"],
                "verified_on": model["verified_on"],
                "evidence": model["evidence"],
                "license": model["license"],
                "config": model["config"],
                "source_kind": model["source"],
                "record_name": model["name"],
                "identity_certainty": identity_certainty(name, model["name"]),
            }
        )
        offering = models[key]["offerings"][-1]
        linked = [c for c in channels if c["id"] in model["channel_ids"]]
        offering["auth_status"] = [
            {
                "channel_id": c["id"],
                "status": c["auth_status"],
                "callable_status": c["callable_status"],
            }
            for c in linked
        ]
        offering["cost_basis"] = [c["cost_basis"] for c in linked]
        offering["quota_pool_id"] = POOL_BY_PROVIDER.get(source)
        covered.setdefault(model["id"], []).append(key)

    for model in rows:
        name = model["name"]
        if is_reference(name):
            references.append(
                {
                    "record_id": model["id"],
                    "name": name,
                    "kind": "目录 / 产品入口 / 型号待核验",
                    "reason": "不是一个已明确型号的独立模型；完整原始记录仍在只读快照。",
                    "raw": model,
                }
            )
            covered[model["id"]] = ["reference"]
            continue
        key = family_key(name)
        if key:
            for member_name, official_id in MANUAL_FAMILIES[key]:
                assert official_id in model["config"], (member_name, official_id)
                add(
                    model,
                    member_name,
                    official_id,
                    "从同一系列记录中明确列出的官方 ID 拆分；不同版本/后缀不合并。",
                )
            continue
        add(model, display_name(name))

    assert set(covered) == {m["id"] for m in rows}, "每条原始记录必须恰好被归类一次"
    offerings = [o for m in models.values() for o in m["offerings"]]
    assert len({o["id"] for o in offerings}) == len(offerings), "来源方案 ID 必须唯一"
    assert len({m["name"] for m in models.values()}) == len(models), "独立型号名称必须唯一"

    output = {
        "schema": "model-management-canonical/v1",
        "raw_snapshot_sha256": hashlib.sha256(SNAPSHOT.read_bytes()).hexdigest(),
        "counts": {
            "raw_records": len(rows),
            "unique_models": len(models),
            "source_offerings": len(offerings),
            "reference_records": len(references),
            "covered_raw_records": len(covered),
        },
        "identity_policy": IDENTITY_POLICY,
        "uncertain_aliases": (
            []
            if (snapshot.get("provenance") or {}).get("kind") == "example"
            else UNCERTAIN_ALIASES
        ),
        "models": list(models.values()),
        "references": references,
        "record_mapping": covered,
    }
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description="从 snapshot.json 派生 canonical.json")
    parser.add_argument("--check", action="store_true", help="只校验仓库中的 canonical.json 是否与快照一致，不写文件")
    args = parser.parse_args()

    if not SNAPSHOT.is_file():
        message = f"找不到快照：{SNAPSHOT}（数据目录未就绪，或 data_dir 配错了）"
        if args.check:
            print("跳过：" + message, file=sys.stderr)
            return 0
        print(message, file=sys.stderr)
        return 2

    output = build()
    text = json.dumps(output, ensure_ascii=False, indent=2) + "\n"
    if args.check:
        if not OUTPUT.is_file():
            print("缺少 canonical.json，请运行 python3 tools/build_canonical.py", file=sys.stderr)
            return 1
        if OUTPUT.read_text(encoding="utf-8") != text:
            print("canonical.json 与 snapshot.json 不一致，请运行 python3 tools/build_canonical.py", file=sys.stderr)
            return 1
        print("canonical.json 已与快照同步：" + json.dumps(output["counts"], ensure_ascii=False))
        return 0

    OUTPUT.write_text(text, encoding="utf-8")
    print(json.dumps(output["counts"], ensure_ascii=False))
    for model in output["models"]:
        if len(model["offerings"]) > 1:
            print(
                "Merged declared identity:",
                model["name"],
                "|",
                [(o["provider"], o["model_id"]) for o in model["offerings"]],
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
