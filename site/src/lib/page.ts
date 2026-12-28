// The two checks of a page, with the same arithmetic as in the servers, so that a browser can do them on a real page.
// PostgreSQL's checksum is in src/include/storage/checksum_impl.h, the fingerprint in patch 9 (storage/integrity_map.h).

export const PAGE = 8192;

const OFFSETS = new Uint32Array([
  0x5b1f36e9, 0xb8525960, 0x02ab50aa, 0x1de66d2a, 0x79ff467a, 0x9bb9f8a3, 0x217e7cd2, 0x83e13d2c,
  0xf8d4474f, 0xe39eb970, 0x42c6ae16, 0x993216fa, 0x7b093b5d, 0x98daff3c, 0xf718902a, 0x0b1c9cdb,
  0xe58f764b, 0x187636bc, 0x5d7b3bb1, 0xe73de7de, 0x92bec979, 0xcca6c0b2, 0x304a0979, 0x85aa43d4,
  0x783125bb, 0x6ca8eaa2, 0xe407eac6, 0x4b5cfc3e, 0x9fbf8c76, 0x15ca20be, 0xf2ca9fd3, 0x959bd756,
]);

const view = (page: Uint8Array) => new DataView(page.buffer, page.byteOffset, PAGE);

/** A page that was never used. PostgreSQL accepts it without a checksum. */
export const isNew = (page: Uint8Array) => view(page).getUint16(14, true) === 0;

/** What the page itself says that its checksum is. */
export const storedChecksum = (page: Uint8Array) => view(page).getUint16(8, true);

/** What the checksum of this content in this place has to be. */
export function checksum(page: Uint8Array, block: number) {
  const v = view(page);
  const sums = OFFSETS.slice();
  const mix = (j: number, value: number) => {
    const t = sums[j] ^ value;
    sums[j] = Math.imul(t, 16777619) ^ (t >>> 17);
  };
  // The checksum counts as zero while it is computed: the upper half of the third word is something else.
  for (let i = 0; i < PAGE / 4; i++) mix(i % 32, i === 2 ? v.getUint32(8, true) & 0xffff0000 : v.getUint32(i * 4, true));
  for (let i = 0; i < 64; i++) mix(i % 32, 0);
  const folded = sums.reduce((a, b) => a ^ b, 0);
  return (((folded ^ block) >>> 0) % 65535) + 1;
}

/** Tells this version of a page from every other one: IngotSQL keeps it outside the page. 0 for a page never used. */
export function fingerprint(page: Uint8Array) {
  if (isNew(page)) return 0;
  const v = view(page);
  const mask = (1n << 64n) - 1n;
  let h = ((BigInt(v.getUint32(0, true)) << 32n) | BigInt(v.getUint32(4, true))) ^ (BigInt(storedChecksum(page)) << 48n);
  h ^= h >> 33n;
  h = (h * 0xff51afd7ed558ccdn) & mask;
  h ^= h >> 33n;
  h = (h * 0xc4ceb9fe1a85ec53n) & mask;
  h ^= h >> 33n;
  return Number(h >> 32n) || 1;
}

/** PostgreSQL's own check: is the checksum in the page the one that its content must have? */
export const passesPostgres = (page: Uint8Array, block: number) =>
  isNew(page) ? page.every((b) => b === 0) : storedChecksum(page) === checksum(page, block);

/** The check of IngotSQL: that one, and the fingerprint has to be the one of the last write. */
export const passesIngot = (page: Uint8Array, block: number, last: number) =>
  passesPostgres(page, block) && fingerprint(page) === last;

export interface Row { at: number; id: number; balance: number; old: boolean }

/** The rows on a page of two integer columns. An old version of a row has the transaction that replaced it. */
export function rows(page: Uint8Array): Row[] {
  const v = view(page);
  const found: Row[] = [];
  for (let at = 24; at < Math.min(v.getUint16(12, true), PAGE); at += 4) {
    const item = v.getUint32(at, true);
    const offset = item & 0x7fff;
    if (((item >>> 15) & 3) !== 1 || offset + 32 > PAGE) continue;
    const data = offset + page[offset + 22];
    if (data + 8 <= PAGE) found.push({ at: offset, id: v.getInt32(data, true), balance: v.getInt32(data + 4, true), old: v.getUint32(offset + 4, true) !== 0 });
  }
  return found;
}

/** What a byte of the page is, in words. */
export function meaning(page: Uint8Array, at: number, all = rows(page)) {
  if (isNew(page)) return 'empty, as if nobody had ever written here';
  const lower = view(page).getUint16(12, true);
  if (at < 8) return 'the place in the log of the last change';
  if (at < 10) return 'the checksum, inside the page';
  if (at < 24) return 'the header of the page';
  if (at < lower) return `the pointer to row ${(at - 24) / 4 + 1 | 0} of the page`;
  const row = all.find((r) => at >= r.at && at < r.at + 32);
  if (!row) return 'free space';
  const part = at - row.at - page[row.at + 22];
  const whose = `account ${row.id}${row.old ? ' before the payment' : ''}`;
  return part < 0 ? `the number of the transaction that wrote ${whose}` : part < 4 ? `the number of ${whose}` : `the balance of ${whose}: ${row.balance.toLocaleString('en-US')}`;
}

export const hex = (value: number, digits: number) => value.toString(16).toUpperCase().padStart(digits, '0');
export const decode = (text: string) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));
