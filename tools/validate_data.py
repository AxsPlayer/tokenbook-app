#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 data/*.json：字段、类型、枚举、唯一性、跨文件引用与新鲜度。

只依赖标准库。任何错误都会以「文件 · 字段 · 原因」输出并以非零码退出。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from data_path import resolve_data_dir  # noqa: E402

# 仓库示例账本允许用 example:+3h 这种相对到期，打开时再由服务端改成绝对时间。
EXAMPLE_DUE_RE = re.compile(
    r"^example:(?P<sign>[+-])(?:(?P<days>\d+)d)?(?:(?P<hours>\d+)h)?(?:(?P<minutes>\d+)m)?$"
)


def is_example_due_token(value) -> bool:
    return isinstance(value, str) and bool(EXAMPLE_DUE_RE.fullmatch(value.strip()))


DATA = resolve_data_dir()

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CAPS = {"文本大模型", "生图", "视频", "语音合成", "语音识别", "视觉理解", "音乐"}
BUCKETS = {"已接入", "待授权", "不可用"}
POLICIES = {"可按请求核验调用", "待授权", "暂禁用"}
SOURCES = {"云API", "本地权重"}
RUN_STATES = {"已发现待验证", "历史实测可用", "未接入"}
CHANNEL_TYPES = {"CLI", "云MCP", "本地API"}
CALLABLE_STATES = {"历史快照待复核", "暂禁用", "未登录", "认证失败"}
ROUTE_STATES = {"按请求核验", "暂禁用", "未配置", "阻塞待登录"}
BALANCE_STATES = {"已核验", "未核验", "未登录", "未接入", "不适用", "历史记录"}
REQUEST_TYPES = {"access", "change_default", "compare"}
REQUEST_STATES = {"queued", "accepted", "rejected", "done"}
COMPARE_IDS = {"image", "video", "text", "tts", "music", "asr"}

# 一条对比记录「算不算样本」必须写死，而不是让人从 result 文案里猜。
# 只有前三种真的产生过产出；后三种是路由建议、目录可见、通道未打通，
# 把它们和样本混在一起计数，会让「9 条记录」听起来比实际强。
COMPARE_KINDS = {"并排评测", "单次样本", "烟测", "路由建议", "目录可见", "通道未打通"}
COMPARE_EVIDENCE_KINDS = {"并排评测", "单次样本", "烟测"}


@dataclass
class Issue:
    file: str
    field: str
    message: str
    level: str = "error"

    def as_dict(self) -> dict:
        return {"file": self.file, "field": self.field, "message": self.message, "level": self.level}

    def __str__(self) -> str:
        return f"{self.file} · {self.field} · {self.message}"


