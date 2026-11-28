import { headers } from 'next/headers';
import { Publish } from '@/components/Publish';
import type { Account, Post } from '@/lib/api';
import { load } from '@/lib/backend';

type Search = Promise<{ post?: string; campaign?: string }>;

export default async function Page({ searchParams }: { searchParams: Search }) {
  const [who, query] = await Promise.all([headers(), searchParams]);
  const [accounts, posts] = await Promise.all([
    load<Account[]>('/api/accounts', who),
    load<Post[]>('/api/posts', who),
  ]);
  // Only a post that has not gone out can be opened for editing.
  const editing =
    (posts || []).find((p) => p.id === query.post && ['stub', 'draft', 'scheduled'].includes(p.status)) || null;
  return (
    <Publish
      accounts={accounts || []}
      initialPosts={posts || []}
      editing={editing}
      campaignId={query.campaign || ''}
    />
  );
}
