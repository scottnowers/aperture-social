'use client';

import { useEffect, useState } from 'react';
import { call, type QrMarkSetting } from '@/lib/api';
import { useApp } from './Shell';

/**
 * The team's own mark for the middle of its QR codes: one SVG of plain
 * shapes, drawn on every code made from then on.
 */
export function QrMark() {
  const { guard, notify, status } = useApp();
  const [saved, setSaved] = useState<QrMarkSetting | null>(null);
  const [file, setFile] = useState<{ name: string; svg: string } | null>(null);
  const [size, setSize] = useState(0.24);
  const [pad, setPad] = useState('round');
  // Changed on every save so the preview is drawn again.
  const [drawn, setDrawn] = useState(0);
  const [problem, setProblem] = useState('');

  useEffect(() => {
    call<QrMarkSetting>('GET', '/api/qr-mark')
      .then((m) => {
        setSaved(m);
        setSize(m.size);
        setPad(m.pad);
      })
      .catch(() => {});
  }, []);

  if (!status?.links_url || !saved) return null;
  const has = !!saved.svg;
  const changed = !!file || (has && (size !== saved.size || pad !== saved.pad));

  const took = (m: QrMarkSetting) => {
    setSaved(m);
    setFile(null);
    setDrawn(Date.now());
  };
  const save = async () => {
    setProblem('');
    try {
      took(await call<QrMarkSetting>('PUT', '/api/qr-mark', { ...(file ? { svg: file.svg } : {}), size, pad }));
    } catch (e) {
      // Said beside the form: it is what to change in the file.
      return setProblem(e instanceof Error ? e.message : String(e));
    }
    notify('Mark saved. Codes drawn from now on carry it.');
  };
  const remove = async () => {
    took(await call<QrMarkSetting>('DELETE', '/api/qr-mark'));
    notify('Mark removed. Codes are plain again.');
  };

  return (
    <section className="card wide">
      <div className="bar">
        <h2>Mark on QR codes</h2>
        <span className="meta push">{has ? 'on every code' : 'none: codes are plain'}</span>
      </div>
      <div className="linkdetail">
        <div className="qr">
          <img src={`/api/qr-mark/preview?v=${drawn}`} alt="How the team’s QR codes look now" width={180} height={180} />
        </div>
        <div className="qrmark">
          <label htmlFor="qrmark-file">{has ? 'Replace the mark (SVG file)' : 'The mark (SVG file)'}</label>
          <input
            id="qrmark-file"
            type="file"
            accept=".svg,image/svg+xml"
            onChange={async (e) => {
              const picked = e.target.files?.[0];
              setProblem('');
              setFile(picked ? { name: picked.name, svg: await picked.text() } : null);
            }}
          />
          <label htmlFor="qrmark-size">Size: {Math.round(size * 100)}% of the code’s width</label>
          <input
            id="qrmark-size"
            type="range"
            min={saved.sizes.smallest * 100}
            max={saved.sizes.largest * 100}
            step={1}
            value={Math.round(size * 100)}
            onChange={(e) => setSize(Number(e.target.value) / 100)}
          />
          <label htmlFor="qrmark-pad">White around it</label>
          <select id="qrmark-pad" value={pad} onChange={(e) => setPad(e.target.value)}>
            <option value="round">Round</option>
            <option value="square">Square</option>
          </select>
          <div className="row">
            <button
              className="primary"
              type="button"
              disabled={!changed}
              onClick={(e) => guard(e.currentTarget, save)}
            >
              Save
            </button>
            {has && (
              <button type="button" onClick={(e) => guard(e.currentTarget, remove)}>
                Remove the mark
              </button>
            )}
          </div>
          {problem && (
            <p className="hint warn" role="alert">
              {problem}
            </p>
          )}
        </div>
      </div>
      <p className="hint">
        One mark for the whole team, in the middle of every QR code drawn from now on. Codes already
        printed keep working and do not change. Use a simple black-and-white shape: only plain
        shapes are kept, so turn text into outlines first. A code with a mark is denser than a plain
        one: print it at least 3 cm (1.25 in) wide, keep the white margin, and scan a printed copy
        with two different phones before a print run.
      </p>
    </section>
  );
}
