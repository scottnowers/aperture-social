'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import { call, type Campaign, type Post } from '@/lib/api';
import { Asks } from './Asks';
import { Links } from './Links';
import { Todo } from './Todo';
import { Comments } from './ItemDialog';
import { Badge, useApp } from './Shell';

const STATUSES = ['planning', 'active', 'completed', 'archived'];
const COLORS = ['#4EB3E8', '#F17A2E', '#16A34A', '#9333EA', '#DC2626', '#CA8A04', '#0D9488', '#64748B'];

const span = (c: Campaign): string => {
  const show = (d: string) =>
    new Date(`${d}T12:00`).toLocaleDateString([], { month: 'short', day: 'numeric', year: 'numeric' });
  if (!c.starts_on) return 'No dates yet';
  return c.ends_on && c.ends_on !== c.starts_on ? `${show(c.starts_on)} to ${show(c.ends_on)}` : show(c.starts_on);
};

function Swatches({ value, onChange }: { value: string; onChange: (c: string) => void }) {
  return (
    <span className="swatches">
      {COLORS.map((c) => (
        <button
          key={c}
          type="button"
          aria-label={`Colour ${c}`}
          aria-pressed={value.toUpperCase() === c}
          style={{ background: c }}
          onClick={() => onChange(c)}
        />
      ))}
    </span>
  );
}

export function Campaigns() {
  const { guard, campaigns, refresh } = useApp();
  const router = useRouter();
  const [name, setName] = useState('');
  const [starts, setStarts] = useState('');
  const [ends, setEnds] = useState('');
  const [color, setColor] = useState(COLORS[0]);
  const [archived, setArchived] = useState(false);

  const create = async () => {
    const made = await call<Campaign>('POST', '/api/campaigns', {
      name,
      color,
      starts_on: starts || null,
      ends_on: ends || null,
    });
    await refresh();
    router.push(`/campaigns/${made.id}`);
  };

  const shown = campaigns.filter((c) => archived || c.status !== 'archived');

  return (
    <>
      <section className="card">
        <div className="bar">
          <h2>Campaigns</h2>
          <label className="check push">
            <input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} />
            Show archived
          </label>
        </div>
        {!shown.length && (
          <p className="empty">&gt; no campaigns yet. a campaign gathers the posts, tasks and events of one push.</p>
        )}
        {shown.map((c) => (
          <Link className="campaign" key={c.id} href={`/campaigns/${c.id}`}>
            <i style={{ background: c.color }} />
            <span className="name">{c.name}</span>
            <Badge status={c.status} />
            <span className="meta">{span(c)}</span>
            {c.counts && (
              <span className="meta">
                {c.counts.posts_published} published, {c.counts.posts_planned} planned
              </span>
            )}
          </Link>
        ))}
      </section>
      <section className="card">
        <h2>New campaign</h2>
        <label htmlFor="c-name">Name</label>
        <input
          id="c-name"
          maxLength={200}
          autoComplete="off"
          placeholder="Spring demonstration"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <div className="row">
          <div className="grow">
            <label htmlFor="c-starts">Starts</label>
            <input id="c-starts" type="date" value={starts} onChange={(e) => setStarts(e.target.value)} />
          </div>
          <div className="grow">
            <label htmlFor="c-ends">Ends</label>
            <input id="c-ends" type="date" value={ends} onChange={(e) => setEnds(e.target.value)} />
          </div>
        </div>
        <div className="label">Colour on the calendar</div>
        <Swatches value={color} onChange={setColor} />
        <div className="actions">
          <button className="primary" type="button" onClick={(e) => guard(e.currentTarget, create)}>
            Create campaign
          </button>
        </div>
      </section>
    </>
  );
}

