'use client';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import {
  ASK_KINDS,
  call,
  networkName,
  profileLink,
  type Ask,
  type Partner,
  type Post,
  type ShortLink,
} from '@/lib/api';
import { Badge, CampaignTag, useApp } from './Shell';

const day = (d: string) =>
  new Date(`${d}T12:00`).toLocaleDateString([], { month: 'short', day: 'numeric', year: 'numeric' });

/**
 * One thing asked of a partner: who to message and where, how far it has got,
 * and where the link to what they posted is pasted in. That link is what makes
 * it done.
 */
export function AskRow({
  ask: a,
  reload,
  showOwner = true,
  showCampaign = true,
  showPartner = true,
  onLink,
}: {
  ask: Ask;
  reload: () => Promise<void>;
  showOwner?: boolean;
  showCampaign?: boolean;
  showPartner?: boolean;
  /** Called when a measured link is made, so a list of links beside it can catch up. */
  onLink?: () => void;
}) {
  const { guard, notify, status } = useApp();
  const [url, setUrl] = useState('');
  const [linking, setLinking] = useState(false);
  const [destination, setDestination] = useState('');
  const open = a.status !== 'done' && a.status !== 'declined';

  const move = (to: Ask['status'], message: string) => async () => {
    await call('PATCH', `/api/asks/${a.id}`, { status: to });
    await reload();
    notify(message);
  };
  const posted = async () => {
    if (!url.trim()) throw new Error('Paste the link to what they posted');
    await call('POST', `/api/asks/${a.id}/engagements`, { url });
    setUrl('');
    await reload();
    notify(`Recorded what ${a.partner.name} posted.`);
  };
  const unpost = (id: string) => async () => {
    await call('DELETE', `/api/engagements/${id}`);
    await reload();
    notify('Link removed.');
  };
  const remove = async () => {
    await call('DELETE', `/api/asks/${a.id}`);
    await reload();
    notify('Ask removed.');
  };
  const makeLink = async () => {
    const made = await call<ShortLink>('POST', '/api/links', { destination, ask_id: a.id });
    setLinking(false);
    setDestination('');
    await reload();
    onLink?.();
    notify(`Link for ${a.partner.name}: ${made.url}`);
  };
  const copy = (l: ShortLink) => async () => {
    await navigator.clipboard.writeText(l.url);
    notify('Address copied.');
  };

  return (
    <div className="todo">
      <Badge status={a.status} />
      <div className="what">
        <span className="clip">
          {showPartner && (
            <>
              <Link href={`/partners/${a.partner.id}`}>{a.partner.name}</Link>:{' '}
            </>
          )}
          {ASK_KINDS[a.kind] || a.kind}
          {a.note && `. ${a.note}`}
        </span>
        {a.post && <span className="clip meta">About our post: {a.post.text}</span>}

        {open && (
          <div className="byhand">
            {a.partner.channels.map((c) => (
              <a
                className="button small"
                key={c.id}
                href={profileLink(c.platform, c.handle, c.service_url)}
                target="_blank"
                rel="noopener"
                title={`${c.handle} on ${networkName(c.platform)}`}
              >
                Open {networkName(c.platform)}
              </a>
            ))}
            {!a.partner.channels.length && <span className="meta">No channels listed for them yet.</span>}
            {a.status === 'to_ask' && (
              <button className="small" type="button" onClick={(e) => guard(e.currentTarget, move('asked', 'Marked as asked.'))}>
                Asked
              </button>
            )}
            {a.status === 'asked' && (
              <>
                <button className="small" type="button" onClick={(e) => guard(e.currentTarget, move('agreed', 'Marked as agreed.'))}>
                  Agreed
                </button>
                <button className="small" type="button" onClick={(e) => guard(e.currentTarget, move('declined', 'Marked as declined.'))}>
                  Declined
                </button>
              </>
            )}
            {a.status === 'to_ask' && (
              <button className="small" type="button" onClick={(e) => guard(e.currentTarget, remove)}>
                Remove
              </button>
            )}
          </div>
        )}
        {a.status === 'declined' && (
          <div className="byhand">
            <button className="small" type="button" onClick={(e) => guard(e.currentTarget, move('to_ask', 'Back on the list to ask.'))}>
              Ask again
            </button>
          </div>
        )}
        {a.status !== 'to_ask' && a.status !== 'declined' && (
          <div className="byhand">
            <input
              aria-label={`Link to what ${a.partner.name} posted`}
              placeholder={a.engagements.length ? 'Another link, if they posted elsewhere too' : 'Paste the link to what they posted'}
              maxLength={600}
              autoComplete="off"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
            <button className="small" type="button" onClick={(e) => guard(e.currentTarget, posted)}>
              Posted
            </button>
          </div>
        )}

        <div className="links">
          {a.engagements.map((e) => (
            <span key={e.id}>
              <a href={e.url} target="_blank" rel="noopener">
                Their post on {networkName(e.platform)}
                {e.handle && ` (${e.handle})`}
              </a>{' '}
              <button className="small" type="button" aria-label="Remove this link" onClick={(ev) => guard(ev.currentTarget, unpost(e.id))}>
                Remove
              </button>
            </span>
          ))}
          {a.links.map((l) => (
            <span key={l.id}>
              <span className="handle">{l.url.replace(/^https?:\/\//, '')}</span>{' '}
              <span className="meta">
                {l.clicks.toLocaleString()} clicks, {l.visitors.toLocaleString()} visitors
              </span>{' '}
              <button className="small" type="button" onClick={(e) => guard(e.currentTarget, copy(l))}>
                Copy
              </button>
            </span>
          ))}
          {!!status?.links_url && !a.links.length && a.status !== 'declined' && !linking && (
            <button className="small" type="button" onClick={() => setLinking(true)}>
              Make a link for them
            </button>
          )}
        </div>
        {linking && (
          <div className="byhand">
            <input
              type="url"
              aria-label={`Where the link for ${a.partner.name} leads`}
              placeholder="Where it leads: https://"
              autoComplete="off"
              value={destination}
              onChange={(e) => setDestination(e.target.value)}
            />
            <button className="small" type="button" onClick={(e) => guard(e.currentTarget, makeLink)}>
              Make link
            </button>
            <button className="small" type="button" onClick={() => setLinking(false)}>
              Cancel
            </button>
          </div>
        )}
      </div>
      <span className="meta">
        {showCampaign && <CampaignTag tag={a.campaign} />} {a.due_on ? `by ${day(a.due_on)}` : ''}
        {showOwner && a.owner && ` · ${a.owner.name}`}
      </span>
    </div>
  );
}

/**
 * What a campaign asks of its partners, or everything asked of one partner.
 * Give one of the two.
 */
export function Asks({
  campaignId,
  partnerId,
  onLink,
}: {
  campaignId?: string;
  partnerId?: string;
  onLink?: () => void;
}) {
  const { guard, notify, people, me, campaigns } = useApp();
  const [asks, setAsks] = useState<Ask[] | null>(null);
  const [partners, setPartners] = useState<Partner[] | null>(null);
  const [posts, setPosts] = useState<Post[]>([]);
  const [form, setForm] = useState({ other: '', kind: 'repost', note: '', post: '', owner: '', due: '' });
  // On a partner's page the campaign is chosen; on a campaign's page, the partner.
  const campaign = campaignId || form.other;

  const reload = useCallback(async () => {
    setAsks(await call<Ask[]>('GET', `/api/asks?${campaignId ? `campaign_id=${campaignId}` : `partner_id=${partnerId}`}`));
  }, [campaignId, partnerId]);
  useEffect(() => {
    reload().catch(() => {});
    if (campaignId) call<Partner[]>('GET', '/api/partners').then(setPartners).catch(() => {});
  }, [reload, campaignId]);
  useEffect(() => {
    setPosts([]);
    if (campaign) call<Post[]>('GET', `/api/posts?campaign_id=${campaign}`).then(setPosts).catch(() => {});
  }, [campaign]);

  const add = async () => {
    if (!form.other) throw new Error(campaignId ? 'Choose the partner to ask' : 'Choose the campaign it is for');
    await call('POST', '/api/asks', {
      campaign_id: campaign,
      partner_id: partnerId || form.other,
      kind: form.kind,
      note: form.note,
      post_id: form.post || null,
      owner_id: form.owner || null,
      due_on: form.due || null,
    });
    setForm({ ...form, note: '', post: '' });
    await reload();
    notify('Added. It is on the to-do list of whoever is asking.');
  };

  const done = (asks || []).filter((a) => a.status === 'done').length;
  const choices = campaignId ? partners || [] : campaigns.filter((c) => c.status !== 'archived');

  return (
    <section className="card wide">
      <div className="bar">
        <h2>{campaignId ? 'Partners' : 'Asked of them'}</h2>
        <span className="meta">
          {campaignId
            ? 'who is asked to pass this campaign on, and what they posted'
            : 'in every campaign, with the links to what they posted'}
        </span>
        {campaignId && (
          <Link className="button push" href="/partners">
            All partners
          </Link>
        )}
      </div>
      <div className="linkform">
        <div>
          <label htmlFor="ask-other">{campaignId ? 'Partner' : 'Campaign'}</label>
          <select id="ask-other" value={form.other} onChange={(e) => setForm({ ...form, other: e.target.value, post: campaignId ? form.post : '' })}>
            <option value="">Choose</option>
            {choices.map((x) => (
              <option key={x.id} value={x.id}>
                {x.name}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="ask-kind">Asking for</label>
          <select id="ask-kind" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
            {Object.entries(ASK_KINDS).map(([k, label]) => (
              <option key={k} value={k}>
                {label}
              </option>
            ))}
          </select>
        </div>
        <div className="grow2">
          <label htmlFor="ask-note">What exactly (optional)</label>
          <input
            id="ask-note"
            maxLength={500}
            placeholder="Repost the launch on Friday morning"
            autoComplete="off"
            value={form.note}
            onChange={(e) => setForm({ ...form, note: e.target.value })}
          />
        </div>
        <div>
          <label htmlFor="ask-post">About our post</label>
          <select id="ask-post" value={form.post} onChange={(e) => setForm({ ...form, post: e.target.value })}>
            <option value="">The campaign in general</option>
            {posts
              .filter((p) => p.status !== 'archived')
              .map((p) => (
                <option key={p.id} value={p.id}>
                  {(p.text || p.brief).slice(0, 60)}
                </option>
              ))}
          </select>
        </div>
        <div>
          <label htmlFor="ask-owner">Who asks</label>
          <select id="ask-owner" value={form.owner} onChange={(e) => setForm({ ...form, owner: e.target.value })}>
            <option value="">Me</option>
            {people
              .filter((p) => p.id !== me?.id && !p.official)
              .map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
          </select>
        </div>
        <div>
          <label htmlFor="ask-due">By (optional)</label>
          <input id="ask-due" type="date" value={form.due} onChange={(e) => setForm({ ...form, due: e.target.value })} />
        </div>
        <button className="primary" type="button" onClick={(e) => guard(e.currentTarget, add)}>
          Add
        </button>
      </div>
      {campaignId && partners && !partners.length && (
        <p className="hint">
          No partners are listed yet. <Link href="/partners">Add one</Link>, with their channels, first.
        </p>
      )}

      {asks && !asks.length && <p className="empty">&gt; nothing asked {campaignId ? 'of a partner in this campaign' : 'of them'} yet.</p>}
      {(asks || []).map((a) => (
        <AskRow key={a.id} ask={a} reload={reload} showCampaign={!campaignId} showPartner={!partnerId} onLink={onLink} />
      ))}
      <p className="hint">
        {asks && asks.length > 0 && `${done} of ${asks.length} done. `}
        The app does not contact anyone: message the partner on their own channel, then mark it
        asked. It is done when the link to what they posted is pasted in. A link made for a partner
        counts the visitors they send, apart from everyone else’s.
      </p>
    </section>
  );
}
