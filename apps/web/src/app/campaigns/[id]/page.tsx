import { headers } from 'next/headers';
import { notFound } from 'next/navigation';
import { CampaignPage } from '@/components/Campaigns';
import type { Campaign } from '@/lib/api';
import { load } from '@/lib/backend';

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const campaign = await load<Campaign>(`/api/campaigns/${encodeURIComponent(id)}`, await headers());
  if (!campaign) notFound();
  return <CampaignPage initial={campaign} />;
}
