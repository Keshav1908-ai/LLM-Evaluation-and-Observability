import type { NextConfig } from "next";

// The browser only ever talks to this Next.js origin; /api/* is proxied to FastAPI so the session cookie
// stays first-party (HttpOnly, SameSite=Lax) and no CORS configuration is needed.
// 127.0.0.1 rather than "localhost": on Windows the latter tries IPv6 first and stalls ~2 s per connection.
const BACKEND_URL = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  poweredByHeader: false,
  devIndicators: false,
  // The dev server is reached via 127.0.0.1 (see above); allow its HMR/dev resources from that origin.
  allowedDevOrigins: ["127.0.0.1"],
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${BACKEND_URL}/api/:path*` },
      { source: "/backend-health", destination: `${BACKEND_URL}/health` },
      // Interactive API reference (Swagger UI) served by FastAPI.
      { source: "/api-docs", destination: `${BACKEND_URL}/docs` },
      { source: "/openapi.json", destination: `${BACKEND_URL}/openapi.json` },
    ];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
