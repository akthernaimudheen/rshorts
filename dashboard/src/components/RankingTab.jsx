import { useState, useEffect, useRef } from 'react';
import { Trophy, Loader2, Download, Plus, X, Volume2 } from 'lucide-react';
import { getApiUrl } from '../config';
import { apiFetch } from '../lib/api';

const CRITERIA = ['most surprising', 'funniest', 'most satisfying', 'best trick', 'most useful tip'];

export default function RankingTab() {
  const [urls, setUrls] = useState(['', '']);
  const [criterion, setCriterion] = useState('most surprising');
  const [voice, setVoice] = useState('amy');
  const [voices, setVoices] = useState(['amy', 'hfc_male']);
  const [music, setMusic] = useState(true);

  const [status, setStatus] = useState('idle');
  const [logs, setLogs] = useState([]);
  const [result, setResult] = useState(null);
  const pollRef = useRef(null);

  useEffect(() => {
    apiFetch(getApiUrl('/api/faceless/voices'))
      .then((r) => r.json()).then((d) => { if (d.voices?.length) setVoices(d.voices); })
      .catch(() => {});
    return () => clearInterval(pollRef.current);
  }, []);

  const setUrl = (i, v) => setUrls((u) => u.map((x, j) => (j === i ? v : x)));
  const addUrl = () => setUrls((u) => (u.length < 6 ? [...u, ''] : u));
  const rmUrl = (i) => setUrls((u) => (u.length > 2 ? u.filter((_, j) => j !== i) : u));

  const start = async () => {
    const clean = urls.map((u) => u.trim()).filter(Boolean);
    if (clean.length < 2 || status === 'processing') return;
    setStatus('processing'); setLogs([]); setResult(null);
    try {
      const res = await apiFetch(getApiUrl('/api/ranking/generate'), {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ urls: clean, criterion, voice, music }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Failed to start');
      poll(data.job_id);
    } catch (e) {
      setStatus('failed'); setLogs((l) => [...l, String(e.message || e)]);
    }
  };

  const poll = (id) => {
    clearInterval(pollRef.current);
    pollRef.current = setInterval(async () => {
      try {
        const r = await apiFetch(getApiUrl(`/api/ranking/status/${id}`));
        const d = await r.json();
        setLogs(d.logs || []);
        if (d.status === 'completed') { setStatus('completed'); setResult(d.result); clearInterval(pollRef.current); }
        else if (d.status === 'failed') { setStatus('failed'); clearInterval(pollRef.current); }
      } catch { /* keep polling */ }
    }, 3000);
  };

  const busy = status === 'processing';

  return (
    <div className="max-w-2xl mx-auto py-8 px-4">
      <div className="text-center mb-8">
        <div className="text-xs tracking-widest text-neutral-500 mb-2">04 · RANKING VIDEO</div>
        <h1 className="text-3xl font-serif mb-2">rank a set of clips</h1>
        <p className="text-neutral-400 text-sm">
          2–6 video URLs + a criterion → a #N-to-#1 countdown short with narration and captions.
        </p>
      </div>

      <label className="block text-sm mb-1 text-neutral-300">Source videos</label>
      <div className="space-y-2 mb-2">
        {urls.map((u, i) => (
          <div key={i} className="flex gap-2">
            <input value={u} onChange={(e) => setUrl(i, e.target.value)} disabled={busy}
              placeholder={`https://… clip ${i + 1}`}
              className="flex-1 rounded-lg bg-neutral-900 border border-neutral-700 px-3 py-2 text-sm focus:outline-none focus:border-orange-500" />
            {urls.length > 2 && (
              <button onClick={() => rmUrl(i)} disabled={busy} className="px-2 text-neutral-500 hover:text-white"><X size={16} /></button>
            )}
          </div>
        ))}
      </div>
      {urls.length < 6 && (
        <button onClick={addUrl} disabled={busy} className="text-xs text-neutral-400 hover:text-white flex items-center gap-1 mb-5">
          <Plus size={12} /> add another
        </button>
      )}

      <label className="block text-sm mb-1 text-neutral-300">Rank by</label>
      <input value={criterion} onChange={(e) => setCriterion(e.target.value)} disabled={busy}
        list="criteria" className="w-full rounded-lg bg-neutral-900 border border-neutral-700 px-3 py-2 text-sm mb-1" />
      <datalist id="criteria">{CRITERIA.map((c) => <option key={c} value={c} />)}</datalist>
      <div className="flex flex-wrap gap-2 mb-5">
        {CRITERIA.map((c) => (
          <button key={c} onClick={() => setCriterion(c)} disabled={busy}
            className="text-xs px-2 py-1 rounded-full bg-neutral-800 text-neutral-400 hover:text-white">{c}</button>
        ))}
      </div>

      <div className="flex items-center gap-6 mb-6">
        <label className="text-sm text-neutral-300 flex items-center gap-2">
          <Volume2 size={14} />
          <select value={voice} onChange={(e) => setVoice(e.target.value)} disabled={busy}
            className="rounded-lg bg-neutral-900 border border-neutral-700 px-2 py-1.5 text-sm">
            {voices.map((v) => <option key={v} value={v}>{v}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-2 text-sm text-neutral-300 cursor-pointer">
          <input type="checkbox" checked={music} disabled={busy}
            onChange={(e) => setMusic(e.target.checked)} className="accent-orange-500" /> Music
        </label>
      </div>

      <button onClick={start} disabled={busy || urls.filter((u) => u.trim()).length < 2}
        className="w-full flex items-center justify-center gap-2 rounded-lg bg-orange-500 hover:bg-orange-400 disabled:opacity-40 text-black font-medium py-2.5 mb-6">
        {busy ? <Loader2 size={16} className="animate-spin" /> : <Trophy size={16} />}
        {busy ? 'Building countdown…' : 'Generate ranking video'}
      </button>

      {(busy || logs.length > 0) && status !== 'completed' && (
        <div className="rounded-lg bg-black border border-neutral-800 p-3 font-mono text-xs text-neutral-400 max-h-64 overflow-y-auto mb-6">
          {logs.map((l, i) => <div key={i}>{l}</div>)}
        </div>
      )}
      {status === 'failed' && <div className="text-sm text-red-400 mb-4">Failed — see log above.</div>}

      {status === 'completed' && result && (
        <div className="rounded-xl border border-neutral-800 overflow-hidden">
          <video src={getApiUrl(result.video_url)} controls className="w-full bg-black max-h-[70vh]" />
          <div className="p-4">
            <div className="font-medium mb-1">{result.title}</div>
            <div className="text-sm text-neutral-400 mb-3">by “{result.criterion}” · {result.duration}s · built in {result.elapsed}s</div>
            <ol className="text-sm text-neutral-300 space-y-1 mb-3">
              {result.ranking?.map((r) => (
                <li key={r.rank}><span className="text-orange-400 font-semibold">#{r.rank}</span> {r.label} — <span className="text-neutral-500">{r.why}</span></li>
              ))}
            </ol>
            <a href={getApiUrl(result.video_url)} download
              className="inline-flex items-center gap-1.5 text-sm px-3 py-1.5 rounded-lg bg-neutral-800 hover:bg-neutral-700">
              <Download size={14} /> Download MP4
            </a>
          </div>
        </div>
      )}
    </div>
  );
}
