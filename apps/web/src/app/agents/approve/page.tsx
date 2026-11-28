import { Approve } from '@/components/Agents';

type Search = Promise<{ request?: string }>;

export default async function Page({ searchParams }: { searchParams: Search }) {
  return <Approve requestId={(await searchParams).request || ''} />;
}
