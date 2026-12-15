import contextlib
import io
import unittest
from unittest.mock import patch

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import check_privacy as gate


class PrivacyTest(unittest.TestCase):
    def test_examples(self):
        for value in ('ORD_TEST_001', '0' * 23, 'a@example.org', '/Users/YOU/code',
                      '000' + '42' * 10, 'ORD_' + '0' * 17 + 'Ab123',
                      '123+sample@' + 'users.noreply.github.com',
                      '/home/example/x', '/Volumes/example-disk', 'git@' + 'github.com:owner/repo'):
            self.assertFalse(list(gate.findings(value)))

    def test_patterns(self):
        for value in ('ORD_' + '2' * 17 + 'ab123', '42' * 11 + '9', '/Users/' + 'synthetic42',
                      '/home/' + 'synthetic42', 'C:\\Users\\' + 'synthetic42', 'tester@' + 'mail.tld',
                      '-----BEGIN ' + 'OPENSSH PRIVATE KEY-----', 'ghp_' + 'z' * 36,
                      'sk-' + 'a' * 32, 'api_key=' + 'b' * 20):
            self.assertTrue(list(gate.findings('example /Users/YOU ' + value)))

    def scan(self, history):
        secret = b'person@' + b'mail.tld'
        ids = [bytes([i]) * 40 for i in b'abcdef']
        entries = (b'100644 ' + ids[0] + b' 0\tunchanged.txt\0' +
                   b'100644 ' + ids[1] + b' 0\t.env\0' +
                   b'100644 ' + ids[1] + b' 0\t' + secret + b'\0')
        records = [(b'blob', secret), (b'blob', b''), (b'commit', b'author A <' + secret + b'> 0 +0000'),
                   (b'tag', b'tagger A <' + secret + b'> 0 +0000'), (b'blob', b'/Users/' + b'synthetic42'),
                   (b'tree', b'100644 accounts.json\0' + bytes(20))]

        def git(*args):
            if args[0] == 'ls-files':
                self.assertIn('--stage', args)
                return entries
            if args[0] == 'rev-parse':
                return b'false\n'
            self.assertIn('--all', args)
            return b'\n'.join(ids)

        def objects(oids):
            for oid in oids:
                yield (oid, *records[ids.index(oid)])

        output = io.StringIO()
        with patch.object(gate, 'git', git), patch.object(gate, 'objects', objects), contextlib.redirect_stderr(output):
            self.assertEqual(gate.check(history), 1)
        text = output.getvalue()
        self.assertNotIn(secret.decode(), text)
        self.assertNotIn('synthetic42', text)
        self.assertIn('unchanged.txt:1', text)
        self.assertIn('敏感配置', text)
        return text

    def test_history_noreply(self):
        author = b' <123+sample@' + b'users.noreply.github.com> 0 +0000'
        oid = b'a' * 40
        records = [(oid, b'commit', b'author A' + author + b'\ncommitter A' + author),
                   (oid, b'tag', b'tagger A' + author)]
        with patch.object(gate, 'git', side_effect=[b'', b'false', oid]), patch.object(gate, 'objects', return_value=records):
            self.assertEqual(gate.check(True), 0)

    def test_private_paths(self):
        for path in ('config.json', 'temp/billing.json', 'tokenbook-ledger/info.txt',
                     'temp/api-keys.env', 'tokenbook-profile.json',
                     'scratch/run.txt', 'copy/USER.local.json', 'dump.bundle', 'backup.zip',
                     'tokenbook-recovery/rebuild.py', 'logs/raw.jsonl', '.workbuddy/test.txt'):
            self.assertTrue(gate.local_path(path), path)
        for path in ('data/billing.json', 'tests/fixtures/ui/billing.json', 'tools/ops.example.json'):
            self.assertFalse(gate.local_path(path))
            self.assertTrue(gate.protected(path))

    def test_snapshot_pin(self):
        root = b'a' * 40
        base = [b'tokenbook.saferoot\n' + root + b'\0', root + b'\n',
                b'100644 blob ' + b'b' * 40 + b'\tdata/billing.json\0']
        with patch.object(gate, 'git', side_effect=base + [b'100644 ' + b'c' * 40 + b' 0\tdata/billing.json\0']):
            with self.assertRaises(ValueError):
                gate.verify_snapshot()
        with patch.object(gate, 'git', side_effect=base[:1] + [root + b'\n' + b'd' * 40]):
            with self.assertRaises(ValueError):
                gate.verify_snapshot(True)

    def test_image_approval_is_local_and_exact(self):
        root, before, after = (c * 40 for c in (b'a', b'b', b'c'))
        path = b'docs/images/demo.png'
        config = b'tokenbook.saferoot\n' + root + b'\0tokenbook.reviewedimage\n' + after + b' ' + path + b'\0'
        base = b'100644 blob ' + before + b'\t' + path + b'\0'
        for dest, blob, ok in ((path, after, True), (path, root, False),
                               (b'docs/images/private.png', after, False), (b'data/billing.json', after, False)):
            entry = b'100644 ' + blob + b' 0\t' + dest + b'\0'
            if dest != path:
                entry += b'100644 ' + before + b' 0\t' + path + b'\0'
            with patch.object(gate, 'git', side_effect=[config, root, base, entry]):
                if ok:
                    gate.verify_snapshot()
                else:
                    with self.assertRaises(ValueError):
                        gate.verify_snapshot()

    def test_index(self):
        self.assertNotIn('历史', self.scan(False))

    def test_history(self):
        text = self.scan(True)
        self.assertEqual(text.count('历史'), 4)
        self.assertIn('个人路径', text)
        self.assertIn('accounts.json', text)
