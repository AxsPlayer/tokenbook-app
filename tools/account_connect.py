"""Product discovery and opt-in first sync. Browser authentication stays in EgoLite."""
from __future__ import annotations

import hashlib
import json
import os
import plistlib
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from ledger_io import write_json_atomic

ROOT = Path(__file__).resolve().parents[1]
WEB = ('web', 'bills', 'subscriptions')
CHANNELS = WEB + ('cli',)
ACTIVE = ('opening', 'waiting', 'syncing')
LOCK = threading.RLock()
_jobs = {}


def detected(product, clients, env):
    pid = product['id']
    hints = []
    if pid == 'workbuddy':
        hints.extend(name + ' 本机记录' for name in ('WorkBuddy', 'CodeBuddy') if name in clients)
    if pid == 'openai-pending' and 'Codex' in clients:
        hints.append('检测到 Codex，请确认是否使用 ChatGPT 账户')
    binary = (product.get('cli') or {}).get('binary')
    if binary and env.get(binary):
        hints.append('已安装 ' + Path(env[binary]).name)
    if pid == 'libtv-vip' and env.get('libtv'):
        hints.append('已安装 libtv')
    for name in {'workbuddy': ('WorkBuddy', 'CodeBuddy'), 'openai-pending': ('ChatGPT',),
                 'antigravity': ('Antigravity',), 'jimeng-vip': ('即梦AI',),
                 'deepseek-api': ('DeepSeek',)}.get(pid, ()):
        if any((base / (name + '.app')).is_dir() for base in (Path('/Applications'), Path.home() / 'Applications')):
            hints.append('已安装 ' + name + ('，请确认是否使用 API' if name == 'DeepSeek' else ''))
    return hints


def entry_id(product, ch):
    return (product.get(ch) or {}).get('id') or product['id']


def enabled(product, accounts):
    return [ch for ch in product['channels'] if any(
        isinstance(a, dict) and a.get('id') == entry_id(product, ch) and a.get('enabled', True) is True
        for a in accounts.get(ch) or [])]


def read(path):
    try:
        obj = json.loads(path.read_text(encoding='utf-8'))
        return obj if isinstance(obj, dict) else {}
    except (ValueError, OSError):
        return {}


def schedule_ready():
    if sys.platform != 'darwin':
        return False
    import start_macos as startup
    try:
        spec = plistlib.loads(startup.agent_file(startup.COLLECT).read_bytes())
        args = spec.get('ProgramArguments', [])
        return ('--scheduled' in args and str(ROOT / 'tools/collector/collect.py') in args
                and spec.get('StartInterval') == 3600
                and startup.service_info(startup.COLLECT)['state'] in ('waiting', 'running'))
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False


def configure(product, channels, accounts, wizard, env):
    """Only a catalog entry may supply navigation targets or commands."""
    if not isinstance(channels, list) or any(ch not in CHANNELS or ch not in product['channels'] for ch in channels):
        raise ValueError('请选择该产品支持的采集范围')
    if not set(product['channels']).intersection(CHANNELS) or product.get('deprecated'):
        raise ValueError('此产品暂不支持直接连接')
    if channels and product.get('placeholder'):
        raise ValueError('请先配置该产品的组织地址')
    if set(channels).intersection(WEB):
        if not env.get('ego-browser'):
            raise ValueError('未找到 EgoLite，请先安装并启用 ego-browser')
        if os.environ.get('TOKENBOOK_WEB_DRIVER', 'ego') != 'ego':
            raise ValueError('当前服务通过环境变量指定了其他浏览器，请先取消该设置')
    if 'cli' in channels and not env.get(product['cli']['binary']):
        raise ValueError('未找到该产品的命令行工具')
    fresh = wizard.build_accounts([product['id']], {'products': [product]}, env)
    for ch, entries in fresh.items():
        if ch not in CHANNELS:
            continue
        row = entries[0]
        if ch in channels and ch in WEB and (not row.get('url', '').startswith('https://') or '<' in row['url']):
            raise ValueError('请先配置正确的官网地址')
        rows = accounts.setdefault(ch, [])
        if not isinstance(rows, list) or not all(isinstance(v, dict) for v in rows):
            raise ValueError('账户清单格式有误，未覆盖原文件')
        found = [i for i, old in enumerate(rows) if old.get('id') == row['id']]
        if len(found) > 1:
            raise ValueError('同一个产品有重复配置，请先检查账户清单')
        if ch not in channels and found:
            rows[found[0]]['enabled'] = False
        elif channels:
            row['enabled'] = ch in channels
            if ch == 'subscriptions' and row.get('items'):
                row['items'] = [product['id']]
            if found:
                old = rows[found[0]]
                if ch == 'bills' and type(old.get('pages')) is int:
                    row['pages'] = min(50, max(1, old['pages']))
                if ch == 'cli':
                    row = {**old, **row}
                rows[found[0]] = row
            else:
                rows.append(row)
    return accounts


