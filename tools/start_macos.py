"""Interactive macOS launcher. Never replace a listener or a user LaunchAgent."""
import argparse
import http.client
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import time
import tempfile

if __package__:
    from . import labels
else:
    import labels

ROOT = Path(__file__).resolve().parents[1]
BASE = 'http://127.0.0.1:8770/'
SERVER = labels.active_label('serve')
COLLECT = labels.active_label('collect-hourly')
REGISTERED = ('running', 'waiting', 'failed')


def agent_file(label):
    return Path.home() / 'Library/LaunchAgents' / (label + '.plist')


def service_info(label):
    if sys.platform != 'darwin':
        return {'state': 'unsupported'}
    try:
        p = subprocess.run(['/bin/launchctl', 'print', f'gui/{os.getuid()}/{label}'],
                           capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return {'state': 'unknown'}
    if p.returncode:
        if 'Could not find service' not in p.stderr:
            return {'state': 'unknown'}
        return {'state': 'inactive' if agent_file(label).is_file() else 'absent'}
    pid = re.search(r'^\s*pid = (\d+)', p.stdout, re.M)
    last = re.search(r'^\s*last exit code = (\d+)', p.stdout, re.M)
    return {'state': 'running' if pid else 'failed' if last and int(last[1]) else 'waiting',
            'current': bool(pid and int(pid[1]) == os.getpid())}


def diagnostics():
    return {'server': service_info(SERVER), 'collector': service_info(COLLECT)}


def probe():
    """Distinguish a free port from an unrelated HTTP service, including redirects."""
    conn = http.client.HTTPConnection('127.0.0.1', 8770, timeout=3)
    try:
        try:
            conn.connect()
        except ConnectionRefusedError:
            return None
        conn.request('GET', '/api/meta')
        response = conn.getresponse()
        if response.status == 200:
            meta = json.loads(response.read(1024 * 1024))
            if (isinstance(meta, dict) and isinstance(meta.get('data_source'), dict)
                    and isinstance(meta.get('validation'), dict) and 'canonical' in meta
                    and 'settings' in meta and 'files' in meta):
                return meta
    except (ValueError, OSError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    raise RuntimeError('8770 已被其他程序占用或未能确认服务身份。已保留原进程，请检查端口后重试。')


def activate(label, *, check_only=False):
    file = agent_file(label)
    state = service_info(label)['state']
    if state in REGISTERED and not check_only:
        return True
    if state == 'absent':
        return False
    if state != 'inactive' and not (check_only and state in ('waiting', 'failed')):
        raise RuntimeError(f'{label} 注册状态未知，已跳过。')
    peers = labels.candidates('serve') if label == SERVER else (
        *labels.candidates('collect-hourly'), *labels.candidates('collect'))
    inactive_peers = []
    for peer in peers:
        if peer == label:
            continue
        peer_state = service_info(peer)['state']
        if peer_state == 'inactive':
            inactive_peers.append(peer)
        elif peer_state != 'absent':
            raise RuntimeError(f'请先核对 {peer}，已避免重复注册。')
    info = file.lstat()
    if file.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise RuntimeError(f'{file.name} 所有者或权限异常，已保留原文件。')
    config = plistlib.loads(file.read_bytes())
    args = config.get('ProgramArguments') if isinstance(config, dict) else None
    if (not isinstance(args, list) or len(args) < 2 or not all(isinstance(a, str) for a in args)
            or config.get('Label') != label or config.get('Program', args[0]) != args[0]
            or not all(Path(p).is_absolute() and Path(p).is_file() for p in args[:2])
            or not os.access(args[0], os.X_OK)):
        raise RuntimeError(f'{file.name} 中的程序路径或标签不正确，请检查原配置。')
    if label == COLLECT:
        script = Path(args[1]).name
        hourly = ((script == 'collect.py' and args[2:4] == ['--tier', 'hourly'])
                  or (script == 'run_interval.sh' and args[2:] == ['hourly']))
        if (not hourly or config.get('RunAtLoad') or config.get('KeepAlive') or '--ignore-lock' in args
                or config.get('StartInterval') != 3600 or any(k in config for k in (
                    'WatchPaths', 'QueueDirectories', 'StartCalendarInterval', 'StartOnMount',
                    'Sockets', 'MachServices', 'LaunchEvents'))):
            raise RuntimeError('小时采集有自定义触发条件或跳过锁，已保留原配置并跳过。')
    domain = f'gui/{os.getuid()}'
    disabled = subprocess.run(['/bin/launchctl', 'print-disabled', domain],
                              capture_output=True, text=True, timeout=3)
    if disabled.returncode or not disabled.stdout.strip():
        raise RuntimeError('无法确认登录项是否禁用，已跳过。')
    def is_disabled(name):
        return re.search(rf'"{re.escape(name)}"\s*=>\s*(disabled|true)\b', disabled.stdout)

    # 旧版文件可保留供回退，只有明确禁用且未加载时才允许共存。
    for peer in inactive_peers:
        if not is_disabled(peer) or service_info(peer)['state'] != 'inactive':
            raise RuntimeError(f'请先核对 {peer}，已避免重复注册。')
    if config.get('Disabled') or is_disabled(label):
        raise RuntimeError(f'{label} 已禁用，请检查「系统设置 → 通用 → 登录项与扩展」。')
    if check_only:
        return config
    if label == SERVER and probe() is not None:
        raise RuntimeError('已有面板占用 8770，已保留原进程。')
    p = subprocess.run(['/bin/launchctl', 'bootstrap', domain, str(file)],
                       capture_output=True, text=True, timeout=12)
    if p.returncode:
        print(f'{label} 加载返回 {p.returncode}', (p.stderr or p.stdout).strip())
        print('请在当前登录用户的终端重试，并检查「系统设置 → 通用 → 登录项与扩展」。')
    return service_info(label)['state'] in REGISTERED


HOURLY_ARGS = ['--tier', 'hourly', '--scheduled', '--rules-only', '--no-shot', '--no-login-prompt']


def refresh_hourly():
    file = agent_file(COLLECT)
    state = service_info(COLLECT)['state']
    if state not in ('inactive', 'waiting', 'failed'):
        raise RuntimeError('小时采集未安装、正在运行或状态未知，未更新。')
    config = activate(COLLECT, check_only=True)
    if not config:
        raise RuntimeError('小时采集未安装。')
    args = config['ProgramArguments']
    if Path(args[1]).resolve() != (ROOT / 'tools/collector/collect.py').resolve():
        raise RuntimeError('请在小时任务对应的运行副本中执行刷新。')
    if args[2:] == HOURLY_ARGS:
        print('小时任务参数已是最新。')
        return
    tail = iter(args[4:])
    for flag in tail:
        if flag in ('--only', '--channels'):
            value = next(tail, '')
            if value and not value.startswith('-'):
                continue
        if flag not in ('--rules-only', '--no-login-prompt', '--no-shot', '--no-llm', '--no-learn'):
            raise RuntimeError('小时任务有自定义参数，已保留原配置。')
    before = file.read_bytes()
    if plistlib.loads(before) != config or service_info(COLLECT)['state'] != state:
        raise RuntimeError('小时任务状态已变化，已取消。')
    config['ProgramArguments'] = args[:2] + HOURLY_ARGS

    def replace(data):
        with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as tmp:
            tmp.write(data)
        os.replace(tmp.name, file)

    registered = state in REGISTERED
    if registered:
        subprocess.run(['/bin/launchctl', 'bootout', f'gui/{os.getuid()}/{COLLECT}'], check=True, timeout=12)
    try:
        replace(plistlib.dumps(config))
        if registered and not activate(COLLECT):
            raise RuntimeError('小时任务未重新注册。')
    except Exception:
        replace(before)
        if registered and service_info(COLLECT)['state'] == 'inactive':
            activate(COLLECT)
        raise
    print('已更新小时任务参数。')


def repair_login(meta):
    failed = False
    for label in (SERVER, COLLECT):
        try:
            state = service_info(label)['state']
            if state == 'absent' and label == COLLECT:
                print('未安装小时采集，保持原状。')
                continue
            if label == SERVER and meta and state != 'running':
                raise RuntimeError('已保留现有面板。请在原终端正常退出临时实例后重试。')
            if state not in REGISTERED and not activate(label):
                raise RuntimeError('未注册，请核对现有登录项文件。')
            if label == SERVER and not meta:
                wait_ready()
            state = service_info(label)['state']
            if state not in ('running', 'waiting') or (label == SERVER and state != 'running'):
                raise RuntimeError(f'当前状态为 {state}，请检查日志。')
            print(label, state)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, plistlib.InvalidFileException) as exc:
            failed = True
            print(label, exc)
    if failed:
        raise RuntimeError('部分登录项未就绪，未停止任何实例或改写配置。')


def show(meta, open_browser):
    src = meta['data_source']
    route = 'welcome' if not src.get('external') else 'overview' if meta['validation'].get('ok') else 'settings'
    url = BASE + '#/' + route
    print('示例账本，请先建立个人账本。' if route == 'welcome' else '账本需要检查。' if route == 'settings' else '个人账本就绪。', url, flush=True)
    if open_browser:
        subprocess.run(['/usr/bin/open', url], check=False)


def wait_ready(child=None):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if child and child.poll() is not None:
            break
        meta = probe()
        if meta:
            return meta
        time.sleep(0.25)
    raise RuntimeError('服务没有正常响应，请查看 ~/Library/Logs/tokenbook/server.log 并确认账本位置允许后台访问。')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--no-open', action='store_true')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--foreground', action='store_true', help='不安装登录项，仅在当前终端运行')
    mode.add_argument('--repair-login', action='store_true', help='仅重新注册已有登录项，不强制启用或立即采集')
    mode.add_argument('--refresh-hourly', action='store_true', help='仅刷新本运行副本的小时任务参数')
    args = parser.parse_args()
    os.umask(0o077)
    if args.refresh_hourly:
        return refresh_hourly()
    meta = probe()
    if args.repair_login:
        if sys.platform != 'darwin':
            raise RuntimeError('仅 macOS 支持登录项修复。')
        return repair_login(meta)
    if meta:
        print('复用现有面板。登录项状态可在设置中查看。修复已有登录项可用 bash "启动 Tokenbook.command" --repair-login。')
        show(meta, not args.no_open)
        return
    if not args.foreground and sys.platform == 'darwin':
        try:
            if all(service_info(name)['state'] == 'absent' for name in labels.candidates('serve')):
                import stage_macos
                stage_macos.main()
            if agent_file(COLLECT).is_file() and service_info(COLLECT)['state'] == 'inactive':
                print('小时采集未加载。确认没有其他采集计划后，可运行 bash "启动 Tokenbook.command" --repair-login。')
            if activate(SERVER):
                info = service_info(SERVER)
                if info['state'] != 'running':
                    subprocess.run(['/bin/launchctl', 'kickstart', f'gui/{os.getuid()}/{SERVER}'], timeout=8)
                show(wait_ready(), not args.no_open)
                return
        except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError, plistlib.InvalidFileException) as exc:
            print('常驻启动未完成。', exc)
        if service_info(SERVER)['state'] in ('running', 'waiting', 'failed'):
            raise RuntimeError('系统已注册服务但尚未就绪，请检查 server.log。已避免重复启动。')
        meta = probe()
        if meta:
            show(meta, not args.no_open)
            return
    print('临时运行中。请保留终端窗口，按 Control+C 停止。', flush=True)
    env = os.environ.copy()
    env.setdefault('TOKENBOOK_READ_ONLY', '1')
    env.setdefault('MM_AUTO_RELOAD', '0')
    child = subprocess.Popen([sys.executable, str(ROOT / 'server.py')], cwd=ROOT, env=env)
    try:
        show(wait_ready(child), not args.no_open)
        raise SystemExit(child.wait())
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=5)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (RuntimeError, OSError, subprocess.SubprocessError, plistlib.InvalidFileException) as exc:
        raise SystemExit(str(exc))
