import { redirect } from 'next/navigation';

type Search = Promise<{ post?: string; campaign?: string }>;

/** The front door is the to-do list. Older links to a post or a campaign's composer still work. */
export default async function Page({ searchParams }: { searchParams: Search }) {
  const { post, campaign } = await searchParams;
  if (post) redirect(`/publish?post=${encodeURIComponent(post)}`);
  if (campaign) redirect(`/publish?campaign=${encodeURIComponent(campaign)}`);
  redirect('/todo');
}
