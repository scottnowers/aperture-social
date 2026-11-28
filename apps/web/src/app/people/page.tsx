import { headers } from 'next/headers';
import { People } from '@/components/People';
import type { Person } from '@/lib/api';
import { load } from '@/lib/backend';

export default async function Page() {
  const people = await load<Person[]>('/api/people', await headers());
  return <People initial={people || []} />;
}
