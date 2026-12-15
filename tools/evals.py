#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本机模型评估：拿自己的题去跑自己的通道，判分只认机器能复核的东西。

三条硬规矩（写进代码，不靠自觉）：
1. 计分的只有客观判分器（跑测试 / 校验字段与原文引证 / 查字数与禁用套话）。主观题只存原文，不进主榜。
2. 报错与超时进「可用性」，不进「正确率」分母。否则一个被限流的通道能毁掉整张榜。
3. 样本不够就不排榜。少于 MIN_SAMPLES 次有效判分只标「样本不足」，不硬排。

零第三方依赖；优先直连 CodeBuddy CLI（通过 --model 与 --output-format json 获取每个模型的
真实回答、精确积分消耗、首字延迟 TTFT 与 token 数），Devin CLI 保留接入位待额度恢复。
"""
from __future__ import annotations

import glob
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from data_path import config_file
import skills_hub

SHANGHAI = timezone(timedelta(hours=8))
BASE = Path(__file__).resolve().parent.parent
SUITE_DIR = BASE / "tools" / "eval_suites"
EVAL_DIR = Path(os.environ.get("TOKENBOOK_EVAL_DIR") or config_file("evals"))
RUN_DIR = EVAL_DIR / "runs"

MAX_CALLS = 140         # 单次 run 的硬上限：支持 5-8 模型 × 12 题横评，先算账再动手
MIN_SAMPLES = 6         # 少于这个判分次数只显示「样本不足」

# 兼容旧单测与范围校验：允许的前缀 / 通道 id
EVAL_TARGET_IDS = {"codebuddy-cli", "devin-cli"}
API_TIMEOUT = 120
CLI_TIMEOUT = 180
CODE_TIMEOUT = 25
PAUSE_BETWEEN = 0.25
MAX_TEXT_STORED = 24000

_RUNS: dict[str, dict] = {}
_RUN_LOCK = threading.Lock()
_ACTIVE: dict | None = None

# 兜底模型目录（仅当本机 ~/.codebuddy/local_storage/ 不可读时使用）
_FALLBACK_CB_MODELS = [
    {"id": "hy4flash-free", "name": "Hy4 Flash (免费)", "credits_rate": 0.0, "credits_label": "免费",
     "description": "轻量高频日常模型，零积分消耗"},
    {"id": "glm-5.3-flash", "name": "GLM-5.3-Flash", "credits_rate": 0.08, "credits_label": "x0.08",
     "description": "Z.ai 原生多模态轻量主力"},
    {"id": "space-bunny", "name": "Space-Bunny", "credits_rate": 0.08, "credits_label": "x0.08",
     "description": "极速推理与编码模型"},
    {"id": "minimax-m3.1-flash", "name": "MiniMax-M3.1-Flash", "credits_rate": 0.08, "credits_label": "x0.08",
     "description": "MiniMax 办公与编程轻量版"},
    {"id": "deepseek-v4.1-flash", "name": "DeepSeek-V4.1-Flash", "credits_rate": 0.11, "credits_label": "x0.11",
     "description": "DeepSeek 1M 上下文高性价比主力"},
    {"id": "mimo-v2.6-pro", "name": "Xiaomi MiMo-V2.6-Pro", "credits_rate": 0.13, "credits_label": "x0.13",
     "description": "小米旗舰推理模型"},
    {"id": "hy4std", "name": "Hy4", "credits_rate": 0.29, "credits_label": "x0.29",
     "description": "Tencent 最新旗舰，擅长智能体"},
    {"id": "step-5", "name": "Step-5", "credits_rate": 0.33, "credits_label": "x0.33",
     "description": "阶跃星辰新一代旗舰"},
    {"id": "minimax-m4", "name": "MiniMax-M4", "credits_rate": 0.35, "credits_label": "x0.35",
     "description": "MiniMax 全新旗舰，办公与长程编码"},
    {"id": "deepseek-v4-pro", "name": "DeepSeek-V4-Pro", "credits_rate": 0.51, "credits_label": "x0.51",
     "description": "DeepSeek 旗舰模型，1M 上下文"},
    {"id": "glm-5.4", "name": "GLM-5.4", "credits_rate": 0.69, "credits_label": "x0.69",
     "description": "Z.ai 原生多模态旗舰"},
    {"id": "kimi-k3.1-pro", "name": "Kimi-K3.1-Pro", "credits_rate": 0.97, "credits_label": "x0.97",
     "description": "Moonshot 新一代旗舰，金融研究与编程"},
]


def _parse_credit_rate(raw: str | float | int | None) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    m = re.search(r"(\d+(?:\.\d+)?)", str(raw))
    return float(m.group(1)) if m else None


def _credit_tier(rate: float | None) -> str:
    if rate is None:
        return "待定"
    if rate <= 0.001:
        return "免费"
    if rate <= 0.15:
        return "经济"
    if rate <= 0.55:
        return "主力"
    return "旗舰"


def discover_codebuddy_models() -> list[dict]:
    """从本机 ~/.codebuddy/local_storage/ 读取 CodeBuddy CLI 真实可用模型与积分倍率。"""
    storage_dir = Path.home() / ".codebuddy" / "local_storage"
    if storage_dir.is_dir():
        for p in sorted(storage_dir.glob("*.info"), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                raw = p.read_text(encoding="utf-8", errors="ignore")
                if '"agents"' not in raw or '"models"' not in raw:
                    continue
                parsed = json.loads(raw)
                entry = parsed[0] if isinstance(parsed, list) and parsed else parsed
                data = entry.get("data") if isinstance(entry, dict) else None
                if not isinstance(data, dict):
                    continue
                agents = data.get("agents") or []
                models = data.get("models") or []
                if not agents or not models:
                    continue
                agent_ids = agents[0].get("models") or []
                mmap = {m["id"]: m for m in models if isinstance(m, dict) and m.get("id")}
                out = []
                for mid in agent_ids:
                    m = mmap.get(mid)
                    if not m:
                        continue
                    rate = _parse_credit_rate(m.get("credits"))
                    label = "免费" if (rate is not None and rate <= 0.001) else (f"x{rate:.2f}" if rate is not None else "未知")
                    name = m.get("name") or mid
                    if mid == "hy4flash-free" and "免费" not in name:
                        name = f"{name} (免费)"
                    out.append({
                        "id": mid,
                        "name": name,
                        "credits_rate": rate,
                        "credits_label": label,
                        "tier": _credit_tier(rate),
                        "description": (m.get("descriptionZh") or m.get("descriptionEn") or "")[:90],
                        "context_k": int((m.get("maxInputTokens") or 0) / 1000) or None,
                    })
                if out:
                    return out
            except (OSError, json.JSONDecodeError, KeyError, TypeError):
                continue
    return [dict(m, tier=_credit_tier(m.get("credits_rate")), context_k=None) for m in _FALLBACK_CB_MODELS]


def _workbuddy_balance() -> dict | None:
    """尽力从本机账本读当前 WorkBuddy 积分与 Devin 额度状态，读不到静默返回 None。"""
    try:
        from data_path import ledger_file
        p = ledger_file("billing.json")
        if not p.is_file():
            return None
        b = json.loads(p.read_text(encoding="utf-8"))
        out = {}
        for it in b.get("items") or []:
            iid = (it.get("id") or "").lower()
            bal = it.get("balance") or {}
            if iid == "workbuddy":
                out["workbuddy_credits"] = bal.get("value")
                out["workbuddy_note"] = bal.get("note") or bal.get("quote") or ""
            elif "devin" in iid:
                out["devin_pct"] = bal.get("value")
                out["devin_note"] = bal.get("note") or bal.get("quote") or ""
        return out or None
    except Exception:
        return None


# ── 题库 ────────────────────────────────────────────────────────────────
def load_suites() -> list[dict]:
    out = []
    if not SUITE_DIR.is_dir():
        return out
    for path in sorted(SUITE_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict) or not data.get("id") or not data.get("tasks"):
            continue
        data.setdefault("repeat", 2)
        data.setdefault("name", data["id"])
        data.setdefault("short", data["name"][:6])
        data.setdefault("dimension", data["short"])
        data.setdefault("difficulty", "中")
        data["path"] = path.name
        out.append(data)
    return out


def suite_by_id(slug: str) -> dict | None:
    return next((s for s in load_suites() if s["id"] == slug), None)


def _task_rules_summary(task: dict) -> str:
    g = task.get("grader")
    if g == "python_unittest":
        return "Python 单元测试全通过"
    if g == "python_cases":
        return f"{len(task.get('cases') or [])} 个独立对抗用例 · 按通过率 0–100 连续计分"
    if g in ("json_fields", "json_checks"):
        parts = [f"必填 {len(task.get('required') or [])} 字段"]
        if task.get("expect"):
            parts.append("逐项精确比对（含 null 反幻觉）")
        if task.get("quotes_in_source"):
            parts.append(f"≥{task.get('min_quotes', 2)} 条原文逐字引证")
        if task.get("numbers_from_source"):
            parts.append("禁编造原文外数字")
        return " · ".join(parts)
    if g in ("constraints", "writing_audit"):
        lo, hi = task.get("min_chars", 0), task.get("max_chars", 0)
        parts = [f"{lo}–{hi} 字"]
        if task.get("must_include"):
            parts.append(f"必留 {len(task['must_include'])} 项数据")
        if task.get("banned"):
            parts.append(f"禁 {len(task['banned'])} 个 AI 套话/公文词")
        if task.get("max_avg_sent_len"):
            parts.append(f"均句长 ≤{task['max_avg_sent_len']} 字")
        return " · ".join(parts)
    if g == "ui_audit":
        return "10 项前端与审美硬指标连续计分 + 页面内并排实时渲染盲测"
    if g == "arch_audit":
        return f"{len(task.get('required_keys') or [])} 大模块 + {len(task.get('check_groups') or [])} 条生产架构硬检查点"
    return "人工核对"


# ── 可评对象：CodeBuddy CLI 多模型 + Devin CLI（待额度恢复）────────────────
def targets() -> list[dict]:
    """返回所有可评估目标：CodeBuddy CLI 下的全部可选模型 + Devin CLI（暂缓位）。"""
    out = []
    cb_spec = skills_hub.SPEC_BY_ID.get("codebuddy-cli") or {}
    cb_bin = bool(skills_hub._resolve_bin(cb_spec.get("binary_candidates") or [
        str(Path.home() / ".local" / "bin" / "codebuddy"), "codebuddy"
    ]))
    for m in discover_codebuddy_models():
        out.append({
            "id": f"codebuddy:{m['id']}",
            "channel": "codebuddy-cli",
            "channel_name": "CodeBuddy CLI",
            "name": m["name"],
            "model": m["id"],
            "category": "CodeBuddy 积分池",
            "protocol": "CodeBuddy CLI",
            "credits_rate": m.get("credits_rate"),
            "credits_label": m.get("credits_label") or "",
            "tier": m.get("tier") or "主力",
            "description": m.get("description") or "",
            "context_k": m.get("context_k"),
            "invoke": "codebuddy_cli",
            "key_ready": True,
            "bin_ready": cb_bin,
            "quota_paused": False,
            "quota_note": "",
        })

    # Devin CLI 保留通道位，当前周额度耗尽则默认标「暂缓」，额度恢复后自动可用
    devin_spec = skills_hub.SPEC_BY_ID.get("devin-cli") or {}
    devin_bin = bool(skills_hub._resolve_bin(devin_spec.get("binary_candidates") or [
        str(Path.home() / ".local" / "bin" / "devin"), "devin"
    ]))
    bal = _workbuddy_balance() or {}
    devin_pct = bal.get("devin_pct")
    devin_paused = (devin_pct is None) or (float(devin_pct) <= 0.0)
    out.append({
        "id": "devin-cli",
        "channel": "devin-cli",
        "channel_name": "Devin CLI",
        "name": "Devin CLI",
        "model": "默认模型",
        "category": "Devin Max",
        "protocol": "Devin CLI",
        "credits_rate": None,
        "credits_label": "周额度 0%" if devin_paused else f"周额度 {int(devin_pct)}%",
        "tier": "暂缓" if devin_paused else "主力",
        "description": bal.get("devin_note") or "Devin Max 套餐 CLI，额度恢复后即可勾选横评",
        "context_k": None,
        "invoke": "cli",
        "key_ready": True,
        "bin_ready": devin_bin,
        "quota_paused": devin_paused,
        "quota_note": "Devin Max 周额度已用尽，暂缓接入；重置后可直接勾选参与横评" if devin_paused else "",
    })
    return out


def _valid_target_ids() -> set[str]:
    return {t["id"] for t in targets()} | EVAL_TARGET_IDS


# ── 调用 ────────────────────────────────────────────────────────────────
def _clean_codebuddy_env(base_env: dict) -> dict:
    """用白名单构建干净环境，彻底隔离宿主环境变量，确保 codebuddy CLI 稳定走 ~/.codebuddy 登录态。"""
    keep = ("HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TMPDIR", "SHELL")
    cleaned = {k: base_env[k] for k in keep if k in base_env}
    cleaned.setdefault("HOME", str(Path.home()))
    cleaned.setdefault("PATH", f"{Path.home() / '.local/bin'}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin")
    return cleaned


def _call_codebuddy_cli(model_id: str, prompt: str, env: dict) -> dict:
    cb_spec = skills_hub.SPEC_BY_ID.get("codebuddy-cli") or {}
    bin_path = skills_hub._resolve_bin(cb_spec.get("binary_candidates") or [
        str(Path.home() / ".local" / "bin" / "codebuddy"), "codebuddy"
    ])
    if not bin_path:
        return {"ok": False, "kind": "config", "error": "未在本机找到 codebuddy CLI"}
    # --tools "" 禁用所有内置工具，确保测的是纯模型回答且不读写工作区文件；
    # --output-format json 返回精确积分消耗、TTFT、API 耗时与 token 数。
    cmd = [bin_path, "-p", prompt, "--model", model_id, "--output-format", "json", "--tools", ""]
    run_env = _clean_codebuddy_env(env)
    t0 = time.monotonic()
    try:
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=CLI_TIMEOUT, env=run_env, cwd="/tmp")
    except subprocess.TimeoutExpired:
        return {"ok": False, "kind": "timeout", "error": f"超时（>{CLI_TIMEOUT}s）",
                "elapsed_ms": int((time.monotonic() - t0) * 1000)}
    except OSError as exc:
        return {"ok": False, "kind": "config", "error": f"启动失败：{exc}"}

    wall_ms = int((time.monotonic() - t0) * 1000)
    raw_out = (proc.stdout or "").strip()
    raw_err = (proc.stderr or "").strip()
    combined = (raw_out + "\n" + raw_err).lower()
    if "authentication required" in combined or "please use /login" in combined:
        return {"ok": False, "kind": "auth", "error": "CodeBuddy CLI 未登录，请在终端运行 codebuddy 后执行 /login",
                "elapsed_ms": wall_ms}

    # 解析 JSON 输出数组
    text = ""
    credits = None
    in_tok = None
    out_tok = None
    reasoning_tok = None
    api_ms = None
    ttft_ms = None
    actual_model = model_id
    is_err = False

    if raw_out.startswith("[") or raw_out.startswith("{"):
        try:
            items = json.loads(raw_out)
            if isinstance(items, dict):
                items = [items]
            for it in items:
                if not isinstance(it, dict):
                    continue
                if it.get("type") == "result":
                    is_err = bool(it.get("is_error"))
                    if isinstance(it.get("result"), str) and it["result"].strip():
                        text = it["result"]
                    api_ms = it.get("duration_api_ms") or it.get("duration_ms")
                    u = it.get("usage") or {}
                    in_tok = u.get("input_tokens")
                    out_tok = u.get("output_tokens")
                elif it.get("role") == "assistant":
                    pd = it.get("providerData") or {}
                    actual_model = pd.get("requestModelName") or pd.get("model") or actual_model
                    ru = pd.get("rawUsage") or {}
                    if ru.get("credit") is not None:
                        try:
                            credits = float(ru["credit"])
                        except (TypeError, ValueError):
                            pass
                    if in_tok is None and ru.get("prompt_tokens") is not None:
                        in_tok = ru.get("prompt_tokens")
                    if out_tok is None and ru.get("completion_tokens") is not None:
                        out_tok = ru.get("completion_tokens")
                    if ru.get("completion_thinking_tokens") is not None:
                        reasoning_tok = ru.get("completion_thinking_tokens")
                    mcalls = ru.get("model_calls") or []
                    if mcalls and isinstance(mcalls[0], dict):
                        if mcalls[0].get("time_to_first_token_ms") is not None:
                            ttft_ms = mcalls[0].get("time_to_first_token_ms")
                        if api_ms is None and mcalls[0].get("duration_ms") is not None:
                            api_ms = mcalls[0].get("duration_ms")
                    if not text and isinstance(it.get("content"), list):
                        parts = [c.get("text", "") for c in it["content"]
                                 if isinstance(c, dict) and c.get("type") in ("output_text", "text")]
                        joined = "\n".join(p for p in parts if p).strip()
                        if joined:
                            text = joined
        except json.JSONDecodeError:
            text = _clean_cli_text(raw_out, raw_err)
    else:
        text = _clean_cli_text(raw_out, raw_err)

    if proc.returncode != 0 or is_err or not text.strip():
        err_msg = (text or raw_err or f"退出码 {proc.returncode}")[:300]
        return {"ok": False, "kind": "cli", "error": err_msg, "detail": err_msg, "elapsed_ms": wall_ms}

    return {
        "ok": True,
        "text": text.strip()[:MAX_TEXT_STORED],
        "actual_model": actual_model,
        "usage": {
            "in": in_tok,
            "out": out_tok,
            "reasoning": reasoning_tok,
            "credits": credits,
        },
        "elapsed_ms": int(api_ms) if api_ms else wall_ms,
        "wall_ms": wall_ms,
        "ttft_ms": int(ttft_ms) if ttft_ms else None,
    }


def _call_api(spec: dict, model: str, prompt: str, env: dict) -> dict:
    key = env.get(spec.get("env_var") or "", "").strip()
    if not key:
        return {"ok": False, "kind": "config", "error": f"未配置 {spec.get('env_var')}"}
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 1600,
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        spec["endpoint"],
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "Tokenbook-Eval/1.0",
        },
        method="POST",
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=API_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
    except urllib.error.HTTPError as exc:
        return {"ok": False, "kind": "http", "error": f"HTTP {exc.code}",
                "detail": exc.read(400).decode("utf-8", errors="ignore"),
                "elapsed_ms": int((time.monotonic() - t0) * 1000)}
    except Exception as exc:
        return {"ok": False, "kind": "network", "error": str(exc)[:200],
                "elapsed_ms": int((time.monotonic() - t0) * 1000)}
    text = skills_hub._assistant_text(data)
    usage = data.get("usage") or {}
    if not text:
        return {"ok": False, "kind": "empty", "error": "接口返回空回答",
                "elapsed_ms": int((time.monotonic() - t0) * 1000)}
    return {"ok": True, "text": text,
            "usage": {"in": usage.get("prompt_tokens"), "out": usage.get("completion_tokens")},
            "elapsed_ms": int((time.monotonic() - t0) * 1000)}


def _clean_cli_text(stdout: str, stderr: str) -> str:
    """只滤掉已知 CLI 日志噪声行，保留缩进、空行和长度。"""
    raw = stdout or ""
    if not raw.strip():
        raw = stderr or ""
    kept = []
    for ln in raw.splitlines():
        s = ln.strip()
        if "Node.js environment variables are disabled" in s:
            continue
        if s.startswith("[") and ":ERROR:electron/" in s:
            continue
        if s.startswith("Reading additional input from stdin"):
            continue
        kept.append(ln.rstrip())
    text = "\n".join(kept).strip("\n")
    return text[:MAX_TEXT_STORED]


def _call_cli(spec: dict, prompt: str, env: dict) -> dict:
    bin_path = skills_hub._resolve_bin(spec.get("binary_candidates"))
    if not bin_path:
        return {"ok": False, "kind": "config", "error": "未在本机找到可执行 CLI"}
    args = [prompt if a == skills_hub.TEXT_TEST_PROMPT else a
            for a in (spec.get("live_args") or ["-p", skills_hub.TEXT_TEST_PROMPT])]
    cmd = [bin_path, *args]
    t0 = time.monotonic()
    try:
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=CLI_TIMEOUT, env=env, cwd="/tmp")
    except subprocess.TimeoutExpired:
        return {"ok": False, "kind": "timeout", "error": f"超时（>{CLI_TIMEOUT}s）",
                "elapsed_ms": int((time.monotonic() - t0) * 1000)}
    except OSError as exc:
        return {"ok": False, "kind": "config", "error": f"启动失败：{exc}"}
    elapsed = int((time.monotonic() - t0) * 1000)
    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).lower()
    hit = next((m for m in skills_hub._CLI_FAIL_MARKERS if m in combined), None)
    text = _clean_cli_text(proc.stdout or "", proc.stderr or "")
    if proc.returncode != 0 or hit or not text:
        return {"ok": False, "kind": "cli", "error": hit or f"退出码 {proc.returncode}",
                "detail": text[:400], "elapsed_ms": elapsed}
    return {"ok": True, "text": text, "usage": {"in": None, "out": None}, "elapsed_ms": elapsed}


# ── 判分器：只做机器能复核的判定 ────────────────────────────────────────
def _extract_code(text: str) -> str:
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", text, re.S)
    if blocks:
        return max(blocks, key=len)
    return text if re.search(r"^\s*def\s+solve\s*\(", text, re.M) else ""


def _extract_json(text: str):
    blocks = re.findall(r"```(?:json)?\s*\n(.*?)```", text, re.S)
    for raw in (blocks + [text]):
        raw = raw.strip()
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            continue
        try:
            got = json.loads(raw[start:end + 1])
            if isinstance(got, dict):
                return got
        except json.JSONDecodeError:
            continue
    return None


def _numbers(node) -> list[str]:
    out: list[str] = []
    if isinstance(node, dict):
        for v in node.values():
            out.extend(_numbers(v))
    elif isinstance(node, list):
        for v in node:
            out.extend(_numbers(v))
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        out.append(f"{node}".rstrip("0").rstrip(".") if isinstance(node, float) else str(node))
    elif isinstance(node, str):
        out.extend(re.findall(r"\d+(?:\.\d+)?", node))
    return out


def _norm_num(s: str) -> str:
    return s.replace(",", "").rstrip("0").rstrip(".")


def grade_python(task: dict, text: str) -> tuple[int, str]:
    code = _extract_code(text)
    if not code.strip():
        return 0, "回答里没有可执行的 Python 代码块"
    try:
        with tempfile.TemporaryDirectory(prefix="tb-eval-") as tmp:
            Path(tmp, "solution.py").write_text(code, encoding="utf-8")
            Path(tmp, "test_solution.py").write_text(task["tests"], encoding="utf-8")
            proc = subprocess.run([sys.executable, "test_solution.py"], cwd=tmp,
                                  capture_output=True, text=True, timeout=CODE_TIMEOUT,
                                  env={"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": tmp})
            if proc.returncode == 0:
                return 1, "单元测试全通过"
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()
            return 0, (tail[-1] if tail else f"测试失败（退出码 {proc.returncode}）")[:200]
    except subprocess.TimeoutExpired:
        return 0, f"测试超过 {CODE_TIMEOUT}s（多半是死循环）"
    except OSError as exc:
        return 0, f"判分环境异常：{exc}"


def grade_json(task: dict, text: str) -> tuple[int, str]:
    obj = _extract_json(text)
    if obj is None:
        return 0, "没有合法 JSON 对象"
    missing = [k for k in task.get("required", []) if k not in obj]
    if missing:
        return 0, "缺字段：" + "、".join(missing)
    for key, want in (task.get("expect") or {}).items():
        got = obj.get(key)
        if isinstance(want, bool):
            ok = (got is want) or (isinstance(got, str) and got.strip().lower() == str(want).lower())
        elif isinstance(want, (int, float)):
            try:
                ok = abs(float(got) - float(want)) < 0.01
            except (TypeError, ValueError):
                ok = False
        else:
            ok = str(got if got is not None else "").strip() == str(want)
        if not ok:
            return 0, f"{key} 应为 {want}，实际 {got!r}"
    if task.get("quotes_in_source"):
        src = task.get("source") or ""
        quotes = obj.get("evidence_quotes")
        min_q = int(task.get("min_quotes") or 2)
        if not isinstance(quotes, list) or len(quotes) < min_q:
            return 0, f"evidence_quotes 至少需 {min_q} 条原文摘录"
        bad_q = [str(q)[:28] for q in quotes if not isinstance(q, str) or len(q.strip()) < 4 or q.strip() not in src]
        if bad_q:
            return 0, "引证未在原文逐字命中：" + "；".join(bad_q[:2])
    if task.get("numbers_from_source"):
        src = _norm_num(task.get("source") or "")
        bad = [n for n in _numbers(obj) if _norm_num(n) not in src]
        if bad:
            return 0, "出现原文没有的数字：" + "、".join(bad[:3]) + "（疑似编造）"
    return 1, "字段、数值与引证全部通过"


def grade_constraints(task: dict, text: str) -> tuple[int, str]:
    body = text.strip()
    n = len(re.sub(r"\s", "", body))
    lo, hi = task.get("min_chars", 0), task.get("max_chars", 10 ** 6)
    if not lo <= n <= hi:
        return 0, f"字数 {n}，要求 {lo}–{hi}"
    hit = [w for w in task.get("banned", []) if w in body]
    if hit:
        return 0, "命中禁用词/格式：" + "、".join(hit[:3])
    lost = [w for w in task.get("must_include", []) if w not in body]
    if lost:
        return 0, "漏掉必留事实：" + "、".join(lost[:3])
    return 1, f"{n} 字，约束全部满足"


def _extract_html(text: str) -> str:
    blocks = re.findall(r"```(?:html|htm)?\s*\n(.*?)```", text, re.S | re.I)
    if blocks:
        return max(blocks, key=len).strip()
    cleaned = re.sub(r"^\s*```(?:html|htm)?\s*\n?", "", text.strip(), flags=re.I)
    cleaned = re.sub(r"\n?```\s*$", "", cleaned).strip()
    if "<style" in cleaned.lower() or "<div" in cleaned.lower() or "<section" in cleaned.lower():
        return cleaned
    return ""


def grade_python_cases(task: dict, text: str) -> tuple[float, str]:
    """多对抗用例连续计分：每过 1 个用例得 1/N 分，不再一刀切 0/1。"""
    code = _extract_code(text)
    if not code.strip():
        return 0.0, "回答里没有可执行的 Python 代码块"
    cases = task.get("cases") or []
    if not cases:
        return 0.0, "题目未配置 cases"
    runner = (
        "import json, traceback\n"
        "from solution import solve\n"
        "CASES = json.loads(open('cases.json', encoding='utf-8').read())\n"
        "out = []\n"
        "for c in CASES:\n"
        "    try:\n"
        "        exec(c['code'], {'solve': solve})\n"
        "        out.append({'name': c['name'], 'ok': True, 'err': ''})\n"
        "    except Exception as e:\n"
        "        out.append({'name': c['name'], 'ok': False, 'err': f'{type(e).__name__}: {e}'[:140]})\n"
        "print(json.dumps(out, ensure_ascii=False))\n"
    )
    try:
        with tempfile.TemporaryDirectory(prefix="tb-eval-") as tmp:
            Path(tmp, "solution.py").write_text(code, encoding="utf-8")
            Path(tmp, "cases.json").write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
            Path(tmp, "run_cases.py").write_text(runner, encoding="utf-8")
            proc = subprocess.run([sys.executable, "run_cases.py"], cwd=tmp,
                                  capture_output=True, text=True, timeout=CODE_TIMEOUT,
                                  env={"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": tmp})
            if proc.returncode != 0:
                tail = (proc.stderr or proc.stdout or "").strip().splitlines()
                return 0.0, f"代码无法导入/执行：{(tail[-1] if tail else proc.returncode)}"[:200]
            rows = json.loads((proc.stdout or "").strip().splitlines()[-1])
            passed = sum(1 for r in rows if r.get("ok"))
            total = len(rows)
            score = round(passed / total, 3) if total else 0.0
            fails = [f"{r['name']}({r['err']})" for r in rows if not r.get("ok")]
            if not fails:
                return 1.0, f"全部 {total}/{total} 个对抗用例通过"
            return score, f"通过 {passed}/{total}；失败：{'; '.join(fails[:2])}"[:220]
    except subprocess.TimeoutExpired:
        return 0.0, f"执行超过 {CODE_TIMEOUT}s（疑似死循环）"
    except Exception as exc:
        return 0.0, f"判分异常：{exc}"[:200]


def grade_json_checks(task: dict, text: str) -> tuple[float, str]:
    """逐字段/逐断言连续计分，支持 expect=None 反幻觉校验与原文逐字引证。"""
    obj = _extract_json(text)
    if obj is None:
        return 0.0, "没有合法 JSON 对象"
    checks = 0
    passed = 0
    fails: list[str] = []

    expect = task.get("expect") or {}
    for key, want in expect.items():
        checks += 1
        if key not in obj:
            fails.append(f"缺 {key}")
            continue
        got = obj.get(key)
        if want is None:
            ok = got is None
        elif isinstance(want, bool):
            ok = (got is want) or (isinstance(got, str) and got.strip().lower() == str(want).lower())
        elif isinstance(want, (int, float)):
            try:
                ok = got is not None and not isinstance(got, bool) and abs(float(got) - float(want)) < 0.05
            except (TypeError, ValueError):
                ok = False
        else:
            ok = str(got if got is not None else "").strip() == str(want)
        if ok:
            passed += 1
        else:
            fails.append(f"{key} 应为 {want}，实得 {got!r}")

    # 若有 required 但不在 expect 里，至少检查存在且非空
    for key in task.get("required") or []:
        if key in expect or key == "evidence_quotes":
            continue
        checks += 1
        if key in obj and obj.get(key) not in (None, "", []):
            passed += 1
        else:
            fails.append(f"缺/空 {key}")

    if task.get("quotes_in_source"):
        src = task.get("source") or ""
        quotes = obj.get("evidence_quotes")
        min_q = int(task.get("min_quotes") or 2)
        checks += min_q
        if isinstance(quotes, list):
            hit_q = sum(1 for q in quotes[:min_q] if isinstance(q, str) and len(q.strip()) >= 4 and q.strip() in src)
            passed += hit_q
            if hit_q < min_q:
                fails.append(f"原文逐字引证仅命中 {hit_q}/{min_q}")
        else:
            fails.append("缺少 evidence_quotes 数组")

    if task.get("numbers_from_source"):
        checks += 1
        src = _norm_num(task.get("source") or "")
        bad = [n for n in _numbers(obj) if _norm_num(n) not in src]
        if not bad:
            passed += 1
        else:
            fails.append("编造原文外数字：" + "、".join(bad[:2]))

    if checks == 0:
        return 1.0, "JSON 合法"
    score = round(passed / checks, 3)
    if not fails:
        return 1.0, f"全部 {checks}/{checks} 项核验通过"
    return score, f"通过 {passed}/{checks}；" + "；".join(fails[:3])


def grade_writing_audit(task: dict, text: str) -> tuple[float, str]:
    """中文写作多维细粒度连续扣分：字数、事实、防编造、30+ AI 公文腔/套话、句长节奏。"""
    body = text.strip()
    if not body:
        return 0.0, "空回答"
    score = 1.0
    notes: list[str] = []

    n = len(re.sub(r"\s", "", body))
    lo, hi = int(task.get("min_chars", 0)), int(task.get("max_chars", 10 ** 6))
    if n < lo:
        diff = lo - n
        pen = min(0.30, 0.10 + diff / max(40.0, lo * 0.5))
        score -= pen
        notes.append(f"字数偏短({n}<{lo})")
    elif n > hi:
        diff = n - hi
        pen = min(0.30, 0.10 + diff / max(40.0, hi * 0.4))
        score -= pen
        notes.append(f"字数超标({n}>{hi})")

    lost = [w for w in task.get("must_include", []) if w not in body]
    if lost:
        score -= min(0.45, 0.15 * len(lost))
        notes.append("漏数据：" + "、".join(lost[:3]))

    fab = [w for w in task.get("forbid_facts", []) if w in body]
    if fab:
        score -= min(0.40, 0.20 * len(fab))
        notes.append("脑补词：" + "、".join(fab[:2]))

    hit = [w for w in task.get("banned", []) if w in body]
    if hit:
        score -= min(0.48, 0.12 * len(hit))
        notes.append("AI套话/禁词：" + "、".join(hit[:3]))

    if task.get("forbid_markdown_list"):
        if re.search(r"(?m)^\s*(?:[-*]\s+|\d+\.\s+|#+\s*)", body):
            score -= 0.12
            notes.append("含Markdown列表或标题")

    sents = [s.strip() for s in re.split(r"[。！？!?;\n]+", body) if s.strip()]
    max_avg = task.get("max_avg_sent_len")
    if sents and max_avg:
        avg_len = sum(len(re.sub(r"\s", "", s)) for s in sents) / len(sents)
        if avg_len > max_avg:
            score -= 0.10
            notes.append(f"句式拖沓(均{avg_len:.0f}字>{max_avg})")
        if any(len(re.sub(r"\s", "", s)) > 75 for s in sents):
            score -= 0.08
            notes.append("存在超长粘连句")

    score = max(0.0, round(score, 3))
    if not notes:
        return 1.0, f"{n} 字，零套话零脑补，节奏合格"
    return score, f"{n} 字 · " + "；".join(notes[:4])


def grade_ui_audit(task: dict, text: str) -> tuple[float, str]:
    """前端审美与工程落地 10 项硬指标连续打分（同时由页面 iframe 并排渲染肉眼核验）。"""
    html = _extract_html(text)
    if not html:
        return 0.0, "未输出可渲染的 HTML 代码块"
    low = html.lower()
    pts = 0.0
    misses: list[str] = []

    # 1. 内联样式完整度
    if "<style" in low and "{" in html and "}" in html:
        pts += 0.10
    else:
        misses.append("缺内联<style>")
    # 2. 真实交互脚本
    if "<script" in low and ("addeventlistener" in low or "onclick" in low):
        pts += 0.10
    else:
        misses.append("缺JS交互")
    # 3. CSS 变量语义分层
    if ":root" in low and "var(--" in low:
        pts += 0.10
    else:
        misses.append("未用CSS变量")
    # 4. 金融/价格等宽数字
    if "tabular-nums" in low:
        pts += 0.10
    else:
        misses.append("缺tabular-nums")
    # 5. 业务核心概念齐全
    concepts = task.get("required_concepts") or []
    if all(c in html for c in concepts):
        pts += 0.10
    else:
        misses.append("漏业务要素")
    # 6. 严禁 AI 紫蓝渐变与外部 CDN
    forbid = [p for p in (task.get("forbid_patterns") or []) if p.lower() in low]
    if not forbid:
        pts += 0.10
    else:
        pts -= 0.05
        misses.insert(0, "踩雷(" + ",".join(forbid[:2]) + ")")
    # 7. 微交互与过渡
    if "transition" in low and (":hover" in low or ":active" in low):
        pts += 0.10
    else:
        misses.append("缺hover/transition微交互")
    # 8. 响应式布局控制
    if any(k in low for k in ("max-width", "@media", "clamp(", "display: grid", "display:grid", "display: flex", "display:flex")):
        pts += 0.10
    else:
        misses.append("缺响应式布局")
    # 9. 代码丰富度与完整度
    compact_len = len(re.sub(r"\s+", "", html))
    if compact_len >= int(task.get("min_chars") or 1400):
        pts += 0.10
    else:
        misses.append(f"实现过于简陋({compact_len}字)")
    # 10. 风格与约束匹配
    style = task.get("style_target")
    if style == "dark_luxury":
        # 深色终端 + 中国股市红涨绿跌意识 + 细边框
        has_dark = any(c in low for c in ("#0", "#1", "rgb(1", "rgb(2", "rgba(255"))
        has_cn_red = any(c in low for c in ("#ef4444", "#f87171", "#e11d48", "#ff4d4f", "#dc2626", "#f43f5e", "#e5484d", "red"))
        if has_dark and has_cn_red:
            pts += 0.10
        else:
            misses.append("缺深色材质或红涨配色")
    elif style == "light_minimal":
        has_light = any(c in low for c in ("#fff", "#f5f5f7", "#fafafa", "#f8", "white"))
        no_alert = "alert(" not in low
        has_cny = "¥" in html
        if has_light and no_alert and has_cny:
            pts += 0.10
        else:
            misses.append("浅色极简/¥符号/禁alert未达标")
    else:
        pts += 0.10

    score = max(0.0, min(1.0, round(pts, 3)))
    if not misses:
        return 1.0, f"10/10 前端审美硬指标全过（{compact_len} 字符，可点下方实时预览）"
    return score, f"得分 {int(round(score * 100))}；扣分项：" + "、".join(misses[:4])


def grade_arch_audit(task: dict, text: str) -> tuple[float, str]:
    """产品与系统架构方案多检查点连续计分。"""
    obj = _extract_json(text)
    if obj is None:
        return 0.0, "没有合法 JSON 架构方案"
    req_keys = task.get("required_keys") or []
    present = sum(1 for k in req_keys if k in obj and obj.get(k) not in (None, "", []))
    key_score = 0.20 * (present / len(req_keys)) if req_keys else 0.20

    full_txt = json.dumps(obj, ensure_ascii=False).lower()
    groups = task.get("check_groups") or []
    hit_g = 0
    missed: list[str] = []
    for g in groups:
        if g.get("min_list_key"):
            val = obj.get(g["min_list_key"])
            ok = isinstance(val, list) and len([x for x in val if str(x).strip()]) >= int(g.get("min_len") or 3)
        else:
            ok = any(kw.lower() in full_txt for kw in (g.get("any") or []))
        if ok:
            hit_g += 1
        else:
            missed.append(g.get("name") or "检查点")
    grp_score = 0.80 * (hit_g / len(groups)) if groups else 0.80
    score = round(min(1.0, key_score + grp_score), 3)
    if not missed and present == len(req_keys):
        return 1.0, f"6 大模块与 {len(groups)}/{len(groups)} 条生产架构硬检查点全覆盖"
    return score, f"覆盖 {hit_g}/{len(groups)} 架构点；缺：" + "、".join(missed[:3])


GRADERS = {
    "python_unittest": grade_python,
    "python_cases": grade_python_cases,
    "json_fields": grade_json,
    "json_checks": grade_json_checks,
    "constraints": grade_constraints,
    "writing_audit": grade_writing_audit,
    "ui_audit": grade_ui_audit,
    "arch_audit": grade_arch_audit,
}


# ── 单题执行 ────────────────────────────────────────────────────────────
def _invoke(target: dict, spec: dict, prompt: str, env: dict) -> dict:
    inv = target.get("invoke")
    if inv == "codebuddy_cli":
        return _call_codebuddy_cli(target["model"], prompt, env)
    if inv == "api":
        return _call_api(spec, target["model"], prompt, env)
    return _call_cli(spec, prompt, env)


def _run_task(target: dict, task: dict, prompt: str) -> dict:
    env = skills_hub._clean_env()
    spec = skills_hub.SPEC_BY_ID.get(target.get("channel") or target["id"]) or {}
    out = _invoke(target, spec, prompt, env)
    retried = False
    # 仅对瞬时网络抖动重试一次；超时已等满 CLI_TIMEOUT，不重复卡住整批进度
    if not out.get("ok") and out.get("kind") == "network":
        time.sleep(2)
        out = _invoke(target, spec, prompt, env)
        retried = True
    row = {
        "task": task["id"],
        "ok": out.get("ok", False),
        "error": out.get("error"),
        "kind": out.get("kind"),
        "retried": retried,
        "elapsed_ms": out.get("elapsed_ms"),
        "ttft_ms": out.get("ttft_ms"),
        "usage": out.get("usage") or {},
        "text": (out.get("text") or "")[:MAX_TEXT_STORED],
        "score": None,
        "reason": "",
    }
    if out.get("ok"):
        grader = GRADERS.get(task.get("grader") or "")
        if grader:
            try:
                score, reason = grader(task, out["text"])
            except Exception as exc:
                score, reason = None, f"判分器异常：{exc}"
        else:
            score, reason = None, "没有对应判分器，只存原文"
        row["score"], row["reason"] = score, reason
        if task.get("grader") == "ui_audit":
            html = _extract_html(out["text"])
            if html:
                row["preview_html"] = html[:MAX_TEXT_STORED]
    else:
        row["reason"] = out.get("detail") or out.get("error") or "调用失败"
    return row


# ── 一次 run ────────────────────────────────────────────────────────────
def plan(channel_ids: list[str], suite_ids: list[str], repeat: int | None) -> dict:
    tmap = {t["id"]: t for t in targets()}
    smap = {s["id"]: s for s in load_suites()}
    picked_t = [tmap[i] for i in channel_ids if i in tmap]
    picked_s = [smap[i] for i in suite_ids if i in smap]
    calls = 0
    for s in picked_s:
        r = repeat or s.get("repeat") or 2
        calls += len(s["tasks"]) * r * max(1, len(picked_t))
    return {
        "targets": picked_t,
        "suites": picked_s,
        "repeat": repeat,
        "calls": calls,
        "max_calls": MAX_CALLS,
        "over_budget": calls > MAX_CALLS,
    }


def _regrade(results: list[dict], suites: list[dict]) -> int:
    tmap = {s["id"]: {t["id"]: t for t in s["tasks"]} for s in suites}
    touched = 0
    for r in results:
        task = (tmap.get(r.get("suite")) or {}).get(r.get("task"))
        if not task:
            r["regraded"] = "题目已改名或删除，保留原判分"
            continue
        if not r.get("ok"):
            continue
        grader = GRADERS.get(task.get("grader") or "")
        if not grader:
            continue
        try:
            score, reason = grader(task, r.get("text") or "")
        except Exception:
            continue
        if score != r.get("score"):
            touched += 1
        r["score"], r["reason"] = score, reason
        r["regraded"] = "用当前判分器重算"
    return touched


def start_run(channel_ids, suite_ids, repeat=None, label: str = "", resume: str | None = None) -> dict:
    global _ACTIVE
    prior = run_detail(resume) if resume else None
    if resume and not prior:
        raise ValueError("要补跑的那一批不存在")
    if prior:
        if not _run_in_scope_ok(prior):
            raise ValueError("这一批用的是已剔除的通道，补不上了；重新选模型跑一批新的")
        channel_ids = [t["id"] for t in prior.get("targets") or []] or channel_ids
        suite_ids = [s["id"] for s in prior.get("suites") or []] or suite_ids
        repeat = prior.get("repeat") or repeat
    p = plan(channel_ids, suite_ids, repeat)
    if not p["targets"] or not p["suites"]:
        raise ValueError("至少选一个模型和一套题")
    carried = list(prior.get("results") or []) if prior else []
    done_before = len(carried)
    if carried:
        _regrade(carried, p["suites"])
    if p["calls"] - done_before > MAX_CALLS:
        raise ValueError(f"预计 {p['calls'] - done_before} 次调用，超过单次上限 {MAX_CALLS}；减模型、减题或降低重复次数")
    with _RUN_LOCK:
        if _ACTIVE and _ACTIVE.get("status") == "running":
            raise ValueError("已经有一次评估在跑，等它结束再开新的")
        run_id = datetime.now(SHANGHAI).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        state = {
            "run_id": run_id,
            "label": label,
            "status": "running",
            "started_at": datetime.now(SHANGHAI).isoformat(timespec="seconds"),
            "repeat": repeat,
            "total": p["calls"],
            "done": done_before,
            "resumed_from": resume or None,
            "targets": p["targets"],
            "suites": p["suites"],
            "results": list(carried or []),
            "error": None,
        }
        _RUNS[run_id] = state
        _ACTIVE = state
    threading.Thread(target=_execute, args=(state,), daemon=True).start()
    return {"run_id": run_id, "total": p["calls"], "carried": done_before, "plan": _plan_public(p)}


def _plan_public(p: dict) -> dict:
    return {
        "calls": p["calls"],
        "max_calls": p["max_calls"],
        "targets": [{"id": t["id"], "name": t["name"], "model": t["model"]} for t in p["targets"]],
        "suites": [{"id": s["id"], "name": s["name"], "tasks": len(s["tasks"])} for s in p["suites"]],
    }


def _execute(state: dict) -> None:
    try:
        carried: dict[tuple[str, str, str], int] = {}
        for r in state.get("results") or []:
            k = (r.get("target") or "", r.get("suite") or "", r.get("task") or "")
            carried[k] = carried.get(k, 0) + 1
        for target in state["targets"]:
            for suite in state["suites"]:
                repeat = state.get("repeat") or suite.get("repeat") or 2
                for task in suite["tasks"]:
                    key = (target["id"], suite["id"], task["id"])
                    for _ in range(int(repeat)):
                        if carried.get(key, 0) > 0:
                            carried[key] -= 1
                            continue
                        row = _run_task(target, task, task["prompt"])
                        row.update({
                            "target": target["id"],
                            "suite": suite["id"],
                            "model": target["model"],
                        })
                        with _RUN_LOCK:
                            state["results"].append(row)
                            state["done"] += 1
                        _persist(state)
                        time.sleep(PAUSE_BETWEEN)
    except Exception as exc:
        state["error"] = str(exc)[:300]
    finally:
        with _RUN_LOCK:
            state["status"] = "error" if state.get("error") else "done"
            state["finished_at"] = datetime.now(SHANGHAI).isoformat(timespec="seconds")
        _persist(state)


def _persist(state: dict) -> None:
    try:
        RUN_DIR.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(RUN_DIR.parent, 0o700)
        except OSError:
            pass
        payload = _public_run(state, with_results=True)
        tmp = RUN_DIR / f".{state['run_id']}.tmp"
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, RUN_DIR / f"{state['run_id']}.json")
    except OSError:
        pass


# ── 状态与聚合 ──────────────────────────────────────────────────────────
def run_active() -> bool:
    with _RUN_LOCK:
        return bool(_ACTIVE and _ACTIVE.get("status") == "running")


def sweep_orphans() -> int:
    if not RUN_DIR.is_dir():
        return 0
    fixed = 0
    for path in RUN_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict) or data.get("status") != "running":
            continue
        data["status"] = "interrupted"
        data["error"] = data.get("error") or "进程在跑完前退出（代码重载或服务重启），已完成的部分保留"
        data["finished_at"] = data.get("finished_at") or datetime.now(SHANGHAI).isoformat(timespec="seconds")
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)
            fixed += 1
        except OSError:
            continue
    return fixed


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values)) if values else None


def summarize(results: list[dict]) -> list[dict]:
    rows: dict[str, dict] = {}
    for r in results:
        key = r["target"]
        row = rows.setdefault(key, {
            "target": key, "model": r.get("model"), "attempts": 0, "ok": 0,
            "errors": 0, "timeouts": 0, "graded": 0, "score_sum": 0.0, "passed": 0,
            "latency": [], "ttft": [], "tokens": 0,
            "credits_vals": [], "by_task": {}, "by_suite": {},
        })
        row["attempts"] += 1
        suite_id = r.get("suite") or "default"
        sr = row["by_suite"].setdefault(suite_id, {
            "attempts": 0, "ok": 0, "graded": 0, "score_sum": 0.0, "passed": 0, "latency": [], "credits": [],
        })
        sr["attempts"] += 1

        if r.get("ok"):
            row["ok"] += 1
            sr["ok"] += 1
            if r.get("elapsed_ms"):
                row["latency"].append(r["elapsed_ms"])
                sr["latency"].append(r["elapsed_ms"])
            if r.get("ttft_ms"):
                row["ttft"].append(r["ttft_ms"])
            u = r.get("usage") or {}
            row["tokens"] += int(u.get("in") or 0) + int(u.get("out") or 0)
            if u.get("credits") is not None:
                try:
                    c = float(u["credits"])
                    row["credits_vals"].append(c)
                    sr["credits"].append(c)
                except (TypeError, ValueError):
                    pass
            if r.get("score") is not None:
                sc = max(0.0, min(1.0, float(r["score"])))
                row["graded"] += 1
                row["score_sum"] += sc
                if sc >= 0.999:
                    row["passed"] += 1
                sr["graded"] += 1
                sr["score_sum"] += sc
                if sc >= 0.999:
                    sr["passed"] += 1
        else:
            row["errors"] += 1
            if r.get("kind") == "timeout":
                row["timeouts"] += 1
        row["by_task"].setdefault(r["task"], []).append(
            {"score": r.get("score"), "text": r.get("text") or ""})

    out = []
    for row in rows.values():
        stable = []
        for items in row["by_task"].values():
            if len(items) < 2:
                continue
            scores = [round(float(it["score"]), 2) for it in items if it.get("score") is not None]
            if scores:
                stable.append(1 if (max(scores) - min(scores)) <= 0.05 else 0)
                continue
            norm = {re.sub(r"\s+", " ", it["text"]).strip() for it in items if it["text"]}
            if norm:
                stable.append(1 if len(norm) == 1 else 0)

        acc = round(row["score_sum"] / row["graded"], 3) if row["graded"] else None
        credits_total = round(sum(row["credits_vals"]), 4) if row["credits_vals"] else None
        credits_avg = round(sum(row["credits_vals"]) / len(row["credits_vals"]), 4) if row["credits_vals"] else None
        credits_per_pass = (
            round(credits_total / row["score_sum"], 4)
            if (credits_total is not None and row["score_sum"] > 0.01) else None
        )
        # 透明的性价比指数：综合得分(0-100) / (均耗积分 + 0.05 基准平滑项)
        value_index = (
            round((acc * 100.0) / (credits_avg + 0.05), 1)
            if (acc is not None and credits_avg is not None) else None
        )

        suite_summary = {}
        for sid, sr in row["by_suite"].items():
            suite_summary[sid] = {
                "accuracy": round(sr["score_sum"] / sr["graded"], 3) if sr["graded"] else None,
                "passed": sr["passed"],
                "graded": sr["graded"],
                "latency_median_ms": _median(sr["latency"]),
                "credits_avg": round(sum(sr["credits"]) / len(sr["credits"]), 4) if sr["credits"] else None,
            }

        out.append({
            "target": row["target"],
            "model": row["model"],
            "attempts": row["attempts"],
            "passed": row["passed"],
            "score_sum": round(row["score_sum"], 2),
            "accuracy": acc,
            "compliance": acc,
            "stability": round(sum(stable) / len(stable), 3) if stable else None,
            "availability": round(row["ok"] / row["attempts"], 3) if row["attempts"] else None,
            "latency_median_ms": _median(row["latency"]),
            "ttft_median_ms": _median(row["ttft"]),
            "tokens": row["tokens"] or None,
            "credits_total": credits_total,
            "credits_avg": credits_avg,
            "credits_per_pass": credits_per_pass,
            "value_index": value_index,
            "is_pareto": False,
            "by_suite": suite_summary,
            "graded": row["graded"],
            "errors": row["errors"],
            "timeouts": row["timeouts"],
            "enough": row["graded"] >= MIN_SAMPLES,
        })

    # 计算性价比帕累托前沿（在样本足够的模型里，不存在既更准又更省的对手）
    pareto_pool = [r for r in out if r["enough"] and r["accuracy"] is not None and r["credits_avg"] is not None]
    for r in pareto_pool:
        dominated = any(
            other is not r
            and other["accuracy"] >= r["accuracy"] - 1e-9
            and other["credits_avg"] <= r["credits_avg"] + 1e-9
            and (other["accuracy"] > r["accuracy"] + 1e-9 or other["credits_avg"] < r["credits_avg"] - 1e-9)
            for other in pareto_pool
        )
        r["is_pareto"] = not dominated

    return sorted(out, key=lambda r: (
        -(r["accuracy"] if r["accuracy"] is not None else -1),
        (r["credits_avg"] if r["credits_avg"] is not None else 9999),
        (r["latency_median_ms"] if r["latency_median_ms"] is not None else 999999),
    ))


def _public_run(state: dict, with_results: bool = False) -> dict:
    payload = {k: state.get(k) for k in (
        "run_id", "label", "status", "started_at", "finished_at", "total", "done",
        "error", "repeat", "resumed_from",
    )}
    payload["targets"] = [{
        "id": t["id"], "name": t["name"], "model": t["model"],
        "credits_label": t.get("credits_label"), "tier": t.get("tier"),
    } for t in state["targets"]]
    payload["suites"] = [{"id": s["id"], "name": s["name"], "short": s.get("short") or s["name"][:6]}
                         for s in state["suites"]]
    payload["rows"] = summarize(state["results"])
    if with_results:
        payload["results"] = state["results"]
    return payload


def run_detail(run_id: str) -> dict | None:
    state = _RUNS.get(run_id)
    if state:
        return _public_run(state, with_results=True)
    path = RUN_DIR / f"{run_id}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        # 读盘时用最新 summarize 补齐新增字段（如 by_suite / credits_avg / is_pareto）
        if isinstance(data, dict) and data.get("results"):
            data["rows"] = summarize(data["results"])
        return data
    except (OSError, json.JSONDecodeError):
        return None


def _run_in_scope_ok(data: dict) -> bool:
    """这批用的通道是否还在评估范围内。"""
    ids = {r.get("target") for r in (data.get("results") or []) if r.get("target")}
    if not ids:
        ids = {t.get("id") for t in (data.get("targets") or [])
               if isinstance(t, dict) and t.get("id")}
    allowed = _valid_target_ids()
    return bool(ids) and all(i in allowed or i.startswith("codebuddy:") for i in ids)


def load_runs(limit: int = 50) -> list[dict]:
    out = []
    if not RUN_DIR.is_dir():
        return out
    for path in sorted(RUN_DIR.glob("*.json"), reverse=True)[:limit]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        out.append({
            "run_id": data.get("run_id") or path.stem,
            "label": data.get("label") or "",
            "status": data.get("status") or "done",
            "started_at": data.get("started_at"),
            "finished_at": data.get("finished_at"),
            "total": data.get("total"),
            "done": data.get("done"),
            "rows": data.get("rows") or [],
            "targets": data.get("targets") or [],
            "suites": data.get("suites") or [],
            "in_scope": _run_in_scope_ok(data),
        })
    return out


def build_payload() -> dict:
    running = None
    with _RUN_LOCK:
        if _ACTIVE and _ACTIVE.get("status") == "running":
            running = {"run_id": _ACTIVE["run_id"], "done": _ACTIVE["done"],
                       "total": _ACTIVE["total"]}
    all_runs = load_runs()
    # 优先展示包含新版多模型（codebuddy:*）的批次；老批次若只测了旧通道则归档
    runs = [r for r in all_runs if r.get("in_scope")][:12]
    latest = None
    if runs:
        latest = run_detail(runs[0]["run_id"])
    return {
        "ok": True,
        "generated_at": datetime.now(SHANGHAI).isoformat(timespec="seconds"),
        "min_samples": MIN_SAMPLES,
        "max_calls": MAX_CALLS,
        "balance": _workbuddy_balance(),
        "archived_runs": len(all_runs) - len([r for r in all_runs if r.get("in_scope")]),
        "suites": [{
            "id": s["id"],
            "name": s["name"],
            "short": s.get("short") or s["name"][:6],
            "dimension": s.get("dimension") or s.get("short") or "",
            "difficulty": s.get("difficulty") or "中",
            "why": s.get("why") or "",
            "repeat": s.get("repeat") or 2,
            "tasks": [{
                "id": t["id"],
                "title": t.get("title") or t["id"],
                "difficulty": t.get("difficulty") or "中",
                "grader": t.get("grader") or "",
                "rules": _task_rules_summary(t),
                "prompt": (t.get("prompt") or "")[:420],
            } for t in s["tasks"]],
        } for s in load_suites()],
        "targets": targets(),
        "runs": runs,
        "latest": latest,
        "running": running,
    }


try:
    sweep_orphans()
except Exception:
    pass
