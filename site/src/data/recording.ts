// What the first screen shows: pages and answers recorded from real servers (record/record.py) and counts from the damage test.
import recording from '../../record/recording.json';
import damage from '../../../evidence/2026-12-27-nine-patches-damage.json';
import { checksum, decode, fingerprint, hex, passesPostgres, storedChecksum } from '../lib/page.ts';

export const DAMAGE_FILE = '2026-12-27-nine-patches-damage.json';
export type Outcome = 'right' | 'wrong' | 'error';
export type Server = 'postgresql' | 'ingotsql';

export const faults = [
  { id: 'good', evidence: 'control', label: 'Keeps it' },
  { id: 'lost_write', evidence: 'lost_write', label: 'Loses the last write' },
  { id: 'zeroed', evidence: 'zeroed', label: 'Returns zeros' },
  { id: 'misplaced_other_table', evidence: 'misplaced_other_table', label: 'Returns a page of another table' },
  { id: 'misplaced_same_table', evidence: 'misplaced_same_table', label: 'Returns another page of this table' },
  { id: 'torn', evidence: 'torn', label: 'Writes only half' },
  { id: 'bitflip', evidence: 'bitflip', label: 'Flips one bit' },
] as const;
export type Fault = (typeof faults)[number]['id'];

type Pass = Record<string, { by_key: Partial<Record<'correct' | 'error' | 'wrong' | 'crash' | 'not_asked', number>> }>;
const passes = (engine: string, pass: 'alone' | 'with_standby') => {
  const found = damage.results.find((r) => r.engine === engine);
  if (!found) throw new Error(`${DAMAGE_FILE} has no ${engine}`);
  return found[pass] as unknown as Pass;
};
const ENGINE = { postgresql: 'postgresql-19.0', ingotsql: 'ours' } as const;

/** How the damage test ended for one kind of damage. Every page has to be asked for, or the build stops. */
function outcomes(server: Server, fault: Fault, pass: 'alone' | 'with_standby' = 'with_standby') {
  const kind = faults.find((f) => f.id === fault)!.evidence;
  const { correct = 0, error = 0, wrong = 0, crash = 0, not_asked = 0 } = passes(ENGINE[server], pass)[kind].by_key;
  if (crash || not_asked || correct + error + wrong !== damage.pages_per_kind) throw new Error(`${server} ${kind}: not every page was asked for`);
  return { right: correct, error, wrong };
}

const recorded = (server: Server, fault: Fault) => decode((recording.servers[server].pages as Record<Fault, string>)[fault]);

/** The answer of a server as it was recorded, next to how often the damage test ended the same way. */
export function result(server: Server, fault: Fault) {
  const counts = outcomes(server, fault);
  const got = fault === 'good' ? { answer: ['1000'], error: [], standby_after: ['1000'] } : recording.servers[server].answers[fault];
  const answer = got.answer[0] ?? '';
  const outcome: Outcome = got.error.length ? 'error' : answer === '1000' ? 'right' : 'wrong';
  if (counts[outcome] === 0) throw new Error(`${server} ${fault}: the recording says ${outcome}, and the damage test never ended so`);
  if (server === 'postgresql' && (outcome === 'error') === passesPostgres(recorded(server, fault), 0)) throw new Error(`${fault}: the check on this page says something else than the server`);
  return { outcome, answer, error: got.error[0] ?? '', standby: got.standby_after[0] ?? '', count: counts[outcome], of: damage.pages_per_kind };
}

/** The upper half of the entry in the map is the fingerprint of the last write. */
export const last = parseInt(String(recording.servers.ingotsql.map_entry[0][2]).slice(0, 8), 16);

/** Both checks of the page that the disk returns. */
export function checks(fault: Fault) {
  const page = recorded('ingotsql', fault);
  return { page, stored: hex(storedChecksum(page), 4), computed: hex(checksum(page, 0), 4), fits: passesPostgres(page, 0),
    print: fingerprint(page), same: fingerprint(page) === last };
}

export const pages = recording.servers.ingotsql.pages as Record<Fault, string>;
export const damages = faults.filter((f) => f.id !== 'good');
export const table = damages.map((f) => ({ ...f, postgresql: outcomes('postgresql', f.id), ingotsql: outcomes('ingotsql', f.id), alone: outcomes('ingotsql', f.id, 'alone') }));
export const total = (server: 'postgresql' | 'ingotsql' | 'alone', outcome: Outcome) => table.reduce((sum, row) => sum + row[server][outcome], 0);
export const tried = damage.pages_per_kind * damages.length;
