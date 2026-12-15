"""网页采集驱动：默认用本机 Chrome 的 DevTools 协议，也可以选 ego lite。

两个驱动产出一致的证据文件，上层（collect.py / rules.py）不需要知道自己用的是哪个：

    <outdir>/<id>.txt         URL、标题、页面快照
    <outdir>/<id>.png         截图（只在证据轮）
    <outdir>/<id>.rows.json   账单表格（账户标了 bills 才有）
    <outdir>/_manifest.jsonl  每个账户一行，登录态、落点、字数

快照只保留可见文案的层级，一行一个节点：

    root
      container
        text "余额 12,340 积分"
        button "退出登录"

规则只认引号里的文字，所以换驱动不影响规则；反过来说，快照必须把可见文字
**全部**吐出来，漏一句就可能少读一个数。这也是这里不用无障碍树的原因：
无障碍树会丢掉没有语义角色的文本节点，而余额经常就长在那种节点里。

只用 Python 标准库：一个够用的 WebSocket 客户端 + JSON-RPC。不装 npm 包，
不依赖 playwright。
"""
from __future__ import annotations

import base64
import http.client
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import data_path  # noqa: E402

NAV_TIMEOUT = 25          # 秒：单页导航上限。站慢就慢，不无限等。
PAGE_SETTLE = 2500        # 毫秒：导航完再等一会儿，SPA 首屏常常在这之后才渲染
SHOT_MAX_HEIGHT = 4200    # 截图高度上限：账单页能上万像素，按原样截会出几十 MB 的图

CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/snap/bin/chromium",
)


class DriverError(RuntimeError):
    """驱动层失败：找不到浏览器、连不上、协议超时。由调用方决定是跳过还是中止。"""


def find_chrome() -> str | None:
    """按「环境变量 → 常见安装路径 → PATH」找可用的 Chromium 内核浏览器。"""
    explicit = os.environ.get("TOKENBOOK_CHROME") or os.environ.get("CHROME_PATH")
    if explicit and Path(explicit).exists():
        return explicit
    if sys.platform == "darwin":
        for p in CHROME_CANDIDATES:
            if Path(p).exists():
                return p
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium",
                     "chromium-browser", "microsoft-edge", "msedge"):
            found = shutil.which(name)
            if found:
                return found
        if sys.platform.startswith("win"):
            for base in (os.environ.get("PROGRAMFILES", ""), os.environ.get("PROGRAMFILES(X86)", ""),
                         os.environ.get("LOCALAPPDATA", "")):
                if not base:
                    continue
                for rel in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
                    p = Path(base) / rel
                    if p.exists():
                        return str(p)
    return None


def profile_dir() -> Path:
    """采集用的独立浏览器配置目录。

    不用你日常那个 Chrome：那是你的浏览器，登录态、扩展、书签都在里面，
    自动化不该借道进去。这里是一个专属配置，第一次登录一次，之后一直复用。
    """
    d = data_path.config_dir() / "chrome-profile"
    d.mkdir(parents=True, exist_ok=True)
    try:
        d.chmod(0o700)
    except OSError:
        pass
    return d


