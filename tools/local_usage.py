"""Opt-in monthly usage from local client logs. No text, ids or paths in HTTP output."""
import hashlib
import os
import json
import threading
import re
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

SOURCES = {'WorkBuddy': '.workbuddy/projects', 'CodeBuddy': '.codebuddy/projects',
           'Claude Code': '.claude/projects', 'Codex': '.codex/sessions'}
_lock = threading.Lock()
_cache = {}


def _safe_dir(root):
    return not root.parent.is_symlink() and not root.is_symlink() and root.is_dir()


def detect(home=None):
    """Only check known directory names. Do not open logs until the user opts in."""
    home = home or Path.home()
    names = []
    for name, folder in SOURCES.items():
        root = home / folder
        try:
            if (_safe_dir(root) or (name == 'CodeBuddy' and _safe_dir(root.parent / 'logs'))
                    or (name == 'Claude Code' and any(_desktop_roots(home)))):
                names.append(name)
        except OSError:
            continue
    return names


def _time(value):
    if isinstance(value, (float, int)):
        return datetime.fromtimestamp(value / 1000 if value > 1e11 else value)
    return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone().replace(tzinfo=None)


def _count(n):
    if type(n) is not int or n < 0:
        raise ValueError('invalid token count')
    return n


def _model(raw):
    # Never forward arbitrary metadata or free text from a client log.
    if not isinstance(raw, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._:/+-]{0,79}', raw):
        return '未标注'
    prefix, _, short = raw.partition('/')
    return short if short and prefix.lower() in _ROUTE_PREFIXES else raw


_DESKTOP_APPS = ('Claude', 'Claude-3p') + tuple(
    app for app in os.getenv('TOKENBOOK_DESKTOP_APPS', '').split(',')
    if re.fullmatch(r'Claude-[A-Za-z0-9_-]{1,48}', app)
)
_ROUTE_PREFIXES = frozenset(
    name.strip().lower() for name in os.getenv('TOKENBOOK_MODEL_PREFIXES', '').split(',') if name.strip()
)
_SESSION_ID = re.compile(r'[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}', re.I)


def _desktop_roots(home):
    base = home / 'Library/Application Support'
    if not _safe_dir(base):
        return
    for app in _DESKTOP_APPS:
        root = base / app / 'claude-code-sessions'
        if _safe_dir(root):
            yield root


def _session_key(value):
    if isinstance(value, str) and _SESSION_ID.fullmatch(value):
        return hashlib.blake2s(value.lower().encode(), digest_size=16).digest()
    return None


def _desktop_index(home):
    """Code-only session metadata links SDK calls to Desktop. Never use activity as usage."""
    sessions = set()
    encrypted = False
    for root in _desktop_roots(home):
        for account in root.iterdir():
            if not _safe_dir(account):
                continue
            for folder in account.iterdir():
                if not _safe_dir(folder):
                    continue
                for path in folder.glob('local*'):
                    try:
                        if path.is_symlink() or not path.is_file():
                            continue
                        if path.suffix == '.enc':
                            encrypted = True
                            continue
                        if not re.fullmatch(r'local_[a-fA-F0-9-]{36}\.json', path.name) or path.stat().st_size > 4194304:
                            continue
                        obj = json.loads(path.read_bytes())
                        if not isinstance(obj, dict) or not _session_key(obj.get('cliSessionId')):
                            continue
                        prior = obj.get('priorCliSessionIds')
                        ids = [obj['cliSessionId'], obj.get('lastAssistantCliSessionId')]
                        if isinstance(prior, list):
                            ids.extend(prior)
                        sessions.update(filter(None, map(_session_key, ids)))
                    except (OSError, ValueError, RecursionError):
                        continue
    return sessions, encrypted


