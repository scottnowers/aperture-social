'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  call,
  fromLocalInput,
  hasLink,
  imageProblem,
  lengthFor,
  toLocalInput,
  upload,
  type Account,
  type Post,
  type Target,
} from '@/lib/api';
import { Links } from './Links';
import { Posted } from './Posted';
import { Badge, CampaignTag, Owner, useApp } from './Shell';

const IN_FLIGHT = new Set(['publishing', 'queued', 'pending', 'needs_reconcile']);

type Props = {
  accounts: Account[];
  initialPosts: Post[];
  /** A stub, draft or scheduled post opened for editing. */
  editing: Post | null;
  /** The campaign a new post starts in. */
  campaignId: string;
};

export function Publish({ accounts, initialPosts, editing, campaignId }: Props) {
  const [posts, setPosts] = useState(initialPosts);

  const reload = useCallback(async () => setPosts(await call<Post[]>('GET', '/api/posts')), []);

  // Watch closely while something is on its way out, lazily otherwise.
  const busy = posts.some(
    (p) => p.status !== 'scheduled' && p.targets.some((t) => IN_FLIGHT.has(t.status)),
  );
  useEffect(() => {
    const timer = setTimeout(() => reload().catch(() => {}), busy ? 3000 : 30000);
    return () => clearTimeout(timer);
  }, [posts, busy, reload]);

  return (
    <>
      <Compose
        key={editing?.id || 'new'}
        accounts={accounts.filter((a) => a.status === 'active')}
        editing={editing}
        campaignId={campaignId}
        onSent={reload}
      />
      {/* What is put up in person usually carries a QR code: make it here, tied to the post. */}
      {editing?.targets.some((t) => t.platform === 'inperson') && <Links postId={editing.id} />}
      <section className="card wide">
        <h2>Posts</h2>
        <div className="scroll">
          <Posts posts={posts} reload={reload} />
        </div>
      </section>
    </>
  );
}

