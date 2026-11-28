'use client';

import { useEffect, useState } from 'react';
import { call, type Activity } from '@/lib/api';
import { useApp } from './Shell';

/** What has happened, newest first: the whole team's, or one campaign's. */
export function ActivityLog({ campaignId }: { campaignId: string }) {
  const { campaigns } = useApp();
  const [campaign, setCampaign] = useState(campaignId);
  const [log, setLog] = useState<Activity[] | null>(null);

  useEffect(() => {
    let live = true;
    call<Activity[]>('GET', `/api/activity${campaign ? `?campaign_id=${campaign}` : ''}`)
      .then((rows) => live && setLog(rows))
      .catch(() => live && setLog([]));
    return () => {
      live = false;
    };
  }, [campaign]);

  return (
    <section className="card wide">
      <div className="bar">
        <h2>Activity</h2>
        <select aria-label="Campaign" value={campaign} onChange={(e) => setCampaign(e.target.value)}>
          <option value="">Everything</option>
          {campaigns.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      </div>
      {log && !log.length && <p className="empty">&gt; nothing has happened yet.</p>}
      {(log || []).map((a) => (
        <div className="comment" key={a.id}>
          <div className="meta">
            <b>{a.actor ? a.actor.name : 'The app'}</b>
            {a.via ? ` (as ${a.via})` : ''} {new Date(a.created_at).toLocaleString()}
          </div>
          <div className="body">{a.summary}</div>
        </div>
      ))}
      {log && log.length >= 100 && <p className="hint">Showing the latest 100 entries.</p>}
    </section>
  );
}
