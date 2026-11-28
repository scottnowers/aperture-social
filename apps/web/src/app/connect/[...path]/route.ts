import { proxy } from '@/lib/backend';

// Where a network sends the person back after they approve a connection. The
// API finishes the exchange and redirects to a page here.
export const dynamic = 'force-dynamic';
export { proxy as GET };
