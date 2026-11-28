'use client';

import { useEffect, useState } from 'react';
import { call, type Account, type Person } from '@/lib/api';
import { useApp } from './Shell';

export function People({ initial }: { initial: Person[] }) {
  const { notify, guard, refresh } = useApp();
  const [people, setPeople] = useState(initial);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const me = people.find((p) => p.me);

  useEffect(() => {
    call<Account[]>('GET', '/api/accounts').then(setAccounts).catch(() => {});
  }, []);

  const reload = async () => {
    setPeople(await call<Person[]>('GET', '/api/people'));
    await refresh();
  };

  const link = (signInId: string, personId: string | null, message: string) => async () => {
    await call('PATCH', `/api/people/${signInId}/link`, { person_id: personId });
    await reload();
    notify(message);
  };

  const official = (p: Person, on: boolean) => async () => {
    await call('PATCH', `/api/people/${p.id}/official`, { official: on });
    await reload();
    setAccounts(await call<Account[]>('GET', '/api/accounts'));
    notify(on ? `${p.name} is now the official identity.` : `${p.name} is a teammate again.`);
  };
  const org = people.find((p) => p.official);

  return (
    <>
      <section className="card">
        <h2>People</h2>
        {people.map((p) => {
          const own = accounts.filter((a) => (p.official ? !a.owner_id : a.owner_id === p.id));
          const signIns = p.sign_ins || [];
          return (
            <div className="person" key={p.id}>
              <span className="name">{p.name}</span>
              {p.me && <span className="badge plain">you</span>}
              {p.official && <span className="badge ok">official identity</span>}
              <span className="seen">seen {new Date(p.last_seen_at).toLocaleDateString()}</span>
              <div className="detail">
                <div className="label">Signs in as</div>
                {signIns.map((s, i) => (
                  <div className="line" key={s.id}>
                    <span className="handle">{s.email}</span>
                    {p.me && p.signed_in_as === s.email && <span className="badge plain">now</span>}
                    {i > 0 && (
                      <button
                        className="small"
                        type="button"
                        onClick={(e) =>
                          guard(
                            e.currentTarget,
                            link(s.id, null, `${s.email} is a separate person again.`),
                          )
                        }
                      >
                        Unlink
                      </button>
                    )}
                  </div>
                ))}
                {signIns.length === 1 && people.length > 1 && !p.official && (
                  <select
                    aria-label={`Link ${p.email} to a person`}
                    value=""
                    onChange={(e) => {
                      const to = people.find((x) => x.id === e.target.value);
                      if (to)
                        guard(null, link(p.id, to.id, `${p.email} is now a sign-in of ${to.name}.`));
                    }}
                  >
                    <option value="">This sign-in is another person’s…</option>
                    {people
                      .filter((x) => x.id !== p.id)
                      .map((x) => (
                        <option key={x.id} value={x.id}>
                          It belongs to {x.name}
                        </option>
                      ))}
                  </select>
                )}{' '}
                <button
                  className="small"
                  type="button"
                  onClick={(e) => guard(e.currentTarget, official(p, !p.official))}
                >
                  {p.official ? 'Not the official identity' : 'Make this the official identity'}
                </button>
                {own.length > 0 && (
                  <>
                    <div className="label">{p.official ? 'Official channels' : 'Own accounts'}</div>
                    {own.map((a) => (
                      <div className="line" key={a.id}>
                        <span className="badge plain">{a.platform}</span>
                        <span className="handle">{a.handle}</span>
                      </div>
                    ))}
                  </>
                )}
              </div>
            </div>
          );
        })}
        <p className="hint">
          A person can have more than one sign-in, such as a shared mailbox they also use. Link it
          to them and everything done through it is theirs: posts, tasks, mentions and their own
          accounts. The activity log still records which sign-in was used. Everyone can do
          everything; who can sign in at all is set by the install, not in the app.
        </p>
        <p className="hint">
          The official identity is the organisation itself, such as its shared mailbox. The
          official channels belong to it and stay open to the whole team. It is not offered as an
          owner of personal accounts.
        </p>
      </section>
      {!org && (
        <section className="card">
          <h2>Official channels</h2>

        {accounts
          .filter((a) => !a.owner_id)
          .map((a) => (
            <div className="line" key={a.id}>
              <span className="badge plain">{a.platform}</span>
              <span className="handle">{a.handle}</span>
            </div>
          ))}
        {!accounts.some((a) => !a.owner_id) && <p className="empty">&gt; none connected.</p>}
        <p className="hint">Open to the whole team. Set who an account belongs to under Accounts.</p>
                  </section>
      )}
    </>
  );
}
