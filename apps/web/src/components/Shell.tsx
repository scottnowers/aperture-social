'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { call, NETWORKS, networkName, type Campaign, type Person, type Status } from '@/lib/api';

type Notice = { message: string; error: boolean } | null;
type App = {
  status: Status | null;
  notify: (message: string, error?: boolean) => void;
  /** Run a button's work, disabling it meanwhile and reporting any failure. */
  guard: (button: HTMLButtonElement | null, work: () => Promise<void>) => Promise<void>;
  /** The team and the campaigns, for pickers. Loaded once, refreshed on demand. */
  people: Person[];
  campaigns: Campaign[];
  refresh: () => Promise<void>;
  /** The person signed in (not the sign-in: several can be one person). */
  me: Person | null;
  /** Whose account this is: "official", or the person's name. */
  ownerName: (ownerId: string | null) => string;
};

const Context = createContext<App | null>(null);

export function useApp(): App {
  const app = useContext(Context);
  if (!app) throw new Error('useApp outside Shell');
  return app;
}

type Entry = { href: string; icon: string; label: string; soon?: boolean; count?: 'todo' };

/** The navigation, grouped by what a person comes here to do. */
const NAV: { group: string; entries: Entry[] }[] = [
  {
    group: 'My work',
    entries: [
      { href: '/todo', icon: 'checklist', label: 'To do', count: 'todo' },
      { href: '/publish', icon: 'edit_square', label: 'Write and schedule' },
      { href: '/calendar', icon: 'calendar_month', label: 'Calendar' },
    ],
  },
  {
    group: 'Campaigns',
    entries: [
      { href: '/campaigns', icon: 'campaign', label: 'Campaigns' },
      { href: '/partners', icon: 'handshake', label: 'Partners' },
      { href: '/assets', icon: 'perm_media', label: 'Assets' },
      { href: '/results', icon: 'monitoring', label: 'Results', soon: true },
      { href: '/activity', icon: 'history', label: 'Activity' },
    ],
  },
  {
    group: 'Connections',
    entries: [
      { href: '/accounts', icon: 'hub', label: 'Accounts' },
      { href: '/connections', icon: 'smart_toy', label: 'Claude connections' },
    ],
  },
  {
    group: 'Agents',
    entries: [
      { href: '/voice', icon: 'record_voice_over', label: 'Voice' },
      { href: '/agents/guide', icon: 'menu_book', label: 'Agent guide', soon: true },
    ],
  },
  { group: 'Team', entries: [{ href: '/people', icon: 'group', label: 'People' }] },
];

/** A Material Symbols icon, named as in Google's set. Decorative: the label beside it speaks. */
export function Icon({ name }: { name: string }) {
  return (
    <span className="ms" aria-hidden="true">
      {name}
    </span>
  );
}

export const initials = (name: string) =>
  name
    .split(/[\s._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0])
    .join('')
    .toUpperCase() || '?';

export type Build = { commit: string; built_at: string };