def _events(source, path, start, sessions=frozenset()):
    result, desktop = {}, set()
    previous = None
    context_model = None
    invalid = 0
    with path.open('rb') as stream:
        for line in stream:
            if source == 'Codex':
                if b'"token_count"' not in line and b'"turn_context"' not in line:
                    continue
            elif b'"usage"' not in line:
                continue
            try:
                item = json.loads(line)
                if source == 'Codex':
                    payload = item.get('payload') or {}
                    if item.get('type') == 'turn_context':
                        context_model = payload.get('model')
                        continue
                    if item.get('type') != 'event_msg' or payload.get('type') != 'token_count':
                        continue
                    info = payload.get('info') or {}
                    if not info.get('total_token_usage'):
                        continue
                    model = _model(info.get('model') or payload.get('model') or context_model)
                    total = _count(info['total_token_usage']['total_tokens'])
                    if total == previous:
                        continue
                    last = (info.get('last_token_usage') or {}).get('total_tokens')
                    # The cumulative counter includes previous turns and can reset after compaction.
                    count = _count(last) if last is not None else total - (previous if previous and previous < total else 0)
                    previous = total
                    key = (item['timestamp'], total)
                else:
                    msg = item.get('message')
                    if not isinstance(msg, dict) or not isinstance(msg.get('usage'), dict):
                        continue
                    usage = msg['usage']
                    model = _model(msg.get('model') or (item.get('providerData') or {}).get('model') or item.get('model'))
                    if source == 'Claude Code':
                        if item.get('type') != 'assistant':
                            continue
                        key = msg.get('id') or item.get('uuid')
                        count = _count(usage['input_tokens']) + _count(usage['output_tokens'])
                        count += sum(_count(usage.get(k, 0)) for k in ('cache_creation_input_tokens', 'cache_read_input_tokens'))
                    else:
                        key = (item.get('providerData') or {}).get('messageId') or item.get('id')
                        count = _count(usage['total_tokens'])
                if not key or not count:
                    continue
                at = _time(item['timestamp'])
                if at.date() < start:
                    continue
                digest = hashlib.blake2s(str(key).encode(), digest_size=16).digest()
                if source == 'Claude Code' and (
                        item.get('entrypoint') in ('claude-desktop', 'claude-desktop-3p')
                        or _session_key(item.get('sessionId')) in sessions):
                    desktop.add(digest)
                if digest not in result or count >= result[digest][1]:
                    result[digest] = (at, count, model)
            except (AttributeError, KeyError, ValueError, TypeError, OverflowError, OSError):
                invalid += 1
    return result, invalid, desktop


_BUDDY_CALL = re.compile(
    rb'^\[(\d{1,2})/(\d{1,2})/(\d{4}), (\d{1,2}):(\d{2}):(\d{2}) ([AP]M)\.(\d{3})\] '
    rb'\[Info\] \[pid=\d+\] \[ModelProvider\]\s+(\{.*\})\s*$')


def _buddy_calls(path, start):
    """Read completed calls only. SSE, compaction counters and debug echoes overlap these events."""
    result, invalid = {}, 0
    with path.open('rb') as stream:
        for line in stream:
            if b'agent.model_call.completed' not in line:
                continue
            match = _BUDDY_CALL.fullmatch(line)
            if not match:
                continue
            try:
                item = json.loads(match[9])
                if (not isinstance(item, dict) or item.get('service') != 'agent-cli'
                        or item.get('event_name') != 'agent.model_call.completed' or item.get('result') != 'success'):
                    continue
                key = item.get('conversation_message_id')
                count = _count(item['total_tokens'])
                if not isinstance(key, str) or not key.strip() or not count:
                    continue
                if count != _count(item['input_tokens']) + _count(item['output_tokens']):
                    raise ValueError('inconsistent usage')
                month, day, year, hour, minute, second = map(int, match.groups()[:6])
                if not 1 <= hour <= 12:
                    raise ValueError('invalid 12-hour time')
                hour = hour % 12 + (12 if match[7] == b'PM' else 0)
                at = datetime(year, month, day, hour, minute, second, int(match[8])*1000)
                if at.date() < start:
                    continue
                digest = hashlib.blake2s(key.encode(), digest_size=16).digest()
                result.setdefault(digest, (at, count, _model(item.get('model'))))
            except (ValueError, KeyError, TypeError, OverflowError):
                invalid += 1
    return result, invalid, ()


