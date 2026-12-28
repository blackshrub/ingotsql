// Every page that a search engine may show, with the day of the last commit that changed what the page is made from.
import { execFileSync } from 'node:child_process';

const madeFrom = {
  index: ['site/src/pages/index.astro', 'site/src/components', 'site/src/data', 'site/src/layouts'],
  switch: ['site/src/pages/switch.astro', 'docs/switch.md'],
  evidence: ['site/src/pages/evidence.astro', 'site/src/data', 'evidence/claims.md'],
};

const guides = Object.keys(import.meta.glob('../guides/*.md')).map((file) => file.slice('../guides/'.length, -'.md'.length));
for (const guide of guides) madeFrom[guide] = [`site/src/guides/${guide}.md`];
const pages = [...Object.keys(import.meta.glob('./*.astro')).map((file) => file.slice(2, -6)).filter((page) => !['404', '[guide]'].includes(page)), ...guides];

function changed(page) {
  const from = madeFrom[page];
  if (!from) throw new Error(`sitemap.xml.js has to know what the page "${page}" is made from.`);
  try {
    return execFileSync('git', ['log', '-1', '--format=%cs', '--', ...from.map((path) => `:/${path}`)], { encoding: 'utf8' }).trim();
  } catch {
    return ''; // built without git: the date is optional
  }
}

export const GET = ({ site }) => {
  const entries = pages.map((page) => {
    const day = changed(page);
    return `<url><loc>${new URL(page === 'index' ? '/' : `/${page}`, site)}</loc>${day && `<lastmod>${day}</lastmod>`}</url>`;
  });
  return new Response(`<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
${entries.join('\n')}
</urlset>
`);
};
