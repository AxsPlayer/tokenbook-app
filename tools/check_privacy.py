#!/usr/bin/env python3
"""检查完整 Git 索引。--history 额外检查所有引用可达的对象。"""
import argparse
import os
import re
import subprocess
import sys


ORDER = re.compile(r'(?<![A-Za-z0-9])ORD_[0-9]{14,}[A-Za-z0-9]*|(?<![0-9])[0-9]{23}(?![0-9])', re.I)
HOME = re.compile(r'(?i)(?:/(?:Users|home|Volumes)/|[a-z]:[\\/]+Users[\\/]+)([\w.@-]+)')
EXAMPLES = {'you', 'yourname', 'yourusername', 'your_username', 'user', 'username',
            'example', 'demo', 'test', 'xxx', 'placeholder', '用户名', '你的用户名'}
EMAIL = re.compile(r'(?<![a-zA-Z0-9_+.%~-])[a-zA-Z0-9_+.%~-]+@([a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)+)')
RESERVED = ('example.com', 'example.org', 'example.net', 'example', 'invalid', 'test', 'localhost')
CONFIG = re.compile(r'(?i)(?:\.env(?:\..+)?|(?:data|ops)\.local\.json|accounts\.json|learned_rules\.json|credentials(?:\.json)?|secrets?\.(?:json|ya?ml|toml)|id_(?:rsa|ed25519|ecdsa)|.+\.(?:p12|pfx|private\.md))')
KEYS = [
    ('私钥', re.compile(r'-----BEGIN (?:[A-Z0-9-]+ )*PRIVATE KEY-----')),
    ('访问密钥', re.compile(r'(?:sk-(?:proj-|ant-)?[\w-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[\w]{30,}|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{35}|xox[baprs]-[\w-]{20,}|sk_live_[A-Za-z0-9]{16,})')),
    ('凭据赋值', re.compile(r'''(?i)\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|secret[_-]?key|password|webhook[_-]?secret)\b["']?\s*[:=]\s*["']?([a-z0-9_+/=.-]{16,})''')),
    ('Webhook', re.compile(r'https://[^\s/]+/(?:open-apis/bot/v2/hook|services)/[a-zA-Z0-9_/-]{20,}')),
]


def findings(text):
    for match in ORDER.finditer(text):
        value = match[0]
        if len(set(value)) > 1 and not value.upper().startswith(('000', 'ORD_000', '1234567890' * 2 + '123')):
            yield '订单号'
    for match in HOME.finditer(text):
        name = match[1].lower()
        if match[0].lower().startswith('/volumes/') and (name in {'data', '不存在的盘'} or name.startswith('example-')):
            continue
        if name not in EXAMPLES:
            yield '个人路径'
    for match in EMAIL.finditer(text):
        if match[0].startswith('git@') and text.startswith(':', match.end()):
            continue
        domain = match[1].lower()
        if domain != 'users.noreply.github.com' and not any(domain == d or domain.endswith('.' + d) for d in RESERVED):
            yield '邮箱'
    for kind, pattern in KEYS:
        for match in pattern.finditer(text):
            if match.lastindex and match[1].lower().startswith(('example_', 'your_', 'placeholder_', 'test_')):
                continue
            yield kind


def git(*args):
    return subprocess.check_output(['git', '--no-replace-objects', *args], stderr=subprocess.DEVNULL,
                                   env=dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL=''))


def index_entries():
    for entry in git('ls-files', '--cached', '--stage', '--full-name', '-z', ':/').split(b'\0'):
        if entry:
            meta, path = entry.split(b'\t', 1)
            mode, oid, _ = meta.split()
            yield mode, oid, path.decode('utf-8', 'replace')


def objects(oids):
    # 每批只请求一个对象，避免一次载入整段历史或管道互锁。
    with subprocess.Popen(['git', '--no-replace-objects', 'cat-file', '--batch'],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env=dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='')) as proc:
        for oid in oids:
            proc.stdin.write(oid + b'\n')
            proc.stdin.flush()
            actual, kind, size = proc.stdout.readline().split()
            body = proc.stdout.read(int(size))
            if actual != oid or proc.stdout.read(1) != b'\n':
                raise ValueError
            yield oid, kind, body
        proc.stdin.close()
        if proc.wait():
            raise ValueError


def tree_names(body, width):
    pos = 0
    while pos < len(body):
        end = body.index(b'\0', pos)
        yield body[pos:end].split(b' ', 1)[1].decode('utf-8', 'replace')
        pos = end + 1 + width


LOCAL = re.compile(r'(?i)(?:config\.json|private-services\.json|tokenbook-profile\.json|api-keys\.env|fx-history\.json|\.collector-daily\.json|.+\.(?:bundle|zip|tar|gz|dmg|key|pem|jsonl|log|sqlite\w*|local\.json|bak\w*))')
PRIVATE_DIRS = {'tokenbook-recovery', 'tokenbook-ledger', 'scratch', '.workbuddy', '.config', 'artifacts'}
LEDGERS = {'billing.json', 'monthly-costs.json', 'snapshot.json', 'canonical.json', 'spend-history.json',
           'requests.json', 'software.json', 'comparisons.json'}


def local_path(path):
    parts = path.lower().split('/')
    return bool(PRIVATE_DIRS.intersection(parts) or LOCAL.fullmatch(parts[-1]) or
                (parts[-1] in LEDGERS and '/'.join(parts[:-1]) not in {'data', 'tests/fixtures/ui'}))


