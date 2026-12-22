/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  distDir: process.env.OO_NEXT_DIST_DIR || '.next',
  devIndicators: false,
  async redirects() {
    const resultPreviews = ['results', 'ws-a', 'ws-a1', 'ws-a2', 'ws-a-phase-2', 'ws-b'];
    return [
      ...resultPreviews.map(name => ({
        source: '/lab/' + name,
        destination: '/results/demo-nsclc-kras-g12c',
        permanent: true,
      })),
      { source: '/lab/:path*', destination: '/atlas', permanent: true },
      // Unfinished workspace: not offered on the public site.
      { source: '/workspace', destination: '/atlas', permanent: false },
    ];
  },
  env: {
    NEXT_PUBLIC_API_URL: process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000',
    NEXT_PUBLIC_STRIPE_PUBLISHABLE_KEY: process.env.NEXT_PUBLIC_STRIPE_PUBLISHABLE_KEY || '',
  },
  images: {
    remotePatterns: [],
  },
};

module.exports = nextConfig;
