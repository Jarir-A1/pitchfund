import type { NextConfig } from "next";

/**
 * The browser only ever talks to this Next.js server. Requests to /api/* are proxied
 * to the FastAPI backend, so the session cookie is first-party (no third-party-cookie
 * problems) and Server-Sent Events stream through the same origin.
 *
 * BACKEND_INTERNAL_URL is read at build time:
 *   local dev       http://localhost:8000          (default)
 *   docker compose  http://backend:8000
 *   Vercel          https://<your-backend>.onrender.com
 */
const backend = (process.env.BACKEND_INTERNAL_URL || "http://localhost:8000").replace(/\/$/, "");

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
];

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  // This is a signed-in dashboard where every page is per-user and live, so the
  // classic dynamic rendering model is used instead of Cache Components.
  cacheComponents: false,
  compress: false, // let the reverse proxy compress; keeps SSE streams unbuffered
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default nextConfig;
