// What a search engine reads about the project and its guides (schema.org). It says nothing that the page does not say.
import { file, REPO } from './links.ts';

const HOME = 'https://ingotsql.com/';
const project = { '@type': 'Organization', '@id': `${HOME}#project`, name: 'IngotSQL', url: HOME, logo: `${HOME}apple-touch-icon.png`, sameAs: [REPO] };

export const home = (description: string) => ({ '@context': 'https://schema.org', '@graph': [
  project,
  { '@type': 'WebSite', '@id': `${HOME}#site`, name: 'IngotSQL', url: HOME, inLanguage: 'en', publisher: { '@id': project['@id'] } },
  { '@type': 'SoftwareApplication', '@id': `${HOME}#software`, name: 'IngotSQL', url: HOME, description, applicationCategory: 'DeveloperApplication', applicationSubCategory: 'Relational database',
    operatingSystem: 'Linux', isAccessibleForFree: true, offers: { '@type': 'Offer', price: '0', priceCurrency: 'USD' }, license: file('LICENSING.md'), sameAs: [REPO], publisher: { '@id': project['@id'] } },
] });

export const article = (a: { heading: string; description: string; published: string; updated: string; address: string }) => ({ '@context': 'https://schema.org', '@type': 'TechArticle',
  headline: a.heading, description: a.description, datePublished: a.published, dateModified: a.updated, inLanguage: 'en', image: `${HOME}social.png`, mainEntityOfPage: a.address,
  author: { '@type': 'Organization', name: project.name, url: HOME }, publisher: project });
