'use client';

import { useCallback, useEffect, useState } from 'react';
import { call, type AgentConnection, type AgentRequest } from '@/lib/api';
import { useApp } from './Shell';

/**
 * Another Claude asking to connect. Only someone signed in here can let it
 * in, and it then acts as them.
 */
export function Approve({ requestId }: { requestId: string }) {
  const { guard } = useApp();
  const [asked, setAsked] = useState<AgentRequest | null>(null);
  const [gone, setGone] = useState(!requestId);
  const [name, setName] = useState('');
  const [maySchedule, setMaySchedule] = useState(false);

  useEffect(() => {
    if (!requestId) return;
    call<AgentRequest>('GET', `/api/agents/requests/${requestId}`)
      .then((a) => {
        setAsked(a);
        setName(a.client_name);
      })
      .catch(() => setGone(true));
  }, [requestId]);

  const answer = (path: string, body?: unknown) => async () => {
    const { redirect } = await call<{ redirect: string }>(
      'POST',
      `/api/agents/requests/${requestId}/${path}`,
      body,
    );
    location.assign(redirect);
  };

  if (gone)
    return (
      <section className="card">
        <h2>Connect an agent</h2>
        <p className="empty">&gt; this request has expired. Start the connection again from Claude.</p>
      </section>
    );
  if (!asked) return null;

  return (
    <section className="card">
      <h2>Connect an agent</h2>
      <p>
        <b>{asked.client_name}</b> is asking to connect to Aperture Social. Afterwards you are sent
        back to <b>{asked.returns_to}</b>.
      </p>
      <p>
        It will act as <b>you ({asked.person.name})</b>. It can read campaigns, the calendar, posts,
        accounts and people; create and edit campaigns and events; plan and write posts, mark them
        ready and comment. It cannot delete anything, connect accounts or attach images. Everything
        it does is recorded in Activity under your name, marked as done through the agent.
      </p>
      <label htmlFor="agent-name">Name for this connection</label>
      <input
        id="agent-name"
        maxLength={200}
        autoComplete="off"
        value={name}
        onChange={(e) => setName(e.target.value)}
      />
      <label className="check">
        <input
          type="checkbox"
          checked={maySchedule}
          onChange={(e) => setMaySchedule(e.target.checked)}
        />{' '}
        May schedule posts
      </label>
      <p className="hint">
        Scheduled posts publish by themselves. Leave this off to keep scheduling with a person; you
        can change it later on the Claude connections page.
      </p>
      <div className="row">
        <button
          className="primary"
          type="button"
          onClick={(e) =>
            guard(e.currentTarget, answer('approve', { name, may_schedule: maySchedule }))
          }
        >
          Connect
        </button>
        <button type="button" onClick={(e) => guard(e.currentTarget, answer('deny'))}>
          Decline
        </button>
      </div>
      <p className="hint">
        Only approve a connection you started yourself from Claude. You can cut it off at any time
        on the Claude connections page.
      </p>
    </section>
  );
}

/** The agents that are connected, and the address to connect another. */
export function AgentConnections() {
  const { status, guard, notify, me } = useApp();
  const [connections, setConnections] = useState<AgentConnection[]>([]);
  const url = status?.agents_url || '';

  const reload = useCallback(async () => {
    setConnections(await call<AgentConnection[]>('GET', '/api/agents/connections'));
  }, []);
  useEffect(() => {
    if (url) reload().catch(() => {});
  }, [url, reload]);

  if (!url)
    return (
      <section className="card wide">
        <h2>Claude connections</h2>
        <p className="empty">&gt; this install has no address for Claude to connect to.</p>
        <p className="hint">
          An operator switches it on by giving the install an agents hostname. See the README,
          “Letting Claude work in it”.
        </p>
      </section>
    );

  const copy = async () => {
    await navigator.clipboard.writeText(url);
    notify('Address copied.');
  };
  const allow = (c: AgentConnection, on: boolean) => async () => {
    await call('PATCH', `/api/agents/connections/${c.id}`, { may_schedule: on });
    await reload();
    notify(on ? `${c.name} may now schedule posts.` : `${c.name} may no longer schedule posts.`);
  };
  const revoke = (c: AgentConnection) => async () => {
    await call('DELETE', `/api/agents/connections/${c.id}`);
    await reload();
    notify(`${c.name} is disconnected.`);
  };

  return (
    <section className="card wide">
      <h2>Claude connections</h2>
      <label htmlFor="agents-url">Address to give Claude</label>
      <div className="row">
        <input className="grow" id="agents-url" readOnly value={url} />
        <button type="button" onClick={(e) => guard(e.currentTarget, copy)}>
          Copy
        </button>
      </div>
      <p className="hint">
        In Claude, add a custom connector with this address (in Claude Code:{' '}
        <code>claude mcp add --transport http aperture-social {url}</code>). You are then asked
        here to approve it, and it acts as you.
      </p>
      {connections.map((c) => (
        <div className="person" key={c.id}>
          <span className="name">{c.name}</span>
          <span className="badge plain">acts as {c.person.name}</span>
          {c.may_schedule && <span className="badge wait">may schedule</span>}
          <span className="seen">
            {c.last_used_at ? `used ${new Date(c.last_used_at).toLocaleDateString()}` : 'not used yet'}
          </span>
          <div className="detail">
            {c.person.id === me?.id && (
              <button
                className="small"
                type="button"
                onClick={(e) => guard(e.currentTarget, allow(c, !c.may_schedule))}
              >
                {c.may_schedule ? 'Stop it scheduling' : 'Let it schedule'}
              </button>
            )}{' '}
            <button className="small" type="button" onClick={(e) => guard(e.currentTarget, revoke(c))}>
              Disconnect
            </button>
          </div>
        </div>
      ))}
      {!connections.length && <p className="empty">&gt; no agents connected.</p>}
      <p className="hint">
        A connected agent plans and writes posts as its person and marks them ready. It schedules
        only if that person lets it. Anyone on the team can disconnect one.
      </p>
    </section>
  );
}
