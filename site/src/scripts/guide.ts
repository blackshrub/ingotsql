// Chapters fold. On a phone they start folded, and their headings are the contents of the page. Who comes back finds open what was open.
export {};
const chapters = [...document.querySelectorAll<HTMLDetailsElement>('.chapter')];
const KEPT = `open ${location.pathname}`;
const kept = sessionStorage.getItem(KEPT);
const [arrival] = performance.getEntriesByType('navigation') as PerformanceNavigationTiming[];

function show(chapter: HTMLDetailsElement) { chapter.classList.remove('moves'); chapter.open = true; }

/** Opens the chapter that an address points into, at once: only then the browser can go there. */
function open(hash: string) {
  const place = document.getElementById(decodeURIComponent(hash.slice(1)));
  const chapter = place?.closest<HTMLDetailsElement>('.chapter');
  if (chapter) show(chapter);
  return place;
}

if (kept !== null && arrival?.type !== 'navigate') chapters.forEach((chapter, i) => { chapter.open = kept.split(',').includes(String(i)); });
else if (matchMedia('(max-width: 900px)').matches) for (const chapter of chapters) chapter.open = false;
const place = open(location.hash);
if (arrival?.type === 'navigate') place?.scrollIntoView();

addEventListener('click', (e) => { const link = (e.target as Element).closest<HTMLAnchorElement>('a[href*="#"]'); if (link?.pathname === location.pathname) open(link.hash); });
addEventListener('hashchange', () => open(location.hash));
addEventListener('beforeprint', () => chapters.forEach(show));
for (const chapter of chapters) {
  chapter.querySelector('summary')!.addEventListener('click', () => chapter.classList.add('moves'));
  chapter.addEventListener('toggle', () => sessionStorage.setItem(KEPT, chapters.flatMap((c, i) => c.open ? i : []).join(',')));
}

// The menu shows the chapter that is being read: the one under a line in the upper part of the window.
const menu = new Map([...document.querySelectorAll<HTMLAnchorElement>('.contents a')].map((link) => [decodeURIComponent(link.hash.slice(1)), link]));
const line = new IntersectionObserver((entries) => {
  for (const { target, isIntersecting } of entries) {
    const link = menu.get(target.querySelector('h2')!.id);
    if (isIntersecting) link?.setAttribute('aria-current', 'true'); else link?.removeAttribute('aria-current');
  }
}, { rootMargin: '-15% 0px -84% 0px' });
for (const chapter of chapters) line.observe(chapter);
