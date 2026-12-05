'use client';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import {
  call,
  composeLink,
  networkName,
  timeOf,
  type Ask,
  type Comment,
  type Item,
  type Post,
  type Target,
} from '@/lib/api';
import { AskRow } from './Asks';
import { ItemDialog, type ItemSeed } from './ItemDialog';
import { Posted } from './Posted';
import { Badge, CampaignTag, Net, useApp } from './Shell';

type List = { posts: Post[]; mentions: Comment[]; asks: Ask[] };

const due = (iso: string | null): string =>
  iso
    ? `${new Date(iso).toLocaleDateString([], { month: 'short', day: 'numeric', year: 'numeric' })} ${timeOf(iso)}`
    : 'no date';

/** Who a post is waiting on: the person assigned, or whoever wrote it. */
export const responsible = (p: Post) => p.assignee || p.author;

/** What a post is waiting for. */
const step = (p: Post): 'stub' | 'draft' | 'ready' | 'manual' | 'review' =>
  p.status === 'stub'
    ? 'stub'
    : p.status === 'draft'
      ? p.ready
        ? 'ready'
        : 'draft'
      : p.status === 'published' || p.status === 'partial'
        ? 'review'
        : 'manual';

/**
 * The content each person is responsible for: posts to write, to finish, to
 * post by hand on a network the app does not post to, and to look at once
 * they are out.
 */