def _buddy_log_files(root):
    if root.is_symlink() or root.parent.is_symlink() or not root.is_dir():
        return
    for folder in root.iterdir():
        if folder.is_symlink() or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', folder.name) or not folder.is_dir():
            continue
        for path in folder.glob('*.log'):
            if not path.is_symlink() and path.is_file():
                yield path


def _summary(totals, today, last):
    first = today.replace(day=1)
    return {'month': sum(n for (day, _), n in totals.items() if day >= first) or None,
            'today': sum(n for (day, _), n in totals.items() if day == today) or None,
            'daily': [{'date': day.isoformat(), 'model': model, 'tokens': n}
                      for (day, model), n in sorted(totals.items())],
            'last': last.strftime('%m-%d %H:%M') if last else None}


def snapshot(home=None, now=None):
    now = now or datetime.now()
    home = home or Path.home()
    first = now.date().replace(day=1)
    start = min(first, now.date() - timedelta(days=29))
    rows, current = [], {}
    with _lock:
        for name, folder in SOURCES.items():
            root = home / folder
            events = {}
            skipped = 0
            touched = nonempty = encrypted = False
            desktop_keys, sessions = set(), frozenset()
            if name == 'Claude Code':
                try:
                    linked, encrypted = _desktop_index(home)
                    sessions = frozenset(linked)
                except OSError:
                    # An inaccessible Desktop profile must not hide readable project logs.
                    skipped += 1
            try:
                logs = root.parent / 'logs'
                if not (_safe_dir(root) or sessions or encrypted or (name == 'CodeBuddy' and _safe_dir(logs))):
                    continue
                def sources():
                    if _safe_dir(root):
                        for path in root.rglob('*.jsonl'):
                            yield path, False
                    if name == 'CodeBuddy':
                        for path in _buddy_log_files(logs):
                            yield path, True
                for path, runtime in sources():
                    try:
                        if path.is_symlink() or not path.is_file():
                            continue
                        stat = path.stat()
                        modified = datetime.fromtimestamp(stat.st_mtime).date()
                        if modified == now.date() and not runtime:
                            touched = True
                            nonempty |= stat.st_size > 0
                        if modified < start:
                            continue
                        tag = (path, stat.st_mtime_ns, stat.st_size, start, sessions)
                        if tag not in _cache:
                            _cache[tag] = _buddy_calls(path, start) if runtime else _events(name, path, start, sessions)
                        data, bad, marked = current[tag] = _cache[tag]
                        desktop_keys.update(marked)
                        skipped += bad
                        for key, rec in data.items():
                            if key not in events or rec[1] > events[key][1]:
                                events[key] = rec
                    except OSError:
                        skipped += 1
            except OSError:
                skipped += 1
            totals, desktop = Counter(), Counter()
            last = desktop_last = None
            for key, (at, count, model) in events.items():
                if at <= now:
                    totals[at.date(), model] += count
                    last = max(last, at) if last else at
                    if key in desktop_keys:
                        desktop[at.date(), model] += count
                        desktop_last = max(desktop_last, at) if desktop_last else at
            activity = 'recorded' if last and last.date() == now.date() else (
                'empty' if touched and not nonempty else 'no_usage' if touched else 'no_log')
            row = {'name': name, 'skipped': skipped, 'activity': activity, **_summary(totals, now.date(), last)}
            if name == 'Claude Code':
                cutoff = now.date() - timedelta(days=29)
                recent = sum(n for (day, _), n in desktop.items() if day >= cutoff) or None
                row['desktop'] = {'encrypted': encrypted, 'recent': recent,
                                  **_summary(desktop, now.date(), desktop_last)}
            rows.append(row)
        _cache.clear()
        _cache.update(current)
    return {'enabled': True, 'as_of': now.isoformat(timespec='seconds'), 'rows': rows}
