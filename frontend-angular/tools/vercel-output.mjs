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
import { cpSync, existsSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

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

const hashed = '/(.*)-[A-Za-z0-9_-]{8}\\.(js|css|woff2?)';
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
    { src: hashed, headers: { 'Cache-Control': 'public, max-age=31536000, immutable' }, continue: true },
    { src: '/api/(.*)', dest: `${backend}/api/$1` },
    { handle: 'filesystem' },
    { src: '/(.*)', dest: '/index.html' },
  ],
};
writeFileSync(join(out, 'config.json'), JSON.stringify(config, null, 2) + '\n');
console.log(`Vercel output written. /api is forwarded to ${backend}`);