def open_login(product, channels, ego):
    first = 'bills' if 'bills' in channels else next(ch for ch in WEB if ch in channels)
    target = [{'id': product['id'], 'name': product['name'], 'url': product[first]['url']}]
    template = (ROOT / 'tools/collector/login_flow.mjs').read_text(encoding='utf-8')
    proc = subprocess.run([ego, 'nodejs'], input=template.replace('__LOGINS__', json.dumps(target)),
                          text=True, capture_output=True, timeout=100)
    if proc.returncode:
        return False
    # EgoLite 0.6.4 sends console.log to stderr even on successful hand-off.
    for line in reversed((proc.stderr + '\n' + proc.stdout).splitlines()):
        try:
            report = json.loads(line)
        except ValueError:
            continue
        if isinstance(report, dict) and product['id'] in (report.get('opened') or []):
            if sys.platform == 'darwin':
                subprocess.run(['/usr/bin/open', '-a', 'ego lite'], capture_output=True, timeout=10)
            return True
    return False


def outcome(run, product, channels):
    """Never infer success from an existing balance or a zero exit code."""
    if not read(run / 'run-complete.json').get('finished_at'):
        return 'error', '未确认本轮写入，请稍后重新连接。', False
    evidence = read(run / 'channel-results.json')
    captures = read(run / 'capture-summary.json')
    notes, good, login = [], 0, False
    for ch in channels:
        aid = entry_id(product, ch)
        row = next((r for r in captures.get(ch, []) if r.get('id') == aid), {})
        value = evidence.get(product['id'], {}).get(ch) or evidence.get(aid, {}).get(ch)
        name = {'web': '额度', 'cli': '命令行用量', 'bills': '账单', 'subscriptions': '订阅'}[ch]
        if row.get('login_required'):
            login = True
            notes.append(name + '需要登录')
        elif value and row.get('ok') is not False:
            good += 1
            notes.append(f'核对了 {value} 条账单' if ch == 'bills' else name + '已同步')
        elif row.get('ok') is False:
            notes.append(name + '读取失败')
        elif ch == 'bills':
            notes.append({
                'openai-pending': '未核实网页订阅发票，请确认购买渠道、付款状态和币种。应用商店购买需查原商店',
                'antigravity': '未核实 Google Play 的 AI 套餐付款，请核对购买账号、套餐和币种',
            }.get(product['id'], '未识别到已付款订单，请核对官网账单'))
        else:
            notes.append(name + '未核验')
    phase = 'ok' if good == len(channels) else 'partial' if good else 'error'
    return phase, '，'.join(notes), login


def state(data, pid):
    with LOCK:
        job = _jobs.get((data, pid))
        return dict(job['state']) if job else {}


def recent_runs(data):
    """Latest completed evidence by channel. Never share status between ledgers."""
    ledger_id = hashlib.sha256(str(data.resolve()).encode()).hexdigest()
    results = {}
    for base in ('collect', 'probe'):
        root = ROOT / 'scratch' / base
        if not root.is_dir():
            continue
        for run in sorted(root.glob('20*'), reverse=True)[:30]:
            meta = read(run / 'run-complete.json')
            if meta.get('ledger_id') != ledger_id or not meta.get('finished_at'):
                continue
            captures = read(run / 'capture-summary.json')
            for ch, rows in captures.items():
                for row in rows or []:
                    key = (row.get('id'), ch)
                    if meta['finished_at'] > results.get(key, ('',))[0]:
                        results[key] = (meta['finished_at'], run)
    return results


