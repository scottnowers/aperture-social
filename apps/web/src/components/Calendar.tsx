'use client';

import Link from 'next/link';
import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  addDays,
  call,
  dayKey,
  NETWORKS,
  networkName,
  onDay,
  timeOf,
  type CalendarData,
  type Campaign,
  type Item,
  type Post,
} from '@/lib/api';
import { ItemDialog, type ItemSeed } from './ItemDialog';
import { Badge, initials, Net, useApp } from './Shell';

type View = 'month' | 'week' | 'list';
type Entry =
  | { type: 'post'; at: string; post: Post }
  | { type: 'item'; at: string; item: Item };

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

/** The Monday on or before a date. */
const weekStart = (d: Date): Date => addDays(d, -((d.getDay() + 6) % 7));

function range(view: View, cursor: Date): Date[] {
  if (view === 'week') {
    const start = weekStart(cursor);
    return Array.from({ length: 7 }, (_, i) => addDays(start, i));
  }
  const first = new Date(cursor.getFullYear(), cursor.getMonth(), 1);
  if (view === 'list') {
    const days = new Date(cursor.getFullYear(), cursor.getMonth() + 1, 0).getDate();
    return Array.from({ length: days }, (_, i) => addDays(first, i));
  }
  // Six whole weeks, so the grid never changes height.
  const start = weekStart(first);
  return Array.from({ length: 42 }, (_, i) => addDays(start, i));
}

/** Where a post stands, in the words the to-do list uses. */
const stepOf = (p: Post): string =>
  p.status === 'draft'
    ? p.ready
      ? 'ready'
      : 'draft'
    : p.status === 'scheduled' || p.status === 'publishing'
      ? p.targets.some((t) => t.status === 'manual')
        ? 'manual'
        : p.status
      : p.status === 'published' || p.status === 'partial'
        ? p.reviewed
          ? 'published'
          : 'review'
        : p.status;
const STEPS = ['stub', 'draft', 'ready', 'scheduled', 'manual', 'review', 'published'];
const STEP_NAME: Record<string, string> = {
  stub: 'to write',
  draft: 'draft',
  ready: 'ready',
  scheduled: 'scheduled',
  manual: 'to post by hand',
  review: 'to review',
  published: 'out',
};
/** How many posts a day shows in the month view before the rest are folded away. */
const MONTH_LINES = 4;

const movable = (e: Entry): boolean =>
  e.type === 'item' || ['stub', 'draft', 'scheduled'].includes(e.post.status);

