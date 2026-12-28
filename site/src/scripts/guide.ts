// Chapters fold. On a phone they start folded, and their headings are the contents of the page.
const chapters = [...document.querySelectorAll<HTMLDetailsElement>('.chapter')];

/** Opens the chapter that the address points into, and goes there. */
function visit() {
  const place = document.getElementById(decodeURIComponent(location.hash.slice(1)));
  const chapter = place?.closest<HTMLDetailsElement>('.chapter');
  if (chapter) { chapter.open = true; place!.scrollIntoView(); }
}

if (matchMedia('(max-width: 900px)').matches) for (const chapter of chapters) chapter.open = false;
visit();
addEventListener('hashchange', visit);
// The address stays the same when somebody folds a chapter and follows the same link again.
addEventListener('click', (e) => { const link = (e.target as Element).closest<HTMLAnchorElement>('a[href*="#"]'); if (link && link.href === location.href) visit(); });
addEventListener('beforeprint', () => { for (const chapter of chapters) chapter.open = true; });
