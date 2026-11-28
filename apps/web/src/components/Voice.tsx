'use client';

import { useState } from 'react';
import { call, type VoiceGuide } from '@/lib/api';
import { useApp } from './Shell';

const LIMIT = 20000;

/**
 * The team's standing guidance for whoever writes its content. Every
 * connected agent is given it before it drafts anything.
 */
export function Voice({ initial }: { initial: VoiceGuide }) {
  const { guard, notify, status } = useApp();
  const [saved, setSaved] = useState(initial);
  const [text, setText] = useState(initial.text);
  const changed = text.trim() !== saved.text;

  const save = async () => {
    const next = await call<VoiceGuide>('PUT', '/api/voice', { text });
    setSaved(next);
    setText(next.text);
    notify('Voice saved.');
  };

  return (
    <section className="card wide">
      <div className="bar">
        <h2>Voice</h2>
        <span className="meta push">
          {saved.updated_at
            ? `last changed ${new Date(saved.updated_at).toLocaleDateString()}${saved.updated_by ? ` by ${saved.updated_by.name}` : ''}`
            : 'not written yet'}
        </span>
      </div>
      <label htmlFor="voice">How our content should sound, and what a writer needs to know</label>
      <textarea
        id="voice"
        rows={24}
        maxLength={LIMIT}
        value={text}
        placeholder={
          'Who we are and who we are talking to.\nThe tone we use, and the tone we avoid.\nWords and phrases we use; ones we never use.\nHashtags, links and calls to action.\nSubjects to handle with care, and who to ask.'
        }
        onChange={(e) => setText(e.target.value)}
      />
      <div className="row">
        <button
          className="primary"
          type="button"
          disabled={!changed}
          onClick={(e) => guard(e.currentTarget, save)}
        >
          Save
        </button>
        <span className="meta">
          {text.length.toLocaleString()} of {LIMIT.toLocaleString()} characters
        </span>
      </div>
      <p className="hint">
        Standing guidance for the whole team, in plain words. It applies to every campaign; a
        campaign’s own brief adds to it and wins where the two differ.
        {status?.agents_url
          ? ' A connected agent is given this before it writes or edits a post, so a change here applies from its next session.'
          : ''}{' '}
        Agents cannot change it.
      </p>
    </section>
  );
}
