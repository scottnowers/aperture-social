'use client';

import { useEffect, useState } from 'react';
import { call, fromLocalInput, toLocalInput, type Account, type Post } from '@/lib/api';
import { useApp } from './Shell';

type Fields = { text?: string; brief?: string; campaign_id?: string | null };

/**
 * "I already posted this": the link to a post a person made on the network
 * themselves, and when. It marks the post as out; nothing is sent. With no
 * post it adds one that was never in the plan, from what the composer holds.
 */
export function Posted({
  postId,
  fields,
  onDone,
  onCancel,
}: {
  postId?: string;
  /** What the composer holds now, sent along with the link. */
  fields?: () => Fields;
  onDone: (post: Post) => Promise<void> | void;
  onCancel: () => void;
}) {
  const { guard, notify, status } = useApp();
  const [url, setUrl] = useState('');
  const [when, setWhen] = useState('');
  const [account, setAccount] = useState('');
  const [accounts, setAccounts] = useState<Account[]>([]);
  // Said beside the form: the page's own notice may be scrolled out of sight.
  const [problem, setProblem] = useState('');
  useEffect(() => {
    call<Account[]>('GET', '/api/accounts').then(setAccounts).catch(() => {});
  }, []);

  // In person: nothing went online, so it takes a note on where it went, not a link.
  const picked = accounts.find((a) => a.id === account);
  const noLink = !!picked && !!status?.networks[picked.platform]?.no_link;

  const record = async () => {
    setProblem('');
    if (!noLink && !url.trim()) return setProblem('Paste the link to the post.');
    const body = {
      ...(fields?.() || {}),
      ...(noLink ? { note: url } : { url: url.trim() }),
      posted_at: fromLocalInput(when),
      account_id: account || null,
    };
    let post: Post;
    try {
      post = await call<Post>('POST', postId ? `/api/posts/${postId}/posted` : '/api/posts/posted', body);
    } catch (e) {
      const said = e instanceof Error ? e.message : String(e);
      // The link fits more than one account: the choice is in the list here.
      return setProblem(
        said.startsWith('Which account posted it?')
          ? 'More than one account fits that link. Choose the account that posted it.'
          : said,
      );
    }
    notify('Recorded as posted. Nothing was sent.');
    await onDone(post);
  };

  return (
    <div className="byhand">
      <input
        aria-label={noLink ? 'Where it went' : 'Link to the post'}
        placeholder={noLink ? 'Where it went (optional)' : 'Paste the link to the post you made'}
        maxLength={noLink ? 200 : 600}
        autoComplete="off"
        autoFocus
        value={url}
        onChange={(e) => setUrl(e.target.value)}
      />
      <select aria-label="Account that posted it" value={account} onChange={(e) => setAccount(e.target.value)}>
        <option value="">Account: from the link</option>
        {accounts.map((a) => (
          <option key={a.id} value={a.id}>
            {a.handle} ({a.platform})
          </option>
        ))}
      </select>
      <input
        aria-label="When it was posted (empty: now)"
        title="When it was posted. Leave empty for now."
        type="datetime-local"
        max={toLocalInput(new Date().toISOString())}
        value={when}
        onChange={(e) => setWhen(e.target.value)}
      />
      <button className="small primary" type="button" onClick={(e) => guard(e.currentTarget, record)}>
        Record as posted
      </button>
      <button className="small" type="button" onClick={onCancel}>
        Cancel
      </button>
      {problem && (
        <span className="hint warn" role="alert">
          {problem}
        </span>
      )}
    </div>
  );
}
