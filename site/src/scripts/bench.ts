import { checksum, decode, fingerprint, hex, isNew, meaning, PAGE, passesPostgres, storedChecksum } from '../lib/page.ts';
import { stampSvg } from '../lib/stamp.ts';

const ACROSS = 128, DOWN = PAGE / ACROSS;
const bench = document.querySelector<HTMLElement>('.bench')!;
const canvas = bench.querySelector<HTMLCanvasElement>('[data-page]')!;
const plate = bench.querySelector<HTMLElement>('[data-plate]')!;
const reads = bench.querySelector<HTMLElement>('[data-reads]')!;      // the byte under the pointer
const did = bench.querySelector<HTMLElement>('[data-did]')!;          // what you did last
const came = bench.querySelector<SVGGElement>('[data-came]')!;
const data = JSON.parse(bench.querySelector('[data-pages]')!.textContent!) as { last: number; pages: Record<string, string> };
const pages = Object.fromEntries(Object.entries(data.pages).map(([kind, text]) => [kind, decode(text)]));
const live = bench.querySelector<HTMLElement>('[data-live]')!;
const calm = matchMedia('(prefers-reduced-motion: reduce)');
const point = reads.innerHTML, hint = did.innerHTML;

let base = 'good';                                 // the damage that was chosen last, and your own changes lie on top of it
let shown: Uint8Array = pages.good.slice();        // what is on the paper now
let from = new Float32Array(PAGE), to = from;      // the thickness of the line at each byte, before and after a change
let changed = new Uint8Array(PAGE);                // bytes that are not the ones of the last write
let began = 0, frame = 0, hover = -1;

/** How thick the line is at each byte. Between the bytes of a row it never ends, and where nothing is written it is only ruled. */
function tone(page: Uint8Array) {
  const used = (i: number) => { for (let k = Math.max(0, i - 11); k <= Math.min(PAGE - 1, i + 11); k++) if (page[k]) return true; return false; };
  return Float32Array.from(page, (b, i) => b ? 0.3 + 0.7 * Math.sqrt(b / 255) : used(i) ? 0.1 : 0);
}

function draw(now = performance.now()) {
  frame = 0;
  const box = canvas.getBoundingClientRect();
  const scale = Math.min(devicePixelRatio || 1, 3);
  const w = Math.round(box.width * scale), h = Math.round(box.height * scale);
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  const c = canvas.getContext('2d')!;
  const style = getComputedStyle(canvas);
  const ink = style.getPropertyValue('--ink'), alarm = style.getPropertyValue('--wrong'), line = style.getPropertyValue('--line');
  const dx = w / ACROSS, dy = h / DOWN;
  c.clearRect(0, 0, w, h);
  c.fillStyle = line;
  for (let y = 0; y < DOWN; y++) c.fillRect(0, (y + 0.5) * dy - scale * 0.25, w, scale * 0.5);
  let moving = false;
  const thick = new Float32Array(ACROSS);
  for (let y = 0; y < DOWN; y++) {
    // Each line follows a little later than the one above it, like a plate that is being engraved.
    const p = began ? Math.min(1, Math.max(0, (now - began - y * 4) / 220)) : 1;
    if (p < 1) moving = true;
    const e = 1 - (1 - p) ** 3;
    for (let x = 0; x < ACROSS; x++) thick[x] = (from[y * ACROSS + x] * (1 - e) + to[y * ACROSS + x] * e) * dy * 0.82;
    const middle = (y + 0.5) * dy;
    for (const red of [false, true]) {
      c.fillStyle = red ? alarm : ink;
      c.beginPath();
      for (let x = 0; x < ACROSS; x++) {
        if (thick[x] < 0.05 || (changed[y * ACROSS + x] === 1) !== red) continue;
        // The line swells and thins from one byte to the next instead of jumping.
        const left = (thick[x] + (thick[x - 1] ?? 0)) / 2, right = (thick[x] + (thick[x + 1] ?? 0)) / 2, a = x * dx, b = a + dx, m = a + dx / 2;
        c.moveTo(a, middle - left / 2); c.lineTo(m, middle - thick[x] / 2); c.lineTo(b, middle - right / 2);
        c.lineTo(b, middle + right / 2); c.lineTo(m, middle + thick[x] / 2); c.lineTo(a, middle + left / 2);
      }
      c.fill();
    }
  }
  if (hover >= 0) {
    c.strokeStyle = alarm; c.lineWidth = scale * 1.5;
    c.strokeRect((hover % ACROSS) * dx - dx, Math.floor(hover / ACROSS) * dy, dx * 3, dy);
  }
  if (moving) frame = requestAnimationFrame(draw);
}
const redraw = () => { if (!frame) frame = requestAnimationFrame(draw); };

function show(page: Uint8Array, animate = true) {
  const before = to;
  to = tone(page);
  from = before;
  shown = page;
  changed = Uint8Array.from(page, (b, i) => (b !== pages.good[i] ? 1 : 0));
  began = animate && !calm.matches ? performance.now() : 0;
  const print = fingerprint(page);
  came.innerHTML = isNew(page) ? '' : stampSvg(print, 'c');
  bench.toggleAttribute('data-no-stamp', isNew(page));
  bench.toggleAttribute('data-same', print === data.last && !isNew(page));
  redraw();
}

