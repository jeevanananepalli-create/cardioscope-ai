/**
 * When API_PROXY_TARGET is set at build time (the Azure deployment), the dashboard serves
 * /api/v1/* itself and forwards those requests to the API over the private network, so the
 * site needs one public host name and the API is not exposed on its own.
 */
const apiProxyTarget = process.env.API_PROXY_TARGET?.replace(/\/+$/, "");

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  output: "standalone",
  experimental: {
    // Briefings call an LLM and seeding retains every demo event in Hindsight.
    proxyTimeout: 15 * 60 * 1000,
  },
  async rewrites() {
    return apiProxyTarget ? [{ source: "/api/v1/:path*", destination: `${apiProxyTarget}/api/v1/:path*` }] : [];
  },
};

export default nextConfig;
