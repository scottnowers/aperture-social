'use client';

import { useState } from 'react';
import { call, networkName, type Account } from '@/lib/api';
import { Badge, Owner, useApp } from './Shell';

export function Accounts({ initial }: { initial: Account[] }) {
  const { status, notify, guard, people, me } = useApp();
  const [accounts, setAccounts] = useState(initial);
  const [instance, setInstance] = useState('');
  const [handle, setHandle] = useState('');
  const [password, setPassword] = useState('');
  const byHand = status?.manual_platforms || [];
  const [manualOn, setManualOn] = useState('');
  const [manualName, setManualName] = useState('');
  const [manualServer, setManualServer] = useState('');
  const manualKind = manualOn || byHand[0];
  const inPerson = !!status?.networks[manualKind]?.no_link;
  const on = (platform: string) => status?.platforms.includes(platform);

  const reload = async () => setAccounts(await call<Account[]>('GET', '/api/accounts'));

  // The network's own page asks the person to approve; they come back to /connect.
  const start = (path: string, body?: unknown) => async () => {
    const { authorize_url } = await call<{ authorize_url: string }>('POST', path, body);
    location.href = authorize_url;
  };

  const bluesky = async () => {
    const a = await call<Account>('POST', '/api/accounts/bluesky', {
      handle,
      app_password: password,
    });
    setHandle('');
    setPassword('');
    notify(`Connected ${a.handle}.`);
    await reload();
  };

  const manual = async () => {
    const a = await call<Account>('POST', '/api/accounts/manual', {
      platform: manualKind,
      handle: manualName,
      instance: manualKind === 'mobilizon' ? manualServer : '',
    });
    setManualName('');
    setManualServer('');
    notify(
      inPerson
        ? `Added ${a.handle}. Posts to it wait on the to-do list for someone to do in person.`
        : `Added ${a.handle}. Posts to it wait on the to-do list for someone to post by hand.`,
    );
    await reload();
  };

  const db = status?.database;

  return (
    <>
      <section className="card">
        <h2>Accounts</h2>
        {!accounts.length && (
          <p className="empty">&gt; no accounts connected. the apparatus has nothing to publish to.</p>
        )}
        {accounts.map((a) => (
          <div className="acct" key={a.id}>
            <span className="badge plain">{networkName(a.platform)}</span>
            <span className="handle">{a.handle}</span>
            <Badge status={a.status} />
            {a.manual && <span className="badge plain">by hand</span>}
            <Owner ownerId={a.owner_id} />
            <select
              className="belongs"
              aria-label={`Who ${a.handle} belongs to`}
              value={a.owner_id || ''}
              disabled={!!a.owner_id && a.owner_id !== me?.id}
              title={
                a.owner_id && a.owner_id !== me?.id
                  ? 'Only its owner can change a personal account'
                  : undefined
              }
              onChange={(e) =>
                guard(null, async () => {
                  await call('PATCH', `/api/accounts/${a.id}`, { owner_id: e.target.value || null });
                  await reload();
                })
              }
            >
              <option value="">Official channel</option>
              {people
                .filter((p) => !p.official)
                .map((p) => (
                <option key={p.id} value={p.id}>
                    {p.name}’s own account
                  </option>
                ))}
            </select>
            <button
              className="small"
              type="button"
              onClick={(e) =>
                guard(e.currentTarget, async () => {
                  await call('DELETE', `/api/accounts/${a.id}`);
                  await reload();
                })
              }
            >
              Remove
            </button>
          </div>
        ))}
        <p className="hint">
          An official channel is open to the whole team. A person’s own account can be drafted for
          by anyone, but only that person can publish to it, take its posts down or remove it.
        </p>
      </section>

      <section className="card">
        <h2>Connect</h2>
        {on('bluesky') && (
          <div>
            <label htmlFor="bsky-handle">Connect Bluesky: handle</label>
            <input
              id="bsky-handle"
              placeholder="name.bsky.social"
              autoComplete="off"
              value={handle}
              onChange={(e) => setHandle(e.target.value)}
            />
            <label htmlFor="bsky-pass">App password</label>
            <div className="row">
              <input
                className="grow"
                id="bsky-pass"
                type="password"
                placeholder="xxxx-xxxx-xxxx-xxxx"
                autoComplete="off"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
              <button type="button" onClick={(e) => guard(e.currentTarget, bluesky)}>
                Connect
              </button>
            </div>
            <p className="hint">
              Create one in Bluesky under Settings, Privacy and security, App passwords. Not your
              main password.
            </p>
          </div>
        )}
        {on('x') && (
          <div>
            <div className="label">Connect X</div>
            <button
              type="button"
              onClick={(e) => guard(e.currentTarget, start('/api/accounts/x/start'))}
            >
              Continue with X
            </button>
            <p className="hint">X charges this install&apos;s developer app for each post.</p>
          </div>
        )}
        {on('meta') && (
          <div>
            <div className="label">Connect Instagram and Facebook</div>
            <button
              type="button"
              onClick={(e) => guard(e.currentTarget, start('/api/accounts/meta/start'))}
            >
              Continue with Meta
            </button>
            <p className="hint">
              Meta asks which Pages and Instagram accounts to share. Each Instagram account must be
              a professional one linked to a Page.
            </p>
          </div>
        )}
        {on('mastodon') && (
          <div>
            <label htmlFor="instance">Connect Mastodon: your server</label>
            <div className="row">
              <input
                className="grow"
                id="instance"
                placeholder="mastodon.social"
                autoComplete="off"
                value={instance}
                onChange={(e) => setInstance(e.target.value)}
              />
              <button
                type="button"
                onClick={(e) =>
                  guard(e.currentTarget, start('/api/accounts/mastodon/start', { instance }))
                }
              >
                Connect
              </button>
            </div>
          </div>
        )}
        {byHand.length > 0 && (
          <div>
            <label htmlFor="manual-name">Add an account you post to by hand, or something done in person</label>
            <div className="row">
              <select
                aria-label="Network"
                className="belongs"
                value={manualKind}
                onChange={(e) => setManualOn(e.target.value)}
              >
                {byHand.map((p) => (
                  <option key={p} value={p}>
                    {networkName(p)}
                    {status?.networks[p]?.no_link
                      ? ' (no link)'
                      : status?.networks[p]?.by_hand_only
                        ? ' (by hand only)'
                        : ''}
                  </option>
                ))}
              </select>
              <input
                className="grow"
                id="manual-name"
                placeholder={inPerson ? 'what it is, e.g. Flyers' : 'name, as in its address'}
                autoComplete="off"
                value={manualName}
                onChange={(e) => setManualName(e.target.value)}
              />
              {manualKind === 'mobilizon' && (
                <input
                  className="grow"
                  aria-label="The Mobilizon server the account is on"
                  placeholder="its server, e.g. mobilizon.fr"
                  autoComplete="off"
                  value={manualServer}
                  onChange={(e) => setManualServer(e.target.value)}
                />
              )}
              <button type="button" onClick={(e) => guard(e.currentTarget, manual)}>
                Add
              </button>
            </div>
            <p className="hint">
              The app holds no sign-in for it. When a post to it is due, it waits on the to-do list
              with a link to the network; you post it there and paste the post&apos;s link back.
              In person (flyers, posters, a noticeboard) has no link: it is marked done, with a
              note on where it went.
            </p>
          </div>
        )}
        <details>
          <summary>System</summary>
          {status && (
            <div>
              <p className="sys">&gt; version {status.version}</p>
              <p className="sys">&gt; sign-in: identity-aware proxy, signed header verified</p>
              <p className="sys">
                {db?.state === 'CONFIRMED'
                  ? `> database: ${db.database} as ${db.user} (postgresql ${db.version}), schema ${db.schema}`
                  : `> database: FAILED. ${db?.error}`}
              </p>
              <p className="sys">&gt; networks enabled: {status.platforms.join(', ') || 'none'}</p>
            </div>
          )}
        </details>
      </section>
    </>
  );
}
