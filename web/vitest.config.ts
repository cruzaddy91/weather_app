import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  define: { 'process.env.NEXT_PUBLIC_DATA_MODE': JSON.stringify('mock') },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.ts'],
  },
})
