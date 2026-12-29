"""Exercise the actual embedded collector against in-memory MCP and patch stubs."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import desktop_job


JOB = 'cx-refresh-' + '01ab' * 6
NODE = shutil.which('node')

# Neither the command nor the patch is executed. Only counters, IDs, paging
# metadata and boolean checks leave the harness. All mock content is synthetic.
_HARNESS = r"""
const job = 'TEST_JOB/';
const body = 'MOCK_BODY\n*** End Patch\n*** Add File: impossible.txt\n+\u2028\u2029"测试"\\';
const extra = 'MOCK_PREVIEW';
const latest = 1700000010.75;
const calls = [], reads = [], reports = [], files = new Map(), mistakes = [];
const knownRows = {
    same:      {archived:false, updated: Math.floor(latest)},
    precise:   {archived:false, updated: Math.floor(latest), precise:latest},
    edited:    {archived:false, updated: Math.floor(latest), precise:latest - .25},
    archived:  {archived:false, updated: Math.floor(latest), precise:latest},
    restored:  {archived:true, updated: Math.floor(latest), precise:latest},
    unchanged: {archived:true, updated: Math.floor(latest), precise:latest},
    older:     {archived:true, updated: Math.floor(latest) - 1}
};
const listPages = {
    normal: [['same','precise'],['edited','restored']],
    archive: [['archived'],['unchanged','older','fresh']]
};
const verify = (ok, name) => { if (!ok) mistakes.push(name); };
const reply = (value, fallback) => fallback ?
    {content:[{type:'text',text:JSON.stringify(value)}]} : {structuredContent:value};
const text = x => reports.push(x);
const tools = {
    async exec_command({cmd}) {
        verify(cmd === "Get-Content -LiteralPath '"+job+"inventory.json' -Raw -Encoding UTF8", 'inventory');
        return {exit_code:0,output:JSON.stringify(knownRows)};
    },
    async apply_patch(patch) {
        const prefix = '*** Begin Patch\n*** Add File: '+job;
        verify(patch.startsWith(prefix), 'directory');
        const match = /^([a-z0-9-]+\.json)\n\+([^\r\n\u2028\u2029]+)\n\*\*\* End Patch\s*$/.exec(patch.slice(prefix.length));
        if (!match || files.has(match[1])) {
            mistakes.push('unsafe or duplicate patch');
            return {isError:true};
        }
        files.set(match[1],JSON.parse(match[2]));
        return {isError:false};
    },
    async mcp__codex_app__list_threads(opts) {
        const {archived, cursor} = opts;
        verify(opts.mode==='history' && opts.source==='chatgpt' && typeof archived==='boolean' &&
               opts.limit===50, 'list options');
        const group = archived ? 'archive' : 'normal';
        calls.push([group,cursor ?? null]);
        if (calls.length > 10) throw Error('runaway');
        if (scenario==='listError' && archived) return {isError:true};
        const groups = scenario==='mixed' ? listPages[group] :
            scenario==='noop' ? [archived?['unchanged']:['same','precise']] :
            [archived ? ['valid'] : ['broken']];
        const ids = groups[cursor ? 1 : 0] || [];
        const threads = ids.map(id=>({id,title:'Mock '+id,createdAt:latest-100,
            updatedAt:latest,summary:extra,preview:extra}));
        const nextCursor = scenario==='listLoop' || (!cursor && groups.length>1) ? group+'-2' : null;
        return reply({threads,nextCursor},!!cursor);
    },
    async mcp__codex_app__read_thread(opts) {
        const {threadId:id, cursor} = opts;
        reads.push([id,cursor ?? null]);
        if (reads.length > 20) throw Error('runaway');
        verify(opts.includeTurns===true && opts.turnLimit===10 && opts.maxOutputCharsPerItem===20000,
               'read options');
        const broken = id==='broken';
        if (broken && scenario==='readError' && cursor) return {isError:true};
        const paged = id==='edited' || id==='archived' || (broken && ['readLoop','readError'].includes(scenario));
        const nextCursor = paged && (!cursor || scenario==='readLoop') ? id+'-2' : null;
        const thread = {id:broken && scenario==='wrongId' ? 'other' : id,updatedAt:latest,preview:extra};
        const page = {order:'newest_first',hasMore:!!nextCursor || (broken && scenario==='lostCursor'),nextCursor};
        const turns = [{id:'turn-'+(cursor || 'first'), status:'completed',
            items:[{type:'agentMessage',id:'a',text:body}]}];
        return reply({thread,page,turns,attachments:[{name:'test.png',mimeType:'image/png',url:extra}]}, !cursor);
    }
};
let error = null;
try {
    await (async function collect(){
        COLLECTOR_SOURCE
    })();
} catch (e) {
    error = ['read','pagination'].includes(e.message) ? e.message : 'unexpected';
}
const complete = files.get('complete.json');
const entries = complete?.entries ?? [];
const status = entries.map(({id,archived,pages,failed})=>[id,archived,pages??null,!!failed]);
const parts = [];
for(const [name, item] of files) {
    if (name==='complete.json' || name==='failed.json') continue;
    const match = /^part-(\d+)-(\d+)\.json$/.exec(name);
    verify(match && item.thread.id===entries[Number(match[1])]?.id, 'part identity');
    verify(item.turns[0].items[0].text===body, 'body fidelity');
    verify(!JSON.stringify(item).includes(extra),'irrelevant metadata');
    parts.push([item.thread.id,Number(match?.[2])]);
}
const publicOutput = JSON.stringify([reports,complete]);
verify(!publicOutput.includes('MOCK_BODY') && !publicOutput.includes(extra), 'transcript in manifest or report');
process.stdout.write(JSON.stringify({error,calls,reads,parts,status,complete:!!complete,mistakes,
    reports:mistakes.length ? [] : reports}));
