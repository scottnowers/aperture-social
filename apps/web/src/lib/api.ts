// What the browser uses to talk to the API, through this service's /api proxy.

export type Rules = {
  max_length: number;
  needs_image: boolean;
  image_types: string[];
  max_image_bytes: number;
  price?: { post: number; post_with_link: number };
  /** No connection exists: every account on it is posted to by hand. */
  by_hand_only?: boolean;
  /** Done in person: nothing goes online, so a post is recorded with no link. */
  no_link?: boolean;
};

export type Status = {
  version: string;
  /** What the API was built from. "unknown" outside an image build. */
  build?: { commit: string; built_at: string };
  user: string;
  platforms: string[];
  /** Networks an account can be added to for posting by hand. */
  manual_platforms: string[];
  /** The address other Claude clients connect to. Empty: not offered. */
  agents_url?: string;
  /** The hostname short links live on. Empty: not offered. */
  links_url?: string;
  networks: Record<string, Rules>;
  database:
    | { state: 'CONFIRMED'; database: string; user: string; version: string; schema: string }
    | { state: 'FAILED'; error: string };
};

/** The team's standing guidance for whoever writes its content. */
export type VoiceGuide = {
  text: string;
  updated_at: string | null;
  updated_by: Person | null;
};

/** The team's own mark for the middle of its QR codes. `svg` is null when there is none. */
export type QrMarkSetting = {
  svg: string | null;
  /** Its longer side as a share of the code's width. */
  size: number;
  pad: string;
  sizes: { smallest: number; largest: number };
};

/** A measured short link. A QR code is one of these, drawn. */
export type ShortLink = {
  id: string;
  slug: string;
  url: string;
  destination: string;
  label: string;
  channel: string;
  /** The one post it was made for, if any. */
  post_id: string | null;
  /** The ask of a partner it was made for, if any: its visits count as theirs. */
  ask_id: string | null;
  campaign: { id: string; name: string; color: string } | null;
  archived: boolean;
  created_at: string;
  clicks: number;
  visitors: number;
  last_7_days: number;
};
export type LinkDetail = ShortLink & {
  days: { day: string; clicks: number; visitors: number }[];
  referrers: { host: string; clicks: number }[];
  devices: Record<string, number>;
};

/** Another Claude asking to connect, waiting for a person to decide. */
export type AgentRequest = {
  id: string;
  client_name: string;
  /** Where the person is sent afterwards: a host, or "this computer". */
  returns_to: string;
  person: Person;
};

/** A connected agent. It acts as `person`. */
export type AgentConnection = {
  id: string;
  name: string;
  person: Person;
  may_schedule: boolean;
  created_at: string;
  last_used_at: string | null;
};

export type Account = {
  id: string;
  platform: string;
  handle: string;
  display_name: string;
  service_url: string;
  status: string;
  /** Posted to by hand: the app holds no credentials for it. */
  manual: boolean;
  /** Null: an official channel. Otherwise the person whose own account it is. */
  owner_id: string | null;
};

export type Person = {
  id: string;
  email: string;
  name: string;
  display_name: string;
  last_seen_at: string;
  /** The organisation's own identity: the official channels belong to it. */
  official?: boolean;
  me?: boolean;
  /** Every sign-in that is this person: their own first, then linked ones. */
  sign_ins?: { id: string; email: string; last_seen_at: string }[];
  /** Set on `me` when the current sign-in is a linked one. */
  signed_in_as?: string;
};

export type Target = {
  id: string;
  account_id: string;
  platform: string;
  handle: string;
  /** The server the account is on, where a network is many servers. */
  service_url: string;
  owner_id: string | null;
  /** On an account posted to by hand; status `manual` means it is waiting for that. */
  manual: boolean;
  /** Recorded from a link to a post a person made themselves: the app did not send it. */
  by_hand: boolean;
  status: string;
  url: string | null;
  error: string | null;
};

export type Tag = { id: string; name: string; color: string };

export type Post = {
  id: string;
  /** Empty on a stub: a post planned but not written yet. */
  text: string;
  /** What the post is for, in a line. */
  brief: string;
  status: string;
  /** A draft its person has marked ready to schedule. */
  ready: boolean;
  /** Out, and its person has looked at how it did. */
  reviewed: boolean;
  /** Who is responsible for it; its author when nobody is assigned. */
  assignee: Person | null;
  scheduled_at: string | null;
  campaign: Tag | null;
  author: Person;
  media: { id: string; alt: string } | null;
  /** Measured links made for this post: the QR code on its flyer, say. */
  links: { id: string; slug: string; label: string; destination: string }[];
  targets: Target[];
};

export type Counts = {
  items_open: number;
  items_done: number;
  posts_planned: number;
  posts_published: number;
  /** Asks of partners not yet answered or done. */
  asks_open: number;
  /** Links recorded to what partners posted. */
  partner_posts: number;
};

export type PartnerChannel = { id: string; platform: string; handle: string; service_url: string };

