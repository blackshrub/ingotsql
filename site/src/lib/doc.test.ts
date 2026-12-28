// node --test: the links and the commands of a document on its page.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { onSite, withYours } from './doc.ts';

const link = (to: string, folder = 'site/src/guides') => onSite(`<a href="${to}">x</a>`, folder).match(/ href="(.*?)"/)![1];

test('a link to a page of this site stays, and one to a file goes to the repository or to its page here', () => {
  for (const to of ['/data-checksums#what-they-find-and-what-they-miss', '/#try', '#put-the-rows-back', 'https://www.postgresql.org/']) assert.equal(link(to), to);
  assert.equal(link('https://ingotsql.com/evidence'), '/evidence');
  assert.match(link('../../../bench/damage/guides.py'), /^https:\/\/github\.com\/.*\/bench\/damage\/guides\.py$/);
  assert.equal(link('../../../docs/switch.md#try'), '/switch#try');
});

test('the words of the reader are marked in commands, and nowhere else', () => {
  const html = withYours(onSite('<p>For <code>accounts</code> write <code>ALTER TABLE accounts DISABLE TRIGGER USER</code>.</p><pre><code class="language-sql">REINDEX INDEX accounts_pkey; SELECT id FROM accounts WHERE ctid &gt;= \'(5,0)\' AND oid = 5;</code></pre>', ''));
  assert.deepEqual([...html.matchAll(/data-your="(\w+)">(\w+)</g)].map((m) => m.slice(1).join(' ')), ['table accounts', 'key id', 'table accounts', 'page 5', 'oid 5']);
});

test('a word in a command of the shell knows its place, and a path is one word', () => {
  const html = withYours(onSite('<pre><code class="language-sh">export PGDATABASE=shop\npsql -c "SELECT id FROM accounts WHERE ctid &lt; \'(6,0)\'"\npg_dump -t accounts\npg_waldump --relation=1663/5/16384 --block=5 pg_wal/000000010000000000000001\ndd seek=5 of=/copy/base/5/16384</code></pre>', ''));
  assert.deepEqual([...html.matchAll(/data-your="(\w+)" data-in="(\w+)">([^<]+)</g)].map((m) => m.slice(1).join(' ')),
    ['database shell shop', 'key shell id', 'table shell accounts', 'next shell 6', 'table option accounts', 'space shell 1663', 'oid shell 5', 'file shell 16384', 'block shell 5', 'seek shell 5', 'path shell base/5/16384']);
});

test('a box says what it changes', () => assert.match(withYours(onSite('<!-- changes the table -->\n<pre><code class="language-sql">CLUSTER x;</code></pre>', '')), /^<div class="code changes"><p>This changes the table<\/p><pre/));