"""


class PromptTests(unittest.TestCase):
    @unittest.skipUnless(NODE, 'Node.js is needed for the embedded JS test')
    def test_deferred_discovery_requires_both_tools_without_reading_history(self):
        key='ab1200'*4
        probe=desktop_job.pairing(key)
        code=probe[probe.index('const has='):]
        for names,expected in [
            ([], 'UNAVAILABLE-BOTH'),
            (['read_thread'], 'UNAVAILABLE-LIST'),
            (['list_threads'], 'UNAVAILABLE-READ'),
            (['list_threads','read_thread'], 'READY-'+key),
        ]:
            entries=[dict(name='mcp__codex_app__'+n) for n in names]
            entries.append(dict(name='mcp__other__read_thread'))
            script='const ALL_TOOLS='+json.dumps(entries)+'; const text=console.log;\n'+code
            result=subprocess.run([NODE,'--input-type=module','-'],input=script,
                                  capture_output=True,encoding='utf-8',check=True,timeout=10)
            self.assertEqual(result.stdout.strip(),'CXDESKTOP-'+expected)

    def test_only_generated_job_names(self):
        for name in ('', '../other', JOB + '/a', JOB + '"', JOB + '\n', JOB[:-1]):
            with self.subTest(name=name), self.assertRaises(ValueError):
                desktop_job.prompt(name)
        self.assertIn(JOB, desktop_job.prompt(JOB))


@unittest.skipUnless(NODE, 'Node.js is needed for the embedded JS test')
class CollectorTests(unittest.TestCase):
    def collect(self, scenario):
        prompt = desktop_job.prompt(JOB)
        start = re.search(r'^const\s+dir\s*=', prompt, re.MULTILINE)
        self.assertIsNotNone(start)
        source = prompt[start.start():].split('\n' + chr(96) * 3, 1)[0]
        script = ('const scenario=' + json.dumps(scenario) + ';\n' +
                  _HARNESS.replace('TEST_JOB', JOB).replace('COLLECTOR_SOURCE', source))
        proc = subprocess.run([NODE, '--input-type=module', '-'], input=script, timeout=10,
                              encoding='utf-8', capture_output=True,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(proc.returncode, 0, proc.stderr[:300])
        result = json.loads(proc.stdout)
        self.assertEqual(result['mistakes'], [])
        return result

    def test_both_history_lists_page_and_only_changed_bodies_are_read(self):
        r = self.collect('mixed')
        self.assertIsNone(r['error'])
        self.assertEqual(r['calls'], [['normal', None], ['normal', 'normal-2'],
                                      ['archive', None], ['archive', 'archive-2']])
        self.assertEqual(r['reads'], [['edited', None], ['edited', 'edited-2'], ['restored', None],
                                      ['archived', None], ['archived', 'archived-2'],
                                      ['older', None], ['fresh', None]])
        self.assertEqual(r['parts'], [[uid, int(cursor is not None)] for uid, cursor in r['reads']])
        self.assertEqual(r['status'], [
            ['same', False, None, False], ['precise', False, None, False],
            ['edited', False, 2, False], ['restored', False, 1, False],
            ['archived', True, 2, False], ['unchanged', True, None, False],
            ['older', True, 1, False], ['fresh', True, 1, False]])
        self.assertEqual(r['reports'], [dict(total=8, read=5, failed=0)])

    def test_no_changes_do_not_fetch_bodies(self):
        r = self.collect('noop')
        self.assertEqual(r['reads'], [])
        self.assertEqual(r['parts'], [])
        self.assertTrue(r['complete'])
        self.assertEqual(r['reports'], [dict(total=3, read=0, failed=0)])

    def test_partial_and_cyclic_reads_are_flagged_without_losing_other_results(self):
        for scenario, attempts in [('readError', 2), ('readLoop', 2), ('lostCursor', 1), ('wrongId', 1)]:
            with self.subTest(scenario=scenario):
                r = self.collect(scenario)
                self.assertIsNone(r['error'])
                self.assertEqual(len(r['reads']), attempts + 1)
                self.assertEqual(r['status'][0][0], 'broken')
                self.assertTrue(r['status'][0][3])
                self.assertEqual(r['status'][1], ['valid', True, 1, False])
                self.assertEqual(r['reports'], [dict(total=2, read=1, failed=1)])

    def test_incomplete_listing_cannot_be_reported_as_complete(self):
        for scenario, reason in [('listLoop', 'pagination'), ('listError', 'read')]:
            with self.subTest(scenario=scenario):
                r = self.collect(scenario)
                self.assertEqual(r['error'], reason)
                self.assertEqual(len(r['calls']), 2)
                self.assertFalse(r['complete'])
                self.assertEqual(r['reads'], [])
                self.assertEqual(r['reports'], [])


if __name__ == '__main__':
    unittest.main()