def protected(path):
    return path.startswith(('data/', 'tests/fixtures/', 'docs/images/')) or path.endswith(
        ('.example.json', '.seed.json', '.png', '.jpg', '.jpeg', '.webp', '.gif', '.pdf', '.mp4'))


def verify_snapshot(history=False):
    # 可选的本机保护。固定审核过的根提交，防止强制添加账本、截图或合并另一套历史。
    settings = git('config', '--local', '--list', '-z').split(b'\0')
    roots = [v.split(b'\n', 1)[1] for v in settings if v.startswith(b'tokenbook.saferoot\n')]
    if not roots:
        return
    if len(roots) != 1 or not re.fullmatch(rb'[0-9a-f]{40,64}', roots[0]):
        raise ValueError
    root = roots[0].decode('ascii')
    if git('rev-list', '--max-parents=0', '--all').splitlines() != roots:
        raise ValueError('unexpected history')
    def assets(rev):
        found = {}
        for rec in git('ls-tree', '-rz', rev).split(b'\0'):
            if not rec:
                continue
            meta, name = rec.split(b'\t', 1)
            key = name.decode('utf-8')
            if local_path(key):
                raise ValueError('local file')
            if protected(key.lower()):
                found[key] = meta.split()[2]
        return found
    clean = assets(root)
    index = {path: oid for _, oid, path in index_entries() if protected(path.lower())}
    # Only separately reviewed documentation images can differ from the root.
    # Each local approval binds one exact path to one Git blob, never a directory.
    reviewed = set()
    for setting in settings:
        if setting.startswith(b'tokenbook.reviewedimage\n'):
            blob, path = setting.split(b'\n', 1)[1].split(b' ', 1)
            if not re.fullmatch(rb'[a-f0-9]{40,64}', blob) or not re.fullmatch(rb'docs/images/[a-z0-9-]+\.png', path):
                raise ValueError('invalid image approval')
            reviewed.add((path.decode('ascii'), blob))

    def verify(found):
        if clean.keys() - found.keys():
            raise ValueError('protected asset missing')
        for path, oid in found.items():
            if clean.get(path) != oid and (path, oid) not in reviewed:
                raise ValueError('sample or image changed')

    verify(index)
    if history:
        for rev in git('rev-list', '--all', '--not', root).splitlines():
            verify(assets(rev.decode('ascii')))


def check(history=False):
    count = 0

    def report(location, kind):
        nonlocal count
        count += 1
        print(f'{location}  {kind}', file=sys.stderr)

    def filename(path, location):
        issues = set(findings(path))
        if issues or not path.isprintable():
            for kind in sorted(issues):
                report(location, kind)
        else:
            location += ' ' + path
        name = path.rsplit('/', 1)[-1].lower()
        if ((CONFIG.fullmatch(name) and name not in {'.env.example', '.env.sample', '.env.template'})
                or (local_path(path) and (location.startswith('索引') or name not in LEDGERS))):
            report(location, '敏感配置')
        return location

    indexed = {}
    for mode, oid, path in index_entries():
        location = filename(path, '索引 ' + oid[:12].decode('ascii'))
        if mode != b'160000':
            indexed.setdefault(oid, location)
    pending = dict(indexed)
    if history:
        if git('rev-parse', '--is-shallow-repository').strip() != b'false':
            raise ValueError
        for oid in git('rev-list', '--all', '--objects', '--no-object-names').splitlines():
            pending.setdefault(oid, '历史 ' + oid[:12].decode('ascii'))
    for oid, kind, body in objects(pending):
        location = pending[oid]
        if kind == b'tree':
            for name in tree_names(body, len(oid) // 2):
                filename(name, location)
            continue
        if kind not in (b'blob', b'commit', b'tag'):
            raise ValueError
        encoding = 'utf-16' if body.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8'
        for number, line in enumerate(body.decode(encoding, 'replace').splitlines(), 1):
            issues = set(findings(line))
            if kind in (b'commit', b'tag') and line.startswith(('author ', 'committer ', 'tagger ')):
                identity = re.search(r'<([^<>]+)>', line)
                if identity and not EMAIL.fullmatch(identity[1]):
                    issues.add('提交或标签邮箱')
            for issue in sorted(issues):
                report(f'{location}:{number}', issue)
    return int(count > 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', action='store_true', help='同时扫描所有引用可达的历史，要求完整仓库')
    parser.add_argument('--identity', action='store_true', help='同时检查下一次提交所用的邮箱')
    args = parser.parse_args()
    try:
        if args.identity:
            for var in ('GIT_AUTHOR_IDENT', 'GIT_COMMITTER_IDENT'):
                value = git('var', var).decode('utf-8', 'replace')
                if not re.search(r'<[^<>\s]+@users\.noreply\.github\.com>', value, re.I):
                    print('请为当前仓库配置 GitHub 隐私邮箱，再提交或发布。', file=sys.stderr)
                    return 1
        try:
            verify_snapshot(args.history)
        except ValueError:
            print('本机保护已拦截未审核的样本、截图、私有文件或其他仓库历史。', file=sys.stderr)
            return 1
        return check(args.history)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        print('隐私检查未完成，请检查 Git 仓库、索引和对象是否完整。', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
