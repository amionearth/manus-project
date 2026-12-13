import type { NextConfig } from "next";

const API = process.env.COGNIMEMORY_API ?? "http://127.0.0.1:8770";

const nextConfig: NextConfig = {
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API}/api/:path*` }];
  },
};

export default nextConfig;
