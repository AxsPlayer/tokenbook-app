"""macOS arm64 预览版构建。默认使用目标 Mac 的 Python，内嵌模式须显式提供独立发行版。"""
import hashlib
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
import tomllib

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PREFIX = Path(os.environ['TOKENBOOK_PYTHON_ROOT']) if os.environ.get('TOKENBOOK_PYTHON_ROOT') else None


def run(*args):
    subprocess.run(args, check=True)


def icon(target):
    image = Image.new('RGBA', (1520, 1520))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((120, 120, 1400, 1400), 336, '#D41F35')
    for y, length, color in [(440, 672, '#ffffff'), (676, 470, '#f7d7db'), (912, 269, '#efafb6')]:
        draw.rounded_rectangle((423, y, 423 + length, y + 168), 84, color)
    draw.ellipse((911, 894, 1113, 1096), '#ffffff')
    image.save(target, format='ICNS')


def stage(resources):
    runtime = resources / 'runtime'
    tracked = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode().split('\0')
    patterns = ('web/*.js', 'web/*.css', 'web/*.html', 'web/*.svg', 'web/*/*.svg',
                'tools/*.py', 'tools/ops.example.json', 'tools/eval_suites/*.json',
                'tools/collector/*.py', 'tools/collector/*.mjs', 'tools/collector/*.sh',
                'tools/collector/accounts.example.json', 'tools/collector/catalog.json',
                'tools/collector/learned_rules.seed.json', 'tools/collector/bin/open')
    items = {'server.py', 'LICENSE'}
    items.update(str(p.relative_to(ROOT)) for pattern in patterns for p in ROOT.glob(pattern)
                 if str(p.relative_to(ROOT)) in tracked and not p.name.startswith('test_'))
    for required in ['web/index.html', 'tools/start_macos.py', 'tools/local_usage.py', 'tools/ledger_io.py']:
        if required not in items:
            raise RuntimeError('缺失运行文件 ' + required)
    digest = hashlib.sha256()
    items.update('data/' + n + '.json' for n in ['billing', 'canonical', 'comparisons',
                 'monthly-costs', 'requests', 'snapshot', 'software', 'spend-history'])
    for name in sorted(items):
        src, dst = ROOT / name, runtime / name
        if src.resolve() != src or not src.is_file():
            raise RuntimeError(name)
        content = src.read_bytes()
        if name.startswith('data/') and content != subprocess.check_output(['git', 'show', 'HEAD:' + name], cwd=ROOT):
            raise RuntimeError('拒绝打包变更过的示例账本 ' + name)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(content)
        dst.chmod(src.stat().st_mode & 0o755)
        digest.update(name.encode() + b'\0' + hashlib.sha256(content).digest())
    (resources / 'release').write_text(digest.hexdigest()[:20])
    shutil.copyfile(HERE / 'desktop.py', resources / 'desktop.py')


def python_runtime(contents):
    source = PREFIX / 'lib/python3.13'
    lib = contents / 'Resources/lib/python3.13'
    frameworks = contents / 'Frameworks'
    frameworks.mkdir()
    lib.mkdir(parents=True)
    for p in source.iterdir():
        if p.name.startswith('_sysconfigdata') or p.name in {'sitecustomize.py', 'usercustomize.py'}:
            continue
        if p.suffix == '.py' or p.name == 'LICENSE.txt':
            shutil.copyfile(p, lib / p.name)
        elif (p / '__init__.py').is_file() and p.name not in {'ensurepip', 'idlelib', 'tkinter', 'turtledemo', 'venv', 'test', 'site-packages'}:
            for mod in p.rglob('*.py'):
                rel = mod.relative_to(source)
                if {'tests', 'test'} & set(rel.parts):
                    continue
                (lib / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(mod, lib / rel)
    (lib / 'lib-dynload').symlink_to('../../../Frameworks')
    python = contents / 'MacOS/python3'
    binaries = {python: PREFIX / 'bin/python3'}
    for module in (source / 'lib-dynload').glob('*.so'):
        if not module.name.startswith(('_test', '_xx', 'xx', '_tkinter.', '_curses', 'readline.', '_ctypes_test.')):
            binaries[frameworks / module.name] = module
    while binaries:
        dest, src = binaries.popitem()
        if dest.exists():
            continue
        shutil.copyfile(src, dest)
        dest.chmod(0o755)
        deps = subprocess.check_output(['otool', '-L', dest], text=True).splitlines()[1:]
        changes = []
        for line in deps:
            dep = line.strip().split(' (')[0]
            if dep.startswith(('/usr/lib/', '/System/')):
                continue
            if not dep.startswith(('@rpath/', '@loader_path/')):
                raise RuntimeError(dep)
            name = Path(dep).name
            if name == dest.name:
                continue
            binaries[frameworks / name] = PREFIX / 'lib' / name
            changes.extend(['-change', dep, '@loader_path/../Frameworks/' + name])
        if changes:
            run('install_name_tool', *changes, dest)
        run('codesign', '--force', '--sign', '-', dest)


def main(out):
    if platform.machine() != 'arm64' or sys.version_info[:2] != (3, 11):
        raise RuntimeError('请使用 macOS arm64 Python 3.11')
    out.mkdir(parents=True)
    version = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']['version']
    app = out / 'Tokenbook.app'
    contents = app / 'Contents'
    resources = contents / 'Resources'
    resources.mkdir(parents=True)
    (contents / 'MacOS').mkdir()
    info = dict(CFBundleExecutable='Tokenbook', CFBundleName='Tokenbook', CFBundleIdentifier='com.tokenbook.desktop',
                CFBundlePackageType='APPL', CFBundleVersion=version, CFBundleShortVersionString=version,
                CFBundleIconFile='Tokenbook.icns', LSMinimumSystemVersion='12.0', NSHighResolutionCapable=True)
    (contents / 'Info.plist').write_bytes(plistlib.dumps(info))
    icon(resources / 'Tokenbook.icns')
    stage(resources)
    run('clang', '-arch', 'arm64', '-mmacosx-version-min=12.0', '-fobjc-arc', '-framework', 'Cocoa',
        HERE / 'Tokenbook.m', '-o', contents / 'MacOS/Tokenbook')
    if PREFIX and '--local-python' not in sys.argv:
        python_runtime(contents)
    for path in contents.rglob('*'):
        if path.is_file() and os.fsencode(Path.home()) in path.read_bytes():
            raise RuntimeError('包含本机路径 ' + str(path))
    run('codesign', '--force', '--sign', '-', app)
    run('codesign', '--verify', '--deep', '--strict', app)
    run(sys.executable, '-B', HERE / 'smoke_macos.py', app)
    dmg = out / f'Tokenbook-{version}-arm64.dmg'
    tmp = Path(tempfile.mkdtemp(prefix='.image-', dir=out))
    shutil.copytree(app, tmp / app.name, symlinks=True)
    (tmp / 'Applications').symlink_to('/Applications')
    raw = out / '.image.dmg'
    run('hdiutil', 'makehybrid', '-hfs', '-hfs-volume-name', 'Tokenbook', '-o', raw, tmp)
    run('hdiutil', 'convert', raw, '-format', 'UDZO', '-o', dmg)
    run('hdiutil', 'verify', dmg)
    print(dmg, hashlib.sha256(dmg.read_bytes()).hexdigest())


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve())
