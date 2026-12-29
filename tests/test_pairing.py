"""First connection with an isolated profile and synthetic desktop conversations."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import catalog
import desktop_sync as sync


UID = '12345678-1234-4321-8123-123456789012'


class FirstPairingTests(unittest.TestCase):
    def start(self, patcher):
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        profile = Path(temporary.name).resolve() / '模拟用户 A'
        self.home = profile / '.codex'
        self.home.mkdir(parents=True)
        self.start(patch.dict(os.environ, {
            'HOME': str(profile), 'USERPROFILE': str(profile), 'CODEX_HOME': str(self.home),
            'LOCALAPPDATA': str(profile / 'Local'), 'APPDATA': str(profile / 'Roaming'),
        }))
        self.start(patch.object(Path, 'home', return_value=profile))
        self.start(patch.object(catalog, '_protect', side_effect=lambda b, read=False: b[::-1]))
        self.start(patch.object(sync, 'installed_cli', return_value=profile / 'mock-cli.exe'))
        self.start(patch.object(sync, 'desktop_running', return_value=True))
        launch = self.start(patch.object(os, 'startfile', create=True))
        self.start(patch.object(sync, '_send', side_effect=AssertionError('No queue in pairing tests')))
        self.assertTrue(catalog.store_dir(self.home).is_relative_to(profile))

        sync.connect(self.home)
        launch.assert_called_once()
        uri = urlsplit(launch.call_args.args[0])
        self.assertEqual((uri.scheme, uri.netloc, uri.path), ('codex', 'threads', '/new'))
        query = parse_qs(uri.query)
        self.data = sync.state(self.home)
        self.assertNotIn('id', self.data)
        self.key = self.data['pair']
        self.folder = Path(self.data['cwd'])
        self.assertEqual(Path(query['path'][0]), self.folder)
        self.assertTrue(self.folder.is_dir() and self.folder.is_relative_to(profile))
        self.request = query['prompt'][0]
        self.assertTrue(self.request.startswith('CXDESKTOP-PAIR-' + self.key + ' '))
        self.ready = 'CXDESKTOP-READY-' + self.key
        self.other_key = ('0' if self.key[0] != '0' else '1') + self.key[1:]

    def conversation(self, answer, *, requests=None, stored_first='', cwd=None,
                     archived=False, source='vscode'):
        directory = str(cwd or self.folder)
        log = self.home / 'sessions' / '2026' / '01' / '02' / f'rollout-{UID}.jsonl'
        log.parent.mkdir(parents=True, exist_ok=True)
        rows = [dict(type='session_meta', payload=dict(id=UID, cwd=directory, source=source))]
        for text in requests if requests is not None else [self.request]:
            rows.append(dict(type='event_msg', payload=dict(type='user_message', message=text)))
        rows.append(dict(type='response_item', payload=dict(
            type='message', role='assistant', phase='final_answer',
            content=[dict(type='output_text', text=answer)])))
        log.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        with closing(sqlite3.connect(self.home / 'state_5.sqlite')) as db:
            db.execute('CREATE TABLE IF NOT EXISTS threads (id TEXT PRIMARY KEY, cwd TEXT, '
                       'title TEXT, first_user_message TEXT, archived INTEGER, source TEXT, '
                       'rollout_path TEXT)')
            db.execute('INSERT OR REPLACE INTO threads VALUES (?,?,?,?,?,?,?)',
                       (UID, directory, '已重命名', stored_first, archived, source, str(log)))
            db.commit()

    def assert_pending(self):
        self.assertFalse(sync._pair(self.home, self.data))
        state = sync.state(self.home)
        self.assertEqual(state.get('pair'), self.key)
        self.assertNotIn('id', state)

    def test_first_message_in_rollout_pairs_even_with_renamed_title_and_empty_index(self):
        self.conversation(self.ready)
        self.assertTrue(sync._pair(self.home, self.data))
        state = sync.state(self.home)
        self.assertEqual(state['id'], UID)
        self.assertEqual(Path(state['cwd']), self.folder)
        self.assertNotIn('pair', state)

    def test_index_cannot_replace_first_user_message_in_rollout(self):
        for requests in ([self.request.replace(self.key, self.other_key)],
                         ['普通对话', self.request], []):
            with self.subTest(messages=len(requests)):
                self.conversation(self.ready, requests=requests, stored_first=self.request)
                self.assert_pending()

    def test_requires_exact_ready_reply_for_current_key(self):
        for answer in ('CXDESKTOP-READY-' + self.other_key, '回复示例 ' + self.ready,
                       self.ready + '0', self.request):
            with self.subTest(answer_length=len(answer)):
                self.conversation(answer, stored_first=self.request)
                self.assert_pending()

    def test_other_directory_archive_and_subagent_cannot_pair(self):
        other = self.folder.parent / 'other'
        other.mkdir()
        for options in ({'cwd': other}, {'archived': True}, {'source': 'subagent'}):
            with self.subTest(condition=next(iter(options))):
                self.conversation(self.ready, stored_first=self.request, **options)
                self.assert_pending()

    def test_unavailable_is_immediate_and_persists_blocked_state_without_binding(self):
        self.conversation('CXDESKTOP-UNAVAILABLE')
        with self.assertRaises(sync.SyncIssue):
            sync._pair(self.home, self.data)
        state = sync.state(self.home)
        self.assertTrue(state.get('blocked'))
        self.assertNotIn('id', state)

    def test_explicit_probe_failures_never_queue_or_wait_for_five_minutes(self):
        for code in ('UNAVAILABLE-LIST','UNAVAILABLE-READ','UNAVAILABLE-BOTH','UNCHECKED'):
            with self.subTest(code=code):
                sync.save_state(self.home, self.data)
                self.conversation('CXDESKTOP-'+code)
                with self.assertRaises(sync.SyncIssue):
                    sync._pair(self.home,self.data)
                self.assertEqual(sync.state(self.home), {'blocked':code})
                if os.name=='nt':
                    report=sync.run(self.home,lambda *args:None,threading.Event(),timeout=.1)
                    self.assertEqual(report.problem,sync.BLOCKED[code])
                sync._send.assert_not_called()


if __name__ == '__main__':
    unittest.main()