export function Calendar() {
  const { guard, notify, campaigns, people, status } = useApp();
  const [view, setView] = useState<View>('week');
  const [cursor, setCursor] = useState(() => new Date());
  const [data, setData] = useState<CalendarData>({ posts: [], items: [], campaigns: [] });
  const [campaign, setCampaign] = useState('');
  const [person, setPerson] = useState('');
  const [show, setShow] = useState({ posts: true, events: true });
  const [stepFilter, setStepFilter] = useState('');
  // Networks switched off in the legend.
  const [hidden, setHidden] = useState<string[]>([]);
  const [open, setOpen] = useState<{ item: Item } | { seed: ItemSeed } | null>(null);
  const [over, setOver] = useState<string | null>(null);

  const days = useMemo(() => range(view, cursor), [view, cursor]);
  const start = dayKey(days[0]);
  const end = dayKey(days[days.length - 1]);

  const reload = useCallback(
    async () => setData(await call<CalendarData>('GET', `/api/calendar?start=${start}&end=${end}`)),
    [start, end],
  );
  useEffect(() => {
    reload().catch(() => {});
  }, [reload]);

  // Everything on the calendar, by local day, after the filters.
  const byDay = useMemo(() => {
    const out = new Map<string, Entry[]>();
    const add = (e: Entry) => {
      const key = dayKey(new Date(e.at));
      out.set(key, [...(out.get(key) || []), e]);
    };
    for (const post of data.posts) {
      if (!show.posts || !post.scheduled_at) continue;
      if (campaign && post.campaign?.id !== campaign) continue;
      if (person && (post.assignee || post.author).id !== person) continue;
      if (stepFilter && stepOf(post) !== stepFilter) continue;
      // A post with no account yet belongs to no network, so it always shows.
      if (post.targets.length && post.targets.every((t) => hidden.includes(t.platform))) continue;
      add({ type: 'post', at: post.scheduled_at, post });
    }
    for (const item of data.items) {
      if (!item.starts_at || !show.events) continue;
      if (campaign && item.campaign?.id !== campaign) continue;
      add({ type: 'item', at: item.starts_at, item });
    }
    for (const list of out.values()) list.sort((a, b) => a.at.localeCompare(b.at));
    return out;
  }, [data, campaign, person, show, stepFilter, hidden]);

  const spans = (key: string): Campaign[] =>
    data.campaigns.filter(
      (c) =>
        (!campaign || c.id === campaign) &&
        c.starts_on !== null &&
        c.starts_on <= key &&
        (c.ends_on || c.starts_on) >= key,
    );

  const step = (n: number) => {
    const next = new Date(cursor);
    if (view === 'week') next.setDate(next.getDate() + 7 * n);
    else next.setMonth(next.getMonth() + n, 1);
    setCursor(next);
  };

  const drop = (payload: string, key: string) =>
    guard(null, async () => {
      const [type, id] = payload.split(':');
      if (type === 'post') {
        const post = data.posts.find((p) => p.id === id);
        if (!post || dayKey(new Date(post.scheduled_at!)) === key) return;
        await call('PATCH', `/api/posts/${id}`, { scheduled_at: onDay(post.scheduled_at, key) });
      } else {
        const item = data.items.find((i) => i.id === id);
        if (!item || dayKey(new Date(item.starts_at!)) === key) return;
        const starts = onDay(item.starts_at, key);
        // An event keeps its length.
        const length = item.ends_at
          ? new Date(item.ends_at).getTime() - new Date(item.starts_at!).getTime()
          : null;
        await call('PATCH', `/api/items/${id}`, {
          starts_at: starts,
          ...(length !== null
            ? { ends_at: new Date(new Date(starts).getTime() + length).toISOString() }
            : {}),
        });
      }
      notify(`Moved to ${new Date(`${key}T12:00`).toLocaleDateString([], { dateStyle: 'full' })}.`);
      await reload();
    });

  // The legend: every network this install can post to, and any other on show.
  const networks = useMemo(() => {
    const known = [...Object.keys(status?.networks || {}), ...data.posts.flatMap((p) => p.targets.map((t) => t.platform))];
    const order = Object.keys(NETWORKS);
    return [...new Set(known)].sort((a, b) => order.indexOf(a) - order.indexOf(b));
  }, [status, data]);
  const toggleNetwork = (n: string) =>
    setHidden((h) => (h.includes(n) ? h.filter((x) => x !== n) : [...h, n]));

  const today = dayKey(new Date());
  const title =
    view === 'week'
      ? `Week of ${days[0].toLocaleDateString([], { month: 'long', day: 'numeric', year: 'numeric' })}`
      : cursor.toLocaleDateString([], { month: 'long', year: 'numeric' });

  const chip = (e: Entry) => {
    const tag = e.type === 'post' ? e.post.campaign : e.item.campaign;
    const common = {
      draggable: movable(e),
      onDragStart: (ev: React.DragEvent) =>
        ev.dataTransfer.setData('text/plain', `${e.type}:${e.type === 'post' ? e.post.id : e.item.id}`),
      style: tag ? { borderLeftColor: tag.color } : undefined,
    };
    if (e.type === 'post') {
      const p = e.post;
      const editable = ['stub', 'draft', 'scheduled'].includes(p.status);
      const state = stepOf(p);
      const nets = [...new Set(p.targets.map((t) => t.platform))];
      const who = p.assignee || p.author;
      const handles = [...new Set(p.targets.map((t) => t.handle))];
      const href = editable ? `/publish?post=${p.id}` : '/publish';
      const drag = { draggable: common.draggable, onDragStart: common.onDragStart };
      const about = `${STEP_NAME[state] || state}: ${p.text || p.brief}`;
      // The month has room for one line a post; the week and the list show it whole.
      if (view === 'month')
        return (
          <Link key={`p${p.id}`} href={href} className={`line ${nets[0] || 'none'} ${p.status}`} title={about} {...drag}>
            <span className="time">{timeOf(e.at)}</span>
            {nets.map((n) => (
              <Net key={n} platform={n} />
            ))}
            <span className="title">{p.text || p.brief}</span>
          </Link>
        );
      return (
        <Link key={`p${p.id}`} href={href} className={`block ${nets[0] || 'none'} ${p.status}`} title={about} {...drag}>
          <span className="r1">
            <span className="time">{timeOf(e.at)}</span>
            {nets.map((n) => (
              <Net key={n} platform={n} />
            ))}
            {!nets.length && <span className="meta">no account yet</span>}
            {tag && <i className="dot" style={{ background: tag.color }} title={tag.name} />}
          </span>
          <span className="txt">{p.text || p.brief}</span>
          <span className="r3">
            <span className="avatar sm" title={who.name}>
              {initials(who.name)}
            </span>
            <span className="handles">{handles.join(' ')}</span>
            <Badge status={state} />
          </span>
        </Link>
      );
    }
    const i = e.item;
    return (
      <button
        key={`i${i.id}`}
        type="button"
        className={`chip item ${i.kind} ${i.status}`}
        title={i.title}
        onClick={() => setOpen({ item: i })}
        {...common}
      >
        <span className="time">{timeOf(e.at)}</span>
        <span className="title">◆ {i.title}</span>
        {i.place && <span className="meta">{i.place}</span>}
      </button>
    );
  };

  const cell = (d: Date) => {
    const key = dayKey(d);
    const outside = view === 'month' && d.getMonth() !== cursor.getMonth();
    const entries = byDay.get(key) || [];
    const posts = entries.filter((e) => e.type === 'post').length;
    const folded = view === 'month' ? Math.max(0, entries.length - MONTH_LINES) : 0;
    return (
      <div
        key={key}
        className={
          'day' + (outside ? ' outside' : '') + (key === today ? ' today' : '') + (over === key ? ' over' : '')
        }
        onDragOver={(e) => {
          e.preventDefault();
          setOver(key);
        }}
        onDragLeave={() => setOver((o) => (o === key ? null : o))}
        onDrop={(e) => {
          e.preventDefault();
          setOver(null);
          drop(e.dataTransfer.getData('text/plain'), key);
        }}
      >
        <div className="date">
          <span>
            {view === 'list'
              ? d.toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' })
              : d.getDate()}
          </span>
          {view === 'week' && (
            <b className="weekday">{d.toLocaleDateString([], { weekday: 'short' })}</b>
          )}
          {view === 'week' && posts > 0 && (
            <span className="n">
              {posts} post{posts === 1 ? '' : 's'}
            </span>
          )}
          <button
            type="button"
            className="add"
            aria-label={`Add to ${key}`}
            onClick={() => setOpen({ seed: { starts_at: onDay(null, key), campaign_id: campaign || undefined } })}
          >
            +
          </button>
        </div>
        {spans(key).map((c) => (
          <Link
            key={c.id}
            href={`/campaigns/${c.id}`}
            className="span"
            style={{ background: c.color }}
            title={c.name}
          >
            {c.starts_on === key || d.getDay() === 1 || view === 'list' ? c.name : ' '}
          </Link>
        ))}
        {(folded ? entries.slice(0, MONTH_LINES) : entries).map(chip)}
        {folded > 0 && (
          <button
            type="button"
            className="more"
            onClick={() => {
              setCursor(d);
              setView('week');
            }}
          >
            +{folded} more
          </button>
        )}
        {view === 'week' && !entries.length && <p className="empty">&gt; nothing planned.</p>}
      </div>
    );
  };

  const shown = view === 'list' ? days.filter((d) => byDay.has(dayKey(d)) || spans(dayKey(d)).length) : days;

  return (
    <section className="card wide">
      <div className="bar">
        <h2>{title}</h2>
        <button className="small" type="button" onClick={() => step(-1)} aria-label="Earlier">
          ←
        </button>
        <button className="small" type="button" onClick={() => setCursor(new Date())}>
          Today
        </button>
        <button className="small" type="button" onClick={() => step(1)} aria-label="Later">
          →
        </button>
        <span className="seg push">
          {(['week', 'month', 'list'] as View[]).map((v) => (
            <button
              key={v}
              type="button"
              className="small"
              aria-pressed={view === v}
              onClick={() => setView(v)}
            >
              {v}
            </button>
          ))}
        </span>
        <Link className="button primary" href="/publish">
          New post
        </Link>
      </div>
      <div className="bar filters">
        <select aria-label="Campaign" value={campaign} onChange={(e) => setCampaign(e.target.value)}>
          <option value="">All campaigns</option>
          {campaigns.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
        <select aria-label="Person" value={person} onChange={(e) => setPerson(e.target.value)}>
          <option value="">Everyone</option>
          {people.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
        <select aria-label="Step" value={stepFilter} onChange={(e) => setStepFilter(e.target.value)}>
          <option value="">Every step</option>
          {STEPS.map((k) => (
            <option key={k} value={k}>
              {STEP_NAME[k]}
            </option>
          ))}
        </select>
        {(['posts', 'events'] as const).map((k) => (
          <label className="check" key={k}>
            <input
              type="checkbox"
              checked={show[k]}
              onChange={(e) => setShow({ ...show, [k]: e.target.checked })}
            />
            {k}
          </label>
        ))}
      </div>
      {networks.length > 0 && (
        <div className="legend" role="group" aria-label="Networks shown">
          {networks.map((n) => (
            <button
              key={n}
              type="button"
              className="small"
              aria-pressed={!hidden.includes(n)}
              onClick={() => toggleNetwork(n)}
            >
              <Net platform={n} />
              {networkName(n)}
            </button>
          ))}
        </div>
      )}
      <div className="scroll">
      {view === 'month' && (
        <div className="grid7 head">
          {WEEKDAYS.map((w) => (
            <div key={w} className="label">
              {w}
            </div>
          ))}
        </div>
      )}
      <div className={view === 'list' ? 'daylist' : `grid7 ${view}`}>{shown.map(cell)}</div>
      </div>
      {view === 'list' && !shown.length && <p className="empty">&gt; nothing planned this month.</p>}
      <p className="hint">
        Each post is marked and edged in the colour of the network it is going to. Use + on a day
        to plan a post for it before anyone has written it. Drag a planned post, a
        draft, a scheduled post or an event to another day to move it. A post that has gone
        out stays where it is.
      </p>
      <ItemDialog open={open} onClose={() => setOpen(null)} onSaved={reload} />
    </section>
  );
}
