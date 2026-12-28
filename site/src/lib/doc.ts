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
    .replace(/ href="(?!#|https?:|mailto:)([^"#]*)(#[^"]*)?"/g, (_, to: string, part = '') => {
      const path = new URL(to, `file:///${folder}/`).pathname.slice(1);
      return ` href="${PAGES[path] ? PAGES[path] + part : file(path) + part}"`;
    })
    // A short name or option stays on one line: a break after its hyphens reads as something else.
    .replace(/<code>([^<]{1,30})<\/code>/g, '<code class="whole">$1</code>')
    .replace(/(?<=[\s(>])(20\d\d-\d\d-\d\d)(?=[\s.,)<])/g, '<span class="whole">$1</span>')
    .replace(/<table>.*?<\/table>/gs, (table) => `<div class="scroll" tabindex="0" role="region" aria-label="Table">${named(table)}</div>`)
    .replace(/<pre[^>]*>/g, '<div class="code"><pre tabindex="0">').replace(/<\/pre>/g, '</pre><button class="copy with-script" type="button" aria-live="polite">Copy</button></div>');
}

/** The first heading of the document is the title of the page, so the page writes it itself. */
export const withoutTitle = (html: string) => html.replace(/^\s*<h1[^>]*>.*?<\/h1>/s, '');

/** Every chapter can be folded. */
export const inChapters = (html: string) => html.split(/(?=<h2 )/).map((part) => part.replace(/^(<h2 [^>]*>.*?<\/h2>)(.*)$/s, '<details class="chapter" open><summary>$1</summary><div class="prose">$2</div></details>')).join('');

/** Cuts out the first table, so that the page can show it in its own way. */
export function firstTable(html: string) {
  const from = html.indexOf('<table>'), to = html.indexOf('</table>') + 8;
  if (from < 0) throw new Error('the document has no table');
  return { before: html.slice(0, from), table: html.slice(from, to), after: html.slice(to) };
}
