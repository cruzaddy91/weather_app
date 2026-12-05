import type { NextConfig } from 'next'

// Static export, same shape as Focus Dashboard: the site is files on S3 behind CloudFront, and all
// weather loads at runtime from the FastAPI service (or from mock.json when NEXT_PUBLIC_DATA_MODE=mock).
const nextConfig: NextConfig = {
  reactStrictMode: true,
  output: 'export',
  images: { unoptimized: true },
}

export default nextConfig