class Validator:
    def __init__(self, data_dir: Path) -> None:
        self.data = data_dir
        self.issues: list[Issue] = []

    def error(self, file: str, field: str, message: str, level: str = "error") -> None:
        self.issues.append(Issue(file, field, message, level))

    # ---------- 基础取值 ----------
    def load(self, name: str):
        path = self.data / name
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.error(name, "$", "文件不存在")
        except json.JSONDecodeError as exc:
            self.error(name, "$", f"JSON 解析失败：{exc.msg}（第 {exc.lineno} 行）")
        return None

    def text(self, file, path, obj, key, nullable=False):
        if key not in obj:
            self.error(file, f"{path}.{key}", "缺少字段")
            return None
        value = obj[key]
        if value is None:
            if not nullable:
                self.error(file, f"{path}.{key}", "不能为 null")
            return None
        if not isinstance(value, str) or not value.strip():
            self.error(file, f"{path}.{key}", "应为非空字符串")
            return None
        return value

    def opt_text(self, file, path, obj, key):
        if key not in obj or obj[key] is None:
            return None
        return self.text(file, path, obj, key)

    def flag(self, file, path, obj, key, nullable=False):
        if key not in obj:
            self.error(file, f"{path}.{key}", "缺少字段")
            return None
        value = obj[key]
        if value is None and nullable:
            return None
        if not isinstance(value, bool):
            self.error(file, f"{path}.{key}", "应为布尔值")
            return None
        return value

    def number(self, file, path, obj, key, nullable=True):
        if key not in obj:
            self.error(file, f"{path}.{key}", "缺少字段")
            return None
        value = obj[key]
        if value is None:
            if not nullable:
                self.error(file, f"{path}.{key}", "不能为 null")
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            self.error(file, f"{path}.{key}", "应为数字")
            return None
        return value

    def listing(self, file, path, obj, key, nullable=False):
        if key not in obj:
            self.error(file, f"{path}.{key}", "缺少字段")
            return []
        value = obj[key]
        if value is None and nullable:
            return []
        if not isinstance(value, list):
            self.error(file, f"{path}.{key}", "应为数组")
            return []
        return value

    def mapping(self, file, path, obj, key, nullable=True):
        if key not in obj:
            self.error(file, f"{path}.{key}", "缺少字段")
            return {}
        value = obj[key]
        if value is None and nullable:
            return {}
        if not isinstance(value, dict):
            self.error(file, f"{path}.{key}", "应为对象")
            return {}
        return value

    def enum(self, file, path, value, allowed, nullable=False):
        if value is None and nullable:
            return
        if value not in allowed:
            self.error(file, path, f"取值 {value!r} 不在允许集合 {sorted(allowed)}")

    def date(self, file, path, value, nullable=True):
        if value is None and nullable:
            return
        # 示例账本可以把时间写成 example:-90m 这种相对记号（打开时由服务端换算），
        # timestamp 早就放行这一类；日期字段同样放行，否则仓库自带示例账本一进 CI
        # 就在「as_of 应为 YYYY-MM-DD」上失败——而那份数据本来就是这么设计的。
        if is_example_due_token(value):
            return
        if not isinstance(value, str) or not DATE_RE.match(value):
            self.error(file, path, "应为 YYYY-MM-DD")
            return
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except ValueError:
            self.error(file, path, "不是有效日期")

    def timestamp(self, file, path, value, nullable=True):
        if value is None and nullable:
            return
        if not isinstance(value, str):
            self.error(file, path, "应为 ISO 8601 字符串")
            return
        if is_example_due_token(value):
            return
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            self.error(file, path, "不是有效 ISO 8601 时间")
            return
        if parsed.tzinfo is None:
            self.error(file, path, "缺少时区")

    def evidence_time(self, file, path, value):
        """余额证据时间允许 ISO、YYYY/MM/DD HH:MM 或「刚刚更新」这类短标签。

        机器时间（verified_at / verification_checked_at / provenance.checked_at）
        仍然要求严格带时区的 ISO 8601；这里保留页面证据原样，避免采集器被迫编造时间。
        """
        if value is None:
            return
        if not isinstance(value, str) or not value.strip():
            self.error(file, path, "应为时间字符串或短标签")
            return
        text = value.strip()
        if is_example_due_token(text):
            return
        try:
            datetime.fromisoformat(text.replace("Z", "+00:00"))
            return
        except ValueError:
            pass
        for fmt in ("%Y/%m/%d %H:%M", "%Y/%m/%d"):
            try:
                datetime.strptime(text, fmt)
                return
            except ValueError:
                pass
        if any(ch.isdigit() for ch in text):
            self.error(file, path, "日期无法识别；请用 ISO 8601 或 YYYY/MM/DD HH:MM")
        elif len(text) > 12:
            self.error(file, path, "相对时间标签应简短（≤12 字）")

    def refs(self, file, path, ids, known, label):
        for i, ref in enumerate(ids):
            if not isinstance(ref, str) or not ref:
                self.error(file, f"{path}[{i}]", "引用 ID 应为非空字符串")
            elif ref not in known:
                self.error(file, f"{path}[{i}]", f"引用了不存在的{label}：{ref}")

    def unique(self, file, rows, path, key, label):
        seen = {}
        for i, row in enumerate(rows):
            value = row.get(key)
            if not isinstance(value, str) or not value:
                continue
            if value in seen:
                self.error(file, f"{path}[{i}].{key}", f"{label}重复：{value}（首次见 {path}[{seen[value]}]）")
            else:
                seen[value] = i
        return seen

    # ---------- 逐文件 ----------
    def check_snapshot(self, snapshot) -> dict:
        file = "snapshot.json"
        if not isinstance(snapshot, dict):
            self.error(file, "$", "顶层应为对象")
            return {}
        if snapshot.get("schema") != "model-management-snapshot/v1":
            self.error(file, "schema", "应为 model-management-snapshot/v1")
        self.timestamp(file, "captured_at", snapshot.get("captured_at"), nullable=False)
        self.text(file, "captured_at_label", snapshot, "captured_at_label")
        self.date(file, "ledger_as_of", snapshot.get("ledger_as_of"), nullable=False)
        if not isinstance(snapshot.get("provenance"), dict):
            self.error(file, "provenance", "应为对象")
        if not isinstance(snapshot.get("honesty"), dict):
            self.error(file, "honesty", "应为对象")
        if not isinstance(snapshot.get("machine"), dict):
            self.error(file, "machine", "应为对象")

        models = self.listing(file, "$", snapshot, "models")
        channels = self.listing(file, "$", snapshot, "channels")
        routes = self.listing(file, "$", snapshot, "routes")
        groups = self.listing(file, "$", snapshot, "login_groups")
        self.listing(file, "$", snapshot, "gaps")

        channel_ids = {c.get("id") for c in channels if isinstance(c, dict)}
        model_ids = {m.get("id") for m in models if isinstance(m, dict)}
        self.unique(file, channels, "channels", "id", "通道 ID")
        self.unique(file, models, "models", "id", "模型记录 ID")
        self.unique(file, routes, "routes", "id", "路由 ID")
        self.unique(file, groups, "login_groups", "id", "登录组 ID")

        for i, model in enumerate(models):
            path = f"models[{i}]"
            if not isinstance(model, dict):
                self.error(file, path, "应为对象")
                continue
            self.text(file, path, model, "id")
            self.text(file, path, model, "name")
            self.opt_text(file, path, model, "url")
            self.enum(file, f"{path}.source", model.get("source"), SOURCES)
            self.enum(file, f"{path}.run_status", model.get("run_status"), RUN_STATES)
            self.enum(file, f"{path}.policy", model.get("policy"), POLICIES)
            self.enum(file, f"{path}.bucket", model.get("bucket"), BUCKETS)
            expected = {"可按请求核验调用": "已接入", "待授权": "待授权", "暂禁用": "不可用"}.get(model.get("policy"))
            if expected and model.get("bucket") != expected:
                self.error(file, f"{path}.bucket", f"policy={model.get('policy')} 时应为 {expected}")
            caps = self.listing(file, path, model, "capabilities")
            for j, cap in enumerate(caps):
                self.enum(file, f"{path}.capabilities[{j}]", cap, CAPS)
            self.number(file, path, model, "size_gb", nullable=True)
            self.date(file, f"{path}.verified_on", model.get("verified_on"), nullable=True)
            self.flag(file, path, model, "live_verified")
            self.flag(file, path, model, "commercial_cleared")
            self.refs(file, f"{path}.channel_ids", self.listing(file, path, model, "channel_ids"), channel_ids, "通道")

        for i, channel in enumerate(channels):
            path = f"channels[{i}]"
            if not isinstance(channel, dict):
                self.error(file, path, "应为对象")
                continue
            self.text(file, path, channel, "id")
            self.text(file, path, channel, "name")
            self.enum(file, f"{path}.type", channel.get("type"), CHANNEL_TYPES, nullable=True)
            self.enum(file, f"{path}.callable_status", channel.get("callable_status"), CALLABLE_STATES, nullable=True)
            self.date(file, f"{path}.verified_on", channel.get("verified_on"), nullable=True)
            self.date(file, f"{path}.verified_until", channel.get("verified_until"), nullable=True)
            self.flag(file, path, channel, "live_verified")
            self.refs(file, f"{path}.supports_model_ids", self.listing(file, path, channel, "supports_model_ids"), model_ids, "模型记录")
            self.refs(file, f"{path}.route_ids", self.listing(file, path, channel, "route_ids"), {r.get("id") for r in routes if isinstance(r, dict)}, "路由")

        for i, route in enumerate(routes):
            path = f"routes[{i}]"
            if not isinstance(route, dict):
                self.error(file, path, "应为对象")
                continue
            self.text(file, path, route, "id")
            self.text(file, path, route, "name")
            self.enum(file, f"{path}.enabled", route.get("enabled"), ROUTE_STATES)
            caps = self.listing(file, path, route, "capabilities")
            for j, cap in enumerate(caps):
                self.enum(file, f"{path}.capabilities[{j}]", cap, CAPS)
            self.flag(file, path, route, "live_verified")
            self.refs(file, f"{path}.default_model_ids", self.listing(file, path, route, "default_model_ids"), model_ids, "模型记录")
            self.refs(file, f"{path}.default_channel_ids", self.listing(file, path, route, "default_channel_ids"), channel_ids, "通道")

        for i, group in enumerate(groups):
            path = f"login_groups[{i}]"
            if not isinstance(group, dict):
                self.error(file, path, "应为对象")
                continue
            self.text(file, path, group, "id")
            self.text(file, path, group, "name")
            self.text(file, path, group, "headline")
            self.flag(file, path, group, "live_verified")
            for j, item in enumerate(self.listing(file, path, group, "channels")):
                if not isinstance(item, dict):
                    self.error(file, f"{path}.channels[{j}]", "应为对象")
                    continue
                self.refs(file, f"{path}.channels[{j}].channel_id", [item.get("channel_id")], channel_ids, "通道")
                self.text(file, f"{path}.channels[{j}]", item, "note")
            for j, note in enumerate(self.listing(file, path, group, "notes")):
                if not isinstance(note, str) or not note:
                    self.error(file, f"{path}.notes[{j}]", "应为非空字符串")

        # counts 必须等于模型 bucket 的实际分布
        counts = self.mapping(file, "$", snapshot, "counts", nullable=False)
        actual = {key: 0 for key in BUCKETS}
        actual["未分类"] = 0
        for model in models:
            bucket = model.get("bucket")
            actual[bucket] = actual.get(bucket, 0) + 1
        for key, value in counts.items():
            if not isinstance(value, int) or isinstance(value, bool):
                self.error(file, f"counts.{key}", "应为整数")
            elif value != actual.get(key):
                self.error(file, f"counts.{key}", f"写的是 {value}，实际是 {actual.get(key)}")
        return {"models": models, "channels": channels}

    def check_software(self, software, billing_ids: set[str]) -> None:
        file = "software.json"
        if not isinstance(software, dict):
            self.error(file, "$", "顶层应为对象")
            return
        if software.get("schema") != "model-management-software/v1":
            self.error(file, "schema", "应为 model-management-software/v1")
        self.date(file, "as_of", software.get("as_of"), nullable=False)
        self.text(file, "honesty", software, "honesty")
        items = self.listing(file, "$", software, "items")
        self.unique(file, items, "items", "id", "软件 ID")
        for i, item in enumerate(items):
            path = f"items[{i}]"
            if not isinstance(item, dict):
                self.error(file, path, "应为对象")
                continue
            for key in ("id", "name", "product", "kind", "machine", "status"):
                self.text(file, path, item, key)
            for key in ("command", "version", "account", "manage_label", "billing_id"):
                self.opt_text(file, path, item, key)
            if item.get("manage_url") is not None:
                url = self.text(file, path, item, "manage_url")
                if url and "://" not in url:
                    self.error(file, f"{path}.manage_url", "应是带协议的 URL")
            caps = self.listing(file, path, item, "capabilities")
            for j, cap in enumerate(caps):
                self.enum(file, f"{path}.capabilities[{j}]", cap, CAPS)
            billing_id = item.get("billing_id")
            if billing_id and billing_id not in billing_ids:
                self.error(file, f"{path}.billing_id", f"引用了不存在的额度账户：{billing_id}")

    def check_billing(self, billing, software_ids: set[str]) -> set[str]:
        file = "billing.json"
        if not isinstance(billing, dict):
            self.error(file, "$", "顶层应为对象")
            return set()
        if billing.get("schema") != "model-management-billing/v1":
            self.error(file, "schema", "应为 model-management-billing/v1")
        self.timestamp(file, "verified_at", billing.get("verified_at"), nullable=False)
        self.text(file, "display_timezone", billing, "display_timezone")
        self.text(file, "honesty", billing, "honesty")
        items = self.listing(file, "$", billing, "items")
        ids = self.unique(file, items, "items", "id", "额度账户 ID")
        for i, item in enumerate(items):
            path = f"items[{i}]"
            if not isinstance(item, dict):
                self.error(file, path, "应为对象")
                continue
            for key in ("id", "name", "vendor", "scope"):
                self.text(file, path, item, key)
            self.opt_text(file, path, item, "account")
            # null = 还没读到套餐页，既不能说付费也不能说免费；界面显示「付费待核验」。
            self.flag(file, path, item, "paying", nullable=True)
            for key in ("plan", "renewal_label", "renewal_certainty", "manage_label", "live_source_reason"):
                self.opt_text(file, path, item, key)
            if item.get("manage_url") is not None:
                url = self.text(file, path, item, "manage_url")
                if url and "://" not in url:
                    self.error(file, f"{path}.manage_url", "应是带协议的 URL")
            if "category" in item:
                self.enum(file, f"{path}.category", item.get("category"), {"非模型"}, nullable=True)
            self.listing(file, path, item, "per_model")
            self.refs(file, f"{path}.related_software_ids", self.listing(file, path, item, "related_software_ids"), software_ids, "软件")
            self.timestamp(file, f"{path}.verification_checked_at", item.get("verification_checked_at"), nullable=True)
            self.number(file, path, item, "quota_denominator", nullable=True)

            balance = item.get("balance")
            if not isinstance(balance, dict):
                self.error(file, f"{path}.balance", "应为对象")
            else:
                status = balance.get("status")
                self.enum(file, f"{path}.balance.status", status, BALANCE_STATES)
                value = self.number(file, f"{path}.balance", balance, "value", nullable=True)
                self.opt_text(file, f"{path}.balance", balance, "unit")
                self.opt_text(file, f"{path}.balance", balance, "note")
                self.evidence_time(file, f"{path}.balance.as_of", balance.get("as_of"))
                windows = item.get("usage_windows")
                if status in {"已核验", "历史记录"} and value is None:
                    if not isinstance(windows, list) or not windows:
                        self.error(file, f"{path}.balance", f"status={status} 但既无数值也无 usage_windows")
                if status in {"未核验", "未登录", "未接入", "不适用"} and value is not None:
                    self.error(file, f"{path}.balance.value", f"status={status} 时不应有数值")
                if status in {"已核验", "历史记录"} and balance.get("as_of") is None:
                    self.error(file, f"{path}.balance.as_of", f"status={status} 时必须标注核验时间")

            for key in ("usage_windows", "credit_batches", "credit_buckets"):
                rows = item.get(key)
                if rows is None:
                    continue
                if not isinstance(rows, list):
                    self.error(file, f"{path}.{key}", "应为数组")
                    continue
                for j, row in enumerate(rows):
                    sub = f"{path}.{key}[{j}]"
                    if not isinstance(row, dict):
                        self.error(file, sub, "应为对象")
                        continue
                    if key == "usage_windows":
                        self.text(file, sub, row, "name")
                        percent = self.number(file, sub, row, "used_percent", nullable=False)
                        if percent is not None and not 0 <= percent <= 100:
                            self.error(file, f"{sub}.used_percent", "应在 0–100 之间")
                        self.opt_text(file, sub, row, "reset_label")
                    elif key == "credit_batches":
                        self.number(file, sub, row, "value", nullable=False)
                        self.timestamp(file, f"{sub}.expires_at", row.get("expires_at"), nullable=True)
                        self.text(file, sub, row, "expires_label")
                    else:
                        self.text(file, sub, row, "name")
                        self.number(file, sub, row, "value", nullable=False)
                        if "denominator" in row:
                            self.number(file, sub, row, "denominator", nullable=True)
                        self.opt_text(file, sub, row, "unit")
                        for opt in ("note", "reset_label", "expires_label"):
                            self.opt_text(file, sub, row, opt)

            last = item.get("last_known_balance")
            if last is not None:
                if not isinstance(last, dict):
                    self.error(file, f"{path}.last_known_balance", "应为对象")
                else:
                    self.enum(file, f"{path}.last_known_balance.status", last.get("status"), BALANCE_STATES)
                    self.number(file, f"{path}.last_known_balance", last, "value", nullable=True)
                    self.evidence_time(file, f"{path}.last_known_balance.as_of", last.get("as_of"))

            membership = item.get("membership")
            if membership is not None:
                if not isinstance(membership, dict):
                    self.error(file, f"{path}.membership", "应为对象")
                else:
                    self.flag(file, f"{path}.membership", membership, "verified")
                    self.flag(file, f"{path}.membership", membership, "active", nullable=True)
                    self.opt_text(file, f"{path}.membership", membership, "level")
                    self.opt_text(file, f"{path}.membership", membership, "expires_label")
                    # 自动续费是可选事实：页面没印就不能编一个 false 出来。
                    if "auto_renew" in membership:
                        self.flag(file, f"{path}.membership", membership, "auto_renew", nullable=True)
                    self.timestamp(file, f"{path}.membership.auto_renew_checked_at", membership.get("auto_renew_checked_at"), nullable=True)
                    self.timestamp(file, f"{path}.membership.starts_at", membership.get("starts_at"), nullable=True)
                    self.timestamp(file, f"{path}.membership.expires_at", membership.get("expires_at"), nullable=True)

            provenance = item.get("provenance")
            if provenance is not None:
                if not isinstance(provenance, dict):
                    self.error(file, f"{path}.provenance", "应为对象")
                else:
                    self.text(file, f"{path}.provenance", provenance, "source")
                    self.timestamp(file, f"{path}.provenance.checked_at", provenance.get("checked_at"), nullable=False)
                    self.flag(file, f"{path}.provenance", provenance, "read_only")
        return set(ids)

    def check_comparisons(self, comparisons) -> None:
        file = "comparisons.json"
        if not isinstance(comparisons, dict):
            self.error(file, "$", "顶层应为对象")
            return
        if comparisons.get("schema") != "model-management-comparisons/v1":
            self.error(file, "schema", "应为 model-management-comparisons/v1")
        self.text(file, "honesty", comparisons, "honesty")
        rows = self.listing(file, "$", comparisons, "capabilities")
        self.unique(file, rows, "capabilities", "id", "能力 ID")
        for i, row in enumerate(rows):
            path = f"capabilities[{i}]"
            if not isinstance(row, dict):
                self.error(file, path, "应为对象")
                continue
            self.enum(file, f"{path}.id", row.get("id"), COMPARE_IDS)
            for key in ("name", "status"):
                self.text(file, path, row, key)
            self.opt_text(file, path, row, "notes")
            entries = self.listing(file, path, row, "entries")
            for j, entry in enumerate(entries):
                sub = f"{path}.entries[{j}]"
                if not isinstance(entry, dict):
                    self.error(file, sub, "应为对象")
                    continue
                for key in ("model", "channel", "result", "evidence"):
                    self.text(file, sub, entry, key)
                if entry.get("score") is not None:
                    self.error(file, f"{sub}.score", "本项目不评分；score 必须为 null")
                # kind 必填：界面上「几条记录」和「几条真样本」是两个数，
                # 缺了这个字段就只能从 result 文案里猜，等于没有口径。
                if not entry.get("kind"):
                    self.error(file, f"{sub}.kind", "必须标注证据类型（见 kind_legend）")
                else:
                    self.enum(file, f"{sub}.kind", entry.get("kind"), COMPARE_KINDS)
            # status 是给人看的一句话，容易和 entries 脱节：写着「有样本」却
            # 一条产出都没有，或者反过来。这里对一遍，别让文案自己跑偏。
            has_evidence = any(
                isinstance(e, dict) and e.get("kind") in COMPARE_EVIDENCE_KINDS for e in entries
            )
            status_text = str(row.get("status", ""))
            negative = any(w in status_text for w in ("暂无", "没有", "无对比", "无样本"))
            claims_sample = ("样本" in status_text or "烟测" in status_text) and not negative
            if claims_sample and not has_evidence:
                self.error(file, f"{path}.status", "status 声称有样本/烟测，但没有任何证据类条目")
            if has_evidence and negative:
                self.error(file, f"{path}.status", "status 说暂无样本，但已有证据类条目")

    def check_canonical(self, canonical, snapshot) -> None:
        file = "canonical.json"
        if not isinstance(canonical, dict):
            self.error(file, "$", "顶层应为对象")
            return
        if canonical.get("schema") != "model-management-canonical/v1":
            self.error(file, "schema", "应为 model-management-canonical/v1")
        snapshot_path = self.data / "snapshot.json"
        if snapshot_path.is_file():
            digest = hashlib.sha256(snapshot_path.read_bytes()).hexdigest()
            if canonical.get("raw_snapshot_sha256") != digest:
                self.error(file, "raw_snapshot_sha256", "与当前 snapshot.json 不一致，请运行 python3 tools/build_canonical.py")

        models = self.listing(file, "$", canonical, "models")
        references = self.listing(file, "$", canonical, "references")
        mapping = self.mapping(file, "$", canonical, "record_mapping", nullable=False)
        counts = self.mapping(file, "$", canonical, "counts", nullable=False)
        self.text(file, "identity_policy", canonical, "identity_policy")

        raw_models = snapshot.get("models", []) if isinstance(snapshot, dict) else []
        raw_ids = {m.get("id") for m in raw_models if isinstance(m, dict)}
        channel_ids = {c.get("id") for c in (snapshot.get("channels", []) if isinstance(snapshot, dict) else []) if isinstance(c, dict)}
        billing = self.load("billing.json") or {}
        billing_ids = {b.get("id") for b in billing.get("items", []) if isinstance(b, dict)}

        model_ids = self.unique(file, models, "models", "id", "型号 ID")
        names = self.unique(file, models, "models", "name", "型号名称")
        del names
        offering_ids = []
        record_ids = []
        for i, model in enumerate(models):
            path = f"models[{i}]"
            if not isinstance(model, dict):
                self.error(file, path, "应为对象")
                continue
            self.text(file, path, model, "name")
            caps = self.listing(file, path, model, "capabilities")
            for j, cap in enumerate(caps):
                self.enum(file, f"{path}.capabilities[{j}]", cap, CAPS)
            offerings = self.listing(file, path, model, "offerings")
            if not offerings:
                self.error(file, f"{path}.offerings", "型号至少应有一个来源方案")
            for j, offering in enumerate(offerings):
                sub = f"{path}.offerings[{j}]"
                if not isinstance(offering, dict):
                    self.error(file, sub, "应为对象")
                    continue
                oid = self.text(file, sub, offering, "id") or ""
                offering_ids.append(oid)
                record_id = self.text(file, sub, offering, "record_id")
                if record_id:
                    record_ids.append(record_id)
                    if record_id not in raw_ids:
                        self.error(file, f"{sub}.record_id", f"引用了不存在的原始记录：{record_id}")
                self.text(file, sub, offering, "provider")
                self.opt_text(file, sub, offering, "model_id")
                self.enum(file, f"{sub}.status", offering.get("status"), BUCKETS)
                self.enum(file, f"{sub}.policy", offering.get("policy"), POLICIES)
                self.refs(file, f"{sub}.channel_ids", self.listing(file, sub, offering, "channel_ids"), channel_ids, "通道")
                pool_id = offering.get("pool_id")
                if pool_id and pool_id not in billing_ids:
                    self.error(file, f"{sub}.pool_id", f"引用了不存在的额度账户：{pool_id}")
        if len(set(offering_ids)) != len(offering_ids):
            self.error(file, "models[].offerings[].id", "来源方案 ID 必须唯一")

        ref_ids = self.unique(file, references, "references", "record_id", "引用记录 ID")
        for i, ref in enumerate(references):
            if not isinstance(ref, dict):
                continue
            if ref.get("record_id") not in raw_ids:
                self.error(file, f"references[{i}].record_id", f"引用了不存在的原始记录：{ref.get('record_id')}")
            for key in ("name", "reason"):
                self.text(file, f"references[{i}]", ref, key)

        if set(mapping) != raw_ids:
            missing = sorted(raw_ids - set(mapping))
            extra = sorted(set(mapping) - raw_ids)
            if missing:
                self.error(file, "record_mapping", f"缺少 {len(missing)} 条原始记录")
            if extra:
                self.error(file, "record_mapping", f"多出 {len(extra)} 条不存在的原始记录")
        for raw_id, targets in mapping.items():
            if not isinstance(targets, list) or not targets:
                self.error(file, f"record_mapping.{raw_id}", "应是非空数组")
                continue
            for target in targets:
                if target == "reference":
                    continue
                if target not in model_ids:
                    self.error(file, f"record_mapping.{raw_id}", f"指向不存在的型号：{target}")
            if raw_id in ref_ids and targets != ["reference"]:
                self.error(file, f"record_mapping.{raw_id}", "引用记录必须只映射到 reference")

        expected = {
            "raw_records": len(raw_ids),
            "unique_models": len(models),
            "source_offerings": len(offering_ids),
            "reference_records": len(references),
            "covered_raw_records": len(mapping),
        }
        for key, value in expected.items():
            if counts.get(key) != value:
                self.error(file, f"counts.{key}", f"写的是 {counts.get(key)!r}，实际是 {value}")
        if len(record_ids) != len(offering_ids):
            self.error(file, "models[].offerings[].record_id", "每个来源方案都必须有 record_id")

    def check_requests(self) -> None:
        file = "requests.json"
        store = self.load(file)
        if store is None:
            return
        if not isinstance(store, dict) or not isinstance(store.get("requests"), list):
            self.error(file, "$", "应为 {\"requests\": [...]}")
            return
        rows = store["requests"]
        self.unique(file, rows, "requests", "id", "申请 ID")
        for i, row in enumerate(rows):
            path = f"requests[{i}]"
            if not isinstance(row, dict):
                self.error(file, path, "应为对象")
                continue
            self.text(file, path, row, "id")
            self.enum(file, f"{path}.type", row.get("type"), REQUEST_TYPES)
            status = row.get("status")
            self.enum(file, f"{path}.status", status, REQUEST_STATES)
            self.timestamp(file, f"{path}.created_at", row.get("created_at"), nullable=False)
            self.text(file, path, row, "created_at_label")
            self.flag(file, path, row, "executed")
            self.text(file, path, row, "effects")
            for key in ("model_id", "model_name", "route_id", "route_name", "note", "decided_by", "decision_note", "next_action"):
                self.opt_text(file, path, row, key)
            self.timestamp(file, f"{path}.decided_at", row.get("decided_at"), nullable=True)
            if status in {"accepted", "rejected", "done"} and row.get("decided_at") is None:
                self.error(file, f"{path}.decided_at", f"status={status} 时必须记录处理时间")

    def run(self) -> list[Issue]:
        snapshot = self.load("snapshot.json")
        software = self.load("software.json")
        billing = self.load("billing.json")
        comparisons = self.load("comparisons.json")
        canonical = self.load("canonical.json")

        billing_ids = {
            item.get("id")
            for item in (billing.get("items", []) if isinstance(billing, dict) else [])
            if isinstance(item, dict)
        } if billing else set()
        software_ids = {
            item.get("id")
            for item in (software.get("items", []) if isinstance(software, dict) else [])
            if isinstance(item, dict)
        } if software else set()

        if snapshot is not None:
            self.check_snapshot(snapshot)
        if software is not None:
            self.check_software(software, billing_ids)
        if billing is not None:
            self.check_billing(billing, software_ids)
        if comparisons is not None:
            self.check_comparisons(comparisons)
        if canonical is not None:
            self.check_canonical(canonical, snapshot or {})
        self.check_requests()
        return self.issues


def validate_all(data_dir: Path = DATA) -> list[Issue]:
    """供 server.py /api/meta 与命令行共用。"""
    return Validator(Path(data_dir)).run()


def main() -> int:
    if not (DATA / "snapshot.json").is_file():
        print(
            f"没有可校验的数据：{DATA}\n数据目录未就绪，或 ~/.config/tokenbook/config.json 里的 data_dir 配错了。",
            file=sys.stderr,
        )
        return 2
    issues = validate_all()
    errors = [i for i in issues if i.level == "error"]
    for issue in issues:
        stream = sys.stderr if issue.level == "error" else sys.stdout
        print(("ERROR " if issue.level == "error" else "WARN  ") + str(issue), file=stream)
    files = sorted({i.file for i in issues}) or ["snapshot.json", "software.json", "billing.json",
                                                 "comparisons.json", "canonical.json", "requests.json"]
    if errors:
        print(f"\n失败：{len(errors)} 个错误（涉及 {len(files)} 个文件）。", file=sys.stderr)
        return 1
    print(f"通过：{len(files)} 个文件，0 个错误。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
