import { proxy } from '@/lib/backend';

// Everything under /api is answered by the API service.
export const dynamic = 'force-dynamic';
export { proxy as GET, proxy as POST, proxy as PATCH, proxy as PUT, proxy as DELETE };