def describe(data, product, channels, recent):
    current = state(data, product['id'])
    if current.get('phase') in ACTIVE:
        return current
    if not channels:
        return {'phase': 'idle', 'note': '已暂停自动采集，保留历史记录。'}
    times, messages, verified = [], [], 0
    for ch in channels:
        pair = recent.get((entry_id(product, ch), ch))
        if not pair:
            messages.append({'web': '额度', 'bills': '账单', 'subscriptions': '订阅', 'cli': '命令行'}.get(ch, '数据') + '待同步')
            continue
        stamp, run = pair
        times.append(stamp)
        phase, note, _ = outcome(run, product, [ch])
        verified += int(phase == 'ok')
        messages.append(note)
    if not times or current.get('updated_at', '') >= max(times):
        return current
    phase = 'ok' if verified == len(channels) else 'partial' if verified else 'error'
    return {'phase': phase, 'note': '，'.join(messages), 'updated_at': max(times)}


def run_once(data, product, channels, run):
    cmd = [sys.executable, str(ROOT / 'tools/collector/collect.py'), '--only', product['id'],
           '--channels', ','.join(channels), '--rules-only', '--web-driver', 'ego', '--no-shot',
           '--no-login-prompt', '--no-prune', '--no-learn', '--wait-lock', '1', '--run-dir', str(run)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240,
                          env={**os.environ, 'MODEL_DATA_DIR': str(data)})
    if proc.returncode:
        return 'error', '采集未完成，请检查浏览器和账本写入权限。', False
    return outcome(run, product, channels)


def start(data, product, channels, ego, new_run, finished):
    pid = product['id']
    key = (data, pid)
    web = bool(set(channels).intersection(WEB))
    event = threading.Event()
    job = {'stop': event}

    def update(phase, note):
        with LOCK:
            job['state'] = {'phase': phase, 'note': note,
                            'updated_at': datetime.now().astimezone().isoformat(timespec='seconds')}

    def work():
        try:
            if web:
                if not open_login(product, channels, ego):
                    update('error', 'EgoLite 未能打开官网，请检查浏览器和网络后重试。')
                    return
                update('waiting', '请在 EgoLite 官网完成登录，已登录的账户会自动同步。')
                if event.wait(6):
                    return
            for attempt in range(12):
                if event.is_set() or not set(channels).issubset(enabled(product, read(data / 'accounts.json'))):
                    update('idle', '采集范围已变更')
                    return
                update('syncing', '正在核对登录状态并同步所选数据…')
                run = new_run()
                phase, note, login = run_once(data, product, channels, run)
                if event.is_set():
                    return
                # Some login overlays have no redirect. Allow two extra checks for delayed rendering.
                retry = (login or (phase == 'error' and attempt < 2)) and web
                if not retry or attempt == 11:
                    update(phase, note + ('，请重新连接。' if login else ''))
                    threading.Thread(target=finished, name='ops-after-connect', daemon=True).start()
                    return
                update('waiting', note + '。请在 EgoLite 完成登录，稍后自动检查。')
                if event.wait(min(12 + 4 * attempt, 30)):
                    return
        except subprocess.TimeoutExpired:
            update('error', '浏览器或采集超时，请重新连接。')
        except Exception:
            update('error', '连接中断，请检查 EgoLite 和本机账本后重试。')

    with LOCK:
        old = _jobs.get(key)
        if old:
            old['stop'].set()
        _jobs[key] = job
        if not channels:
            update('idle', '已暂停后续采集，保留历史记录。')
        else:
            update('opening' if web else 'syncing', '正在打开 EgoLite…' if web else '正在同步…')
            threading.Thread(target=work, name='connect-' + pid, daemon=True).start()
        return state(data, pid)
