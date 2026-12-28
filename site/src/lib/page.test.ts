// node --test: the arithmetic of the page against what the servers and pg_checksums said about the same bytes.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { checksum, decode, fingerprint, hex, isNew, passesIngot, passesPostgres, rows, storedChecksum } from './page.ts';

const recording = JSON.parse(readFileSync(new URL('../../record/recording.json', import.meta.url), 'utf8'));

for (const [name, server] of Object.entries<any>(recording.servers)) {
  test(`${name}: every checksum is the one that the server and pg_checksums computed`, () => {
    let compared = 0;
    for (const [kind, text] of Object.entries<string>(server.pages)) {
      const page = decode(text);
      const said = server.answers[kind]?.pg_checksums.join(' ').match(/calculated checksum ([0-9A-F]+) but block contains ([0-9A-F]+)/);
      if (said) {
        assert.deepEqual([hex(checksum(page, 0), 0), hex(storedChecksum(page), 0)], [said[1], said[2]], kind);
        compared++;
      } else assert.ok(passesPostgres(page, 0), `${kind} passes, as pg_checksums says`);
    }
    assert.equal(compared, 3, 'three kinds of damage are found by checksums');
  });
  test(`${name}: PostgreSQL answers exactly when its check passes`, () => {
    for (const [kind, got] of Object.entries<any>(server.answers)) {
      if (name === 'postgresql') assert.equal(got.error.length === 0, passesPostgres(decode(server.pages[kind]), 0), kind);
      else assert.deepEqual(got.answer, ['1000'], kind);
    }
  });
}

test('the fingerprint is the one that the server wrote into its map', () => {
  const { pages, map_entry } = recording.servers.ingotsql;
  const last = parseInt(map_entry[0][2].slice(0, 8), 16);
  assert.equal(map_entry.length, 1);
  assert.equal(fingerprint(decode(pages.good)), last);
  for (const [kind, text] of Object.entries<string>(pages)) assert.equal(passesIngot(decode(text), 0, last), kind === 'good', kind);
});

test('the rows of the page are the ones that the servers answered with', () => {
  const { pages, answers } = recording.servers.postgresql;
  const one = (kind: string) => rows(decode(pages[kind])).filter((r) => r.id === 1 && !r.old).map((r) => String(r.balance));
  assert.deepEqual(one('good'), ['1000']);
  for (const kind of ['lost_write', 'misplaced_other_table', 'zeroed']) assert.deepEqual(one(kind), answers[kind].answer, kind);
  assert.ok(isNew(decode(pages.zeroed)));
});

test('one changed bit anywhere is noticed by both', () => {
  const { pages, map_entry } = recording.servers.ingotsql;
  const good = decode(pages.good);
  const last = parseInt(map_entry[0][2].slice(0, 8), 16);
  for (let at = 0; at < good.length; at++) {
    const page = good.slice();
    page[at] ^= 1 << at % 8;
    assert.ok(!passesPostgres(page, 0) && !passesIngot(page, 0, last), `byte ${at}`);
  }
});