/** Someone outside the team who is asked to pass a campaign on. */
export type Partner = {
  id: string;
  name: string;
  /** The tag their measured links carry. Never changes. */
  slug: string;
  notes: string;
  archived: boolean;
  channels: PartnerChannel[];
  counts?: { asks_open: number; asks_done: number; posts: number };
};

/** What a partner posted: the link to it on their channel. */
export type Engagement = { id: string; platform: string; url: string; handle: string; created_at: string };

/** Something asked of a partner in a campaign. Done once a link to their post is recorded. */
export type Ask = {
  id: string;
  kind: string;
  note: string;
  status: 'to_ask' | 'asked' | 'agreed' | 'done' | 'declined';
  due_on: string | null;
  campaign: Tag;
  partner: Partner;
  /** The post of ours it is about, if it is about one. */
  post: { id: string; text: string; status: string } | null;
  owner: Person | null;
  engagements: Engagement[];
  /** Measured links made for this partner in this campaign. */
  links: ShortLink[];
  asked_at: string | null;
  done_at: string | null;
  created_at: string;
};

export type PartnerDetail = Partner & { asks: Ask[] };

export const ASK_KINDS: Record<string, string> = {
  repost: 'Repost',
  quote: 'Quote post',
  shoutout: 'Shoutout',
  own_post: 'Their own post',
  other: 'Something else',
};

export type Campaign = Tag & {
  slug: string;
  status: string;
  starts_on: string | null;
  ends_on: string | null;
  owner: Person | null;
  brief: string;
  counts?: Counts;
};

export type Item = {
  id: string;
  kind: 'task' | 'event';
  title: string;
  notes: string;
  status: string;
  campaign: Tag | null;
  assignee: Person | null;
  starts_at: string | null;
  ends_at: string | null;
  place: string;
  post_id: string | null;
  completed_at: string | null;
  completed_via: string | null;
};

export type Comment = {
  id: string;
  subject_type: string;
  subject_id: string;
  author: Person;
  body: string;
  mentions: string[];
  created_at: string;
};

export type Activity = {
  id: string;
  actor: Person | null;
  subject_type: string;
  subject_id: string;
  action: string;
  summary: string;
  /** The sign-in used, when it was a linked one. */
  via: string | null;
  created_at: string;
};

export type CalendarData = { posts: Post[]; items: Item[]; campaigns: Campaign[] };

export const STATUS_LABEL: Record<string, string> = {
  idea: 'Idea',
  todo: 'To do',
  doing: 'Doing',
  done: 'Done',
  cancelled: 'Cancelled',
};

/** How each network is named and marked. Its colour is the CSS class of the same key. */
export const NETWORKS: Record<string, { name: string; mark: string }> = {
  x: { name: 'X', mark: 'X' },
  bluesky: { name: 'Bluesky', mark: 'BS' },
  mastodon: { name: 'Mastodon', mark: 'MA' },
  instagram: { name: 'Instagram', mark: 'IG' },
  facebook: { name: 'Facebook', mark: 'FB' },
  tiktok: { name: 'TikTok', mark: 'TT' },
  youtube: { name: 'YouTube', mark: 'YT' },
  reddit: { name: 'Reddit', mark: 'RD' },
  mobilizon: { name: 'Mobilizon', mark: 'MZ' },
  inperson: { name: 'In person', mark: 'IRL' },
};
export const networkName = (platform: string): string => NETWORKS[platform]?.name || platform;

/** The networks a partner can have a channel on: everything that is online. */
export const PARTNER_NETWORKS = Object.keys(NETWORKS).filter((n) => n !== 'inperson');
/** Networks that are many servers, so a channel names its own. */
export const MANY_SERVERS = ['mastodon', 'mobilizon'];

/** A channel's own page on its network: where the team messages a partner. */
export function profileLink(platform: string, handle: string, serviceUrl: string): string {
  const name = encodeURIComponent(handle.replace(/^(@|u\/)/, '').split('@')[0]);
  if (MANY_SERVERS.includes(platform))
    return serviceUrl.startsWith('https://') ? `${serviceUrl}/@${name}` : '#';
  if (platform === 'bluesky') return `https://bsky.app/profile/${name}`;
  if (platform === 'x') return `https://x.com/${name}`;
  if (platform === 'instagram') return `https://www.instagram.com/${name}`;
  if (platform === 'tiktok') return `https://www.tiktok.com/@${name}`;
  if (platform === 'youtube') return `https://www.youtube.com/@${name}`;
  if (platform === 'reddit') return `https://www.reddit.com/user/${name}`;
  return `https://www.facebook.com/${name}`;
}

/** Where a person posts by hand. Only X takes the words in the link. */
export function composeLink(platform: string, text: string, serviceUrl = ''): string {
  if (platform === 'reddit') return 'https://www.reddit.com/submit';
  // Many servers: the account's own. Only ever an https address the API built.
  if (platform === 'mobilizon' && serviceUrl.startsWith('https://')) return serviceUrl;
  if (platform === 'x') return `https://x.com/intent/post?text=${encodeURIComponent(text)}`;
  if (platform === 'instagram') return 'https://www.instagram.com/';
  if (platform === 'tiktok') return 'https://www.tiktok.com/upload';
  if (platform === 'youtube') return 'https://studio.youtube.com/';
  return 'https://www.facebook.com/';
}