export function Todo({ campaignId }: { campaignId?: string }) {
  const { guard, notify, people, me } = useApp();
  // '' is the signed-in person, 'all' the whole team.
  const [who, setWho] = useState(campaignId ? 'all' : '');
  const [list, setList] = useState<List | null>(null);
  const [open, setOpen] = useState<{ item: Item } | { seed: ItemSeed } | null>(null);
  // The post whose link is being recorded: it was already posted by hand.
  const [recording, setRecording] = useState('');

  const reload = useCallback(async () => {
    const query = new URLSearchParams();
    if (who === 'all') query.set('everyone', 'true');
    else if (who) query.set('person_id', who);
    if (campaignId) query.set('campaign_id', campaignId);
    setList(await call<List>('GET', `/api/inbox?${query}`));
  }, [who, campaignId]);
  useEffect(() => {
    reload().catch(() => {});
  }, [reload]);

  const patch = (p: Post, body: Record<string, unknown>, message: string) => async () => {
    await call('PATCH', `/api/posts/${p.id}`, body);
    await reload();
    notify(message);
  };

  const everyone = who === 'all';
  const posts = list?.posts || [];
  const mentions = list?.mentions || [];
  // On a campaign's page its asks have a card of their own, just below.
  const asks = campaignId ? [] : list?.asks || [];
  const whose = everyone ? 'the team' : !who || who === me?.id ? 'you' : people.find((p) => p.id === who)?.name;

  return (
    <section className="card wide">
      <div className="bar">
        <h2>To do</h2>
        <select aria-label="Whose list" value={who} onChange={(e) => setWho(e.target.value)}>
          <option value="">Mine</option>
          {people
            .filter((p) => p.id !== me?.id)
            .map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          <option value="all">Everyone</option>
        </select>
        <button
          className="primary push"
          type="button"
          onClick={() =>
            setOpen({
              seed: { kind: 'post', campaign_id: campaignId, assignee_id: everyone ? undefined : who || me?.id },
            })
          }
        >
          Plan a post
        </button>
      </div>

      {list && !posts.length && !asks.length && <p className="empty">&gt; {campaignId ? 'no posts' : 'nothing'} waiting on {whose}.</p>}
      {posts.map((p) => {
        const s = step(p);
        return (
          <div className="todo" key={p.id}>
            <Badge status={s === 'ready' ? 'ready' : s} />
            <div className="what">
              {s === 'review' || s === 'manual' ? (
                <span className="clip">{p.text || p.brief}</span>
              ) : (
                <Link className="clip" href={`/publish?post=${p.id}`}>
                  {p.text || p.brief}
                </Link>
              )}
              {s === 'manual' &&
                p.targets
                  .filter((t) => t.status === 'manual')
                  .map((t) => <ByHand key={t.id} post={p} target={t} reload={reload} />)}
              {recording === p.id && (
                <Posted
                  postId={p.id}
                  onCancel={() => setRecording('')}
                  onDone={async () => {
                    setRecording('');
                    await reload();
                  }}
                />
              )}
              {s === 'review' && (
                <div className="links">
                  {p.targets.map((t) =>
                    t.url && t.status === 'published' ? (
                      <a key={t.id} href={t.url} target="_blank" rel="noopener">
                        View on {networkName(t.platform)} ({t.handle})
                      </a>
                    ) : (
                      <span key={t.id} className="meta">
                        {t.handle}: {t.status}
                      </span>
                    ),
                  )}
                </div>
              )}
            </div>
            <span className="meta">
              {!campaignId && <CampaignTag tag={p.campaign} />} {due(p.scheduled_at)}
              {everyone && ` · ${responsible(p).name}`}
            </span>
            {s === 'stub' && (
              <Link className="button small" href={`/publish?post=${p.id}`}>
                Write
              </Link>
            )}
            {(s === 'draft' || s === 'ready') && (
              <button
                className="small"
                type="button"
                onClick={(e) =>
                  guard(
                    e.currentTarget,
                    patch(
                      p,
                      { ready: !p.ready },
                      p.ready ? 'No longer marked ready.' : 'Marked ready. It can be scheduled from Publish.',
                    ),
                  )
                }
              >
                {p.ready ? 'Not ready' : 'Mark ready'}
              </button>
            )}
            {(s === 'stub' || s === 'draft' || s === 'ready') && recording !== p.id && (
              <button
                className="small"
                type="button"
                title="You already posted it yourself: record its link. Nothing is sent."
                onClick={() => setRecording(p.id)}
              >
                Already posted
              </button>
            )}
            {s === 'review' && (
              <button
                className="small"
                type="button"
                onClick={(e) => guard(e.currentTarget, patch(p, { reviewed: true }, 'Marked reviewed.'))}
              >
                Reviewed
              </button>
            )}
          </div>
        );
      })}

      {asks.length > 0 && <div className="label">Partners to ask or hear back from</div>}
      {asks.map((a) => (
        <AskRow key={a.id} ask={a} reload={reload} showOwner={everyone} />
      ))}

      {mentions.length > 0 && <div className="label">Mentions</div>}
      {mentions.map((c) => (
        <div className="comment" key={c.id}>
          <div className="meta">
            <b>{c.author.name}</b> mentioned {whose}, {new Date(c.created_at).toLocaleString()}
          </div>
          <div className="body">{c.body}</div>
        </div>
      ))}
      <p className="hint">
        A post moves through here: planned, written, marked ready, then (for a network you post to
        yourself) posted by hand, and looked at once it is out. Scheduling is done from Publish. If
        you have already posted one yourself, “Already posted” takes its link and nothing is sent. A
        partner you are asking stays here until the link to what they posted is recorded.
      </p>
      <ItemDialog open={open} onClose={() => setOpen(null)} onSaved={reload} />
    </section>
  );
}

/** One post waiting to be made by hand on a network: open it there, paste the link back. */
function ByHand({ post, target: t, reload }: { post: Post; target: Target; reload: () => Promise<void> }) {
  const { guard, notify, me, ownerName, status } = useApp();
  const [url, setUrl] = useState('');
  const network = networkName(t.platform);
  // In person: nothing goes online, so it is marked done with a note, not a link.
  const noLink = !!status?.networks[t.platform]?.no_link;

  if (t.owner_id && t.owner_id !== me?.id)
    return (
      <div className="byhand meta">
        {t.handle} is {ownerName(t.owner_id)}’s own account: waiting for them to{' '}
        {noLink ? 'do it in person' : `post it on ${network}`}.
      </div>
    );

  const posted = async () => {
    if (!noLink && !url.trim()) throw new Error(`Paste the link to the post on ${network}`);
    await call('POST', `/api/targets/${t.id}/posted`, noLink ? { note: url } : { url });
    setUrl('');
    await reload();
    notify(noLink ? `Recorded ${t.handle} as done.` : `Recorded as posted to ${t.handle}.`);
  };
  const copy = async () => {
    await navigator.clipboard.writeText(post.text);
    notify('Post text copied.');
  };

  return (
    <div className="byhand">
      <span className="handle">{t.handle}</span>
      {noLink ? (
        <Net platform={t.platform} />
      ) : (
        <a
          className="button small"
          href={composeLink(t.platform, post.text, t.service_url)}
          target="_blank"
          rel="noopener"
        >
          Open {network}
        </a>
      )}
      {/* Only X takes the words in the link; elsewhere they are pasted. */}
      {t.platform !== 'x' && (
        <button className="small" type="button" onClick={(e) => guard(e.currentTarget, copy)}>
          Copy text
        </button>
      )}
      <input
        aria-label={noLink ? `Where ${t.handle} went` : `Link to the post on ${network}`}
        placeholder={noLink ? 'Where it went (optional)' : 'Then paste the post’s link here'}
        maxLength={noLink ? 200 : 600}
        autoComplete="off"
        value={url}
        onChange={(e) => setUrl(e.target.value)}
      />
      <button className="small" type="button" onClick={(e) => guard(e.currentTarget, posted)}>
        {noLink ? 'Done' : 'Posted'}
      </button>
      {/* What goes on the flyer: the post's own measured links, as QR codes to print. */}
      {noLink &&
        post.links.map((l) => (
          <a
            className="button small"
            key={l.id}
            href={`/api/links/${l.id}/qr`}
            download={`${l.slug}.svg`}
            title={`${(status?.links_url || '').replace(/^https?:\/\//, '')}/${l.slug} leads to ${l.destination}`}
          >
            QR: {l.label || l.slug}
          </a>
        ))}
    </div>
  );
}
