import { pages } from '../routes.mjs';

export function GET({site}) {
  const urls = import.meta.env.VERCEL_ENV === 'preview' ? [] : pages;
  const items = urls.map(p => `  <url><loc>${new URL(p.url, site)}</loc></url>`).join('\n');
  return new Response(`<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${items}\n</urlset>\n`);
}
