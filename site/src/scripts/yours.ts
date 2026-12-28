// A reader writes the names of their table once, or pastes the error, and every command on the page has them. Nothing leaves the browser.
export {};
const inputs = [...document.querySelectorAll<HTMLInputElement>('.yours input')];
const words = [...document.querySelectorAll<HTMLElement>('[data-your]')].map((at) => ({ at, name: at.dataset.your!, sample: at.textContent! }));
const KEPT = 'yours', PAGES_IN_A_FILE = 131072;
const given: Record<string, string> = JSON.parse(sessionStorage.getItem(KEPT) ?? '{}');

/** What a message of the server says: where the file is, and which pages. A message about several pages names the damaged one in its second line. */
function read(error: string): Record<string, string> | undefined {
  const file = error.match(/(?:global|base\/(\d+)|pg_tblspc\/(\d+)\/[^/\s]+\/(\d+))\/(\d+)/);
  if (!file) return;
  const pages = error.match(/\bblocks? (\d+)(?:\.\.(\d+))?/), first = pages?.[1], last = pages?.[2] ?? first;
  const block = error.match(/Block (\d+) held/)?.[1] ?? (first === last ? first : undefined), part = Math.floor(Number(block) / PAGES_IN_A_FILE);
  return {
    path: file[0] + (part > 0 ? `.${part}` : ''), oid: file[1] ?? file[3] ?? '0', space: file[2] ?? (file[1] ? '1663' : '1664'), file: file[4],
    ...(first && { page: first, next: String(Number(last) + 1), block: block ?? 'PAGE', seek: block ? String(Number(block) % PAGES_IN_A_FILE) : 'PAGE' }),
  };
}

/** A name as it has to stand at its place: every column with the letter of its table, and quotes that the shell hands on. */
function written(value: string, sample: string, place?: string) {
  const letter = sample.match(/^[a-z]\./)?.[0], text = letter ? value.split(/\s*,\s*/).map((column) => letter + column).join(', ') : value;
  return !text.includes('"') || !place ? text : place === 'option' ? `'${text}'` : text.replaceAll('"', '\\"');
}

function fill() {
  const found = given.error ? read(given.error) : undefined;
  const yours: Record<string, string | undefined> = { ...given, index: given.table?.replace(/^.*\.(?=[^.]+$)/, '').replace(/"?$/, '_pkey$&'), ...found };
  if (!given.table) delete yours.index;
  for (const { at, name, sample } of words) {
    at.textContent = yours[name] ? written(yours[name], sample, at.dataset.in) : sample;
    at.classList.toggle('given', !!yours[name]);
  }
  const said = !given.error ? '' : !found ? 'This text has no file like base/5/16384.'
    : `File ${found.file} ${found.space === '1664' ? 'of all databases together' : `in database ${found.oid}`}${!found.page ? '' : found.next === String(Number(found.page) + 1) ? `, page ${found.page}` : `, pages ${found.page} to ${Number(found.next) - 1}. The log of the server names the damaged ones`}. The commands have these numbers now.`;
  for (const input of inputs) if (input.name === 'error') input.form!.querySelector('output')!.textContent = said;
}

for (const input of inputs) {
  input.value = given[input.name] ?? '';
  input.addEventListener('input', () => {
    given[input.name] = input.value.trim();
    for (const same of inputs) if (same !== input && same.name === input.name) same.value = input.value;
    sessionStorage.setItem(KEPT, JSON.stringify(given));
    fill();
  });
  input.form!.addEventListener('submit', (e) => e.preventDefault());
}
fill();
