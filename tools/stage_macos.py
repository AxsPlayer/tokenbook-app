"""Create a new macOS runtime outside Documents without replacing an existing release."""
import os
import plistlib
import shutil
import sys
import tempfile
from pathlib import Path

if __package__:
    from . import labels
else:
    import labels

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home()
BASE = HOME / 'Library/Application Support/tokenbook'


def main():
    os.umask(0o077)
    # A GitHub ZIP has no .git metadata. Only package public resources, never accounts or caches.
    files = ['server.py', 'LICENSE']
    patterns = ('web/*.js', 'web/*.css', 'web/*.html', 'web/*.svg', 'web/*/*.svg',
                'tools/*.py', 'tools/*.js', 'tools/*.sh', 'tools/ops.example.json',
                'tools/eval_suites/*.json', 'tools/launchd/*.plist', 'tools/collector/*.py',
                'tools/collector/*.sh', 'tools/collector/*.mjs', 'tools/collector/launchd/*.plist',
                'tools/collector/accounts.example.json', 'tools/collector/catalog.json',
                'tools/collector/learned_rules.seed.json', 'tools/collector/bin/open')
    files.extend(str(p.relative_to(ROOT)) for pattern in patterns for p in ROOT.glob(pattern))
    files.extend('data/' + name + '.json' for name in ('billing', 'canonical', 'comparisons',
                 'monthly-costs', 'requests', 'snapshot', 'software', 'spend-history'))
    for required in ('server.py', 'web/index.html', 'tools/start_macos.py', 'tools/local_usage.py'):
        if not (ROOT / required).is_file():
            raise RuntimeError('下载包不完整，缺少 ' + required)
    BASE.mkdir(parents=True, exist_ok=True)
    runtime = Path(tempfile.mkdtemp(prefix='release-', dir=BASE))
    for item in filter(None, files):
        src, dst = ROOT / item, runtime / item
        if src.resolve() != src or not src.is_file() or runtime.resolve() not in dst.resolve().parents:
            raise RuntimeError(f'无法部署 {item}')
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dst)
    logs = HOME / 'Library/Logs/tokenbook'
    if not logs.is_dir():
        logs.mkdir(parents=True)
    template = ROOT / 'tools/launchd/com.tokenbook.serve.example.plist'
    spec = plistlib.loads(template.read_bytes())
    spec['WorkingDirectory'] = str(runtime)
    spec['ProgramArguments'] = [sys.executable, str(runtime / 'server.py')]
    env = spec['EnvironmentVariables']
    env['HOME'] = str(HOME)
    env['TOKENBOOK_READ_ONLY'] = '1'
    env['MM_AUTO_RELOAD'] = '0'
    env['PATH'] = env['PATH'].replace('/Users/YOU', str(HOME))
    if shutil.which('node'):
        env['PATH'] += ':' + str(Path(shutil.which('node')).parent)
    spec['Umask'] = 0o077
    for key in ('StandardErrorPath', 'StandardOutPath'):
        spec[key] = spec[key].replace('/Users/YOU', str(HOME))
    agent = HOME / 'Library/LaunchAgents/com.tokenbook.serve.plist'
    if not agent.parent.is_dir():
        agent.parent.mkdir(parents=True)
    print('运行目录', runtime)
    if any(os.path.lexists(agent.parent / (name + '.plist')) for name in labels.candidates('serve')):
        print('保留现有服务配置。更新前先核对新模板与旧配置。新模板位于', runtime / agent.name)
        agent = runtime / agent.name
    else:
        print('首次加载可在项目目录运行 bash "启动 Tokenbook.command"。')
    with agent.open('xb') as f:
        plistlib.dump(spec, f)
    print('新账本建议放在', HOME / 'tokenbook-ledger')


if __name__ == '__main__':
    main()
