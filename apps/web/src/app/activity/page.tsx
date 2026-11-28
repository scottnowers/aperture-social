import { ActivityLog } from '@/components/ActivityLog';

export default async function Page({ searchParams }: { searchParams: Promise<{ campaign?: string }> }) {
  return <ActivityLog campaignId={(await searchParams).campaign || ''} />;
}
