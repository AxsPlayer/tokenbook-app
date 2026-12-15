#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模型调用方式 Skills 中心：生成标准 SKILL.md、打包下载、本机连通性与实测。

约束：
- 零第三方依赖（仅 Python 标准库）。
- 所有调用方式严格直连官方 CLI / 官方 API / 云 MCP / 本机 MLX，不经过任何本地代理。
- 本地测试只允许白名单 slug，绝不拼接或执行任意用户命令。
"""
from __future__ import annotations

import io
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from data_path import config_file


def _home_bin(name: str) -> str:
    return str(Path.home() / ".local" / "bin" / name)

# 直连进程只接收运行所需的变量，避免继承本机网关配置。
_DIRECT_ENV = frozenset({
    "HOME", "PATH", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE",
    "TERM", "TMPDIR", "TMP", "TEMP", "TZ", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "CURL_CA_BUNDLE", "GOOGLE_APPLICATION_CREDENTIALS",
    "SYSTEMROOT", "APPDATA", "LOCALAPPDATA", "USERPROFILE", "PATHEXT",
})


def _direct_key(name: str) -> bool:
    return name.upper() in _DIRECT_ENV or name in {spec.get("env_var") for spec in SKILLS_SPEC} or name in {
        "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY", "FISH_API_KEY", "OPENROUTER_API_KEY",
        "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_CLOUD_PROJECT",
    }

SHANGHAI = timezone(timedelta(hours=8))
TEXT_TEST_PROMPT = "天空为什么是蓝的？请用20字以内回答。"
OFFICIAL_AGY_PATH = "official-agy"
OFFICIAL_AGY_PATH_LABEL = "官方 agy 直连"

SKILLS_SPEC = [
    # ── 一、官方 CLI（直连官方账号 / 订阅池） ──
    {
        "id": "devin-cli",
        "name": "Devin CLI",
        "category": "官方 CLI",
        "protocol": "CLI",
        "billing_id": "devin-pro",
        "provider_match": ["Devin"],
        "capabilities": ["文本大模型"],
        "models_fallback": ["Claude Opus 5.5 Max", "Claude Opus 5.5 Medium", "Claude Sonnet 5.5 Medium", "SWE-2.1 Medium", "Adaptive"],
        "binary_candidates": [_home_bin("devin"), "devin"],
        "auth_hint": "需先运行官方 `devin auth` 登录（Devin Max 订阅周池）",
        "invoke_cmd": 'devin --respect-workspace-trust false -p "你的任务提示词" --model claude-opus-5-5-max',
        "list_cmd": "devin models",
        "test_kind": "cli_chat",
        "test_method": "真实问答",
        "live_args": ["--respect-workspace-trust", "false", "-p", TEXT_TEST_PROMPT],
        "supports_live": True,
        "summary": "官方 Devin CLI 直连 Devin Max 订阅周额度池，覆盖 Claude Opus/Sonnet 5.5 与 SWE-2.1 等 42 个模型族。",
        "notes": [
            "使用 `--respect-workspace-trust false -p` 非交互单轮输出，适合脚本与 Agent Skill 调用。",
            "套餐内周额度用完前不扣按需钱包；直连官方，不经本地代理。",
        ],
    },
    {
        "id": "antigravity-cli",
        "name": "Google Antigravity CLI (agy)",
        "category": "官方 CLI",
        "retired": True,   # 已停用：不再探测登录态，也不再尝试登录（官方直连地区不合格，放弃）
        "retired_reason": "直连问答被 Google 按地区拒绝（Eligibility check failed）。额度不走这条：仍由 agy statusLine 每轮正常采集。",
        "retired_short": "地区限制：直连不通，额度照采",
        "protocol": "CLI",
        "billing_id": "antigravity",
        "provider_match": ["Google Antigravity"],
        "capabilities": ["文本大模型"],
        "models_fallback": ["Gemini 4 Neon", "Gemini 3.1 Pro", "Claude / GPT 第三方池"],
        "binary_candidates": [_home_bin("agy"), "agy"],
        "auth_hint": "先用官方 `agy`（或 `~/.local/bin/agy`）完成 Google AI Pro OAuth 登录。官方直连可能因地区或资格检查失败；中间层测通不等于官方直连已通。",
        "invoke_cmd": 'agy -p "你的任务提示词" --print-timeout 60s',
        "list_cmd": "agy --help",
        "test_kind": "cli_chat",
        "test_method": "真实问答",
        "live_args": ["-p", TEXT_TEST_PROMPT, "--print-timeout", "25s"],
        "supports_live": True,
        "summary": "官方 Antigravity CLI 直连 Google AI Pro 独立 5 小时 / 每周配额池。",
        "notes": [
            "务必调用本机 `~/.local/bin/agy`（或 PATH 里的 `agy`）。",
            "连通测试只看官方直连：地区不合格就如实记为未通，不拿任何中间层的成功冒充直连已通。",
        ],
    },
    {
        "id": "codex-cli",
        "name": "OpenAI Codex CLI",
        "category": "官方 CLI",
        "protocol": "CLI",
        "billing_id": "openai-pending",
        "provider_match": ["OpenAI", "Codex"],
        "capabilities": ["文本大模型"],
        "models_fallback": ["GPT-5 / Codex 系列"],
        "binary_candidates": [
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
            "codex",
        ],
        "auth_hint": "复用 ChatGPT.app 官方登录态（codex login status）",
        "invoke_cmd": '/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex exec --skip-git-repo-check "你的任务提示词"',
        "list_cmd": "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex login status",
        "test_kind": "cli_chat",
        "test_method": "真实问答",
        "live_args": ["exec", "--skip-git-repo-check", TEXT_TEST_PROMPT],
        "supports_live": True,
        "summary": "ChatGPT.app 附带的官方 Codex CLI，直连 OpenAI 30 天滚动额度，不经由任何第三方中转。",
        "notes": [
            "非交互调用使用 `codex exec --skip-git-repo-check \"...\"`，可用 `-m <model>` 指定模型。",
            "若登录失效，运行 `codex login` 重新走官方浏览器 OAuth。",
        ],
    },
    {
        "id": "cursor-agent-cli",
        "name": "Cursor Agent / Grok Bot CLI",
        "category": "官方 CLI",
        "protocol": "CLI",
        "billing_id": "grok-bot-ultra",
        "provider_match": ["Cursor", "Grok Bot"],
        "capabilities": ["文本大模型"],
        "models_fallback": ["Grok / Claude / GPT（按 Cursor Ultra 账号可用列表）"],
        "binary_candidates": [_home_bin("cursor-agent"), "cursor-agent"],
        "auth_hint": "复用官方 Cursor 账号登录态（cursor-agent status）；使用 Grok 模型走套餐内周池",
        "invoke_cmd": 'cursor-agent -p "你的任务提示词" --model cursor-grok-4.5-low-fast --output-format text --trust',
        "list_cmd": "cursor-agent models",
        "test_kind": "cli_chat",
        "test_method": "真实问答(Grok)",
        "live_args": ["-p", TEXT_TEST_PROMPT, "--model", "cursor-grok-4.5-low-fast", "--output-format", "text", "--trust"],
        "supports_live": True,
        "summary": "官方 cursor-agent CLI 直连 Grok Bot Ultra 套餐内周池（用 Grok 模型不扣额外消费额度）。",
        "notes": [
            "使用 `cursor-grok-4.5-low-fast` / `grok-4.7-low-fast` 走套餐内周池，不触发月度额外消费上限。",
            "先用 `cursor-agent models` 查看当前账号精确模型 ID。",
        ],
    },
    {
        "id": "codebuddy-cli",
        "name": "CodeBuddy / WorkBuddy CLI",
        "category": "官方 CLI",
        "protocol": "CLI",
        "billing_id": "workbuddy",
        "provider_match": ["WorkBuddy", "CodeBuddy"],
        "capabilities": ["文本大模型"],
        "models_fallback": ["WorkBuddy 个人积分池内大模型"],
        "binary_candidates": [_home_bin("codebuddy"), "codebuddy"],
        "auth_hint": "需在终端执行一次 codebuddy 并运行 /login 登录个人账号",
        "invoke_cmd": 'codebuddy -p "你的任务提示词" --output-format text',
        "list_cmd": "codebuddy --version",
        "test_kind": "cli_chat",
        "test_method": "真实问答",
        "live_args": ["-p", TEXT_TEST_PROMPT, "--output-format", "text"],
        "supports_live": True,
        "summary": "官方 CodeBuddy CLI 直连 WorkBuddy 个人积分池（当前 8,468+ 积分），支持管道与 JSON 输出。",
        "notes": [
            "使用 `-p / --print` 即可无交互执行并返回结果。",
            "若提示 Authentication required，在终端打开 `codebuddy` 运行 `/login` 即可。",
        ],
    },
    {
        "id": "claude-code-cli",
        "name": "Claude Code CLI",
        "category": "官方 CLI",
        "retired": True,   # 已停用：不再探测登录态，也不再尝试登录（没有官方 Claude 账号，不再折腾）
        "retired_reason": "没有官方 Claude 账号；不走订阅额度，要调只能自配 ANTHROPIC_API_KEY。",
        "retired_short": "无官方账号，需自配 Key",
        "protocol": "CLI",
        "billing_id": None,
        "provider_match": ["Claude Code", "Anthropic"],
        "capabilities": ["文本大模型"],
        "models_fallback": ["Claude Sonnet / Opus（需官方 Claude 账号或 ANTHROPIC_API_KEY）"],
        "binary_candidates": [_home_bin("claude"), "claude"],
        "auth_hint": "需官方 Claude 账号登录（claude /login）或配置 ANTHROPIC_API_KEY",
        "invoke_cmd": 'claude -p "你的任务提示词" --output-format text',
        "list_cmd": "claude --version",
        "test_kind": "cli_chat",
        "test_method": "真实问答",
        "live_args": ["-p", TEXT_TEST_PROMPT, "--output-format", "text"],
        "supports_live": True,
        "summary": "Anthropic 官方 Claude Code CLI，支持无交互 `-p` 与 `--model` 切换。",
        "notes": [
            "若未登录 Anthropic 官方账号，执行 `claude` 并运行 `/login` 即可。",
        ],
    },
    {
        "id": "deepseek-harness-cli",
        "name": "DeepSeek Harness CLI (dsh)",
        "category": "官方 CLI",
        "protocol": "CLI",
        "billing_id": "deepseek-api",
        "provider_match": ["DeepSeek 官方"],
        "capabilities": ["文本大模型"],
        "models_fallback": ["DeepSeek V4.1 Flash"],
        "binary_candidates": [_home_bin("dsh"), "dsh"],
        "auth_hint": "使用 DeepSeek Harness 官方配置（注意清理 ~/.dsh/.env 里遗留的本地代理变量）",
        "invoke_cmd": 'dsh headless "你的任务提示词"',
        "list_cmd": "dsh --version",
        "test_kind": "cli_chat",
        "test_method": "真实问答",
        "live_args": ["headless", TEXT_TEST_PROMPT],
        "supports_live": True,
        "summary": "DeepSeek 官方 Harness CLI，支持 `dsh headless` 单次任务执行。",
        "notes": [
            "若要完全脱离旧中转，请检查 `~/.dsh/.env` 确保只保留官方 DeepSeek 凭证。",
        ],
    },
    {
        "id": "jimeng-novel-cli",
        "name": "即梦短剧 CLI (jimeng-novel)",
        "category": "官方 CLI",
        "protocol": "CLI",
        "billing_id": "jimeng-vip",
        "provider_match": ["即梦短剧 CLI"],
        "capabilities": ["生图", "视频", "语音合成"],
        "models_fallback": ["Seedance 2.5 Flash", "Seedream 5.0 Flash", "Qwen TTS"],
        "binary_candidates": [_home_bin("jimeng-novel"), "jimeng-novel"],
        "auth_hint": "登录即梦账号后，共享即梦 maestro VIP 积分池",
        "invoke_cmd": "jimeng-novel node create --key demo/s01 --type image --model seedream_5.0_flash --prompt '画面描述'",
        "list_cmd": "jimeng-novel model list --type image -j",
        "test_kind": "cli_models",
        "test_method": "远端模型库查询",
        "live_args": ["model", "list", "--type", "image", "-j"],
        "supports_live": False,
        "summary": "即梦短剧画布官方 CLI，覆盖 Seedream 5.0 Flash 生图、Seedance 2.5 Flash 视频与 Qwen TTS 语音。",
        "notes": [
            "连通性通过远端拉取生图模型列表验证登录态与在线接口（零积分消耗），不空烧生图额度。",
            "正式生成前可先运行 `jimeng-novel credit estimate` 核对积分。",
        ],
    },
    {
        "id": "dreamina-canvas-cli",
        "name": "即梦画布 CLI (dreamina-canvas)",
        "category": "官方 CLI",
        "protocol": "CLI",
        "billing_id": "jimeng-vip",
        "provider_match": ["即梦画布 CLI"],
        "capabilities": ["生图", "视频", "语音合成"],
        "models_fallback": ["即梦画布全系生图 / 视频 / 音色模型"],
        "binary_candidates": [_home_bin("dreamina-canvas"), "dreamina-canvas"],
        "auth_hint": "先执行 `dreamina-canvas auth login`（或用 `dreamina-canvas auth status` 确认登录）",
        "invoke_cmd": "dreamina-canvas model list --type image --format json --non-interactive",
        "list_cmd": "dreamina-canvas auth status",
        "test_kind": "cli_models",
        "test_method": "远端模型库查询",
        "live_args": ["model", "list", "--type", "image", "--format", "json", "--non-interactive"],
        "supports_live": False,
        "summary": "即梦画布官方 CLI，支持 typed 画布节点、工作流报价与运行、音色查询。",
        "notes": [
            "连通性通过远端实时拉取画布生图模型清单验证云端会话（零积分消耗）。",
            "与 jimeng-novel 共用即梦 maestro VIP 积分池。",
        ],
    },
    # ── 二、直连 HTTP API（按量计费） ──
    {
        "id": "openrouter-api",
        "name": "OpenRouter 直连 API",
        "category": "直连 API",
        "protocol": "HTTP API (OpenAI 兼容)",
        "billing_id": "openrouter",
        "provider_match": ["OpenRouter"],
        "capabilities": ["文本大模型", "视觉理解"],
        "models_fallback": ["anthropic/claude-sonnet-4", "openai/gpt-5", "google/gemini-2.5-pro", "deepseek/deepseek-chat"],
        "env_var": "OPENROUTER_API_KEY",
        "endpoint": "https://openrouter.ai/api/v1/chat/completions",
        "probe_url": "https://openrouter.ai/api/v1/auth/key",
        "test_kind": "api_chat",
        "test_method": "真实问答",
        "test_model": "openai/gpt-4o-mini",
        "auth_hint": "在 ~/.config/tokenbook/api-keys.env 配置 OPENROUTER_API_KEY",
        "invoke_cmd": (
            'curl -s https://openrouter.ai/api/v1/chat/completions \\\n'
            '  -H "Authorization: Bearer $OPENROUTER_API_KEY" \\\n'
            '  -H "Content-Type: application/json" \\\n'
            '  -d \'{"model":"openai/gpt-4o-mini","messages":[{"role":"user","content":"天空为什么是蓝的？"}]}\''
        ),
        "supports_live": True,
        "summary": "OpenRouter 官方按量 API（OpenAI 协议兼容），一个 Key 稳定直连全球主流模型，无封号风险。",
        "notes": [
            "测试直接向 `openai/gpt-4o-mini` 发送极短问答（max_tokens=48，单次约 $0.00002），验证真实推理连通。",
        ],
    },
    {
        "id": "deepseek-api",
        "name": "DeepSeek 官方 API",
        "category": "直连 API",
        "protocol": "HTTP API (OpenAI 兼容)",
        "billing_id": "deepseek-api",
        "provider_match": ["DeepSeek 官方"],
        "capabilities": ["文本大模型"],
        "models_fallback": ["deepseek-chat", "deepseek-reasoner"],
        "env_var": "DEEPSEEK_API_KEY",
        "endpoint": "https://api.deepseek.com/chat/completions",
        "probe_url": "https://api.deepseek.com/models",
        "test_kind": "api_chat",
        "test_method": "真实问答",
        "test_model": "deepseek-chat",
        "auth_hint": "在 ~/.config/tokenbook/api-keys.env 配置 DEEPSEEK_API_KEY",
        "invoke_cmd": (
            'curl -s https://api.deepseek.com/chat/completions \\\n'
            '  -H "Authorization: Bearer $DEEPSEEK_API_KEY" \\\n'
            '  -H "Content-Type: application/json" \\\n'
            '  -d \'{"model":"deepseek-chat","messages":[{"role":"user","content":"天空为什么是蓝的？"}]}\''
        ),
        "supports_live": True,
        "summary": "DeepSeek 官方直连 API（OpenAI 兼容），国内直连低延迟，充值余额永不过期。",
        "notes": [
            "测试直接向 `deepseek-chat` 发送极短问答（max_tokens=48），验证真实推理连通与延时。",
        ],
    },
    {
        "id": "fish-audio-api",
        "name": "Fish Audio TTS API",
        "category": "直连 API",
        "protocol": "HTTP REST API",
        "billing_id": "fish-audio",
        "provider_match": ["Fish Audio"],
        "capabilities": ["语音合成"],
        "models_fallback": ["s2.1-pro-free", "Fish Speech / S1 TTS"],
        "env_var": "FISH_API_KEY",
        "endpoint": "https://api.fish.audio/v1/tts",
        "probe_url": "https://api.fish.audio/model?page_size=1",
        "test_kind": "api_tts",
        "test_method": "真实语音合成(免费)",
        "test_model": "s2.1-pro-free",
        "auth_hint": "在 ~/.config/tokenbook/api-keys.env 配置 FISH_API_KEY",
        "invoke_cmd": (
            'curl -s https://api.fish.audio/v1/tts \\\n'
            '  -H "Authorization: Bearer $FISH_API_KEY" \\\n'
            '  -H "Content-Type: application/json" \\\n'
            '  -H "model: s2.1-pro-free" \\\n'
            '  -d \'{"text":"你好","format":"mp3"}\' --output out.mp3'
        ),
        "supports_live": True,
        "summary": "Fish Audio 官方语音合成 API，支持免费模型 `s2.1-pro-free` 与付费高质量音色。",
        "notes": [
            "测试调用免费模型 `s2.1-pro-free` 真实合成 2 字 MP3 音频并校验音频字节流（零费用）。",
        ],
    },
    # ── 三、云 MCP 与本机开源 ──
    {
        "id": "libtv-mcp",
        "name": "LibTV 云 MCP",
        "category": "云 MCP",
        "protocol": "MCP",
        "billing_id": "libtv-vip",
        "provider_match": ["LibTV"],
        "capabilities": ["生图", "视频", "音乐", "语音合成"],
        "models_fallback": ["Mureka V9", "Seedance 2.5", "Seedream 5.5", "ElevenMusic V3", "Seed Audio 1.0"],
        "mcp_keywords": ["libtv", "liblib"],
        "endpoint": "https://mcp.liblib.tv/mcp",
        "probe_url": "https://mcp.liblib.tv/.well-known/oauth-protected-resource",
        "test_kind": "mcp_probe",
        "test_method": "Remote MCP 端点探测",
        "auth_hint": "官方 Remote MCP（https://mcp.liblib.tv/mcp）。请在所用客户端中添加并 Trust 该连接器，再完成 OAuth 授权",
        "invoke_cmd": "claude mcp add --transport http libtv https://mcp.liblib.tv/mcp",
        "supports_live": False,
        "summary": "LibTV 官方 HTTP Remote MCP，走 OAuth 一键授权，覆盖画布/生图/视频/音乐/剪辑全工具链。",
        "notes": [
            "官方接入页：https://www.liblib.tv/plugin ，不发静态 API Key，客户端按 OAuth 完成授权。",
            "CodeBuddy / WorkBuddy：在连接器管理页右上角自定义连接器中 Trust `libtv` 并授权即可。",
            "Codex CLI：`codex plugin marketplace add https://github.com/liblib-ai/marketplace.git --ref main && codex plugin add libtv@libtv`。",
        ],
    },
    {
        "id": "local-mlx",
        "name": "本机 MLX 推理",
        "category": "本地开源",
        "protocol": "本地 CLI / HTTP API",
        "billing_id": "local-mlx",
        "provider_match": ["本地 MLX"],
        "capabilities": ["文本大模型", "生图", "语音合成", "语音识别", "音乐"],
        "models_fallback": ["Qwen3-ASR-1.7B-8bit", "Qwen-Image 2.1 Q4", "Fish Audio Drama 3 3bit", "Higgs Audio v3 TTS 4B"],
        "binary_candidates": [_home_bin("mlx-serve"), "mlx-serve"],
        "endpoint": "http://127.0.0.1:11234/v1/models",
        "test_kind": "local_http",
        "test_method": "临时启停服务实测",
        "auth_hint": "纯本地 Apple Silicon 离线运行，无需 API Key（测试时自动临时启动验证后立即关闭）",
        "invoke_cmd": "mlx-serve serve --host 127.0.0.1 --port 11234",
        "list_cmd": "mlx-serve list",
        "supports_live": False,
        "summary": "本机 Apple Silicon 离线推理栈（mlx-serve / mflux-generate / mlx_audio.*），零费用、零封号风险。",
        "notes": [
            "点击连通性测试会自动临时拉起 `mlx-serve` 校验本地 `/v1/models` 权重挂载，测完立刻关闭释放资源。",
        ],
    },
]

SPEC_BY_ID = {s["id"]: s for s in SKILLS_SPEC}
# 已停用的直连渠道：体检不探、手动也不测，彻底不再尝试登录这两个。
RETIRED_CHANNEL_IDS = {s["id"] for s in SKILLS_SPEC if s.get("retired")}


def _resolve_bin(candidates: list[str] | None) -> str | None:
    for c in candidates or []:
        if os.path.isabs(c):
            if os.path.isfile(c) and os.access(c, os.X_OK):
                return c
        else:
            found = shutil.which(c)
            if found:
                return found
    return None


LOCAL_KEYS_FILE = config_file("api-keys.env")
TEST_HISTORY_FILE = config_file("skill-tests.json")
_HISTORY_LOCK = threading.Lock()


def load_test_history() -> dict[str, dict]:
    """读取上次本地连通性测试结果（按 skill id 索引）。"""
    if not TEST_HISTORY_FILE.is_file():
        return {}
    try:
        data = json.loads(TEST_HISTORY_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("results"), dict):
            return data["results"]
    except (OSError, json.JSONDecodeError):
        return {}
    return {}


def _save_test_result(slug: str, result: dict) -> dict:
    now = datetime.now(SHANGHAI)
    record = {
        "ok": bool(result.get("ok")),
        "id": slug,
        "mode": result.get("mode") or "probe",
        "test_method": result.get("test_method") or "",
        "command": result.get("command") or "",
        "elapsed_ms": result.get("elapsed_ms"),
        "summary": result.get("summary") or "",
        "output": str(result.get("output") or "")[:600],
        "tested_at": now.isoformat(timespec="seconds"),
        "tested_at_label": now.strftime("%Y-%m-%d %H:%M:%S"),
    }
    for key in ("test_path", "test_path_label", "model"):
        if result.get(key):
            record[key] = result[key]
    with _HISTORY_LOCK:
        results = load_test_history()
        results[slug] = record
        payload = {
            "updated_at": record["tested_at"],
            "updated_at_label": record["tested_at_label"],
            "results": results,
        }
        try:
            TEST_HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = TEST_HISTORY_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, TEST_HISTORY_FILE)
        except OSError:
            pass
    return record


def _load_local_api_keys() -> dict[str, str]:
    """从本机私有文件读取 API Key（供 launchd 托管的 server.py 与终端共享，权限 600，绝不入库）。"""
    out: dict[str, str] = {}
    if not LOCAL_KEYS_FILE.is_file():
        return out
    try:
        for raw in LOCAL_KEYS_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            k, _, v = line.partition("=")
            k = k.strip()
            v = v.strip()
            if not k or not _direct_key(k):
                continue
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                v = v[1:-1]
            if v:
                out[k] = v
    except OSError:
        return {}
    return out


def _clean_env() -> dict[str, str]:
    """构造干净的直连环境：剔除本机遗留的网关变量，合并本机私有密钥文件，补齐 PATH 与系统代理。"""
    env = _load_local_api_keys()
    for k, v in os.environ.items():
        if _direct_key(k):
            env[k] = v
    extra_path = f"{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/local/bin"
    env["PATH"] = f"{extra_path}:{env.get('PATH', '/usr/bin:/bin')}"
    # 若缺少代理变量，从 macOS scutil 补齐（便于直连 Google/OpenAI/Anthropic）
    if not any(env.get(k) for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy")):
        try:
            out = subprocess.run(["scutil", "--proxy"], capture_output=True, text=True, timeout=3).stdout
            kv = {}
            for line in out.splitlines():
                if ":" in line:
                    k, _, v = line.partition(":")
                    kv[k.strip()] = v.strip()
            if kv.get("HTTPEnable") == "1" and kv.get("HTTPProxy") and kv.get("HTTPPort"):
                u = f"http://{kv['HTTPProxy']}:{kv['HTTPPort']}"
                env["HTTP_PROXY"] = env["http_proxy"] = u
            if kv.get("HTTPSEnable") == "1" and kv.get("HTTPSProxy") and kv.get("HTTPSPort"):
                u = f"http://{kv['HTTPSProxy']}:{kv['HTTPSPort']}"
                env["HTTPS_PROXY"] = env["https_proxy"] = u
        except Exception:
            pass
    return env


def _models_for_spec(spec: dict, canonical: dict | None) -> list[dict]:
    providers = set(spec.get("provider_match") or [])
    found = []
    if canonical and providers:
        for m in canonical.get("models", []):
            for o in m.get("offerings", []):
                if o.get("provider") in providers:
                    found.append(
                        {
                            "name": m.get("name"),
                            "model_id": o.get("model_id"),
                            "status": o.get("status"),
                            "capabilities": m.get("capabilities") or [],
                        }
                    )
    if found:
        return found
    return [{"name": n, "model_id": None, "status": "参考型号", "capabilities": spec.get("capabilities", [])} for n in spec.get("models_fallback", [])]


def _billing_summary(spec: dict, billing: dict | None) -> dict | None:
    bid = spec.get("billing_id")
    if not bid or not billing:
        return None
    row = next((x for x in billing.get("items", []) if x.get("id") == bid), None)
    if not row:
        return None
    bal = row.get("balance") or {}
    return {
        "id": bid,
        "name": row.get("name"),
        "plan": row.get("plan"),
        "status": bal.get("status"),
        "value": bal.get("value"),
        "unit": bal.get("unit"),
    }


def _check_mcp_configured(keywords: list[str]) -> tuple[bool, str]:
    p = Path.home() / ".workbuddy" / "mcp.json"
    if not p.is_file():
        return False, "未找到 ~/.workbuddy/mcp.json（请确认宿主客户端连接器状态）"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        servers = list((data.get("mcpServers") or {}).keys())
        matched = [s for s in servers if any(k in s.lower() for k in keywords)]
        if matched:
            return True, f"已在 ~/.workbuddy/mcp.json 发现 MCP：{', '.join(matched)}"
        return False, f"~/.workbuddy/mcp.json 中未见含 {'/'.join(keywords)} 的条目（如通过内置连接器授权，请直接在对话内调用）"
    except Exception as exc:
        return False, f"读取 mcp.json 失败：{exc}"


def render_skill_md(spec: dict, models: list[dict], bill: dict | None, resolved_bin: str | None) -> str:
    caps = "、".join(spec.get("capabilities") or [])
    desc = f"{spec['name']} 直连调用技能（{spec['protocol']}，覆盖：{caps}）。不经过本地代理，直连官方通道。"
    lines = [
        "---",
        f"name: {spec['id']}",
        f"description: {desc}",
        "---",
        "",
        f"# {spec['name']} 调用指南",
        "",
        f"> **接入方式**：{spec['category']} · `{spec['protocol']}`（直连官方）",
        f"> **适用能力**：{caps}",
        "",
        "## 简介",
        spec["summary"],
        "",
    ]
    if bill:
        val_txt = (
            f"{bill['value']} {bill['unit'] or ''}".strip()
            if bill.get("status") == "已核验" and bill.get("value") is not None
            else str(bill.get("status") or "未核验")
        )
        lines += [
            "## 关联账户与当前额度",
            f"- 账户：{bill['name']}（`{bill['id']}`）",
            f"- 套餐：{bill.get('plan') or '—'}",
            f"- 当前余额：{val_txt}",
            "",
        ]
    lines.append("## 覆盖模型")
    for m in models:
        mid = f" (`{m['model_id']}`)" if m.get("model_id") else ""
        st = f" · {m['status']}" if m.get("status") else ""
        lines.append(f"- **{m['name']}**{mid}{st}")
    lines.append("")

    lines.append("## 前置条件与认证")
    if spec.get("binary_candidates"):
        lines.append(f"- 本机命令路径：`{resolved_bin or spec['binary_candidates'][0]}`")
    if spec.get("env_var"):
        lines.append(f"- 环境变量：`{spec['env_var']}`")
        lines.append(f"- 请求端点：`{spec.get('endpoint')}`")
    lines.append(f"- 认证说明：{spec['auth_hint']}")
    lines.append("")

    lines += [
        "## 标准调用方式",
        "```bash",
        spec["invoke_cmd"],
        "```",
        "",
    ]
    if spec.get("list_cmd"):
        lines += [
            "## 连通性与状态自检（零消耗）",
            "```bash",
            spec["list_cmd"],
            "```",
            "",
        ]
    elif spec.get("probe_url") and spec.get("env_var"):
        lines += [
            "## 连通性与鉴权自检（零消耗）",
            "```bash",
            f'curl -fsS "{spec["probe_url"]}" -H "Authorization: Bearer ${spec["env_var"]}"',
            "```",
            "",
        ]
    if spec.get("notes"):
        lines.append("## 注意事项")
        for n in spec["notes"]:
            lines.append(f"- {n}")
        lines.append("")
    return "\n".join(lines)


def build_skills_payload(billing: dict | None = None, canonical: dict | None = None) -> dict:
    items = []
    ready_count = 0
    passed_count = 0
    failed_count = 0
    latest_tested_at = None
    latest_tested_label = None
    local_keys = _load_local_api_keys()
    history = load_test_history()
    for spec in SKILLS_SPEC:
        models = _models_for_spec(spec, canonical)
        bill = _billing_summary(spec, billing)
        resolved_bin = _resolve_bin(spec.get("binary_candidates"))
        env_var = spec.get("env_var")
        env_set = bool(env_var and (os.environ.get(env_var) or local_keys.get(env_var)))

        if spec["protocol"] == "CLI" or spec["id"] == "local-mlx":
            ready = bool(resolved_bin)
            ready_label = "本机 CLI 已就绪" if ready else "未找到本机 CLI"
        elif env_var:
            ready = env_set
            ready_label = f"已配置 ${env_var}" if ready else f"待配置 ${env_var}"
        elif spec["protocol"] == "MCP":
            ok_mcp, mcp_note = _check_mcp_configured(spec.get("mcp_keywords") or [])
            ready = ok_mcp
            ready_label = "MCP 已配置" if ok_mcp else "宿主连接器托管"
        else:
            ready = False
            ready_label = "待确认"

        if spec.get("retired"):
            ready = False
            ready_label = "已停用（不再探测登录态、不再登录）"

        if ready:
            ready_count += 1

        last_test = history.get(spec["id"])
        if isinstance(last_test, dict):
            if last_test.get("ok"):
                passed_count += 1
            else:
                failed_count += 1
            t_at = last_test.get("tested_at")
            if t_at and (latest_tested_at is None or str(t_at) > str(latest_tested_at)):
                latest_tested_at = t_at
                latest_tested_label = last_test.get("tested_at_label")

        skill_md = render_skill_md(spec, models, bill, resolved_bin)
        items.append(
            {
                "id": spec["id"],
                "name": spec["name"],
                "category": spec["category"],
                "protocol": spec["protocol"],
                "capabilities": spec.get("capabilities") or [],
                "summary": spec["summary"],
                "auth_hint": spec["auth_hint"],
                "invoke_cmd": spec["invoke_cmd"],
                "list_cmd": spec.get("list_cmd"),
                "endpoint": spec.get("endpoint"),
                "env_var": env_var,
                "env_set": env_set,
                "binary_path": resolved_bin,
                "ready": ready,
                "ready_label": ready_label,
                "retired": bool(spec.get("retired")),
                "retired_reason": spec.get("retired_reason") or "",
                "retired_short": spec.get("retired_short") or "",
                "supports_live": bool(spec.get("supports_live")),
                "test_method": spec.get("test_method") or "连通性测试",
                "models": models,
                "billing": bill,
                "notes": spec.get("notes") or [],
                "skill_md": skill_md,
                "download_url": f"/api/skills/{spec['id']}/download",
                "last_test": last_test,
            }
        )
    return {
        "ok": True,
        "generated_at": datetime.now(SHANGHAI).isoformat(timespec="seconds"),
        "total": len(items),
        "ready_count": ready_count,
        "passed_count": passed_count,
        "failed_count": failed_count,
        "untested_count": len(items) - passed_count - failed_count,
        "last_tested_at": latest_tested_at,
        "last_tested_at_label": latest_tested_label,
        "bundle_url": "/api/skills/bundle.zip",
        "items": items,
    }


def build_skill_md_bytes(slug: str, billing: dict | None = None, canonical: dict | None = None) -> tuple[str, bytes] | None:
    spec = SPEC_BY_ID.get(slug)
    if not spec:
        return None
    models = _models_for_spec(spec, canonical)
    bill = _billing_summary(spec, billing)
    resolved_bin = _resolve_bin(spec.get("binary_candidates"))
    md = render_skill_md(spec, models, bill, resolved_bin)
    return f"{slug}-SKILL.md", md.encode("utf-8")


def build_skills_bundle_zip(billing: dict | None = None, canonical: dict | None = None) -> bytes:
    payload = build_skills_payload(billing, canonical)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        readme = (
            "# Tokenbook · 直连调用 Skills 包\n\n"
            f"生成时间：{payload['generated_at']}\n"
            f"共 {payload['total']} 个直连 Skill（全部绕开本地代理）。\n\n"
            "## 安装方法\n"
            "将解压后的子目录复制到 `~/.workbuddy/skills/` 或 `~/.claude/skills/` 即可在任意会话中复用。\n"
        )
        zf.writestr("README.md", readme)
        for item in payload["items"]:
            zf.writestr(f"{item['id']}/SKILL.md", item["skill_md"])
    return buf.getvalue()


def test_skill(slug: str, mode: str = "probe", persist: bool = True) -> dict:
    """在本地安全测试指定 Skill 是否能调通，并默认将结果与时间戳持久化落盘。

    mode:
      - probe: 零消耗连通性 / 登录态 / 鉴权检查（默认）
      - live : 对支持 headless 的 CLI 发起最小单轮真实调用（"Reply with exactly: OK"）
    """
    if slug in RETIRED_CHANNEL_IDS:
        now = datetime.now(SHANGHAI)
        return {
            "slug": slug,
            "ok": False,
            "summary": "该渠道已停用：不再探测登录态，也不再尝试登录",
            "tested_at": now.isoformat(timespec="seconds"),
            "tested_at_label": now.strftime("%Y-%m-%d %H:%M:%S"),
        }
    res = _execute_skill_test(slug, mode)
    if persist and slug in SPEC_BY_ID:
        return _save_test_result(slug, res)
    now = datetime.now(SHANGHAI)
    res.setdefault("tested_at", now.isoformat(timespec="seconds"))
    res.setdefault("tested_at_label", now.strftime("%Y-%m-%d %H:%M:%S"))
    return res


_CLI_FAIL_MARKERS = (
    "authentication required",
    "not logged in",
    "please run /login",
    "please use /login",
    "eligibility check failed",
    "not currently available in your location",
    "actionrequirederror",
    "usage limit reached",
    "quota reached",
    "refusing to run in an untrusted workspace",
    "workspace trust required",
    "unauthorized",
    "invalid api key",
)

def _direct_urlopen(req: urllib.request.Request, timeout: float):
    """访问本机服务时绕开 HTTPS_PROXY，避免把 127.0.0.1 送进系统代理。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(req, timeout=timeout)


