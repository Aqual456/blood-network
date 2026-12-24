import type { NextConfig } from "next";

const api = process.env.BACKEND_URL ?? "http://localhost:8000";
const dev = process.env.NODE_ENV !== "production";
const csp = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${dev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  `connect-src 'self'${dev ? " ws:" : ""}`,
  "frame-ancestors 'none'",
  "base-uri 'self'",
].join("; ");

export default {
  output: "standalone",
  compress: false, // gzip would hold back server-sent events
  // Same origin for browser and API: the refresh cookie stays SameSite=Strict and CORS is not needed.
  rewrites: async () => [{ source: "/api/:path*", destination: `${api}/api/:path*` }],
  headers: async () => [{ source: "/:path*", headers: [{ key: "Content-Security-Policy", value: csp }, { key: "X-Content-Type-Options", value: "nosniff" }, { key: "Referrer-Policy", value: "no-referrer" }] }],
} satisfies NextConfig;
