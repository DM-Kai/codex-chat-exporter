"""Offline checks of desktop receipts, incremental cache updates and job lifetime."""
from __future__ import annotations

from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import catalog
import desktop_sync as sync


STAMP = 1_720_000_000.25
PAIR = '12345678-1234-4321-8123-123456789012'


def entry(uid, *, archived=False, updated=STAMP, pages=1, failed=False):
    row = dict(id=uid, title='合成标题 ' + uid, createdAt=STAMP - 300,
               updatedAt=updated, archived=archived)
    if pages is not None:
        row['pages'] = pages
    if failed:
        row['failed'] = True
    return row


class DesktopSyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path.cwd(), prefix='test-desktop-')
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.home = base / '用户' / '.codex'
        self.folder = base / '同步目录'
        self.home.mkdir(parents=True)
        self.folder.mkdir()
        self.stop = threading.Event()
        self.connection = dict(id=PAIR, cwd=str(self.folder))
        self.start(patch.dict(os.environ, {
            'HOME': str(self.home.parent), 'USERPROFILE': str(self.home.parent),
            'CODEX_HOME': str(self.home), 'LOCALAPPDATA': str(base / 'Local'),
            'APPDATA': str(base / 'Roaming'),
        }))
        # Keep the tests independent of system cryptography and user profiles.
        self.start(patch.object(catalog, '_protect', side_effect=lambda data, read=False: data[::-1]))
        if os.name != 'nt':
            self.start(patch.object(sync, '_exclusive', side_effect=lambda home: nullcontext()))
        self.start(patch.object(sync, 'installed_cli', return_value=base / 'mock-cli.exe'))
        self.start(patch.object(sync, 'desktop_running', return_value=True))
        self.start(patch.object(sync, '_folder', return_value=self.folder))
        self.send = self.start(patch.object(sync, '_send'))
        self.send.side_effect = self.deliver
        self.root = catalog.store_dir(self.home)
        self.assertTrue(self.root.is_relative_to(base))
        sync.save_state(self.home, self.connection)
        self.jobs = []
        self.inventory = []
        self.revisions = {}
        self.pause = False

    def start(self, p):
        value = p.start()
        self.addCleanup(p.stop)
        return value

    def deliver(self, cli, uid, prompt, cwd):
        job = self.folder / sync.state(self.home)['job']
        self.assertEqual(uid, PAIR)
        self.assertEqual(cwd, self.folder)
        self.assertIn(job.name, prompt)
        self.assertEqual(job.parent, self.folder)
        self.jobs.append(job)
        self.inventory.append(json.loads((job / 'inventory.json').read_text('utf-8')))
        if self.pause:
            self.stop.set()
        else:
            self.publish(job, self.entries)

    def publish(self, job, entries):
        for i, row in enumerate(entries):
            uid = row['id']
            n = row.get('pages', 0)
            for j in range(n):
                revision = self.revisions.get((uid, j), row['updatedAt'] - 1.45)
                turn = dict(id=f't-{j}', status='completed', startedAt=STAMP - 60 - j,
                            completedAt=STAMP - 55 - j, items=[
                                dict(id=f'u-{j}', type='userMessage',
                                     content=[dict(type='text', text=f'合成提问 {uid}/{j}')]),
                                dict(id=f'a-{j}', type='agentMessage', text=f'合成回复 {uid}/{j}')
                            ])
                part = dict(thread=dict(id=uid, updatedAt=revision), turns=[turn],
                            page=dict(order='newest_first', hasMore=j + 1 < n,
                                      cursor=str(j) if j else None,
                                      nextCursor=str(j + 1) if j + 1 < n else None))
                (job / f'part-{i}-{j}.json').write_bytes(catalog._serialize(part))
        (job / 'complete.json').write_bytes(catalog._serialize(dict(entries=entries)))

    def refresh(self, *entries, resume=False):
        self.entries = entries
        return sync.run(self.home, lambda *args: None, self.stop, resume=resume, timeout=.1)

    def saved(self, uid):
        return catalog.file_for(self.root, uid).read_bytes()

    def assert_clean(self):
        self.assertEqual(sync.state(self.home), self.connection)
        self.assertTrue(all(not path.exists() for path in self.jobs))

    def test_incremental_and_archive_only_changes_in_both_directions(self):
        first = self.refresh(entry('one'), entry('two', archived=True))
        self.assertEqual((first.total, first.added, first.archived, first.messages), (2, 2, 1, 4))
        self.assertEqual(self.inventory[0], {})
        before = self.saved('two')
        second = self.refresh(entry('one', archived=True), entry('two', archived=True, pages=None))
        self.assertEqual((second.updated, second.skipped, second.archived, second.failed), (1, 1, 2, 0))
        self.assertEqual(self.inventory[1]['one'],
                         dict(updated=int(STAMP), precise=STAMP, archived=False))
        self.assertEqual(self.saved('two'), before)
        third = self.refresh(entry('one', archived=True, pages=None), entry('two'))
        self.assertEqual((third.updated, third.skipped, third.archived, third.failed), (1, 1, 1, 0))
        self.assertTrue(self.inventory[2]['one']['archived'])
        latest, errors = catalog.inventory(self.home)
        self.assertEqual(errors, 0)
        self.assertFalse(latest['two']['archived'])
        self.assert_clean()

    def test_missing_changed_body_is_not_a_skip_and_partial_read_keeps_old_copy(self):
        self.refresh(entry('old'), entry('good'))
        before = self.saved('old')
        report = self.refresh(entry('old', failed=True, updated=STAMP + 15),
                              entry('good', updated=STAMP + .25, pages=2))
        self.assertEqual((report.failed, report.updated, report.messages), (1, 1, 6))
        self.assertTrue(report.summary()[2])
        self.assertEqual(self.saved('old'), before)
        self.assertEqual(catalog.inventory(self.home)[0]['good']['precise'], STAMP + .25)
        for partial in (entry('old', pages=None, updated=STAMP + .1),
                        entry('old', pages=None, archived=True)):
            report = self.refresh(partial, entry('good', updated=STAMP + .25, pages=None))
            self.assertEqual((report.failed, report.skipped), (1, 1))
            self.assertEqual(self.saved('old'), before)
        self.assert_clean()

    def test_stable_revision_offset_accepted_but_changes_between_pages_rejected(self):
        report = self.refresh(entry('history', pages=2))
        self.assertEqual((report.added, report.failed, report.messages), (1, 0, 4))
        path = catalog.file_for(self.root, 'history')
        messages = catalog.extract(path, 'history')
        self.assertEqual([m['text'] for m in messages if m['role'] == 'user'],
                         ['合成提问 history/1', '合成提问 history/0'])
        before = self.saved('history')
        self.revisions['history', 1] = STAMP + 10 - 1.25
        report = self.refresh(entry('history', updated=STAMP + 10, pages=2))
        self.assertEqual((report.failed, report.updated, report.messages), (1, 0, 4))
        self.assertEqual(self.saved('history'), before)
        self.assert_clean()

    def test_stop_preserves_request_and_later_refresh_collects_it_only_once(self):
        other = self.folder / 'unrelated.json'
        other.write_text('unchanged', encoding='utf-8')
        self.pause = True
        self.assertTrue(self.refresh().problem)
        job, = self.jobs
        self.assertEqual(sync.state(self.home)['job'], job.name)
        self.assertTrue((job / 'inventory.json').exists())
        self.publish(job, [entry('late', archived=True)])
        self.stop.clear()
        report = self.refresh()
        self.assertEqual((report.added, report.archived, report.messages), (1, 1, 2))
        self.assertIsNone(self.refresh(resume=True))
        self.send.assert_called_once()
        self.assertEqual(other.read_text('utf-8'), 'unchanged')
        self.assert_clean()

    def test_disjoint_account_never_overwrites_or_adds_records(self):
        self.refresh(entry('existing'))
        before = self.saved('existing')
        report = self.refresh(entry('other-account', archived=True))
        self.assertIn('账号', report.problem)
        self.assertEqual(self.saved('existing'), before)
        self.assertEqual(set(catalog.inventory(self.home)[0]), {'existing'})
        self.assert_clean()

    def test_cancelling_before_start_sends_nothing(self):
        self.stop.set()
        self.assertTrue(self.refresh().problem)
        self.send.assert_not_called()
        self.assert_clean()

    def test_tools_lost_after_pairing_keeps_snapshot_and_stops_queueing(self):
        self.refresh(entry('existing'))
        before=self.saved('existing')
        def unavailable(*args):
            job=self.folder / sync.state(self.home)['job']
            (job/'failed.json').write_text('{"reason":"tools"}',encoding='utf-8')
        self.send.side_effect=unavailable
        self.assertIn('不可用',self.refresh().problem)
        self.assertEqual(sync.state(self.home),{'blocked':'TOOLS'})
        self.assertTrue(self.refresh().problem)
        self.assertEqual(self.send.call_count,2)
        self.assertEqual(before,self.saved('existing'))

    def test_compatible_times_in_revision_and_incremental_checks(self):
        from datetime import datetime, timezone
        iso=datetime.fromtimestamp(STAMP,timezone.utc).isoformat()
        self.revisions['one',0]=iso
        self.revisions['two',0]=STAMP*1000
        self.assertEqual(self.refresh(entry('one'),entry('two')).added,2)
        report=self.refresh(entry('one',updated=iso,pages=None),
                            entry('two',updated=STAMP*1000,pages=None))
        self.assertEqual((report.skipped,report.failed),(2,0))


if __name__ == '__main__':
    unittest.main()