export function CampaignPage({ initial }: { initial: Campaign }) {
  const { guard, notify, people, refresh } = useApp();
  const router = useRouter();
  const [c, setC] = useState(initial);
  const [name, setName] = useState(initial.name);
  const [brief, setBrief] = useState(initial.brief);
  const [posts, setPosts] = useState<Post[]>([]);
  // Counted up when a link is made for a partner, so the list of links is read again.
  const [linksMade, setLinksMade] = useState(0);

  useEffect(() => {
    call<Post[]>('GET', `/api/posts?campaign_id=${initial.id}`).then(setPosts).catch(() => {});
  }, [initial.id]);

  const patch = async (body: Partial<Record<string, unknown>>, message?: string) => {
    setC(await call<Campaign>('PATCH', `/api/campaigns/${c.id}`, body));
    await refresh();
    if (message) notify(message);
  };

  const remove = async () => {
    await call('DELETE', `/api/campaigns/${c.id}`);
    await refresh();
    router.push('/campaigns');
  };

  const counts = c.counts;

  return (
    <>
      <section className="card wide">
        <div className="bar">
          <i className="dot" style={{ background: c.color }} />
          <input
            className="title grow"
            aria-label="Campaign name"
            maxLength={200}
            value={name}
            onChange={(e) => setName(e.target.value)}
            onBlur={() => name.trim() && name !== c.name && guard(null, () => patch({ name }))}
          />
          <select
            aria-label="Status"
            value={c.status}
            onChange={(e) => guard(null, () => patch({ status: e.target.value }))}
          >
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </div>
        <div className="row">
          <div>
            <label htmlFor="cp-starts">Starts</label>
            <input
              id="cp-starts"
              type="date"
              value={c.starts_on || ''}
              onChange={(e) => guard(null, () => patch({ starts_on: e.target.value || null }))}
            />
          </div>
          <div>
            <label htmlFor="cp-ends">Ends</label>
            <input
              id="cp-ends"
              type="date"
              value={c.ends_on || ''}
              onChange={(e) => guard(null, () => patch({ ends_on: e.target.value || null }))}
            />
          </div>
          <div className="grow">
            <label htmlFor="cp-owner">Lead</label>
            <select
              id="cp-owner"
              value={c.owner?.id || ''}
              onChange={(e) => guard(null, () => patch({ owner_id: e.target.value || null }))}
            >
              <option value="">Nobody</option>
              {people.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <div className="label">Colour</div>
            <Swatches value={c.color} onChange={(color) => guard(null, () => patch({ color }))} />
          </div>
        </div>
        {counts && (
          <div className="stats">
            <div>
              <b>{counts.posts_published}</b>posts published
            </div>
            <div>
              <b>{counts.posts_planned}</b>posts planned
            </div>
            <div>
              <b>{counts.partner_posts}</b>partner posts
            </div>
            <div>
              <b>{c.slug}</b>tag on measured links
            </div>
          </div>
        )}
      </section>

      <section className="card">
        <h2>Brief</h2>
        <label htmlFor="cp-brief">The goal, the audience, the message, what success looks like</label>
        <textarea id="cp-brief" className="tall" value={brief} onChange={(e) => setBrief(e.target.value)} />
        <div className="actions">
          <button
            type="button"
            disabled={brief === c.brief}
            onClick={(e) => guard(e.currentTarget, () => patch({ brief }, 'Brief saved.'))}
          >
            Save brief
          </button>
        </div>
      </section>

      <section className="card">
        <h2>Discussion</h2>
        <Comments subjectType="campaign" subjectId={c.id} />
      </section>

      <Todo campaignId={c.id} />

      <Asks campaignId={c.id} onLink={() => setLinksMade((n) => n + 1)} />

      <Links key={linksMade} campaignId={c.id} />

      <section className="card">
        <div className="bar">
          <h2>Posts</h2>
          <Link className="button push" href={`/publish?campaign=${c.id}`}>
            New post
          </Link>
        </div>
        {!posts.length && <p className="empty">&gt; no posts in this campaign yet.</p>}
        {posts.map((p) => (
          <div className="acct" key={p.id}>
            <Badge status={p.ready ? 'ready' : p.status} />
            <span className="grow clip">
              {['stub', 'draft', 'scheduled'].includes(p.status) ? (
                <Link href={`/publish?post=${p.id}`}>{p.text || p.brief}</Link>
              ) : (
                p.text
              )}
            </span>
            <span className="meta">
              {p.scheduled_at ? new Date(p.scheduled_at).toLocaleString() : 'no date'}
            </span>
          </div>
        ))}
      </section>

      <section className="card">
        <h2>More</h2>
        <div className="actions">
          <Link className="button small" href={`/activity?campaign=${c.id}`}>
            Activity
          </Link>
          <button className="small" type="button" onClick={(e) => guard(e.currentTarget, remove)}>
            Delete campaign
          </button>
          <span className="hint">Only an empty campaign can be deleted. Archive one with work in it.</span>
        </div>
      </section>
    </>
  );
}
