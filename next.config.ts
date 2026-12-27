import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  poweredByHeader: false,
  // Render serves this client-side workspace as a static site when requested.
  output: process.env.NEXT_OUTPUT_MODE === "export" ? "export" : undefined,
};

export default nextConfig;
