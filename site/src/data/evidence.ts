// Every number of a test on these pages is counted from its raw data in ../evidence. The build stops when a sentence no longer fits.
const files = import.meta.glob([
  '../../../evidence/2026-12-26-forgetful-disk-{ours,postgresql}-[1-4].json',
  '../../../evidence/2026-12-28-ten-patches-forgetful-disk-[1-4].json',
  '../../../evidence/2026-12-27-damaged-files-eight-databases.json',
  '../../../evidence/2026-12-27-transactions.json',
  '../../../evidence/2026-12-27-clickbench.json',
  '../../../evidence/2026-12-27-map-cost-{memory,disk}.json',
  '../../../evidence/2026-12-26-margin{,-warm}.json',
  '../../../evidence/2026-12-27-nine-patches-switch.json',
  '../../../evidence/2026-12-28-ten-patches-regress.txt',
], { query: '?raw', import: 'default', eager: true }) as Record<string, string>;

const text = (name: string) => files[`../../../evidence/${name}`] ?? must(false, `${name} is there`);
const load = (name: string) => JSON.parse(text(name));
export function must(true_: boolean, sentence: string): never | any { if (!true_) throw new Error(`The raw data no longer says: ${sentence}`); }
const middle = (values: number[]) => { const v = [...values].sort((a, b) => a - b), m = v.length >> 1; return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2; };
const sum = (values: number[]) => values.reduce((a, b) => a + b, 0);
export const n = (value: number, digits = 0) => value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });

/* Power cuts on a disk that forgets what it confirmed */
export type End = 'wrong' | 'reported' | 'error' | 'alarm' | 'right';
const ends: Record<string, End> = { right: 'right', 'right, with an alarm': 'alarm', error: 'error', 'wrong, but reported': 'reported', 'silently wrong': 'wrong' };
function cuts(names: string[]) {
  const runs = names.map(load).flatMap((f) => (f.runs ?? [f]) as any[]);      // a run that broke off before its first cut has none
  const count = { wrong: 0, reported: 0, error: 0, alarm: 0, right: 0 } as Record<End, number>;
  for (const run of runs) for (const [how, times] of Object.entries(run.outcomes as Record<string, number>)) count[ends[how] ?? must(false, `a power cut ends in one of five ways, and not ${how}`)] += times;
  const total = sum(Object.values(count));
  must(total === sum(runs.map((r) => r.cuts)) && runs.every((r) => r.standby_after && r.lie === 20), 'every cut counts, both had a standby, and the disk forgot its last 20 flushes');
  return { count, total, lost: sum(runs.map((r) => r.lost)) };
}
export const powerCuts = {
  postgresql: cuts([1, 2, 3, 4].map((k) => `2026-12-26-forgetful-disk-postgresql-${k}.json`)),
  ingotsql: cuts([1, 2, 3, 4].map((k) => `2026-12-26-forgetful-disk-ours-${k}.json`)),
  latest: cuts([1, 2, 3, 4].map((k) => `2026-12-28-ten-patches-forgetful-disk-${k}.json`)),
};
{
  const { postgresql: p, ingotsql: i, latest } = powerCuts;
  must(p.total === i.total && i.count.right + i.count.error === i.total && i.count.error === 1, 'IngotSQL came back right every time but one');
  must(latest.count.right + latest.count.error === latest.total && latest.total === p.total && !latest.lost, 'with ten patches a cut came back right or asked, and lost nothing');
}

/* The same damage in eight databases */
const NAMES: Record<string, string> = { ours: 'IngotSQL', cockroachdb: 'CockroachDB', yugabytedb: 'YugabyteDB', tidb: 'TiDB', clickhouse: 'ClickHouse', duckdb: 'DuckDB', postgresql: 'PostgreSQL', mysql: 'MySQL' };
const damaged = load('2026-12-27-damaged-files-eight-databases.json');
export const blocks = damaged.ours.trials.length as number;
/** PostgreSQL: blocks whose damage changed no answer, because nobody reads what was on them. */
export const unread = damaged.postgresql.trials.filter((t: any) => t.verdict === 'no effect').length as number;
must(unread + damaged.postgresql.trials.filter((t: any) => t.verdict === 'wrong').length === 300, 'three of the six kinds of damage pass the checks of PostgreSQL');
export const databases = Object.entries(NAMES).map(([id, name]) => {
  must(damaged[id].trials.length === blocks, `${name} got ${blocks} damaged blocks`);
  return { id, name, wrong: damaged[id].trials.filter((t: any) => t.verdict === 'wrong').length as number };
}).sort((a, b) => a.wrong - b.wrong);

/* What it costs */
const orders = (engine: string) => load('2026-12-27-transactions.json').engines[engine].runs.filter((r: any) => r.test === 'tpcc').map((r: any) => r.new_orders_per_min) as number[];
const [ours, theirs] = [orders('ours'), orders('postgresql')];
must(Math.max(...ours) > Math.min(...theirs) && Math.max(...theirs) > Math.min(...ours), 'the rounds overlap, so new orders are a tie');
const bench = load('2026-12-27-clickbench.json').engines;
const hot = (engine: string) => sum(bench[engine].seconds.map((q: number[]) => Math.min(...q.slice(1))));
const margin = load('2026-12-26-margin.json').raw, warm = load('2026-12-26-margin-warm.json').raw;
const start = (engine: string) => middle(margin[engine].start_after_power_cut_ms) / 1000;
const range = (values: number[]) => `${n(Math.min(...values))} to ${n(Math.max(...values))}`;
export const cost = {
  spread: { less: (1 - middle(ours) / middle(theirs)) * 100, ingotsql: range(ours), postgresql: range(theirs) },
  orders: { ingotsql: middle(ours), postgresql: middle(theirs) },
  start: { ingotsql: start('margin_60'), postgresql: start('postgresql') },
  wal: { ingotsql: warm.margin_60.wal_on_disk_mb[0] as number, postgresql: warm.postgresql.wal_on_disk_mb[0] as number },
  clickbench: { ingotsql: hot('ours'), postgresql: hot('postgresql'), duckdb: hot('duckdb'), clickhouse: hot('clickhouse'), questions: bench.ours.seconds.length as number },
};
export interface Interval { median: number; low: number; high: number }
const operations = [['Read a row', 'read_us'], ['Write a row', 'write_us'], ['Scan a table', 'scan_ms'], ['Load a table', 'load_and_index_700k_rows_ms'], ['Make 300 tables', 'create_300_tables_ms'], ['Checkpoint after that', 'checkpoint_ms']];
const extra = (place: string, key: string) => load(`2026-12-27-map-cost-${place}.json`).cost_percent[`${key}: map_on against postgresql`] as Interval;
export const single = operations.map(([name, key]) => ({ name, memory: extra('memory', key), disk: extra('disk', key) }));

/* Moving a running server there and back */
const moved = load('2026-12-27-nine-patches-switch.json');
must(moved.lost === 0 && moved.twice === 0 && moved.balance_ok && moved.clients === 8, 'eight clients lost nothing and did nothing twice');
export const move = { confirmed: moved.confirmed as number, clients: moved.clients as number };

/* PostgreSQL's own tests */
const suites = text('2026-12-28-ten-patches-regress.txt');
export const ownTests = sum([...suites.matchAll(/pass, (\d+) tests ok, 0 not ok/g)].map((m) => Number(m[1])));
must(ownTests === 600 && !/FAIL/.test(suites), 'all 600 tests pass');
