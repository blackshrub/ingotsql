import { defineConfig } from 'astro/config';

export default defineConfig({
  site: 'https://ingotsql.com',
  trailingSlash: 'never',
  build: { inlineStylesheets: 'always', format: 'directory' },
  markdown: { syntaxHighlight: false },
  // Scripts stay in files, so that the page can forbid all others. The numbers come from ../evidence, the guides from ../docs.
  vite: { build: { assetsInlineLimit: 0 }, server: { fs: { allow: ['..'] } } },
  devToolbar: { enabled: false },
});
