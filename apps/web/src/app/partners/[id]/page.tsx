import { headers } from 'next/headers';
import { notFound } from 'next/navigation';
import { PartnerPage } from '@/components/Partners';
import type { PartnerDetail } from '@/lib/api';
import { load } from '@/lib/backend';

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const partner = await load<PartnerDetail>(`/api/partners/${encodeURIComponent(id)}`, await headers());
  if (!partner) notFound();
  return <PartnerPage initial={partner} />;
}
