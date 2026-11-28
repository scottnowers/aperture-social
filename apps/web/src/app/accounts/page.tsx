import { headers } from 'next/headers';
import { Accounts } from '@/components/Accounts';
import type { Account } from '@/lib/api';
import { load } from '@/lib/backend';

export default async function Page() {
  const accounts = await load<Account[]>('/api/accounts', await headers());
  return <Accounts initial={accounts || []} />;
}
