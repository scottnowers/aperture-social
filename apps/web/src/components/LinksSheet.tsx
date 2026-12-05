'use client';

import { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { downloadQrPng, NETWORKS, networkName, type ShortLink } from '@/lib/api';
import { useApp } from './Shell';

/**
 * Chosen links laid out with their QR codes, to look over, print or save as
 * a PDF, and hand to a designer or a partner. It sits directly under <body>
 * so that printing can leave the rest of the page out.
 */
export function LinksSheet({ links, onClose }: { links: ShortLink[]; onClose: () => void }) {
  const { guard } = useApp();
  const print = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    print.current?.focus();
    const key = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    document.addEventListener('keydown', key);
    return () => {
      document.removeEventListener('keydown', key);
      before?.focus();
    };
  }, [onClose]);

  return createPortal(
    <div className="handoff" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="sheet" role="dialog" aria-modal="true" aria-labelledby="handoff-title">
        <div className="bar">
          <h2 id="handoff-title">Links and QR codes</h2>
          <span className="meta">
            {links.length === 1 ? '1 link' : `${links.length} links`}, {new Date().toLocaleDateString(undefined, { dateStyle: 'long' })}
          </span>
          <span className="push noprint">
            <button ref={print} className="primary" type="button" onClick={() => window.print()}>
              Print or save as PDF
            </button>{' '}
            <button type="button" onClick={onClose}>
              Close
            </button>
          </span>
        </div>
        <div className="codes">
          {links.map((l) => (
            <div className="code" key={l.id}>
              <img src={`/api/links/${l.id}/qr`} alt={`QR code for ${l.url}`} width={160} height={160} />
              <div>
                <b>{l.label || l.slug}</b>
                <div className="handle">{l.url.replace(/^https?:\/\//, '')}</div>
                <div className="meta leads">leads to {l.destination.replace(/^https:\/\//, '')}</div>
                {(l.channel || l.campaign) && (
                  <div className="meta">
                    {[l.channel && (NETWORKS[l.channel] ? networkName(l.channel) : l.channel), l.campaign?.name]
                      .filter(Boolean)
                      .join(' · ')}
                  </div>
                )}
                <div className="noprint files">
                  <a className="button small" href={`/api/links/${l.id}/qr`} download={`${l.slug}.svg`}>
                    SVG
                  </a>{' '}
                  <button
                    className="small"
                    type="button"
                    onClick={(e) => guard(e.currentTarget, () => downloadQrPng(`/api/links/${l.id}/qr`, `${l.slug}.png`))}
                  >
                    PNG
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>,
    document.body,
  );
}
