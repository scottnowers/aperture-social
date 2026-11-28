import type { Metadata } from 'next';
import { headers } from 'next/headers';
import { Shell } from '@/components/Shell';
import type { Status } from '@/lib/api';
import { load } from '@/lib/backend';
import './globals.css';

export const metadata: Metadata = { title: 'Aperture Social' };
export const dynamic = 'force-dynamic';

// Runs before paint, so the saved theme never flashes the other one.
const MODE = `try{document.documentElement.dataset.theme=localStorage.getItem('mode')||'standard'}catch(e){}`;

export default async function Layout({ children }: { children: React.ReactNode }) {
  const status = await load<Status>('/api/status', await headers());
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="" />
        <link
          rel="stylesheet"
          href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@500;600;700&family=Inter:wght@400;500;600&family=JetBrains+Mono:wght@400;700&display=swap"
        />
        <link
          rel="stylesheet"
          href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:opsz,wght,FILL,GRAD@24,400,0,0&display=block"
        />
        <script dangerouslySetInnerHTML={{ __html: MODE }} />
      </head>
      <body>
        <Shell
          status={status}
          build={{
            commit: process.env.BUILD_COMMIT || 'unknown',
            built_at: process.env.BUILD_TIME || 'unknown',
          }}
        >
          {children}
        </Shell>
      </body>
    </html>
  );
}
