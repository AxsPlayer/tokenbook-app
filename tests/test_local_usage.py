import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import local_usage as usage


class LocalCounts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.now = datetime.now().replace(microsecond=0)

    def write(self, source, rows):
        path = self.home / usage.SOURCES[source] / 'example.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a') as f:
            for r in rows:
                print(json.dumps({'timestamp':self.now.isoformat(), **r}), file=f)

    def row(self):
        return usage.snapshot(self.home, self.now)['rows'][0]

    def test_codex_repeated_cumulative_and_change(self):
        def event(n):
            return {'type':'event_msg','payload':{'type':'token_count','info':{'total_token_usage':{'total_tokens':n}}}}
        self.write('Codex', [event(20),event(20),event(45)])
        self.assertEqual(self.row()['today'],45)
        self.write('Codex', [event(60)])
        self.assertEqual(self.row()['today'],60)

    def test_assistant_cache_and_duplicates(self):
        event = {'type':'assistant','message':{'id':'secret','usage':{'input_tokens':4,'output_tokens':6,'cache_read_input_tokens':11}}}
        self.write('Claude Code', [event,event])
        self.assertEqual(self.row()['month'],21)
        self.assertNotIn('secret',json.dumps(self.row()))

    def desktop_file(self, app='Claude-3p', folder='claude-code-sessions'):
        path = self.home / 'Library/Application Support' / app / folder / 'account/org/local_12345678-1234-1234-1234-123456789abc.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def claude(self, mid, n, **attrs):
        return dict(type='assistant', message={'id':mid, 'model':'claude',
                    'usage':{'input_tokens':n, 'output_tokens':1}}, **attrs)

    def test_desktop_is_subset_even_when_duplicate_has_more_tokens(self):
        self.write('Claude Code', [self.claude('one', 4, entrypoint='claude-desktop-3p'),
                                   self.claude('two', 10, entrypoint='sdk-cli'),
                                   self.claude('three', 3, entrypoint='claude-desktop')])
        other = self.home / usage.SOURCES['Claude Code'] / 'second.jsonl'
        other.write_text(json.dumps(self.claude('one', 8, timestamp=self.now.isoformat(),entrypoint='sdk-cli')))
        row = self.row()
        self.assertEqual(row['today'], 24)
        self.assertEqual(row['desktop']['today'], 13)
        self.assertEqual(row['desktop']['daily'], [{'date':self.now.date().isoformat(), 'model':'claude','tokens':13}])
        self.assertEqual(row['desktop']['last'], row['last'])

    def test_desktop_association_updates_without_project_change(self):
        ids = ['12345678-1234-1234-1234-123456789ab' + x for x in 'abcd']
        self.write('Claude Code', [self.claude(k, 2, sessionId=k, entrypoint='sdk-cli') for k in ids])
        self.assertIsNone(self.row()['desktop']['month'])
        self.desktop_file().write_text(json.dumps(dict(cliSessionId=ids[0], lastAssistantCliSessionId=ids[1],
            priorCliSessionIds=[ids[2], None, {}], title='private title', completedTurns=400)))
        self.desktop_file(folder='local-agent-mode-sessions').write_text(json.dumps(dict(cliSessionId=ids[3])))
        row = self.row()
        self.assertEqual(row['today'], 12)
        self.assertEqual(row['desktop']['month'], 9)
        self.assertNotIn('private',json.dumps(row))
        self.assertNotIn(ids[0],json.dumps(row))
        self.assertNotIn('sessionId',json.dumps(row))

    def test_desktop_metadata_cannot_create_tokens(self):
        path = self.desktop_file('Claude')
        path.write_text('not json')
        path.with_suffix('.enc').write_text('private data')
        self.assertIn('Claude Code',usage.detect(self.home))
        row = self.row()
        self.assertTrue(row['desktop']['encrypted'])
        self.assertIsNone(row['today'])
        self.assertIsNone(row['desktop']['today'])
        self.assertEqual(row['daily'], [])
        self.assertEqual(row['activity'], 'no_log')

    def test_desktop_window_and_symlink(self):
        self.now = self.now.replace(day=1, hour=12)
        key = '12345678-1234-1234-1234-123456789abc'
        path = self.desktop_file()
        target = self.home / 'unrelated.json'
        target.write_text(json.dumps(dict(cliSessionId=key)))
        path.symlink_to(target)
        self.write('Claude Code',[self.claude('other', 2, sessionId=key),
            self.claude('past', 4, entrypoint='claude-desktop', timestamp=(self.now-timedelta(days=1)).isoformat()),
            self.claude('future', 9, entrypoint='claude-desktop', timestamp=(self.now+timedelta(days=1)).isoformat())])
        d = self.row()['desktop']
        self.assertEqual(sum(x['tokens'] for x in d['daily']), 5)
        self.assertEqual(d['recent'], 5)
        self.assertIsNone(d['month'])
        self.assertIsNone(d['today'])

    def test_buddy_time_duplicates_and_invalid(self):
        event = {'id':'abc','timestamp':int(self.now.timestamp()*1000),'providerData':{'messageId':'mid'},'message':{'usage':{'total_tokens':123}}}
        self.write('WorkBuddy',[event,dict(event,id='other'),dict(event,timestamp='bad')])
        self.assertEqual(self.row()['today'],123)
        self.assertEqual(self.row()['skipped'],1)

    def test_model_changes_and_rollover(self):
        self.now = self.now.replace(day=1, hour=15)
        def event(n, day):
            return {'timestamp': (self.now - timedelta(days=day)).isoformat(), 'type': 'event_msg',
                    'payload': {'type': 'token_count', 'info': {'total_token_usage': {'total_tokens': n}}}}
        self.write('Codex', [event(10,31), {'type':'turn_context','payload':{'model':'first'}},
                             event(40,1),event(40,1), {'type':'turn_context','payload':{'model':'second'}},event(55,0)])
        row = self.row()
        self.assertEqual([(x['model'],x['tokens']) for x in row['daily']], [('first',30),('second',15)])
        self.assertEqual(row['month'],15)
        self.assertEqual(row['today'],15)

    def test_buddy_model_and_unknown(self):
        self.write('WorkBuddy', [{'id':str(i), 'providerData':{'model':model},'message':{'usage':{'total_tokens':20}}}
                                for i,model in enumerate(['provider/test','<bad markup>',None])])
        self.assertEqual({x['model']:x['tokens'] for x in self.row()['daily']}, {'provider/test':20, '未标注':40})

    def test_empty_and_unchanged_logs(self):
        self.write('CodeBuddy', [])
        self.assertEqual(self.row()['activity'], 'empty')
        self.now += timedelta(days=1)
        self.assertEqual(self.row()['activity'], 'no_log')
        self.assertIsNone(self.row()['today'])

    def runtime(self, message_id, *, when=None, prefix='', filename='1.log', **extra):
        at = when or self.now
        path = self.home / '.codebuddy/logs' / at.strftime('%Y-%m-%d') / filename
        path.parent.mkdir(parents=True,exist_ok=True)
        event = dict(service='agent-cli',event_name='agent.model_call.completed',result='success',
                     conversation_message_id=message_id,model='m1',input_tokens=15,output_tokens=5,total_tokens=20)
        event.update(extra)
        stamp = at.strftime('%m/%d/%Y, %I:%M:%S ') + ('AM' if at.hour < 12 else 'PM')
        with path.open('a') as f:
            print(f'[{stamp}.000] [Info] [pid=12] [ModelProvider]  '+prefix+json.dumps(event),file=f)

    def test_codebuddy_runtime_only_and_cache(self):
        self.runtime('private-key')
        self.assertEqual(usage.detect(self.home),['CodeBuddy'])
        self.assertEqual(self.row()['today'],20)
        self.runtime('second')
        self.assertEqual(self.row()['today'],40)
        self.assertNotIn('private-key',json.dumps(self.row()))
        self.assertNotIn('logs',json.dumps(self.row()))

    def test_codebuddy_runtime_overlap_and_invalid(self):
        self.write('CodeBuddy',[{'id':'local','providerData':{'messageId':'duplicate'},'message':{'usage':{'total_tokens':20}}}])
        self.runtime('duplicate')
        self.runtime('unique')
        self.runtime('unique',filename='1.old.log')
        self.runtime('echo',prefix='qua.end: ')
        self.runtime('bad',total_tokens=999)
        self.runtime('failed',result='failure')
        self.runtime('foreign',service='other')
        self.runtime('not-completed',event_name='agent.model_call.started')
        self.runtime('',input_tokens=15)
        self.assertEqual(self.row()['today'],40)
        self.assertEqual(self.row()['skipped'],1)
        self.assertEqual(self.row()['activity'],'recorded')

    def test_codebuddy_midnight_and_noon(self):
        self.now = self.now.replace(hour=12,minute=2,second=0)
        self.runtime('midnight',when=self.now.replace(hour=0,minute=1))
        self.runtime('noon',when=self.now.replace(minute=0))
        self.runtime('yesterday',when=self.now-timedelta(hours=13))
        self.runtime('future',when=self.now+timedelta(hours=1))
        self.assertEqual(self.row()['today'],40)
        self.assertTrue(self.row()['last'].endswith('12:00'))

    def test_no_data_not_zero(self):
        self.write('CodeBuddy',[{'id':'a','timestamp':(self.now.replace(day=1)-timedelta(days=1)).isoformat(),'message':{'usage':{'total_tokens':10}}}])
        self.assertIsNone(self.row()['month'])