def _iter_model_ids(payload) -> list[str]:
    if isinstance(payload, dict):
        items = payload.get("data") or payload.get("models") or payload.get("items") or []
    elif isinstance(payload, list):
        items = payload
    else:
        items = []
    ids: list[str] = []
    for it in items:
        if isinstance(it, dict):
            mid = it.get("id") or it.get("name") or it.get("model")
        else:
            mid = it
        if isinstance(mid, str) and mid.strip():
            ids.append(mid.strip())
    return ids


def _reply_fail_marker(text: str, extra: tuple[str, ...] = ()) -> str | None:
    low = (text or "").lower()
    return next((m for m in (_CLI_FAIL_MARKERS + extra) if m in low), None)


def _assistant_text(data: dict) -> str:
    msg = ((data.get("choices") or [{}])[0].get("message") or {})
    content = msg.get("content")
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict):
                parts.append(str(part.get("text") or ""))
            elif part:
                parts.append(str(part))
        return "".join(parts).strip()
    if isinstance(content, str) and content.strip():
        return content.strip()
    return str(msg.get("text") or "").strip()


def _stamp_official_agy_path(slug: str, result: dict) -> dict:
    if slug == "antigravity-cli" and isinstance(result, dict):
        result.setdefault("test_path", OFFICIAL_AGY_PATH)
        result.setdefault("test_path_label", OFFICIAL_AGY_PATH_LABEL)
    return result


