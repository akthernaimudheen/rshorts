import { useState } from 'react';
import { api } from './api';

export default function RankingReview({ job, onDone }) {
  const [rows, setRows] = useState(job.review.ranking);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const change = (index, key, value) => setRows(old => old.map((row, i) => i === index ? { ...row, [key]: value } : row));
  return <section className="upload-panel" aria-label="Review ranking moments"><h2>Review your countdown</h2>
    <p>{job.review.title} · Credits stay reserved until rendering finishes or you cancel.</p>
    <p>Watch each source to confirm the action finishes. Change both timestamps to replace the selected moment from that source.</p>
    {rows.map((row, index) => <fieldset key={row.source_index} className="ranking-moment"><legend>#{rows.length - index} {row.label}</legend>
      <a href={`${row.source_url}&t=${Math.floor(row.best_start)}s`} target="_blank" rel="noreferrer">Watch source from this moment ↗</a>
      <p>{row.one_liner}</p>
      <div className="creation-options"><label className="creation-field">Start (seconds)<input type="number" min="0" max={row.source_duration} step="0.1" value={row.best_start} onChange={e => change(index, 'best_start', Number(e.target.value))}/></label>
        <label className="creation-field">End (seconds)<input type="number" min={row.best_start + .1} max={row.source_duration} step="0.1" value={row.best_end} onChange={e => change(index, 'best_end', Number(e.target.value))}/></label></div>
      <button type="button" className="secondary-button" disabled={busy} onClick={() => change(index, 'best_end', Math.min(row.source_duration, row.best_end + 2))}>Extend ending +2s</button>{' '}
      <button type="button" className="secondary-button" disabled={busy || row.best_end - row.best_start <= 2} onClick={() => change(index, 'best_end', row.best_end - 2)}>Trim ending −2s</button>
      <p>{(row.best_end - row.best_start).toFixed(1)} seconds · Source {row.source_duration.toFixed(1)} seconds</p>
      {(row.warnings || []).map((warning, i) => <p key={i} className="creation-hint">{warning}</p>)}
    </fieldset>)}
    {error && <p role="alert">{error}</p>}
    <button className="primary-button" disabled={busy || rows.some(r => r.best_start < 0 || r.best_end <= r.best_start || r.best_end > r.source_duration || r.best_end - r.best_start > 90)} onClick={async () => {
      setBusy(true); setError('');
      try { await api.request(`/api/ranking/jobs/${job.id}/review`, { method: 'POST', body: { ranking: rows.map(({ source_index, best_start, best_end }) => ({ source_index, best_start, best_end })) } }); await onDone(); }
      catch (e) { setError(e.message); } finally { setBusy(false); }
    }}>{busy ? 'Saving…' : 'Approve moments and render'}</button>
  </section>;
}
