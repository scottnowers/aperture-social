'use client';

import { useEffect, useRef, useState } from 'react';
import {
  call,
  fromLocalInput,
  toLocalInput,
  type Comment,
  type Item,
} from '@/lib/api';
import { useApp } from './Shell';

type Kind = 'post' | 'event';

/** What a new entry starts with: a day picked on the calendar, a campaign, a person. */
export type ItemSeed = Partial<{
  /** 'post' plans a post to be written later; it is the default. */
  kind: Kind;
  assignee_id: string;
  campaign_id: string;
  starts_at: string;
  title: string;
}>;

type Props = {
  /** An existing item to edit, or a seed for a new one. Null closes the dialog. */
  open: { item: Item } | { seed: ItemSeed } | null;
  onClose: () => void;
  onSaved: () => void | Promise<void>;
};

export function ItemDialog({ open, onClose, onSaved }: Props) {
  const { guard, notify, people, campaigns } = useApp();
  const dialog = useRef<HTMLDialogElement>(null);
  const item = open && 'item' in open ? open.item : null;
  const seed = open && 'seed' in open ? open.seed : null;

  const [kind, setKind] = useState<Kind>('post');
  const [title, setTitle] = useState('');
  const [notes, setNotes] = useState('');
  const [campaign, setCampaign] = useState('');
  const [assignee, setAssignee] = useState('');
  const [starts, setStarts] = useState('');
  const [ends, setEnds] = useState('');
  const [place, setPlace] = useState('');

  useEffect(() => {
    const el = dialog.current;
    if (!el) return;
    if (!open) {
      if (el.open) el.close();
      return;
    }
    setKind(item ? 'event' : seed?.kind || 'post');
    setTitle(item?.title || seed?.title || '');
    setNotes(item?.notes || '');
    setCampaign(item?.campaign?.id || seed?.campaign_id || '');
    setAssignee(item?.assignee?.id || seed?.assignee_id || '');
    setStarts(toLocalInput(item?.starts_at || seed?.starts_at || null));
    setEnds(toLocalInput(item?.ends_at || null));
    setPlace(item?.place || '');
    if (!el.open) el.showModal();
  }, [open, item, seed]);

  const save = async () => {
    if (kind === 'post') {
      if (!title.trim()) throw new Error('Say what the post is for');
      await call('POST', '/api/posts', {
        stub: true,
        brief: title,
        scheduled_at: fromLocalInput(starts),
        campaign_id: campaign || null,
        assignee_id: assignee || null,
      });
      notify('Planned. It waits on the calendar and the to-do list until someone writes it.');
      await onSaved();
      onClose();
      return;
    }
    if (!title.trim()) throw new Error('Give the event a title');
    const body = {
      kind: 'event',
      title,
      notes,
      campaign_id: campaign || null,
      starts_at: fromLocalInput(starts),
      ends_at: fromLocalInput(ends),
      place,
    };
    if (item) await call('PATCH', `/api/items/${item.id}`, body);
    else await call('POST', '/api/items', body);
    await onSaved();
    onClose();
  };

  const remove = async () => {
    if (!item) return;
    await call('DELETE', `/api/items/${item.id}`);
    notify(`Removed “${item.title}” from the plan.`);
    await onSaved();
    onClose();
  };

  return (
    <dialog ref={dialog} onClose={onClose} onClick={(e) => e.target === dialog.current && onClose()}>
      {open && (
        <div className="sheet">
          <h2>{item ? 'Event' : 'Add to the plan'}</h2>
          <div className="row">
            <div>
              <label htmlFor="item-kind">Kind</label>
              <select
                id="item-kind"
                value={kind}
                onChange={(e) => setKind(e.target.value as Kind)}
              >
                {!item && <option value="post">Post to write</option>}
                <option value="event">Event</option>
              </select>
            </div>
            <div className="grow">
              <label htmlFor="item-title">{kind === 'post' ? 'What the post is for' : 'Title'}</label>
              <input
                id="item-title"
                maxLength={300}
                autoComplete="off"
                placeholder={kind === 'event' ? 'Demonstration at City Hall' : 'Launch day announcement'}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
              />
            </div>
          </div>
          <div className="row">
            <div className="grow">
              <label htmlFor="item-campaign">Campaign</label>
              <select id="item-campaign" value={campaign} onChange={(e) => setCampaign(e.target.value)}>
                <option value="">None</option>
                {campaigns
                  .filter((c) => c.status !== 'archived' || c.id === campaign)
                  .map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
              </select>
            </div>
            {kind === 'post' && (
              <div className="grow">
                <label htmlFor="item-assignee">Responsible</label>
                <select id="item-assignee" value={assignee} onChange={(e) => setAssignee(e.target.value)}>
                  <option value="">Me</option>
                  {people.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>
            )}

          </div>
          <div className="row">
            <div className="grow">
              <label htmlFor="item-starts">{kind === 'event' ? 'Starts' : 'Ready by'}</label>
              <input
                id="item-starts"
                type="datetime-local"
                value={starts}
                onChange={(e) => setStarts(e.target.value)}
              />
            </div>
            {kind === 'event' && (
              <div className="grow">
                <label htmlFor="item-ends">Ends</label>
                <input
                  id="item-ends"
                  type="datetime-local"
                  value={ends}
                  onChange={(e) => setEnds(e.target.value)}
                />
              </div>
            )}
          </div>
          {kind === 'event' && (
            <>
              <label htmlFor="item-place">Place</label>
              <input
                id="item-place"
                maxLength={300}
                autoComplete="off"
                value={place}
                onChange={(e) => setPlace(e.target.value)}
              />
            </>
          )}
          {kind !== 'post' && (
            <>
              <label htmlFor="item-notes">Notes</label>
              <textarea id="item-notes" value={notes} onChange={(e) => setNotes(e.target.value)} />
            </>
          )}
          <div className="actions">
            <button className="primary" type="button" onClick={(e) => guard(e.currentTarget, save)}>
              {item ? 'Save' : 'Add to plan'}
            </button>
            <button type="button" onClick={onClose}>
              Cancel
            </button>
            {item && (
              <button
                className="small push"
                type="button"
                onClick={(e) => guard(e.currentTarget, remove)}
              >
                Remove
              </button>
            )}
          </div>
          {item && <Comments subjectType="item" subjectId={item.id} />}
        </div>
      )}
    </dialog>
  );
}

/** The discussion on one campaign, plan item or post. */
export function Comments({ subjectType, subjectId }: { subjectType: string; subjectId: string }) {
  const { guard, people } = useApp();
  const [comments, setComments] = useState<Comment[]>([]);
  const [body, setBody] = useState('');
  const [mentions, setMentions] = useState<string[]>([]);
  const path = `/api/comments?subject_type=${subjectType}&subject_id=${subjectId}`;

  useEffect(() => {
    let live = true;
    setComments([]);
    call<Comment[]>('GET', path)
      .then((rows) => live && setComments(rows))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [path]);

  const send = async () => {
    if (!body.trim()) throw new Error('Write a comment');
    await call('POST', '/api/comments', {
      subject_type: subjectType,
      subject_id: subjectId,
      body,
      mentions,
    });
    setBody('');
    setMentions([]);
    setComments(await call<Comment[]>('GET', path));
  };

  const name = (id: string) => people.find((p) => p.id === id)?.name || 'someone';

  return (
    <div className="comments">
      <div className="label">Discussion</div>
      {comments.map((c) => (
        <div className="comment" key={c.id}>
          <div className="meta">
            <b>{c.author.name}</b> {new Date(c.created_at).toLocaleString()}
            {c.mentions.length > 0 && <> · for {c.mentions.map(name).join(', ')}</>}
          </div>
          <div className="body">{c.body}</div>
        </div>
      ))}
      <textarea
        className="short"
        placeholder="Add a comment for the team."
        value={body}
        onChange={(e) => setBody(e.target.value)}
      />
      <div className="row">
        <select
          className="grow"
          aria-label="Mention a teammate"
          value=""
          onChange={(e) => e.target.value && setMentions([...new Set([...mentions, e.target.value])])}
        >
          <option value="">
            {mentions.length ? `Mentioning ${mentions.map(name).join(', ')}` : 'Mention a teammate…'}
          </option>
          {people.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
        {mentions.length > 0 && (
          <button className="small" type="button" onClick={() => setMentions([])}>
            Clear
          </button>
        )}
        <button type="button" onClick={(e) => guard(e.currentTarget, send)}>
          Comment
        </button>
      </div>
    </div>
  );
}