def _clean_cli_reply(stdout: str, stderr: str) -> str:
    """提取干净的文本回答，过滤 Electron 噪声日志与 Codex banner。"""
    raw = (stdout or "").strip() or (stderr or "").strip()
    lines = []
    for ln in raw.splitlines():
        s = ln.strip()
        if not s:
            continue
        if "Node.js environment variables are disabled" in s:
            continue
        if s.startswith("[") and ":ERROR:electron/" in s:
            continue
        if s.startswith("Reading additional input from stdin"):
            continue
        lines.append(s)
    return "\n".join(lines[:8])[:600]


def _execute_skill_test(slug: str, mode: str = "probe") -> dict:
    spec = SPEC_BY_ID.get(slug)
    if not spec:
        return {"ok": False, "id": slug, "error": "未知的 skill id"}
    t0 = time.monotonic()
    env = _clean_env()
    kind = spec.get("test_kind") or "cli_chat"
    method = spec.get("test_method") or "真实连通测试"

    # 1) 文本官方 CLI：真实发送短问题（“天空为什么是蓝的？”）
    if kind == "cli_chat":
        bin_path = _resolve_bin(spec.get("binary_candidates"))
        if not bin_path:
            return _stamp_official_agy_path(slug, {
                "ok": False,
                "id": slug,
                "mode": "live",
                "test_method": method,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
                "summary": "未在本机找到可执行 CLI",
                "output": f"尝试路径：{', '.join(spec.get('binary_candidates') or [])}",
            })
        cmd = [bin_path, *(spec.get("live_args") or ["-p", TEXT_TEST_PROMPT])]
        timeout = 45
        try:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                cwd="/tmp",
            )
            elapsed = int((time.monotonic() - t0) * 1000)
            combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            low = combined.lower()
            hit_fail = next((m for m in _CLI_FAIL_MARKERS if m in low), None)
            clean_out = _clean_cli_reply(proc.stdout or "", proc.stderr or "")
            ok = proc.returncode == 0 and not hit_fail and bool(clean_out)
            if ok:
                first_line = clean_out.splitlines()[0][:80]
                summary = f"真问答通过：{first_line}"
            elif hit_fail:
                first_err = (clean_out.splitlines()[0] if clean_out else hit_fail)[:120]
                summary = f"鉴权/限制未通过：{first_err}"
            else:
                summary = f"执行失败（退出码 {proc.returncode}）"
            return _stamp_official_agy_path(slug, {
                "ok": ok,
                "id": slug,
                "mode": "live",
                "test_method": method,
                "command": " ".join(cmd),
                "returncode": proc.returncode,
                "elapsed_ms": elapsed,
                "summary": summary,
                "output": clean_out or "(无输出)",
            })
        except subprocess.TimeoutExpired:
            elapsed = int((time.monotonic() - t0) * 1000)
            return _stamp_official_agy_path(slug, {
                "ok": False,
                "id": slug,
                "mode": "live",
                "test_method": method,
                "command": " ".join(cmd),
                "elapsed_ms": elapsed,
                "summary": f"真问答超时（>{timeout}s），请检查代理或额度状态",
                "output": "",
            })
        except OSError as exc:
            elapsed = int((time.monotonic() - t0) * 1000)
            return _stamp_official_agy_path(slug, {
                "ok": False,
                "id": slug,
                "mode": "live",
                "test_method": method,
                "elapsed_ms": elapsed,
                "summary": f"启动失败：{exc}",
                "output": "",
            })

    # 2) 图片/视频官方 CLI（即梦短剧/画布）：远端实时拉取模型列表（零生图积分消耗）
    if kind == "cli_models":
        bin_path = _resolve_bin(spec.get("binary_candidates"))
        if not bin_path:
            return {
                "ok": False,
                "id": slug,
                "mode": "probe",
                "test_method": method,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
                "summary": "未在本机找到可执行 CLI",
                "output": "",
            }
        cmd = [bin_path, *(spec.get("live_args") or [])]
        try:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=15,
                env=env,
                cwd="/tmp",
            )
            elapsed = int((time.monotonic() - t0) * 1000)
            raw = (proc.stdout or "").strip()
            err = (proc.stderr or "").strip()
            ok = proc.returncode == 0
            names = []
            if ok and raw:
                try:
                    data = json.loads(raw)
                    items = (
                        (data.get("data") or {}).get("models")
                        or (data.get("data") or {}).get("items")
                        or []
                    )
                    for it in items:
                        if isinstance(it, dict):
                            nm = it.get("displayName") or it.get("name") or it.get("key") or it.get("model")
                            if nm:
                                names.append(str(nm))
                    if not items:
                        ok = False
                except json.JSONDecodeError:
                    ok = False
            if ok:
                sample = "、".join(names[:4])
                summary = f"远端在线，返回 {len(names)} 个生图模型（{sample}…）"
                output = f"远端可用生图模型（共 {len(names)} 个）：{', '.join(names[:12])}"
            else:
                summary = f"远端查询失败（退出码 {proc.returncode}）"
                output = (err or raw)[:500]
            return {
                "ok": ok,
                "id": slug,
                "mode": "probe",
                "test_method": method,
                "command": " ".join(cmd),
                "returncode": proc.returncode,
                "elapsed_ms": elapsed,
                "summary": summary,
                "output": output,
            }
        except Exception as exc:
            elapsed = int((time.monotonic() - t0) * 1000)
            return {
                "ok": False,
                "id": slug,
                "mode": "probe",
                "test_method": method,
                "command": " ".join(cmd),
                "elapsed_ms": elapsed,
                "summary": f"远端查询异常：{exc}",
                "output": "",
            }

    # 3) 直连文本 HTTP API（OpenRouter / 通用中转站 / DeepSeek）：真实短问答
    if kind == "api_chat":
        env_var = spec.get("env_var") or ""
        api_key = env.get(env_var, "").strip()
        if not api_key:
            return {
                "ok": False,
                "id": slug,
                "mode": "live",
                "test_method": method,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
                "summary": f"未配置环境变量 {env_var}",
                "output": f'请先在 ~/.config/tokenbook/api-keys.env 中配置 {env_var}。',
            }
        endpoint = spec["endpoint"]
        test_model = spec.get("test_model") or "gpt-4o-mini"
        payload = json.dumps(
            {
                "model": test_model,
                "messages": [{"role": "user", "content": TEXT_TEST_PROMPT}],
                "max_tokens": 48,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": "ModelManagement-SkillTest/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                elapsed = int((time.monotonic() - t0) * 1000)
                ans = (
                    ((data.get("choices") or [{}])[0].get("message") or {}).get("content")
                    or ""
                ).strip()
                ok = 200 <= resp.status < 300 and bool(ans)
                return {
                    "ok": ok,
                    "id": slug,
                    "mode": "live",
                    "test_method": method,
                    "command": f"POST {endpoint} (model={test_model})",
                    "elapsed_ms": elapsed,
                    "summary": f"真问答通过（{test_model}）：{ans[:70]}" if ok else "接口返回空回答",
                    "output": f"问：{TEXT_TEST_PROMPT}\n答：{ans}" if ans else json.dumps(data, ensure_ascii=False)[:400],
                }
        except urllib.error.HTTPError as exc:
            elapsed = int((time.monotonic() - t0) * 1000)
            err_body = exc.read(500).decode("utf-8", errors="ignore")
            return {
                "ok": False,
                "id": slug,
                "mode": "live",
                "test_method": method,
                "command": f"POST {endpoint} (model={test_model})",
                "elapsed_ms": elapsed,
                "summary": f"HTTP {exc.code} 推理调用失败",
                "output": err_body[:500],
            }
        except Exception as exc:
            elapsed = int((time.monotonic() - t0) * 1000)
            return {
                "ok": False,
                "id": slug,
                "mode": "live",
                "test_method": method,
                "command": f"POST {endpoint} (model={test_model})",
                "elapsed_ms": elapsed,
                "summary": f"网络连接失败：{exc}",
                "output": "",
            }

    # 4) Fish Audio 语音合成 API：调用免费模型 s2.1-pro-free 合成 2 字 MP3（零费用真合成）
    if kind == "api_tts":
        env_var = spec.get("env_var") or ""
        api_key = env.get(env_var, "").strip()
        if not api_key:
            return {
                "ok": False,
                "id": slug,
                "mode": "live",
                "test_method": method,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
                "summary": f"未配置环境变量 {env_var}",
                "output": f"请先配置 {env_var}。",
            }
        endpoint = spec["endpoint"]
        test_model = spec.get("test_model") or "s2.1-pro-free"
        req = urllib.request.Request(
            endpoint,
            data=json.dumps({"text": "你好", "format": "mp3"}, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "model": test_model,
                "User-Agent": "ModelManagement-SkillTest/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                audio = resp.read()
                elapsed = int((time.monotonic() - t0) * 1000)
                ct = resp.headers.get("Content-Type") or "audio/mpeg"
                ok = 200 <= resp.status < 300 and len(audio) > 1000
                return {
                    "ok": ok,
                    "id": slug,
                    "mode": "live",
                    "test_method": method,
                    "command": f"POST {endpoint} (model={test_model}, text='你好')",
                    "elapsed_ms": elapsed,
                    "summary": f"真实合成 MP3 成功（{len(audio):,} 字节，免费模型 {test_model}）" if ok else "合成音频字节异常",
                    "output": f"HTTP {resp.status} · Content-Type: {ct} · 音频体积: {len(audio):,} bytes（已校验非空，不落盘）",
                }
        except urllib.error.HTTPError as exc:
            elapsed = int((time.monotonic() - t0) * 1000)
            err_body = exc.read(500).decode("utf-8", errors="ignore")
            return {
                "ok": False,
                "id": slug,
                "mode": "live",
                "test_method": method,
                "command": f"POST {endpoint}",
                "elapsed_ms": elapsed,
                "summary": f"HTTP {exc.code} 语音合成失败",
                "output": err_body[:500],
            }
        except Exception as exc:
            elapsed = int((time.monotonic() - t0) * 1000)
            return {
                "ok": False,
                "id": slug,
                "mode": "live",
                "test_method": method,
                "command": f"POST {endpoint}",
                "elapsed_ms": elapsed,
                "summary": f"网络连接失败：{exc}",
                "output": "",
            }

    # 5) 本地开源 MLX：若未常驻则自动临时启动服务 → 校验 /v1/models → 立即优雅关闭
    if kind == "local_http":
        bin_path = _resolve_bin(spec.get("binary_candidates"))
        if not bin_path:
            return {
                "ok": False,
                "id": slug,
                "mode": "probe",
                "test_method": method,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
                "summary": "未在本机找到 mlx-serve 可执行文件",
                "output": "",
            }
        # 先检查默认端口是否已有常驻服务（有则直接探测，不去关用户自己开的服务）
        for existing_port in (11234, 8000):
            check_url = f"http://127.0.0.1:{existing_port}/v1/models"
            try:
                with urllib.request.urlopen(urllib.request.Request(check_url, method="GET"), timeout=1.5) as resp:
                    if 200 <= resp.status < 300:
                        data = json.loads(resp.read(4096).decode("utf-8", errors="ignore"))
                        models = [m.get("id") for m in (data.get("data") or []) if isinstance(m, dict) and m.get("id")]
                        elapsed = int((time.monotonic() - t0) * 1000)
                        return {
                            "ok": True,
                            "id": slug,
                            "mode": "probe",
                            "test_method": method,
                            "command": f"GET {check_url}（复用已运行服务）",
                            "elapsed_ms": elapsed,
                            "summary": f"本地服务在线，发现 {len(models)} 个可用模型（{'、'.join(models[:4])}）",
                            "output": f"端口 {existing_port} 已常驻运行；可用模型：{', '.join(models)}",
                        }
            except Exception:
                pass

        # 否则选空闲端口临时拉起 mlx-serve，测完在 finally 中立刻关闭
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            tmp_port = sock.getsockname()[1]
        cmd = [bin_path, "serve", "--host", "127.0.0.1", "--port", str(tmp_port)]
        proc = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            url = f"http://127.0.0.1:{tmp_port}/v1/models"
            models = None
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    break
                try:
                    with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=1.5) as resp:
                        if 200 <= resp.status < 300:
                            data = json.loads(resp.read(4096).decode("utf-8", errors="ignore"))
                            models = [m.get("id") for m in (data.get("data") or []) if isinstance(m, dict) and m.get("id")]
                            break
                except Exception:
                    time.sleep(0.2)
            elapsed = int((time.monotonic() - t0) * 1000)
            ok = models is not None
            if ok:
                summary = f"临时启动测通并已关闭：发现 {len(models)} 个本地模型（{'、'.join(models[:4])}）"
                output = f"临时端口 127.0.0.1:{tmp_port} 响应 HTTP 200；可服务模型：{', '.join(models) or '无'}；测后已自动关闭释放资源。"
            else:
                stderr_tail = ""
                if proc.poll() is not None and proc.stderr:
                    stderr_tail = (proc.stderr.read() or "")[:300]
                summary = "临时启动 mlx-serve 未能在 12s 内就绪"
                output = stderr_tail or "请检查本地模型权重目录是否正常挂载。"
            return {
                "ok": ok,
                "id": slug,
                "mode": "probe",
                "test_method": method,
                "command": " ".join(cmd) + " && GET /v1/models && stop",
                "elapsed_ms": elapsed,
                "summary": summary,
                "output": output,
            }
        finally:
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)

    # 6) 云 MCP（实测 Remote MCP OAuth 元数据端点连通性与本地注册状态）
    if spec["protocol"] == "MCP" or kind == "mcp_probe":
        ok_mcp, note = _check_mcp_configured(spec.get("mcp_keywords") or [])
        probe_url = spec.get("probe_url")
        if probe_url:
            req = urllib.request.Request(
                probe_url,
                headers={"User-Agent": "ModelManagement-SkillProbe/1.0"},
                method="GET",
            )
            try:
                with urllib.request.urlopen(req, timeout=12) as resp:
                    body = resp.read(1200).decode("utf-8", errors="ignore")
                    elapsed = int((time.monotonic() - t0) * 1000)
                    cfg_hint = "本地 mcp.json 已注册" if ok_mcp else "待在客户端注册并 OAuth 授权"
                    return {
                        "ok": 200 <= resp.status < 300,
                        "id": slug,
                        "mode": "probe",
                        "test_method": method,
                        "command": f"GET {probe_url}",
                        "elapsed_ms": elapsed,
                        "summary": f"Remote MCP 端点在线（HTTP {resp.status} · {cfg_hint}）",
                        "output": f"{note}\n{body[:360]}",
                    }
            except Exception as exc:
                elapsed = int((time.monotonic() - t0) * 1000)
                return {
                    "ok": False,
                    "id": slug,
                    "mode": "probe",
                    "test_method": method,
                    "command": f"GET {probe_url}",
                    "elapsed_ms": elapsed,
                    "summary": f"Remote MCP 端点探测失败：{exc}",
                    "output": note,
                }
        elapsed = int((time.monotonic() - t0) * 1000)
        return {
            "ok": ok_mcp,
            "id": slug,
            "mode": "probe",
            "test_method": method,
            "elapsed_ms": elapsed,
            "summary": "MCP 配置检查完成" if ok_mcp else "MCP 由客户端连接器托管，无法从命令行直接探测",
            "output": note,
        }

    return {"ok": False, "id": slug, "mode": mode, "test_method": method, "summary": "暂不支持该协议的自动测试", "output": ""}
