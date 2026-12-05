import type { NextConfig } from 'next';

// A server, not a static export: pages read who is signed in on each request
// and call the API from the server. `standalone` keeps the image small.
// React's development runtime needs eval(); production never allows it.
const devEval = process.env.NODE_ENV === 'production' ? '' : " 'unsafe-eval'";

const securityHeaders = [
  { key: 'Strict-Transport-Security', value: 'max-age=31536000; includeSubDomains' },
  { key: 'X-Content-Type-Options', value: 'nosniff' },
  { key: 'X-Frame-Options', value: 'DENY' },
  { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
  { key: 'Permissions-Policy', value: 'camera=(), microphone=(), geolocation=()' },
  {
    key: 'Content-Security-Policy',
    // Next inlines its bootstrap scripts. Fonts come from Google Fonts; image
    // previews are blob: URLs made in the browser. Everything else is same-origin.
    value: `default-src 'self'; script-src 'self' 'unsafe-inline'${devEval}; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob:; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; object-src 'none'`,
  },
];

const nextConfig: NextConfig = {
  output: 'standalone',
  outputFileTracingRoot: __dirname,
  poweredByHeader: false,
  async headers() {
    return [
      { source: '/:path*', headers: securityHeaders },
      // A QR code is an SVG that may hold a mark a person uploaded, and a browser
      // can open it on its own: nothing in it may run or load. Later rules win.
      ...['/api/links/:id/qr', '/api/qr-mark/preview'].map((source) => ({
        source,
        headers: [
          {
            key: 'Content-Security-Policy',
            value: "default-src 'none'; style-src 'unsafe-inline'; sandbox",
          },
        ],
      })),
    ];
  },
};

export default nextConfig;