# --------------------------------------------------------------- WebSocket
class _WS:
    """够用的 WebSocket 客户端：文本帧、分片、ping/pong、关闭。"""

    def __init__(self, url: str, timeout: float = 30):
        u = urlsplit(url)
        self.host = u.hostname or "127.0.0.1"
        self.port = u.port or 80
        path = u.path or "/"
        if u.query:
            path += "?" + u.query
        self.sock = socket.create_connection((self.host, self.port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise DriverError("浏览器没回握手指令，可能不是调试端口")
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        status_line = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status_line:
            raise DriverError(f"WebSocket 握手被拒：{status_line.decode('latin-1')}")
        self._buf = rest

    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(min(65536, max(4096, n - len(self._buf))))
            if not chunk:
                raise DriverError("浏览器连接已断开")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _send_frame(self, payload: bytes, opcode: int = 0x1) -> None:
        mask = os.urandom(4)
        n = len(payload)
        header = bytes([0x80 | opcode])
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", n)
        self.sock.sendall(header + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def send_text(self, text: str) -> None:
        self._send_frame(text.encode())

    def recv_text(self) -> str:
        msg = b""
        while True:
            b1, b2 = self._read(2)
            fin = b1 & 0x80
            opcode = b1 & 0x0F
            masked = b2 & 0x80
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if masked else None
            payload = self._read(ln)
            if mask:
                payload = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
            if opcode == 0x9:      # ping
                self._send_frame(payload, 0xA)
                continue
            if opcode == 0xA:      # pong
                continue
            if opcode == 0x8:
                raise DriverError("浏览器主动关闭了连接")
            msg += payload
            if fin:
                return msg.decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self._send_frame(b"", 0x8)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


# -------------------------------------------------------------------- CDP
class _CDP:
    def __init__(self, ws_url: str):
        self.ws = _WS(ws_url)
        self._id = 0

    def call(self, method: str, params: dict | None = None, session: str | None = None,
             timeout: float = 60) -> dict:
        self._id += 1
        msg = {"id": self._id, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.ws.send_text(json.dumps(msg))
        deadline = time.time() + timeout
        while True:
            left = deadline - time.time()
            if left <= 0:
                raise DriverError(f"{method} 超时（{timeout:.0f}s）")
            self.ws.sock.settimeout(max(1.0, min(left, 10.0)))
            try:
                data = json.loads(self.ws.recv_text())
            except socket.timeout:
                continue
            if data.get("id") == self._id:
                if data.get("error"):
                    raise DriverError(f"{method}: {data['error'].get('message')}")
                return data.get("result", {}) or {}
            # 事件：当前不用，但别因为收到事件就以为没响应
    def close(self) -> None:
        self.ws.close()


def _http_json(url: str, timeout: float = 5) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _probe_endpoint(profile: Path) -> str | None:
    """端口可能被复用，须同时匹配专用配置记录的浏览器实例路径。"""
    try:
        port_text, endpoint = (profile / "DevToolsActivePort").read_text().splitlines()
        port = int(port_text)
        if not 0 < port <= 65535 or not endpoint.startswith("/devtools/browser/"):
            return None
        version = _http_json(f"http://127.0.0.1:{port}/json/version", timeout=2)
        expected = f"ws://127.0.0.1:{port}{endpoint}"
        if isinstance(version, dict) and version.get("webSocketDebuggerUrl") == expected:
            return expected
    except (OSError, ValueError, http.client.HTTPException):
        pass
    return None


def _launch_chrome(exe: str, profile: Path) -> tuple[subprocess.Popen | None, str]:
    """起一个带调试端口的 Chrome。端口交给系统分配（--remote-debugging-port=0），
    从 DevToolsActivePort 读回来，避免和别人抢固定端口。"""
    endpoint = _probe_endpoint(profile)
    if endpoint is not None:
        return None, endpoint
    started = subprocess.Popen(
        [
            exe,
            "--remote-debugging-port=0",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--window-size=1440,1200",
            # 后台试读无需桌面窗口。登录则由 open_login 使用同一专用配置显式打开。
            "--headless=new",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        endpoint = _probe_endpoint(profile)
        status = started.poll()
        if endpoint is not None:
            return (started if status is None else None), endpoint
        if status is not None:
            if os.path.lexists(profile / "SingletonLock"):
                raise DriverError(
                    f"Chrome 已退出（退出码 {status}），Tokenbook 专用配置 chrome-profile 存在锁，"
                    "无法连接调试端口。若专用登录窗口仍打开，请关闭该窗口后重试，无需关闭日常浏览器。")
            raise DriverError(f"Chrome 启动后退出（退出码 {status}），未找到可用的专用调试端口")
        time.sleep(0.3)
    started.terminate()
    try:
        started.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    raise DriverError("Chrome 30 秒内没打开调试端口")


_GRAB_JS = r"""
(async (cfg) => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const txt = (el) => ((el.innerText || el.textContent || "") + "").trim();

  for (const label of cfg.clicks || []) {
    try {
      const all = [...document.querySelectorAll("a,button,[role=button],li,span,div")];
      const hit = all.find((e) => txt(e) === label && e.offsetParent !== null);
      if (hit) hit.click();
    } catch (e) {}
    await sleep(1800);
  }

  if (cfg.waitFor) {
    const re = new RegExp(cfg.waitFor, "i");
    const deadline = Date.now() + (cfg.waitTimeout || 12000);
    while (Date.now() < deadline) {
      if (re.test(document.body ? document.body.innerText : "")) break;
      await sleep(600);
    }
  }

  let rows = null;
  if (cfg.bills) {
    if (cfg.billsWait) await sleep(cfg.billsWait);
    rows = [];
    const pages = Math.max(1, Number(cfg.pages) || 1);
    for (let p = 1; p <= pages; p++) {
      const sel = cfg.table || "table";
      for (const t of [...document.querySelectorAll(sel)]) {
        for (const tr of t.querySelectorAll("tr")) {
          const cells = [...tr.querySelectorAll("th,td")].map((c) => (c.innerText || "").trim());
          if (cells.length) rows.push(cells);
        }
      }
      if (p >= pages) break;
      let clicked = false;
      const lis = [...document.querySelectorAll("li,a,button")]
        .filter((e) => e.offsetParent !== null && txt(e) === String(p + 1));
      if (lis.length) { lis[0].click(); clicked = true; }
      if (!clicked) break;
      await sleep(2200);
    }
  }

  let apiBody = null;
  if (cfg.api && cfg.api.url) {
    try {
      const headers = {};
      const auth = cfg.api.auth || {};
      if (auth.header && auth.fromCookie) {
        const m = document.cookie.match(new RegExp("(?:^|; )" + auth.fromCookie + "=([^;]*)"));
        if (m) headers[auth.header] = decodeURIComponent(m[1]);
      }
      const r = await fetch(cfg.api.url, { headers, credentials: "include" });
      apiBody = await r.text();
    } catch (e) {
      apiBody = "ERROR " + (e && e.message ? e.message : e);
    }
  }

  const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "META", "LINK", "TITLE"]);
  const clean = (s) => String(s || "").replace(/\s+/g, " ").trim().replace(/"/g, "'");
  const shown = (el) => {
    try {
      const st = getComputedStyle(el);
      if (st.display === "none" || st.visibility === "hidden" || st.opacity === "0") return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 || r.height > 0;
    } catch (e) { return true; }
  };
  const lines = [];
  const roleOf = (el) => {
    const tag = el.tagName;
    if (/^H[1-6]$/.test(tag) || el.getAttribute("role") === "heading") return "heading";
    if (tag === "BUTTON" || el.getAttribute("role") === "button") return "button";
    return "container";
  };
  // 返回这个节点产生的行；没有文字的分支整棵丢掉——布局用的嵌套 div 能占掉
  // 上千行，把真正有数字的那几行挤到文件后面去。
  const walk = (el, depth) => {
    if (depth > 48 || SKIP.has(el.tagName) || !shown(el)) return [];
    const role = roleOf(el);
    const pad = "  ".repeat(depth);
    if (role !== "container") {
      const label = clean(el.innerText || el.textContent || el.getAttribute("aria-label"));
      return label ? [pad + role + ' "' + label + '"'] : [];
    }
    const kids = [];
    for (const node of el.childNodes) {
      if (node.nodeType === 3) {
        const t = clean(node.nodeValue);
        if (t) kids.push("  ".repeat(depth + 1) + 'text "' + t + '"');
      } else if (node.nodeType === 1) {
        for (const line of walk(node, depth + 1)) kids.push(line);
      }
      if (kids.length > 12000) break;
    }
    if (!kids.length) return [];
    return [pad + "container"].concat(kids);
  };
  if (document.body) {
    lines.push("root");
    for (const line of walk(document.body, 1)) lines.push(line);
  }
  let total = 0;
  const capped = [];
  for (const line of lines) {
    total += line.length + 1;
    if (total > 400000 || capped.length >= 12000) break;
    capped.push(line);
  }

  return {
    url: location.href,
    title: document.title || "",
    snap: capped.join("\n"),
    rows,
    apiBody,
  };
})(__CFG__)
"""


def _eval(cdp: _CDP, session: str, expression: str, timeout: float = 60) -> dict:
    res = cdp.call(
        "Runtime.evaluate",
        {"expression": expression, "awaitPromise": True, "returnByValue": True,
         "timeout": int(timeout * 1000)},
        session=session,
        timeout=timeout + 10,
    )
    if res.get("exceptionDetails"):
        detail = res["exceptionDetails"]
        msg = (detail.get("exception") or {}).get("description") or detail.get("text") or "页面脚本报错"
        raise DriverError(str(msg).splitlines()[0][:300])
    return res.get("result", {}).get("value") or {}


_LOGIN_HOST = ("auth.openai.com", "accounts.x.ai", "login.x.com", "login.openai.com")
_LOGIN_URL_RE = r"/(login|signin|sign-in|log-in|auth|unified-login)(\b|/|\?)"
_STRONG_LOGIN_RE = (
    r"(登录以继续|登录后继续|请先登录|立即登录|扫码登录|"
    r"sign in to continue|log in to continue|dashboard_auth_required|auth_required|"
    r'dialog\s+"[^"]*登录)'
)
_WEAK_LOGIN_RE = r"(登录\s*/\s*注册|登录后|点击登录)"


def _host(u: str) -> str:
    try:
        return urlsplit(u).hostname or ""
    except ValueError:
        return ""


def _is_login_url(url: str) -> bool:
    import re
    if re.search(_LOGIN_URL_RE, url or "", re.I):
        return True
    return _host(url) in _LOGIN_HOST


# 同一个产品挂多个域名的（登录在 auth.*，设置页在另一个域），按组算同一个站点，
# 否则每次跳转都会被判成「跑错站点了」。
_SITE_GROUPS = (
    ("chatgpt.com", "chat.openai.com", "openai.com"),
    ("grok.com", "x.ai"),
)


def _in_group(host: str, group: tuple[str, ...]) -> bool:
    return any(host == g or host.endswith("." + g) for g in group)


def _same_site(actual: str, expected: str) -> bool:
    a, e = _host(actual), _host(expected)
    if not a or not e:
        return True
    if a == e or a.endswith("." + e) or e.endswith("." + a):
        return True
    for group in _SITE_GROUPS:
        if _in_group(a, group) and _in_group(e, group):
            return True
    return False


def _needs_login(url: str, body: str, hints: list[str]) -> tuple[bool, str]:
    """登录判定：URL 直指登录路由 / 页面明确要求登录 / 弱信号且读不到余额文案。
    hint 只用来判断「这段文字像不像余额」，不能拿来否决登录。"""
    import re
    if _is_login_url(url):
        return True, "url"
    low = body.lower()
    if re.search(_STRONG_LOGIN_RE, body, re.I | re.M):
        return True, "strong"
    if hints:
        has_hint = any(str(h).lower() in low for h in hints)
    else:
        has_hint = True
    if not has_hint and re.search(_WEAK_LOGIN_RE, body, re.I):
        return True, "weak"
    return False, ""


def _shoot(cdp: _CDP, session: str, path: Path) -> str | None:
    """整页截图：先把视口拉高到内容高度，再截一次。超高页面按上限截。"""
    try:
        size = _eval(cdp, session,
                     "({w: Math.min(document.documentElement.clientWidth || 1440, 1600),"
                     f" h: Math.min(Math.max(document.body ? document.body.scrollHeight : 900, 900), {SHOT_MAX_HEIGHT})}})",
                     timeout=15)
        w = int(size.get("w") or 1440)
        h = int(size.get("h") or 900)
        cdp.call("Emulation.setDeviceMetricsOverride",
                 {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False},
                 session=session)
        shot = cdp.call("Page.captureScreenshot", {"format": "png", "fromSurface": True},
                        session=session, timeout=60)
        path.write_bytes(base64.b64decode(shot.get("data") or ""))
        cdp.call("Emulation.clearDeviceMetricsOverride", session=session)
        return str(path)
    except Exception as err:  # 截图失败不该让整轮采集失败
        return f"ERROR: {err}"


def capture(accounts: list[dict], outdir: Path, shots: bool = True) -> list[dict]:
    """逐账户抓一遍，返回 manifest 列表（和 ego 通道同构）。"""
    outdir.mkdir(parents=True, exist_ok=True)
    exe = find_chrome()
    if not exe:
        raise DriverError("没找到 Chrome：装一个 Chrome 或 Edge，或用 TOKENBOOK_CHROME 指定可执行文件")
    profile = profile_dir()
    started, endpoint = _launch_chrome(exe, profile)
    manifest: list[dict] = []
    cdp = None
    try:
        cdp = _CDP(endpoint)
        for account in accounts:
            aid = account.get("id") or "unknown"
            entry = {"id": aid, "ok": False, "url": account.get("url", ""),
                     "startedAt": time.strftime("%Y-%m-%dT%H:%M:%S")}
            session = None
            target = None
            try:
                target = cdp.call("Target.createTarget", {"url": "about:blank"})["targetId"]
                session = cdp.call("Target.attachToTarget",
                                   {"targetId": target, "flatten": True})["sessionId"]
                cdp.call("Page.enable", session=session)
                cdp.call("Runtime.enable", session=session)
                cdp.call("Page.navigate", {"url": account["url"]}, session=session, timeout=NAV_TIMEOUT)
                # 等 readyState 完成再看页面：SPA 的首次渲染常常晚于 load 事件
                deadline = time.time() + NAV_TIMEOUT
                while time.time() < deadline:
                    state = _eval(cdp, session, "document.readyState", timeout=10)
                    if state == "complete":
                        break
                    time.sleep(0.3)
                time.sleep((account.get("waitMs") or PAGE_SETTLE) / 1000.0)

                cfg = {k: account.get(k) for k in
                       ("clicks", "waitFor", "waitTimeout", "bills", "billsWait", "pages", "table", "api")}
                cfg = {k: v for k, v in cfg.items() if v is not None}
                data = _eval(cdp, session, _GRAB_JS.replace("__CFG__", json.dumps(cfg, ensure_ascii=False)),
                             timeout=180)
                url = data.get("url") or account["url"]
                title = data.get("title") or ""
                body = data.get("snap") or ""
                api_body = data.get("apiBody")

                if data.get("rows") is not None:
                    (outdir / f"{aid}.rows.json").write_text(
                        json.dumps(data["rows"], ensure_ascii=False, indent=1), encoding="utf-8")

                api_note = ""
                if api_body and not str(api_body).startswith("ERROR") and len(str(api_body)) < 400000:
                    api_note = f"\nAPI-RESPONSE: {api_body}\n"
                elif api_body:
                    api_note = f"\nAPI-RESPONSE: {str(api_body)[:300]}\n"
                (outdir / f"{aid}.txt").write_text(
                    f"URL: {url}\nTITLE: {title}\n\n{body}{api_note}", encoding="utf-8")

                screenshot = _shoot(cdp, session, outdir / f"{aid}.png") if shots else None
                login_required, via = _needs_login(url, body, account.get("hint") or [])
                entry.update({"ok": True, "url": url, "title": title, "chars": len(body),
                              "screenshot": screenshot, "login_required": login_required})
                if via:
                    entry["login_via"] = via
                if not _is_login_url(url) and not _same_site(url, account["url"]):
                    entry.update({"ok": False,
                                  "error": f"打开 {account['url']} 后停在了另一个站点：{url}"})
            except Exception as err:  # 一个账户失败不连累其它账户
                entry["error"] = str(err)[:400]
            finally:
                if session:
                    try:
                        cdp.call("Target.closeTarget", {"targetId": target}, timeout=15)
                    except Exception:
                        pass
            manifest.append(entry)
            print(json.dumps(entry, ensure_ascii=False))
    finally:
        (outdir / "_manifest.jsonl").write_text(
            "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in manifest), encoding="utf-8")
        if cdp is not None:
            # 复用登录窗口时只关本轮创建的标签页，保留用户正在使用的窗口。
            if started is not None:
                try:
                    cdp.call("Browser.close", timeout=5)
                except Exception:
                    pass
            cdp.close()
        if started is not None:
            try:
                started.wait(timeout=10)
            except subprocess.TimeoutExpired:
                started.terminate()
    return manifest


def open_login(urls: list[str], outdir: Path | None = None) -> bool:
    """把登录页推到可见窗口里交给用户。用的是同一个采集配置目录，
    所以这里登完，下一轮采集直接就带着登录态。"""
    exe = find_chrome()
    if not exe or not urls:
        return False
    profile = profile_dir()
    login = subprocess.Popen(
        [
            exe,
            "--remote-debugging-port=0",
            "--new-window",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--window-size=1280,960",
            *urls,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        return login.wait(timeout=1) == 0
    except subprocess.TimeoutExpired:
        return True
