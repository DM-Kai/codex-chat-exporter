"""Synthetic read_thread responses only. No account, files or network required."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from desktop_pages import build

START = 1704067200
ENTRY = dict(id='chat', title='标题不作为正文', createdAt=START, updatedAt=START + 90.125, archived=True)


def turn(index):
    return dict(id=f'turn-{index}', status='completed', startedAt=START + index * 10,
                completedAt=START + index * 10 + 1.5, items=[
                    dict(type='userMessage', id=f'u{index}', content=[dict(type='text', text='  问题\n')]),
                    dict(type='agentMessage', id=f'a{index}', text=f'回答 {index}')])


def page(*turns, cursor=None, order='newest_first'):
    return dict(thread={'id': 'chat'}, attachments=[], turns=list(turns),
                page=dict(order=order, limit=10, hasMore=bool(cursor), nextCursor=cursor))


class DesktopPagesTest(unittest.TestCase):
    def test_both_directions_overlap_distinct_repeats(self):
        pages = [page(turn(3), turn(2), cursor='older'), page(turn(2), turn(1))]
        original = deepcopy(pages)
        row = build(ENTRY, pages)
        self.assertEqual(pages, original)
        self.assertEqual(row['schema'], 'codex-conversations/1')
        self.assertTrue(row['archived'])
        self.assertEqual(row['updated'], ENTRY['updatedAt'])
        self.assertNotIn('no_messages', row)
        self.assertEqual([m['text'] for m in row['messages']],
                         [s for i in (1, 2, 3) for s in ('  问题\n', f'回答 {i}')])
        self.assertEqual(row['messages'][0]['timestamp'], '2024-01-01T00:00:10Z')
        self.assertEqual(row['messages'][1]['timestamp'], '2024-01-01T00:00:11.500000Z')
        pages = [page(turn(1), turn(2), order='oldest_first', cursor='newer'),
                 page(turn(3), order='oldest_first')]
        self.assertEqual(build(ENTRY, pages), row)

    def test_excludes_tools_and_hidden_items_and_deduplicates_by_id(self):
        t = turn(1)
        t['items'][0]['content'] += [dict(type='text', text='不可见', isHidden=True)]
        t['items'].extend([
            dict(type='system', text='不可见'), dict(type='commandExecution', text='不可见'),
            dict(type='agentMessage', phase='commentary', text='不可见'),
            dict(type='agentMessage', channel='analysis', text='不可见'),
            dict(type='agentMessage', metadata={'is_hidden': True}, text='不可见'),
            dict(type='agentMessage', recipient='tool', text='不可见'),
            deepcopy(t['items'][1])])
        row = build(ENTRY, [page(t)])
        self.assertNotIn('不可见', str(row))
        self.assertEqual([m['role'] for m in row['messages']], ['user', 'assistant'])
        self.assertEqual(row['notes'], [])

    def test_markers_preserve_text_and_do_not_include_urls(self):
        t = turn(2)
        t['items'][0]['content'].append(dict(type='image', url='unused'))
        t['items'][1]['text'] = '文' * 20000
        row = build(ENTRY, [page(t)])
        self.assertIn('图片未导入', row['messages'][0]['text'])
        self.assertNotIn('unused', str(row))
        self.assertTrue(row['messages'][1]['text'].startswith('文' * 20000))
        self.assertIn('截断', row['messages'][1]['text'])
        self.assertEqual(len(row['notes']), 2)
        p = page(turn(2))
        p['attachments'] = [dict(mimeType='image/png', filename='unused')]
        self.assertIn('图片', build(ENTRY, [p])['notes'][0])
        p['attachments'] = [dict(name='unused.HEIC'), dict(name='other.docx')]
        attachment_row = build(ENTRY, [p])
        self.assertIn('图片', attachment_row['notes'][0])
        self.assertNotIn('unused', str(attachment_row))
        p['attachments'] = [dict(name='image.png.zip')]
        self.assertFalse(build(ENTRY, [p])['notes'])

    def test_no_messages_only_for_empty_history(self):
        row = build(ENTRY, [page()])
        self.assertEqual(row['messages'], [])
        self.assertTrue(row['no_messages'])
        t = turn(1)
        t['items'] = [dict(type='tool', text='other')]
        with self.assertRaises(ValueError):
            build(ENTRY, [page(t)])

    def test_incomplete_or_mixed_pages_rejected_without_disclosing_text(self):
        p = page(turn(2), cursor='older')
        invalid = [
            [], [p], [page(turn(1)), page(turn(2))], [p, p, page(turn(1))],
            [p, page(turn(1), order='oldest_first')], [p, page()],
            [dict(page(turn(1)), thread={'id': 'other'})],
            [dict(page(turn(1)), threadId='other')],
            [page(dict(turn(1), status='inProgress'))],
            [page(dict(turn(1), hasMoreItems=True))],
            [page(dict(turn(1), completedAt='回答'))],
            [dict(page(turn(1)), turns=None)],
        ]
        for pages in invalid:
            with self.assertRaises(ValueError) as caught:
                build(ENTRY, pages)
            self.assertNotIn('问题', str(caught.exception))
            self.assertNotIn('回答', str(caught.exception))

    def test_conflicting_duplicate_keeps_old_snapshot(self):
        before = turn(1)
        after = deepcopy(before)
        after['items'][1]['text'] = '不同版本'
        with self.assertRaises(ValueError):
            build(ENTRY, [page(before, cursor='older'), page(after)])
        before['items'].append(after['items'][1])
        with self.assertRaises(ValueError):
            build(ENTRY, [page(before)])


if __name__ == '__main__':
    unittest.main()