export function Shell({
  status,
  build,
  children,
}: {
  status: Status | null;
  /** What the pages themselves were built from; the API reports its own. */
  build: Build;
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const [notice, setNotice] = useState<Notice>(null);
  const [mode, setMode] = useState('standard');
  const [people, setPeople] = useState<Person[]>([]);
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  // The drawer: narrowed to icons on a wide screen, slid open on a narrow one.
  const [rail, setRail] = useState(false);
  const [open, setOpen] = useState(false);
  const [menu, setMenu] = useState(false);
  const [waiting, setWaiting] = useState(0);
  const [name, setName] = useState('');

  const refresh = useCallback(async () => {
    const [p, c] = await Promise.all([
      call<Person[]>('GET', '/api/people'),
      call<Campaign[]>('GET', '/api/campaigns'),
    ]);
    setPeople(p);
    setCampaigns(c);
  }, []);
  useEffect(() => {
    if (status) refresh().catch(() => {});
  }, [status, refresh]);

  const notify = useCallback(
    (message: string, error = false) => setNotice({ message, error }),
    [],
  );
  const guard = useCallback(
    async (button: HTMLButtonElement | null, work: () => Promise<void>) => {
      if (button) button.disabled = true;
      try {
        await work();
      } catch (e) {
        notify(e instanceof Error ? e.message : String(e), true);
      } finally {
        if (button) button.disabled = false;
      }
    },
    [notify],
  );

  useEffect(() => {
    setMode(document.documentElement.dataset.theme || 'standard');
    try {
      setRail(localStorage.getItem('nav') === 'rail');
    } catch {}
    // A returning account connection leaves its result in the address.
    const url = new URL(location.href);
    const flash = url.searchParams.get('notice');
    if (flash) {
      notify(flash);
      url.searchParams.delete('notice');
      history.replaceState(null, '', url.pathname + url.search);
    }
  }, [notify]);

  // On each page: the notice belongs to the page it was raised on, the
  // drawer and menu close, and the count of what is waiting is brought up to date.
  useEffect(() => {
    setNotice((n) => (n && !n.error ? n : null));
    setOpen(false);
    setMenu(false);
    if (status)
      call<{ posts: unknown[]; asks: unknown[] }>('GET', '/api/inbox')
        .then((list) => setWaiting(list.posts.length + list.asks.length))
        .catch(() => {});
  }, [pathname, status]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
        setMenu(false);
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, []);

  const setTheme = (next: string) => {
    document.documentElement.dataset.theme = next;
    setMode(next);
    try {
      localStorage.setItem('mode', next);
    } catch {}
  };
  const toggleNav = () => {
    if (window.matchMedia('(max-width: 900px)').matches) return setOpen((o) => !o);
    setRail((r) => {
      try {
        localStorage.setItem('nav', r ? 'wide' : 'rail');
      } catch {}
      return !r;
    });
  };

  const me = people.find((p) => p.me) || null;
  useEffect(() => setName(me?.display_name || ''), [me?.display_name]);
  const ownerName = useCallback(
    (ownerId: string | null) =>
      ownerId ? people.find((p) => p.id === ownerId)?.name || 'a teammate' : 'official',
    [people],
  );
  const saveName = async () => {
    await call('PATCH', '/api/me', { display_name: name });
    await refresh();
    notify('Name saved.');
  };

  const db = status?.database;
  const notReady = db && (db.state !== 'CONFIRMED' || db.schema !== 'installed');
  const active = (href: string) => pathname === href || pathname.startsWith(href + '/');
  const here = NAV.flatMap((g) => g.entries.map((e) => ({ group: g.group, ...e }))).find((e) =>
    active(e.href),
  );
  const who = me?.name || status?.user || '';
  const short = (commit: string) => (commit && commit !== 'unknown' ? commit.slice(0, 7) : 'unknown');

  return (
    <Context.Provider value={{ status, notify, guard, people, campaigns, refresh, me, ownerName }}>
      <div className={'app' + (rail ? ' rail' : '') + (open ? ' open' : '')}>
        <header className="top">
          <button
            className="iconbtn"
            type="button"
            aria-label={open ? 'Close the navigation' : 'Open or narrow the navigation'}
            aria-controls="drawer"
            onClick={toggleNav}
          >
            <Icon name="menu" />
          </button>
          <span className="brand">Aperture Social</span>
          {here && (
            <span className="crumb">
              {here.group} / <b>{here.label}</b>
            </span>
          )}
          <Link className="button primary newpost" href="/publish">
            <Icon name="add" />
            <span>New post</span>
          </Link>
          <div className="profile">
            <button
              className="avatar"
              type="button"
              aria-haspopup="true"
              aria-expanded={menu}
              aria-label="Your profile and settings"
              onClick={() => setMenu((m) => !m)}
            >
              {initials(who)}
            </button>
            {menu && (
              <div className="menu">
                <div className="id">
                  <span className="avatar">{initials(who)}</span>
                  <div>
                    <b>{who}</b>
                    <span>signed in as {status?.user}</span>
                  </div>
                </div>
                <label htmlFor="my-name">Your name, as the team sees it</label>
                <div className="row">
                  <input
                    className="grow"
                    id="my-name"
                    maxLength={120}
                    autoComplete="name"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                  />
                  <button className="small" type="button" onClick={(e) => guard(e.currentTarget, saveName)}>
                    Save
                  </button>
                </div>
                <hr />
                <Link className="item" href="/people">
                  <Icon name="group" />
                  People and sign-ins
                </Link>
                <Link className="item" href="/connections">
                  <Icon name="smart_toy" />
                  Claude connections
                </Link>
                <hr />
                <div className="label">Theme</div>
                <div className="seg" role="group" aria-label="Theme">
                  <button type="button" aria-pressed={mode !== 'glados'} onClick={() => setTheme('standard')}>
                    Standard
                  </button>
                  <button type="button" aria-pressed={mode === 'glados'} onClick={() => setTheme('glados')}>
                    GLaDOS
                  </button>
                </div>
                <hr />
                {/* IAP's own sign-out: it clears the sign-in cookie for this site. */}
                <a className="item" href="/?gcp-iap-mode=CLEAR_LOGIN_COOKIE">
                  <Icon name="logout" />
                  Sign out
                </a>
              </div>
            )}
          </div>
        </header>

        <nav className="drawer" id="drawer" aria-label="Sections">
          {NAV.map((g) => (
            <div key={g.group}>
              <div className="group">{g.group}</div>
              {g.entries.map((e) => (
                <Link
                  key={e.href}
                  href={e.href}
                  title={e.label}
                  className={e.soon ? 'dim' : undefined}
                  aria-current={active(e.href) ? 'page' : undefined}
                >
                  <Icon name={e.icon} />
                  <span>{e.label}</span>
                  {e.count === 'todo' && waiting > 0 && <span className="count">{waiting}</span>}
                  {e.soon && <span className="soon">soon</span>}
                </Link>
              ))}
            </div>
          ))}
          <div className="foot">
            <button type="button" onClick={toggleNav}>
              <Icon name={rail ? 'chevron_right' : 'chevron_left'} />
              <span>Collapse</span>
            </button>
          </div>
        </nav>
        {open && (
          <button className="scrim" type="button" aria-label="Close the navigation" onClick={() => setOpen(false)} />
        )}

        <div className="work" onClick={() => menu && setMenu(false)}>
          <main>
            {!status && (
              <div className="notice error">CAUTION: The service could not be reached. Reload to try again.</div>
            )}
            {notReady && (
              <div className="notice error">
                CAUTION: The database is not ready. An operator must run the bootstrap and migration jobs.
              </div>
            )}
            {notice && (
              <div className={'notice' + (notice.error ? ' error' : '')} role="status">
                {(notice.error ? 'CAUTION: ' : 'NOTICE: ') + notice.message}
              </div>
            )}
            {status && !notReady && children}
          </main>
          <footer>
            <span>APERTURE SOCIAL {status?.version || ''}</span>
            <span>pages {short(build.commit)}</span>
            <span>api {short(status?.build?.commit || '')}</span>
            <span>built {build.built_at}</span>
            <span className="push">{status && !notReady ? '> all systems nominal.' : '> the system is not responding.'}</span>
          </footer>
        </div>
      </div>
    </Context.Provider>
  );
}

const BADGE: Record<string, string> = {
  active: 'ok',
  published: 'ok',
  failed: 'bad',
  needs_reauth: 'bad',
  partial: 'wait',
  scheduled: 'plain',
  draft: 'plain',
  stub: 'wait',
  manual: 'wait',
  review: 'wait',
  ready: 'ok',
  to_ask: 'wait',
  asked: 'wait',
  agreed: 'ok',
  declined: 'plain',
  planning: 'plain',
  completed: 'ok',
  done: 'ok',
  idea: 'plain',
  todo: 'plain',
  cancelled: 'plain',
  pending: 'plain',
  deleted: 'plain',
  archived: 'plain',
};

export function Badge({ status }: { status: string }) {
  const label =
    { stub: 'to write', manual: 'to post by hand', review: 'to review' }[status] ||
    status.replace('_', ' ');
  return <span className={`badge ${BADGE[status] || 'wait'}`}>{label}</span>;
}

/** A network's mark in its own colour. The name is always there too, as the title. */
export function Net({ platform }: { platform: string }) {
  return (
    <span className={`net ${platform}`} title={networkName(platform)}>
      {NETWORKS[platform]?.mark || platform.slice(0, 2).toUpperCase()}
    </span>
  );
}

export function CampaignTag({ tag }: { tag: { name: string; color: string } | null }) {
  if (!tag) return null;
  return (
    <span className="tag">
      <i style={{ background: tag.color }} />
      {tag.name}
    </span>
  );
}

/** Whose account it is: official, or one person's own. */
export function Owner({ ownerId }: { ownerId: string | null }) {
  const { ownerName, people } = useApp();
  const org = people.find((p) => p.official);
  return (
    <span className={`badge ${ownerId ? 'wait' : 'plain'}`}>
      {ownerId ? `${ownerName(ownerId)}’s own` : org ? `official · ${org.name}` : 'official'}
    </span>
  );
}