// The API refuses changes without this header; another site cannot send it.
const GUARD = { 'X-Requested-With': 'aperture-social' };

async function answer<T>(res: Response, what: string): Promise<T> {
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = (data as { detail?: unknown }).detail;
    throw new Error(
      typeof d === 'string'
        ? d
        : Array.isArray(d)
          ? d.map((x: { msg: string }) => x.msg).join('; ')
          : `${what} failed (${res.status})`,
    );
  }
  return data as T;
}

export async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: { ...GUARD, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  return answer<T>(res, 'Request');
}

export async function upload(file: File): Promise<{ id: string }> {
  const res = await fetch('/api/media', {
    method: 'POST',
    headers: { ...GUARD, 'Content-Type': file.type || 'application/octet-stream' },
    body: file,
  });
  return answer(res, 'Upload');
}

/** Hands a file made in the page to the browser to save. */
export function saveAs(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** A QR code's SVG, as the API draws it: with the team's mark if it has one. */
export async function qrSvg(svgPath: string): Promise<string> {
  const res = await fetch(svgPath);
  if (!res.ok) throw new Error('Could not draw the QR code');
  return res.text();
}

/**
 * A QR code as a PNG, made here from its SVG so it carries the team's mark:
 * the API's own PNG is always plain.
 */
export async function qrPng(svg: string): Promise<Blob> {
  const source = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml' }));
  try {
    const image = new Image();
    await new Promise<void>((done, failed) => {
      image.onload = () => done();
      image.onerror = () => failed(new Error('Could not draw the QR code'));
      image.src = source;
    });
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 1200;
    const pen = canvas.getContext('2d')!;
    pen.fillStyle = '#fff';
    pen.fillRect(0, 0, 1200, 1200);
    pen.imageSmoothingEnabled = false;
    pen.drawImage(image, 0, 0, 1200, 1200);
    return await new Promise<Blob>((done, failed) =>
      canvas.toBlob((made) => (made ? done(made) : failed(new Error('Could not draw the QR code'))), 'image/png'),
    );
  } finally {
    URL.revokeObjectURL(source);
  }
}

export async function downloadQrPng(svgPath: string, name: string): Promise<void> {
  saveAs(await qrPng(await qrSvg(svgPath)), name);
}

const LINK = /https?:\/\/\S+/g;

/** Length as X counts it: a link is 23, and emoji and CJK characters count double. */
function xLength(text: string): number {
  const links = text.match(LINK) || [];
  let n = links.length * 23;
  for (const ch of text.replace(LINK, '')) {
    const c = ch.codePointAt(0)!;
    n +=
      c <= 4351 || (c >= 8192 && c <= 8205) || (c >= 8208 && c <= 8223) || (c >= 8242 && c <= 8247)
        ? 1
        : 2;
  }
  return n;
}

export const lengthFor = (platform: string, text: string): number =>
  platform === 'x' ? xLength(text) : [...text].length;

export const hasLink = (text: string): boolean => /https?:\/\/\S+/.test(text);

const TYPE_NAMES: Record<string, string> = { 'image/jpeg': 'JPEG', 'image/png': 'PNG' };

/** Why a network would refuse the image, in the API's own terms. */
export function imageProblem(rules: Rules, file: File | null): string | null {
  if (!file) return rules.needs_image ? 'needs an image' : null;
  if (!rules.image_types.length) return 'cannot take images yet';
  if (!rules.image_types.includes(file.type))
    return `needs a ${rules.image_types.map((t) => TYPE_NAMES[t]).join(' or ')} image`;
  if (file.size > rules.max_image_bytes)
    return `takes images up to ${rules.max_image_bytes / 1e6} MB`;
  return null;
}

// --- dates: the API speaks UTC instants, people plan in their own time zone ---

const pad = (n: number) => String(n).padStart(2, '0');

/** The local calendar day of a date, as YYYY-MM-DD. */
export const dayKey = (d: Date): string =>
  `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

/** An instant as the value of a datetime-local input, and back. */
export const toLocalInput = (iso: string | null): string => {
  if (!iso) return '';
  const d = new Date(iso);
  return `${dayKey(d)}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
};
export const fromLocalInput = (value: string): string | null =>
  value ? new Date(value).toISOString() : null;

export const addDays = (d: Date, n: number): Date => {
  const out = new Date(d);
  out.setDate(out.getDate() + n);
  return out;
};

/** The same time of day on another local day (YYYY-MM-DD); 9:00 if it had none. */
export function onDay(iso: string | null, day: string): string {
  const [y, m, d] = day.split('-').map(Number);
  const from = iso ? new Date(iso) : null;
  return new Date(y, m - 1, d, from ? from.getHours() : 9, from ? from.getMinutes() : 0).toISOString();
}

export const timeOf = (iso: string): string =>
  new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
