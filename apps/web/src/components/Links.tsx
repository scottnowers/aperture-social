'use client';

import { Fragment, useCallback, useEffect, useState } from 'react';
import { call, downloadQrPng, NETWORKS, networkName, qrPng, qrSvg, saveAs, type LinkDetail, type ShortLink } from '@/lib/api';
import { zip, type ZipEntry } from '@/lib/zip';
import { CampaignTag, Icon, Net, useApp } from './Shell';

const CHANNELS = [...Object.keys(NETWORKS), 'print', 'email', 'other'];
const channelName = (c: string) => (NETWORKS[c] ? networkName(c) : c);

/** One CSV cell. A spreadsheet runs a cell that starts like a formula, so those are quoted off. */
const cell = (value: string) => `"${(/^[=+\-@\t\r]/.test(value) ? `'${value}` : value).replace(/"/g, '""')}"`;

/**
 * Measured short links: an address on the install's own domain that counts
 * who follows it, and the same address drawn as a QR code.
 */
export function Links({ campaignId, postId }: { campaignId?: string; postId?: string }) {
  const { status, guard, notify, campaigns } = useApp();
  const [links, setLinks] = useState<ShortLink[] | null>(null);
  const [open, setOpen] = useState<LinkDetail | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [form, setForm] = useState({ destination: '', label: '', campaign: campaignId || '', channel: '', slug: '' });
  const host = (status?.links_url || '').replace(/^https?:\/\//, '');
  const scoped = !!(campaignId || postId);

  const reload = useCallback(async () => {
    const only = postId ? `?post_id=${postId}` : campaignId ? `?campaign_id=${campaignId}` : '';
    setLinks(await call<ShortLink[]>('GET', `/api/links${only}`));
  }, [campaignId, postId]);
  useEffect(() => {
    if (host) reload().catch(() => {});
  }, [host, reload]);

  if (!host)
    return (
      <section className="card wide">
        <h2>{postId ? 'Links and QR codes for this post' : 'Links'}</h2>
        <p className="empty">&gt; this install has no hostname for short links yet.</p>
        <p className="hint">An operator switches it on by giving the install a links hostname.</p>
      </section>
    );

  const create = async () => {
    const made = await call<ShortLink>('POST', '/api/links', {
      destination: form.destination,
      label: form.label,
      // Made for a post, it takes that post's campaign and is in person if the post is.
      ...(postId ? { post_id: postId } : { campaign_id: form.campaign || null }),
      channel: form.channel || null,
      slug: form.slug || null,
    });
    setForm({ ...form, destination: '', label: '', slug: '' });
    await reload();
    notify(`Link made: ${made.url}`);
  };
  const copy = (l: ShortLink) => async () => {
    await navigator.clipboard.writeText(l.url);
    notify('Address copied.');
  };
  const archive = (l: ShortLink) => async () => {
    await call('PATCH', `/api/links/${l.id}`, { archived: true });
    setOpen(null);
    await reload();
    notify(`${l.url} no longer works. Its name is not reused.`);
  };
  const toggle = (l: ShortLink) => async () =>
    setOpen(open?.id === l.id ? null : await call<LinkDetail>('GET', `/api/links/${l.id}`));

  // Only links still on the list count, so one archived since it was ticked is not exported.
  const chosen = (links || []).filter((l) => picked.has(l.id));
  const pick = (id: string, on: boolean) => {
    const next = new Set(picked);
    if (on) next.add(id);
    else next.delete(id);
    setPicked(next);
  };
  /** One zip to hand to a designer or a partner: the addresses as a sheet, and each code as SVG and PNG. */
  const exportChosen = async () => {
    const rows = [['What it is for', 'Short link', 'Leads to', 'Used on', 'Campaign', 'QR for print', 'QR for screens']];
    const files: ZipEntry[] = [];
    for (const l of chosen) {
      const svg = await qrSvg(`/api/links/${l.id}/qr`);
      files.push({ name: `qr/${l.slug}.svg`, data: svg });
      files.push({ name: `qr/${l.slug}.png`, data: new Uint8Array(await (await qrPng(svg)).arrayBuffer()) });
      rows.push([
        l.label || l.slug,
        l.url,
        l.destination,
        l.channel ? channelName(l.channel) : '',
        l.campaign?.name || '',
        `qr/${l.slug}.svg`,
        `qr/${l.slug}.png`,
      ]);
    }
    // The mark at the start tells a spreadsheet the sheet is UTF-8.
    const sheet = '\ufeff' + rows.map((r) => r.map(cell).join(',')).join('\r\n') + '\r\n';
    saveAs(zip([{ name: 'links.csv', data: sheet }, ...files]), `links-${new Date().toISOString().slice(0, 10)}.zip`);
    notify(`${chosen.length === 1 ? '1 link' : `${chosen.length} links`} exported with ${chosen.length === 1 ? 'its QR code' : 'their QR codes'}.`);
  };

  return (
    <section className="card wide">
      <div className="bar">
        <h2>{postId ? 'Links and QR codes for this post' : 'Links'}</h2>
        <span className="meta">
          {postId
            ? 'what goes on the flyer or poster: scans are counted against this post'
            : `short addresses on ${host} that count who follows them`}
        </span>
      </div>
      <div className="linkform">
        <div className="grow2">
          <label htmlFor="link-destination">Where it leads</label>
          <input
            id="link-destination"
            type="url"
            placeholder="https://"
            autoComplete="off"
            value={form.destination}
            onChange={(e) => setForm({ ...form, destination: e.target.value })}
          />
        </div>
        <div className="grow2">
          <label htmlFor="link-label">What it is for</label>
          <input
            id="link-label"
            maxLength={200}
            placeholder={postId ? 'Flyer QR, library run' : 'Poster, Eastgate clinic'}
            autoComplete="off"
            value={form.label}
            onChange={(e) => setForm({ ...form, label: e.target.value })}
          />
        </div>
        {!campaignId && !postId && (
          <div>
            <label htmlFor="link-campaign">Campaign</label>
            <select id="link-campaign" value={form.campaign} onChange={(e) => setForm({ ...form, campaign: e.target.value })}>
              <option value="">None</option>
              {campaigns.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </div>
        )}
        <div hidden={!!postId}>
          <label htmlFor="link-channel">Used on</label>
          <select id="link-channel" value={form.channel} onChange={(e) => setForm({ ...form, channel: e.target.value })}>
            <option value="">Not said</option>
            {CHANNELS.map((c) => (
              <option key={c} value={c}>
                {channelName(c)}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="link-slug">Name in the address (optional)</label>
          <input
            id="link-slug"
            maxLength={63}
            placeholder="generated if left empty"
            autoComplete="off"
            value={form.slug}
            onChange={(e) => setForm({ ...form, slug: e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, '') })}
          />
        </div>
        <button className="primary" type="button" onClick={(e) => guard(e.currentTarget, create)}>
          Make link
        </button>
      </div>
      <p className="hint">
        Make one link for each place it will appear (one a network, one a printed item), so their
        numbers can be told apart. An address is public, and once made it is never changed or reused;
        where it leads can be changed at any time, even after it is printed.
        {form.slug && ` This one will be ${host}/${form.slug}.`}
      </p>

      {links && !links.length && <p className="empty">&gt; no links yet.</p>}
      {links && links.length > 0 && (
        <div className="row export">
          <button
            className="small"
            type="button"
            disabled={!chosen.length}
            onClick={(e) => guard(e.currentTarget, exportChosen)}
          >
            <Icon name="download" /> {chosen.length ? `Export ${chosen.length} selected` : 'Export selected'}
          </button>
          <span className="meta">
            tick links to hand them over as one zip: a sheet of the addresses, and each QR code as SVG and PNG
          </span>
        </div>
      )}
      {links && links.length > 0 && (
        <div className="scroll">
          <table className="links">
            <thead>
              <tr>
                <th className="tick">
                  <input
                    type="checkbox"
                    aria-label="Select every link"
                    checked={chosen.length === links.length}
                    ref={(box) => {
                      if (box) box.indeterminate = chosen.length > 0 && chosen.length < links.length;
                    }}
                    onChange={(e) => setPicked(new Set(e.target.checked ? links.map((l) => l.id) : []))}
                  />
                </th>
                <th>Link</th>
                <th>Leads to</th>
                <th>Used on</th>
                {!scoped && <th>Campaign</th>}
                <th className="num">Clicks</th>
                <th className="num">Visitors</th>
                <th className="num">7 days</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {links.map((l) => (
                <Fragment key={l.id}>
                  <tr>
                    <td className="tick">
                      <input
                        type="checkbox"
                        aria-label={`Select ${l.label || l.slug}`}
                        checked={picked.has(l.id)}
                        onChange={(e) => pick(l.id, e.target.checked)}
                      />
                    </td>
                    <td>
                      <b>{l.label || l.slug}</b>
                      <div className="handle">{l.url.replace(/^https?:\/\//, '')}</div>
                    </td>
                    <td className="clip">
                      <a href={l.destination} target="_blank" rel="noopener">
                        {l.destination.replace(/^https:\/\//, '')}
                      </a>
                    </td>
                    <td>{l.channel ? NETWORKS[l.channel] ? <Net platform={l.channel} /> : <span className="badge plain">{l.channel}</span> : ''}</td>
                    {!scoped && (
                      <td>
                        <CampaignTag tag={l.campaign} />
                      </td>
                    )}
                    <td className="num">{l.clicks.toLocaleString()}</td>
                    <td className="num">{l.visitors.toLocaleString()}</td>
                    <td className="num">{l.last_7_days.toLocaleString()}</td>
                    <td className="acts">
                      <button className="small" type="button" onClick={(e) => guard(e.currentTarget, copy(l))}>
                        Copy
                      </button>{' '}
                      <button className="small" type="button" aria-expanded={open?.id === l.id} onClick={(e) => guard(e.currentTarget, toggle(l))}>
                        <Icon name="qr_code_2" /> QR and detail
                      </button>
                    </td>
                  </tr>
                  {open?.id === l.id && (
                    <tr className="detail">
                      <td colSpan={scoped ? 8 : 9}>
                        <div className="linkdetail">
                          <div className="qr">
                            {/* The code is drawn by the API; this is the same file the buttons download. */}
                            <img src={`/api/links/${l.id}/qr`} alt={`QR code for ${l.url}`} width={148} height={148} />
                            <div>
                              <a className="button small" href={`/api/links/${l.id}/qr`} download={`${l.slug}.svg`}>
                                SVG for print
                              </a>{' '}
                              <button
                                className="small"
                                type="button"
                                onClick={(e) => guard(e.currentTarget, () => downloadQrPng(`/api/links/${l.id}/qr`, `${l.slug}.png`))}
                              >
                                PNG for screens
                              </button>
                            </div>
                          </div>
                          <div>
                            <div className="label">Last 30 days</div>
                            {open.days.length ? (
                              <table className="mini">
                                <tbody>
                                  {open.days.slice(-10).map((d) => (
                                    <tr key={d.day}>
                                      <td className="handle">{d.day}</td>
                                      <td className="num">{d.clicks} clicks</td>
                                      <td className="num">{d.visitors} visitors</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            ) : (
                              <p className="empty">&gt; not followed yet.</p>
                            )}
                          </div>
                          <div>
                            <div className="label">Came from</div>
                            {open.referrers.map((r) => (
                              <div className="line" key={r.host}>
                                <span className="handle">{r.host}</span> <span className="meta">{r.clicks}</span>
                              </div>
                            ))}
                            <div className="label">On</div>
                            {Object.entries(open.devices).map(([d, n]) => (
                              <div className="line" key={d}>
                                <span className="handle">{d}</span> <span className="meta">{n}</span>
                              </div>
                            ))}
                            <button className="small" type="button" onClick={(e) => guard(e.currentTarget, archive(l))}>
                              Stop this link working
                            </button>
                          </div>
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="hint">
        Clicks leave out link-preview fetches and other programs. A visitor is counted once a day;
        no cookie is set and no address is stored. Single clicks are kept 30 days, then only daily
        totals. Scanning a QR code counts as a click on its link.
      </p>
    </section>
  );
}
