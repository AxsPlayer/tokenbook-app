#!/usr/bin/env python3
"""领额度落点体检：每个「去领」点开之后，那一页是不是真能领。

为什么要有这个：offers.js 是人工维护的，写一条 url 的时候人是看着活动页写的，
几个月后厂商把活动页改成文档、或者域名换了，页面上还是那颗「去领」——点过去
只有一段说明，人在那儿找不到按钮，最后怀疑是自己不会用。

判定只有三档：
  ok    落地页有领取 / 登录 / 注册 / 控制台之类的可操作控件，或者被送到登录页
  warn  打得开，但通篇没有一个能点的入口（多半是文档页或宣传页）
  fail  打不开、404、报错页

用法：
  python3 tools/check_offers.py            # 全查（要联网，约两分钟）
  python3 tools/check_offers.py --only modelscope-daily
  python3 tools/check_offers.py --json     # 给脚本用

有 warn / fail 时退出码为 1——它适合放进发版前的自查，不适合放进 check.sh
（那个要求离线可跑）。
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OFFERS = ROOT / "web" / "offers.js"
EGO = shutil.which("ego-browser") or str(Path.home() / ".local" / "bin" / "ego-browser")
PER_SITE_TIMEOUT = 30

JS = """
const fs = await import("node:fs/promises");
const SITES = __SITES__;
const OUT = __OUT__;
const task = await taskSpace("领额度落点体检");
const page = task.page("p1");
const out = [];
for (const s of SITES) {
  const rec = { id: s.id, url: s.url };
  try {
    await page.goto(s.url, { timeout: 25000 });
    await page.waitForTimeout(1200);
    Object.assign(rec, await page.evaluate(() => {
      const vis = (el) => { const r = el.getBoundingClientRect(); return r.width > 2 && r.height > 2; };
      const t = (s) => (s || "").replace(/\\s+/g, " ").trim();
      const ctrls = [...document.querySelectorAll("button, a, [role=button], input[type=submit]")].filter(vis);
      const pick = (re) => [...new Set(ctrls.map((el) => t(el.innerText || el.value))
        .filter((x) => x && x.length <= 16 && re.test(x)))].slice(0, 4);
      const body = t(document.body.innerText);
      return {
        final: location.href,
        title: document.title.slice(0, 60),
        claim: pick(/签到|领取|立即领|免费领|免费额度|Claim|Check in/i),
        auth: pick(/登录|注册|Sign in|Log in|Sign up/i),
        console: pick(/控制台|Console|Dashboard|工作台|个人中心|API Key|创建密钥|创建令牌|在线体验|开始使用|立即体验/i),
        body_len: body.length,
        body_head: body.slice(0, 120),
      };
    }));
  } catch (e) {
    rec.error = String(e.message || e).slice(0, 140);
  }
  out.push(rec);
}
await fs.writeFile(OUT, JSON.stringify(out), "utf8");
console.log("__RESULT__" + out.length);
"""

LOGIN_HINT = re.compile(r"/(login|signin|sign-in|account/login|register)", re.I)
DOC_HINT = re.compile(r"文档|Documentation|更新日志|Changelog|指南|Guide|参考|Reference|公告", re.I)


def read_offers() -> list[dict]:
    """从 offers.js 里读条目。前端是唯一数据源，不另存一份。"""
    text = OFFERS.read_text(encoding="utf-8")
    items = []
    for block in re.split(r"\n  \{\n", text)[1:]:

        def field(name: str) -> str:
            m = re.search(name + r":\s*'([^']*)'", block)
            return m.group(1) if m else ""

        if not field("id"):
            continue
        items.append({
            "id": field("id"),
            "vendor": field("vendor"),
            "mode": field("mode"),
            "app": field("app"),
            "url": field("url"),
        })
    return items


def classify(rec: dict) -> tuple[str, str]:
    """ok / warn / fail。

    最容易被骗过的是「文档页页头也挂一个登录按钮」——所以路径先判：
    落在 /docs、/posts、/news 这类路径上，就是文档，页头有登录也不算能领。
    """
    if rec.get("error"):
        return "fail", rec["error"]
    title = rec.get("title") or ""
    head = rec.get("body_head") or ""
    if re.search(r"404|出错了|not found|页面不存在", title + " " + head, re.I):
        return "fail", "落地是 404 / 报错页"
    if (rec.get("body_len") or 0) < 60:
        return "fail", "页面几乎是空的"

    parsed = urlparse(rec.get("final") or rec.get("url") or "")
    path = parsed.path.lower()
    host = (parsed.hostname or "").lower()
    # 文档站三种长相：docs.x.com、x.docs.y.com、x.com/docs/...，都要认出来。
    doc_path = bool(re.search(r"/(docs?|documentation|help|news|posts?|blog|changelog|wiki)(/|$)", path))
    doc_host = host.startswith(("docs.", "help.", "developer.")) or bool(
        re.search(r"(^|\.)docs\.", host))
    doc_title = bool(DOC_HINT.search(title))

    if rec.get("claim"):
        return "ok", "有领取控件：" + "、".join(rec["claim"][:3])
    if doc_path or doc_host or doc_title:
        return "warn", "落点是文档 / 公告页，不是领取页"
    if rec.get("console"):
        return "ok", "有控制台入口：" + "、".join(rec["console"][:3])
    if rec.get("auth"):
        return "ok", "有登录 / 注册入口：" + "、".join(rec["auth"][:3])
    if LOGIN_HINT.search(rec.get("final") or ""):
        return "ok", "被送到登录页，登录后即达"
    if re.search(r"领取|签到|额度|余额|积分|体验|控制台", head):
        return "ok", "页面内容对得上（额度 / 体验入口）"
    return "warn", "没找到任何可操作控件"


def probe(sites: list[dict]) -> list[dict]:
    if not sites:
        return []
    # 结果写文件而不是从 stdout 读：一次查十几条时 stdout 会被截断，
    # 截掉正好是开头的记号，于是「明明跑完了却报没结果」。
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        out_path = fh.name
    script = JS.replace("__SITES__", json.dumps(
        [{"id": s["id"], "url": s["url"]} for s in sites], ensure_ascii=False))
    script = script.replace("__OUT__", json.dumps(out_path))
    try:
        proc = subprocess.run(
            [EGO, "nodejs"], input=script, capture_output=True, text=True,
            timeout=PER_SITE_TIMEOUT * len(sites) + 90,
        )
        try:
            return json.loads(Path(out_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("浏览器没返回结果：" + ((proc.stderr or proc.stdout or "")[-300:])) from exc
    finally:
        Path(out_path).unlink(missing_ok=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="检查领额度条目的落点是否真能领")
    ap.add_argument("--only", default="", help="只查这几条，逗号分隔 id")
    ap.add_argument("--json", action="store_true", dest="as_json", help="输出 JSON")
    args = ap.parse_args()

    items = read_offers()
    # 客户端条目的按钮是「打开」，不跳网页；被动发放不需要人去点，但落点仍要能看到额度。
    targets = [i for i in items if i["url"] and not i["app"]]
    if args.only:
        want = {s.strip() for s in args.only.split(",") if s.strip()}
        targets = [i for i in targets if i["id"] in want]
        if not targets:
            print("没有匹配的条目：" + args.only, file=sys.stderr)
            return 2

    results = probe(targets)
    rows = []
    for rec in results:
        level, why = classify(rec)
        item = next(i for i in targets if i["id"] == rec["id"])
        rows.append({"id": rec["id"], "vendor": item["vendor"], "mode": item["mode"],
                     "url": item["url"], "final": rec.get("final", ""),
                     "level": level, "why": why})

    if args.as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    else:
        width = max(len(r["vendor"]) for r in rows) if rows else 8
        print(f"{'':2s}{'产品'.ljust(width)}  {'档':4s} 说明")
        for r in rows:
            mark = {"ok": "✓", "warn": "!", "fail": "✗"}[r["level"]]
            print(f"{mark:2s}{r['vendor'].ljust(width)}  {r['level']:4s} {r['why']}")
            if r["level"] != "ok" and r["final"] and r["final"] != r["url"]:
                print(f"  {'':{width}}       实际落到 {r['final'][:90]}")
        bad = [r for r in rows if r["level"] != "ok"]
        print(f"\n{len(rows)} 条，{len(rows) - len(bad)} 条可领，{len(bad)} 条要看" if bad
              else f"\n{len(rows)} 条全部可领。")
    return 1 if any(r["level"] != "ok" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
