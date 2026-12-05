import type { Metadata, Viewport } from 'next'
import { Source_Sans_3 } from 'next/font/google'
import type { ReactNode } from 'react'
import '@/styles/tokens.css'
import '@/styles/globals.css'

// Self-hosted at build time by next/font, so no page view reaches Google Fonts.
const sans = Source_Sans_3({ subsets: ['latin'], variable: '--font-source-sans', display: 'swap' })

export const metadata: Metadata = {
  title: 'Weather',
  description: 'Current conditions and a 48 hour forecast for any US location, from the National Weather Service.',
}

// Phone and desktop. The theme follows the system setting (tokens.css has both).
export const viewport: Viewport = {
  width: 'device-width',
  initialScale: 1,
  colorScheme: 'light dark',
  themeColor: [
    { media: '(prefers-color-scheme: light)', color: '#f4f1ea' },
    { media: '(prefers-color-scheme: dark)', color: '#16150e' },
  ],
}

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={sans.variable}>
      <body>{children}</body>
    </html>
  )
}
