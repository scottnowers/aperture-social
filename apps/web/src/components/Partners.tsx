'use client';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import {
  call,
  MANY_SERVERS,
  networkName,
  PARTNER_NETWORKS,
  profileLink,
  type Partner,
  type PartnerDetail,
} from '@/lib/api';
import { Asks } from './Asks';
import { Net, useApp } from './Shell';

/** The organisations and people the team asks to pass its campaigns on. */
export function Partners() {
  const { guard, notify } = useApp();
  const [partners, setPartners] = useState<Partner[] | null>(null);
  const [archived, setArchived] = useState(false);
  const [name, setName] = useState('');
  const [notes, setNotes] = useState('');

  const reload = useCallback(async () => {
    setPartners(await call<Partner[]>('GET', `/api/partners${archived ? '?archived=true' : ''}`));
  }, [archived]);
  useEffect(() => {
    reload().catch(() => {});
  }, [reload]);

  const add = async () => {
    const made = await call<Partner>('POST', '/api/partners', { name, notes });
    setName('');
    setNotes('');
    await reload();
    notify(`${made.name} added. Open them to list their channels.`);
  };

  return (
    <section className="card wide">
      <div className="bar">
        <h2>Partners</h2>
        <span className="meta">who you ask to repost, quote or mention a campaign</span>
        <label className="push check">
          <input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> Show archived
        </label>
      </div>
      <div className="linkform">
        <div>
          <label htmlFor="partner-name">Name</label>
          <input id="partner-name" maxLength={200} autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="grow2">
          <label htmlFor="partner-notes">Note (optional)</label>
          <input
            id="partner-notes"
            maxLength={5000}
            placeholder="Who they are and why they fit"
            autoComplete="off"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
          />
        </div>
        <button className="primary" type="button" onClick={(e) => guard(e.currentTarget, add)}>
          Add partner
        </button>
      </div>

      {partners && !partners.length && <p className="empty">&gt; no partners yet.</p>}
      {(partners || []).map((p) => (
        <div className="acct" key={p.id}>
          <span className="grow">
            <Link href={`/partners/${p.id}`}>
              <b>{p.name}</b>
            </Link>{' '}
            {p.channels.map((c) => (
              <Net key={c.id} platform={c.platform} />
            ))}
            {p.archived && <span className="badge plain">archived</span>}
            {p.notes && <span className="clip meta"> {p.notes}</span>}
          </span>
          <span className="meta">
            {p.counts?.asks_open || 0} open · {p.counts?.asks_done || 0} done · {p.counts?.posts || 0} posts
          </span>
        </div>
      ))}
      <p className="hint">
        A partner is a name, a note and their channels. No contact details are kept here: you reach
        them through their own channel. Asking a partner for something is done from a campaign.
      </p>
    </section>
  );
}

export function PartnerPage({ initial }: { initial: PartnerDetail }) {
  const { guard, notify } = useApp();
  const [p, setP] = useState<Partner>(initial);
  const [name, setName] = useState(initial.name);
  const [notes, setNotes] = useState(initial.notes);
  const [on, setOn] = useState(PARTNER_NETWORKS[1]);
  const [handle, setHandle] = useState('');
  const [server, setServer] = useState('');
  const manyServers = MANY_SERVERS.includes(on);

  const patch = async (body: Record<string, unknown>, message?: string) => {
    setP(await call<Partner>('PATCH', `/api/partners/${p.id}`, body));
    if (message) notify(message);
  };
  const addChannel = async () => {
    const next = await call<Partner>('POST', `/api/partners/${p.id}/channels`, {
      platform: on,
      handle,
      instance: manyServers ? server : '',
    });
    setP({ ...p, channels: next.channels });
    setHandle('');
    setServer('');
  };
  const removeChannel = (id: string) => async () => {
    await call('DELETE', `/api/partner-channels/${id}`);
    setP({ ...p, channels: p.channels.filter((c) => c.id !== id) });
  };

  return (
    <>
      <section className="card wide">
        <div className="bar">
          <input
            className="title grow"
            aria-label="Partner name"
            maxLength={200}
            value={name}
            onChange={(e) => setName(e.target.value)}
            onBlur={() => name.trim() && name !== p.name && guard(null, () => patch({ name }))}
          />
          {p.archived && <span className="badge plain">archived</span>}
          <button
            className="small"
            type="button"
            onClick={(e) =>
              guard(e.currentTarget, () =>
                patch({ archived: !p.archived }, p.archived ? 'Restored.' : 'Archived. Their history is kept.'),
              )
            }
          >
            {p.archived ? 'Restore' : 'Archive'}
          </button>
        </div>
        <label htmlFor="partner-note">Note: who they are, what they care about, how they like to be asked</label>
        <textarea id="partner-note" value={notes} maxLength={5000} onChange={(e) => setNotes(e.target.value)} />
        <div className="actions">
          <button
            type="button"
            disabled={notes === p.notes}
            onClick={(e) => guard(e.currentTarget, () => patch({ notes }, 'Note saved.'))}
          >
            Save note
          </button>
        </div>
        {p.counts && (
          <div className="stats">
            <div>
              <b>{p.counts.posts}</b>posts of theirs recorded
            </div>
            <div>
              <b>{p.counts.asks_done}</b>asks done
            </div>
            <div>
              <b>{p.counts.asks_open}</b>asks open
            </div>
            <div>
              <b>{p.slug}</b>tag on their measured links
            </div>
          </div>
        )}
      </section>

      <section className="card">
        <h2>Channels</h2>
        {!p.channels.length && <p className="empty">&gt; no channels listed yet.</p>}
        {p.channels.map((c) => (
          <div className="acct" key={c.id}>
            <Net platform={c.platform} />
            <span className="handle">{c.handle}</span>
            <a className="button small" href={profileLink(c.platform, c.handle, c.service_url)} target="_blank" rel="noopener">
              Open {networkName(c.platform)}
            </a>
            <button className="small" type="button" onClick={(e) => guard(e.currentTarget, removeChannel(c.id))}>
              Remove
            </button>
          </div>
        ))}
        <label htmlFor="channel-name">Add a channel</label>
        <div className="row">
          <select aria-label="Network" className="belongs" value={on} onChange={(e) => setOn(e.target.value)}>
            {PARTNER_NETWORKS.map((n) => (
              <option key={n} value={n}>
                {networkName(n)}
              </option>
            ))}
          </select>
          <input
            className="grow"
            id="channel-name"
            placeholder="name, as in its address"
            autoComplete="off"
            value={handle}
            onChange={(e) => setHandle(e.target.value)}
          />
          {manyServers && (
            <input
              className="grow"
              aria-label={`The ${networkName(on)} server the account is on`}
              placeholder={on === 'mobilizon' ? 'its server, e.g. mobilizon.fr' : 'its server, e.g. mastodon.social'}
              autoComplete="off"
              value={server}
              onChange={(e) => setServer(e.target.value)}
            />
          )}
          <button type="button" onClick={(e) => guard(e.currentTarget, addChannel)}>
            Add
          </button>
        </div>
        <p className="hint">
          Their channels are where you message them, and where the links to what they post are
          checked against: a link on a Mastodon or Mobilizon server is accepted only if they have a
          channel there.
        </p>
      </section>

      <Asks partnerId={p.id} />
    </>
  );
}
