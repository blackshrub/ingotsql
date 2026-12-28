// A document of the repository as a part of a page. Its links to other files go to the repository, or to the page that shows the file here.
import { file } from './links.ts';

const PAGES: Record<string, string> = { 'docs/switch.md': '/switch', 'evidence/claims.md': '/evidence' };

/** Every cell gets the name of its column, so that a narrow screen can show a row as a card. A table of many numbers stays a table. */
function named(table: string) {
  const heads = [...table.matchAll(/<th[^>]*>(.*?)<\/th>/gs)].map((m) => m[1].replace(/<[^>]+>/g, ''));
  let k = 0;
  return table.replace(/<table>/, heads.length <= 6 ? '<table class="cards">' : '<table>')
    .replace(/<td([^>]*)>/g, (_, rest) => { const head = heads[k++ % heads.length]; return `<td${rest}${head && head !== heads[0] ? ` data-of="${head}"` : ''}>`; });
}

export function onSite(html: string, folder: string) {
  return html
    // A guide names a page of this site by its whole address, so that the link is right in the repository too.
    .replace(/ href="https:\/\/ingotsql\.com(?=\/)/g, ' href="')
    .replace(/ href="(?!#|\/|https?:|mailto:)([^"#]*)(#[^"]*)?"/g, (_, to: string, part = '') => {
      const path = new URL(to, `file:///${folder}/`).pathname.slice(1);
      return ` href="${PAGES[path] ? PAGES[path] + part : file(path) + part}"`;
    })
    // A short name or option stays on one line: a break after its hyphens reads as something else.
    .replace(/<code>([^<]{1,30})<\/code>/g, '<code class="whole">$1</code>')
    .replace(/(?<=[\s(>])(20\d\d-\d\d-\d\d)(?=[\s.,)<])/g, '<span class="whole">$1</span>')
    .replace(/<table>.*?<\/table>/gs, (table) => `<div class="scroll" tabindex="0" role="region" aria-label="Table">${named(table)}</div>`)
    // What a server answers is there to be read: its lines break, and it has no button.
    .replace(/<pre[^>]*>(<code([^>]*)>.*?)<\/pre>/gs, (_, text, kind) => kind.includes('language-text') ? `<div class="code answer"><pre>${text}</pre></div>`
      : `<div class="code"><pre tabindex="0">${text}</pre><button class="copy with-script" type="button" aria-live="polite">Copy</button></div>`);
}

/** What stands in the commands of a guide for something of the reader: the words that scripts/yours.ts replaces. */
const YOURS = new RegExp([
  String.raw`(?<path>base\/5\/16384\b(?!\.))`, String.raw`(?<=relation[(=])(?<space>1663)`, String.raw`(?<=oid = |1663\/)(?<oid>5)(?=[;\/])`, String.raw`(?<!\/)(?<file>\b16384\b)|(?<=1663\/5\/)(?<here>16384)`,
  String.raw`(?<=block=)(?<block>5)\b`, String.raw`(?<=seek=)(?<seek>5)\b`, String.raw`(?<=\()(?<page>5)(?=,0\))`, String.raw`(?<=\()(?<next>6)(?=,0\))`,
  String.raw`(?<table>\baccounts\b)`, String.raw`(?<=USING |^)(?<index>accounts_pkey)\b`, String.raw`(?<key>\b(?:[a-z]\.)?id\b)`, String.raw`(?<=PGDATABASE=)(?<database>shop)\b`,
].join('|'), 'g');
const field = (name: string, label: string, sample: string) => `<label>${label}<input name="${name}" placeholder="${sample.replaceAll('"', '&quot;')}" autocomplete="off" autocapitalize="none" spellcheck="false"></label>`;
const FIELDS: Record<string, string> = {
  error: field('error', 'Paste your error here, and the commands on this page get its numbers', 'ERROR:  invalid page in block 5 of relation "base/5/16384"'),
  database: field('database', 'Your database', 'shop'),
  table: field('table', 'Your table, as the query shows it', 'accounts'),
  key: field('key', 'Its primary key', 'id'),
};
/** In a command of the shell a name stands after the option -t, or inside a text in quotes. */
const place = (code: string, at: number, shell: boolean) => shell ? ` data-in="${/-t(<\/span>)? $/.test(code.slice(0, at)) ? 'option' : 'shell'}"` : '';
const marked = (code: string, shell = false) => code.replace(YOURS, (word: string, ...rest) => {
  const [name] = Object.entries(rest.at(-1) as Record<string, string>).find(([, found]) => found)!;
  return `<b data-your="${name === 'here' ? 'file' : name}"${place(code, rest.at(-3), shell)}>${word}</b>`;
});

/** An option of a command stays in one piece: a line that ends after its first hyphen reads as something else. */
const options = (code: string) => code.replace(/(?<=\s)--?[a-z][^\s<]*/gi, '<span class="whole">$&</span>');

/** Marks these words in every command, also in a short one inside a sentence, puts the fields where the guide says <!-- your: … -->, and says at a box what it changes. */
export const withYours = (html: string) => html
  .replace(/(<div class="code"><pre[^>]*><code([^>]*)>)(.*?)(?=<\/code>)/gs, (_, start: string, kind: string, code: string) => start + (kind.includes('language-sh') ? marked(options(code), true) : marked(code)))
  .replace(/(<code(?: class="whole")?>)((?:(?:INSERT INTO|ALTER TABLE|ALTER PUBLICATION|\\d) [^<]*|\(5,0\)|accounts_pkey))(?=<\/code>)/g, (_, start: string, code: string) => start + marked(code))
  .replace(/<!-- your: (.*?) -->/g, (_, names: string) => `<form class="yours with-script">${names.split(' ').map((name) => {
    if (!FIELDS[name]) throw new Error(`there is no field for ${name}`);
    return FIELDS[name];
  }).join('')}<output aria-live="polite"></output></form>`)
  .replace(/<!-- (changes .*?) -->\s*<div class="code">/g, (_, what: string) => `<div class="code changes"><p>This ${what}</p>`);

/** The first heading of the document is the title of the page, so the page writes it itself. */
export const withoutTitle = (html: string) => html.replace(/^\s*<h1[^>]*>.*?<\/h1>/s, '');

/** The text before the first chapter, and the chapters. */
export function lead(html: string) {
  const at = html.indexOf('<h2 ');
  if (at < 0) throw new Error('the document has no chapters');
  return [html.slice(0, at), html.slice(at)];
}

/** Writes the numbers of the tests into a text that names them: {{tried}}. */
export const filled = (html: string, numbers: Record<string, number>) => html.replace(/\{\{(\w+)\}\}/g, (_, name) => {
  if (!(name in numbers)) throw new Error(`nothing has the number ${name}`);
  return numbers[name].toLocaleString('en-US');
});

/** Every chapter can be folded. */
export const inChapters = (html: string) => html.split(/(?=<h2 )/).map((part) => part.replace(/^(<h2 [^>]*>.*?<\/h2>)(.*)$/s, '<details class="chapter" open><summary>$1</summary><div class="prose">$2</div></details>')).join('');

/** Cuts out the first table, so that the page can show it in its own way. */
export function firstTable(html: string) {
  const from = html.indexOf('<table>'), to = html.indexOf('</table>') + 8;
  if (from < 0) throw new Error('the document has no table');
  return { before: html.slice(0, from), table: html.slice(from, to), after: html.slice(to) };
}