function choose(kind: string) {
  base = kind;
  bench.removeAttribute('data-own');
  did.innerHTML = hint;
  show(pages[kind].slice());
  ring();
}

/** A ring around every byte that you changed, because on a phone a byte is smaller than a grain of sand. */
function ring() {
  const wanted = new Set<string>();
  shown.forEach((b, at) => { if (b !== pages[base][at]) wanted.add(String(at)); });
  plate.querySelectorAll<HTMLElement>('.ring').forEach((r) => { if (!wanted.delete(r.dataset.at!)) r.remove(); });
  for (const at of wanted) {
    const r = document.createElement('i');
    r.className = 'ring'; r.dataset.at = at;
    r.style.left = `${((Number(at) % ACROSS) + 0.5) / ACROSS * 100}%`; r.style.top = `${(Math.floor(Number(at) / ACROSS) + 0.5) / DOWN * 100}%`;
    plate.append(r);
  }
}

/** Both answers in one sentence each, for people who cannot see them change. */
function announce(kind: string) {
  live.textContent = [...bench.querySelectorAll('.server')].map((server) => {
    const number = server.querySelector('.still .number') ?? server.querySelector(`[data-fault=${kind}] .number`)!;
    return `${server.querySelector('h3')!.textContent}: ${number.textContent}. ${server.querySelector(`[data-fault=${kind}] strong`)!.textContent}`;
  }).join(' ');
}

bench.addEventListener('change', (e) => {
  const input = e.target as HTMLInputElement;
  if (input.name !== 'fault') return;
  choose(input.value);
  announce(input.value);
  const row = input.closest('.choices')!, box = input.closest('label')!;      // on a phone the choices are one long row
  row.scrollTo({ left: box.offsetLeft - (row.clientWidth - box.offsetWidth) / 2, behavior: calm.matches ? 'auto' : 'smooth' });
});

const byteAt = (e: PointerEvent | MouseEvent) => {
  const box = canvas.getBoundingClientRect();
  const x = Math.floor(((e.clientX - box.left) / box.width) * ACROSS), y = Math.floor(((e.clientY - box.top) / box.height) * DOWN);
  return x >= 0 && x < ACROSS && y >= 0 && y < DOWN ? y * ACROSS + x : -1;
};
const balance = Array.from({ length: PAGE }, (_, at) => at).findIndex((at) => meaning(pages.good, at).startsWith('the balance of account 1:'));      // the keyboard starts there
const tell = (at: number) => { reads.textContent = `Byte ${at.toLocaleString('en-US')}: ${meaning(shown, at)}.`; };

canvas.addEventListener('pointermove', (e) => { if (e.pointerType !== 'mouse') return; hover = byteAt(e); if (hover >= 0) tell(hover); redraw(); });
const leave = () => { hover = -1; reads.innerHTML = point; redraw(); };
canvas.addEventListener('pointerleave', leave);
canvas.addEventListener('click', (e) => { const at = byteAt(e); if (at >= 0) flip(at); });
canvas.addEventListener('blur', leave);
canvas.addEventListener('keydown', (e) => {
  const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -ACROSS, ArrowDown: ACROSS }[e.key];
  if (step) hover = hover < 0 ? balance : Math.min(PAGE - 1, Math.max(0, hover + step));
  else if ((e.key === 'Enter' || e.key === ' ') && hover >= 0) flip(hover);
  else return;
  e.preventDefault();
  if (step) tell(hover);
  redraw();
});

function flip(at: number) {
  const start = pages[base], page = shown.slice();
  const before = isNew(page) ? '' : meaning(page, at);
  page[at] ^= 1 << (at * 5) % 8;
  const flips = page.reduce((sum, b, i) => { for (let d = b ^ start[i]; d; d &= d - 1) sum++; return sum; }, 0);
  if (!flips || passesPostgres(page, 0)) return back();      // a few bits never give a page that passes, and then the sentences below would be wrong
  bench.querySelectorAll<HTMLInputElement>('[name=fault]').forEach((i) => { i.checked = false; });
  bench.setAttribute('data-own', '');
  show(page, false);
  ring();
  bench.querySelector('[data-stored]')!.textContent = hex(storedChecksum(page), 4);
  bench.querySelector('[data-needs]')!.textContent = hex(checksum(page, 0), 4);
  const [what, was] = before.split(': '), is = meaning(page, at).split(': ')[1];
  const where = `in byte ${at.toLocaleString('en-US')}`;
  did.textContent = page[at] === start[at] ? `The bit ${where} is back. ${flips === 1 ? 'One other bit is' : `${flips} others are`} still flipped.`
    : `${flips === 1 ? 'You flipped a bit' : `You flipped ${flips} bits, the last one`} ${where}${what && `, ${what}`}. ${was && is && was !== is ? `${was} became ${is}. ` : ''}Choose it again to put it back.`;
  if (hover >= 0) tell(hover);
  announce('own');
}
/** As before the first flip, with the damage that was chosen then. */
function back() {
  bench.querySelector<HTMLInputElement>(`[name=fault][value=${base}]`)!.checked = true;
  choose(base);
  if (hover >= 0) tell(hover);
}

new ResizeObserver(redraw).observe(canvas);
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', redraw);

bench.setAttribute('data-ready', '');
choose(bench.querySelector<HTMLInputElement>('[name=fault]:checked')?.value ?? 'good');
