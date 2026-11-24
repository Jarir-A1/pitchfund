// Turns the Angular build into a Vercel deployment (Build Output API v3).
//
// Vercel runs `npm run vercel-build`, which builds the app and then runs this file. It copies
// the built pages to .vercel/output/static and writes the routing rules:
//   /api/*      forwarded to the FastAPI backend at BACKEND_INTERNAL_URL (same origin, so
//               the session cookie stays first-party and live updates keep working)
//   files       served as they are
//   any page    index.html, so the Angular router draws it
//
// BACKEND_INTERNAL_URL is read while Vercel builds. After changing it, redeploy.
import { cpSync, existsSync, mkdirSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { join, relative, sep } from 'node:path';

const backend = (process.env.BACKEND_INTERNAL_URL || '').trim().replace(/\/+$/, '');
if (!/^https?:\/\/[^/\s]+$/.test(backend)) {
  console.error(
    'BACKEND_INTERNAL_URL is missing or not a plain address.\n' +
      'In Vercel open Settings, Environment Variables, and set it to your Render address,\n' +
      'for example https://pitchfund-api.onrender.com (no slash at the end). Then redeploy.',
  );
  process.exit(1);
}

const built = join('dist', 'pitchfund-web', 'browser');
if (!existsSync(join(built, 'index.html'))) {
  console.error(`No built app found in ${built}. Run "ng build" first.`);
  process.exit(1);
}

const out = join('.vercel', 'output');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
cpSync(built, join(out, 'static'), { recursive: true });

// Built files whose name contains a content hash never change, so browsers may keep them.
// The rule names the real files one by one: a missing file must not be cached for a year.
const HASHED = /-[A-Za-z0-9_-]{8}\.(js|css|woff2?)$/;
const files = readdirSync(built, { recursive: true, withFileTypes: true })
  .filter((d) => d.isFile())
  .map((d) => relative(built, join(d.parentPath ?? d.path, d.name)).split(sep).join('/'))
  .filter((f) => HASHED.test(f));
const escape = (s) => s.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&');
const LONG_CACHE = { 'Cache-Control': 'public, max-age=31536000, immutable' };
// Several short rules instead of one very long pattern.
const cacheRoutes = [];
let group = [];
const flush = () => {
  if (group.length) cacheRoutes.push({ src: `^/(?:${group.join('|')})$`, headers: LONG_CACHE, continue: true });
  group = [];
};
for (const name of files.map(escape)) {
  if (group.length && group.join('|').length + name.length > 1500) flush();
  group.push(name);
}
flush();

const config = {
  version: 3,
  routes: [
    {
      src: '/(.*)',
      headers: {
        'X-Content-Type-Options': 'nosniff',
        'X-Frame-Options': 'DENY',
        'Referrer-Policy': 'strict-origin-when-cross-origin',
        'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
      },
      continue: true,
    },
    ...cacheRoutes,
    { src: '/api/(.*)', dest: `${backend}/api/$1` },
    { handle: 'filesystem' },
    { src: '/(.*)', dest: '/index.html' },
  ],
};
writeFileSync(join(out, 'config.json'), JSON.stringify(config, null, 2) + '\n');
console.log(`Vercel output written: ${files.length} long-cached files, /api is forwarded to ${backend}`);