function Compose({
  accounts,
  editing,
  campaignId,
  onSent,
}: Omit<Props, 'initialPosts'> & { onSent: () => Promise<void> }) {
  const { status, notify, guard, campaigns, people, me, ownerName } = useApp();
  const router = useRouter();
  const networks = status?.networks || {};
  const [text, setText] = useState(editing?.text || '');
  const [when, setWhen] = useState(toLocalInput(editing?.scheduled_at || null));
  const [alt, setAlt] = useState(editing?.media?.alt || '');
  const [file, setFile] = useState<File | null>(null);
  // The image already on the post being edited, until it is replaced or removed.
  const [kept, setKept] = useState(editing?.media?.id || null);
  const [campaign, setCampaign] = useState(editing?.campaign?.id || campaignId);
  const [brief, setBrief] = useState(editing?.brief || '');
  const [assignee, setAssignee] = useState(editing?.assignee?.id || '');
  const [chosen, setChosen] = useState<Set<string>>(
    new Set(editing?.targets.map((t) => t.account_id) || []),
  );
  const picker = useRef<HTMLInputElement>(null);
  // Recording the link of a post that was already made by hand.
  const [already, setAlready] = useState(false);

  const preview = useMemo(() => (file ? URL.createObjectURL(file) : null), [file]);
  useEffect(() => () => void (preview && URL.revokeObjectURL(preview)), [preview]);

  const picked = accounts.filter((a) => chosen.has(a.id));
  const trimmed = text.trim();

  // Show the network with the least room left.
  let length = [...trimmed].length;
  let limit = Infinity;
  for (const a of picked) {
    const max = networks[a.platform]?.max_length ?? Infinity;
    const used = lengthFor(a.platform, trimmed);
    if (max - used < limit - length) {
      limit = max;
      length = used;
    }
  }

  const problems = picked
    // An image kept from the saved post was checked when it was added.
    .map((a) => [a, !kept && networks[a.platform] && imageProblem(networks[a.platform], file)] as const)
    .filter(([, problem]) => problem);

  // X bills per post, and far more for a post with a link. Say so before sending.
  const onX = picked.filter((a) => a.platform === 'x' && !a.manual).length;
  const byHand = picked.filter((a) => a.manual);
  const price = networks.x?.price;
  const linked = hasLink(trimmed);
  const cost = onX && price ? onX * (linked ? price.post_with_link : price.post) : 0;

  // Someone else's own account: a draft can be written for it, not published.
  const notMine = picked.filter((a) => a.owner_id && a.owner_id !== me?.id);
  // Official channels first, then mine, then teammates'.
  const rank = (a: Account) => (!a.owner_id ? 0 : a.owner_id === me?.id ? 1 : 2);
  const ordered = [...accounts].sort((a, b) => rank(a) - rank(b));

  const clearImage = () => {
    setFile(null);
    setKept(null);
    setAlt('');
    if (picker.current) picker.current.value = '';
  };

  const send = (draft: boolean) => async () => {
    // Saved with no words but a line on what it is for: a planned post.
    const stub = draft && !trimmed && !!brief.trim();
    if (!trimmed && !stub)
      throw new Error(draft ? 'Write the post, or say what it is for' : 'Write something to post');
    if (!draft && !picked.length) throw new Error('Choose at least one account');
    if (!draft && notMine.length)
      throw new Error(
        `Only ${ownerName(notMine[0].owner_id)} can publish to ${notMine[0].handle}. Save a draft for them instead.`,
      );
    const media = file ? (await upload(file)).id : kept;
    const body = {
      text,
      account_ids: [...chosen],
      scheduled_at: fromLocalInput(when),
      media_id: media,
      media_alt: media ? alt : '',
      campaign_id: campaign || null,
      brief,
      assignee_id: assignee || null,
      draft,
      ...(editing ? {} : { stub }),
    };
    const post = editing
      ? await call<Post>('PATCH', `/api/posts/${editing.id}`, body)
      : await call<Post>('POST', '/api/posts', body);
    notify(
      stub
        ? 'Planned. It is on the calendar and the to-do list until someone writes it.'
        : draft
          ? 'Draft saved. Nothing is sent until it is scheduled.'
        : post.scheduled_at && when
          ? `Post scheduled for ${new Date(post.scheduled_at).toLocaleString()}.`
          : 'Post submitted for publishing.',
    );
    await finish();
  };

  const finish = async () => {
    setText('');
    setBrief('');
    setAssignee('');
    setWhen('');
    setChosen(new Set());
    setAlready(false);
    clearImage();
    await onSent();
    if (editing) router.replace('/publish');
  };

  return (
    <section className="card wide">
      <div className="bar">
        <h2>
          {!editing
            ? 'Compose'
            : editing.status === 'stub'
              ? 'Write planned post'
              : `Edit ${editing.status === 'draft' ? 'draft' : 'scheduled post'}`}
        </h2>
        {editing && (
          <Link className="button push" href="/publish">
            Stop editing
          </Link>
        )}
      </div>
      <div className="row">
        <div className="grow">
          <label htmlFor="brief">What it is for (enough by itself to plan a post for later)</label>
          <input
            id="brief"
            maxLength={500}
            autoComplete="off"
            placeholder="Launch day announcement"
            value={brief}
            onChange={(e) => setBrief(e.target.value)}
          />
        </div>
        <div>
          <label htmlFor="assignee">Responsible</label>
          <select id="assignee" value={assignee} onChange={(e) => setAssignee(e.target.value)}>
            <option value="">{editing ? editing.author.name : 'Me'} (author)</option>
            {people.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>
      </div>
      <label htmlFor="text">Post</label>
      <textarea
        id="text"
        placeholder="State the message."
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <label htmlFor="image">Image (JPEG or PNG; Instagram needs a JPEG)</label>
      <input
        id="image"
        ref={picker}
        type="file"
        accept="image/jpeg,image/png"
        onChange={(e) => {
          setFile(e.target.files?.[0] || null);
          setKept(null);
          setAlt('');
        }}
      />
      {((file && preview) || kept) && (
        <div>
          <div className="preview">
            <img src={file && preview ? preview : `/api/media/${kept}`} alt="" />
            <button className="small" type="button" onClick={clearImage}>
              Remove image
            </button>
          </div>
          <label htmlFor="alt">Image description, for people who cannot see it</label>
          <input
            id="alt"
            maxLength={1000}
            autoComplete="off"
            value={alt}
            onChange={(e) => setAlt(e.target.value)}
          />
        </div>
      )}
      <div className="label">Send to</div>
      {!accounts.length && <p className="empty">&gt; connect an account first.</p>}
      {ordered.map((a) => (
        <label className="pick" key={a.id}>
          <input
            type="checkbox"
            checked={chosen.has(a.id)}
            onChange={(e) => {
              const next = new Set(chosen);
              if (e.target.checked) next.add(a.id);
              else next.delete(a.id);
              setChosen(next);
            }}
          />
          <span className="badge plain">{a.platform}</span>
          <span className="handle">{a.handle}</span>
          {a.manual && <span className="badge plain">by hand</span>}
          <Owner ownerId={a.owner_id} />
        </label>
      ))}
      {notMine.map((a) => (
        <p className="hint" key={a.id}>
          {a.handle} is {ownerName(a.owner_id)}’s own account. Save a draft and it will wait in
          their to-do list for them to send.
        </p>
      ))}
      {byHand.length > 0 && (
        <p className="hint">
          {byHand.map((a) => a.handle).join(', ')}: posted by hand. When the post is due it waits on
          the to-do list with a link to the network.
          {byHand.some((a) => ['tiktok', 'youtube'].includes(a.platform)) &&
            ' For TikTok and YouTube the text here is the caption or description; the video is uploaded by its person.'}
          {byHand.some((a) => a.platform === 'reddit') &&
            ' For Reddit the first line is the title; say which subreddit in the plan.'}
          {byHand.some((a) => networks[a.platform]?.no_link) &&
            ' In person nothing goes online: the text is the copy or the brief, and it is marked done on the to-do list. Save it, then open it again to make the QR code for its flyer.'}
        </p>
      )}
      {problems.map(([a, problem]) => (
        <p className="hint warn" key={a.id}>
          {a.handle} {problem}.
        </p>
      ))}
      {cost > 0 && (
        <p className="hint">
          X will charge about ${cost.toFixed(3)} for this post
          {linked ? ', because it contains a link' : ''}.
        </p>
      )}
      <div className="row">
        <div className="grow">
          <label htmlFor="when">Schedule for, or ready by (leave empty to publish now)</label>
          <input
            id="when"
            type="datetime-local"
            value={when}
            onChange={(e) => setWhen(e.target.value)}
          />
        </div>
        <div className="grow">
          <label htmlFor="campaign">Campaign</label>
          <select id="campaign" value={campaign} onChange={(e) => setCampaign(e.target.value)}>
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
      </div>
      <div className="actions">
        <button className="primary" type="button" onClick={(e) => guard(e.currentTarget, send(false))}>
          {when ? 'Schedule' : 'Publish now'}
        </button>
        <button type="button" onClick={(e) => guard(e.currentTarget, send(true))}>
          {trimmed || !brief.trim() ? 'Save draft' : 'Plan for later'}
        </button>
        {!already && (
          <button
            type="button"
            title="You already posted it yourself: record its link. Nothing is sent."
            onClick={() => setAlready(true)}
          >
            Already posted
          </button>
        )}
        <span className={'count' + (length > limit ? ' over' : '')}>
          {Number.isFinite(limit) ? `${length} / ${limit}` : `${length}`}
        </span>
      </div>
      {already && (
        <>
          <Posted
            postId={editing?.id}
            fields={() => ({ text: trimmed, brief, campaign_id: campaign || null })}
            onCancel={() => setAlready(false)}
            onDone={finish}
          />
          <p className="hint">
            For a post you made on the network yourself. It is recorded as out on the account the
            link is on, at the time you give; nothing is sent, and any other accounts chosen above
            are left off.
          </p>
        </>
      )}
    </section>
  );
}

function Posts({ posts, reload }: { posts: Post[]; reload: () => Promise<void> }) {
  if (!posts.length) return <p className="empty">&gt; no posts on record.</p>;
  return (
    <table>
      <thead>
        <tr>
          <th>When</th>
          <th>Post</th>
          <th>Result</th>
          <th />
        </tr>
      </thead>
      <tbody>
        {posts.map((p) => (
          <tr key={p.id} className={p.status === 'archived' ? 'archived' : undefined}>
            <td className="when">
              {p.scheduled_at ? new Date(p.scheduled_at).toLocaleString() : 'No date yet'}
              <div className="hint">{(p.assignee || p.author).name}</div>
              <CampaignTag tag={p.campaign} />
            </td>
            <td className="text">
              {p.media && (
                <img className="thumb" src={`/api/media/${p.media.id}`} alt={p.media.alt} loading="lazy" />
              )}
              {p.text || <i>{p.brief}</i>}
              {p.text && p.brief && <div className="hint">{p.brief}</div>}
            </td>
            <td>
              {p.ready && <Badge status="ready" />}
              {(p.status === 'draft' || p.status === 'stub') && !p.targets.length && !p.ready && (
                <Badge status={p.status} />
              )}
              {p.targets.map((t) => (
                <TargetLine key={t.id} post={p} target={t} reload={reload} />
              ))}
            </td>
            <td className="acts">
              <Actions post={p} reload={reload} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function TargetLine({
  post,
  target: t,
  reload,
}: {
  post: Post;
  target: Target;
  reload: () => Promise<void>;
}) {
  const { guard } = useApp();
  return (
    <>
      <div className="target">
        <span className="handle">{t.handle}</span>
        {t.owner_id && <Owner ownerId={t.owner_id} />}
        <Badge status={['scheduled', 'draft', 'stub'].includes(post.status) ? post.status : t.status} />
        {t.by_hand && t.status === 'published' && <span className="badge plain">by hand</span>}
        {t.url && t.status === 'published' && (
          <a href={t.url} target="_blank" rel="noopener">
            View
          </a>
        )}
        {t.status === 'failed' && (
          <button
            className="small"
            type="button"
            onClick={(e) =>
              guard(e.currentTarget, async () => {
                await call('POST', `/api/targets/${t.id}/retry`);
                await reload();
              })
            }
          >
            Retry
          </button>
        )}
      </div>
      {t.error && <div className="err">{t.error}</div>}
    </>
  );
}

function Actions({ post: p, reload }: { post: Post; reload: () => Promise<void> }) {
  const { notify, guard } = useApp();
  const [armed, setArmed] = useState(false);

  const remove = async () => {
    await call('DELETE', `/api/posts/${p.id}`);
    await reload();
  };
  const sync = async () => {
    const r = await call<{ deleted: number; unknown: number }>('POST', `/api/posts/${p.id}/sync`);
    notify(
      r.deleted
        ? `Sync complete. ${r.deleted} deleted on the network; recorded here.`
        : r.unknown
          ? 'Sync incomplete. A network could not be reached.'
          : 'Sync complete. No change.',
    );
    await reload();
  };
  // Deleting removes the post from the networks, so it takes two presses.
  const del = async () => {
    if (!armed) {
      setArmed(true);
      setTimeout(() => setArmed(false), 5000);
      return;
    }
    await remove();
    notify(
      p.targets.some((t) => t.by_hand && t.status === 'published')
        ? 'Archived here and removed where the app could. A post made by hand must be taken down on its network.'
        : 'Removed from the networks. The post is archived here.',
    );
  };

  const button = (label: string, work: () => Promise<void>) => (
    <button className="small" type="button" onClick={(e) => guard(e.currentTarget, work)}>
      {label}
    </button>
  );

  if (p.status === 'scheduled' || p.status === 'draft' || p.status === 'stub')
    return (
      <>
        <Link className="button small" href={`/publish?post=${p.id}`}>
          {p.status === 'stub' ? 'Write' : 'Edit'}
        </Link>{' '}
        {button(p.status === 'scheduled' ? 'Cancel' : 'Remove', remove)}
      </>
    );
  if (p.status === 'published' || p.status === 'partial')
    return (
      <>
        {button('Sync', sync)}
        {button(armed ? 'Confirm: delete from networks' : 'Delete', del)}
      </>
    );
  // Waiting only for someone to post it by hand: it can still be given up.
  const waiting =
    p.targets.some((t) => t.status === 'manual') &&
    !p.targets.some((t) => IN_FLIGHT.has(t.status));
  if (p.status !== 'publishing' || waiting) return button('Remove', remove);
  return null;
}
