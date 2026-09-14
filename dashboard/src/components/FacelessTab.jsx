import { useState, useEffect, useRef } from 'react';
import { Sparkles, Loader2, Download, Volume2, Music, Film } from 'lucide-react';
import { getApiUrl } from '../config';
import { apiFetch } from '../lib/api';

const EXAMPLES = [
  'why the ocean is salty',
  '3 habits that quietly ruin your focus',
  'how the pyramids were actually built',
  'what happens to your body on no sleep',
];

export default function FacelessTab() {
  const [topic, setTopic] = useState('');
  const [beats, setBeats] = useState(5);
  const [voice, setVoice] = useState('amy');
  const [voices, setVoices] = useState(['amy', 'hfc_male']);
  const [music, setMusic] = useState(true);

  const [_jobId, setJobId] = useState(null);
  const [status, setStatus] = useState('idle'); // idle | processing | completed | failed
  const [logs, setLogs] = useState([]);
  const [result, setResult] = useState(null);
  const pollRef = useRef(null);

  useEffect(() => {
    apiFetch(getApiUrl('/api/faceless/voices'))
      .then((r) => r.json())
      .then((d) => { if (d.voices?.length) setVoices(d.voices); })
      .catch(() => {});
  }, []);

  useEffect(() => () => clearInterval(pollRef.current), []);

  const start = async () => {
    if (!topic.trim() || status === 'processing') return;
    setStatus('processing');
    setLogs([]);
    setResult(null);
    try {
      const res = await apiFetch(getApiUrl('/api/faceless/generate'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ topic: topic.trim(), beats, voice, music }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Failed to start');
      setJobId(data.job_id);
      poll(data.job_id);
    } catch (e) {
      setStatus('failed');
      setLogs((l) => [...l, String(e.message || e)]);
    }
  };

  const poll = (id) => {
    clearInterval(pollRef.current);
    pollRef.current = setInterval(async () => {
      try {
        const r = await apiFetch(getApiUrl(`/api/faceless/status/${id}`));
        const d = await r.json();
        setLogs(d.logs || []);
        if (d.status === 'completed') {
          setStatus('completed');
          setResult(d.result);
          clearInterval(pollRef.current);
        } else if (d.status === 'failed') {
          setStatus('failed');
          clearInterval(pollRef.current);
        }
      } catch { /* keep polling */ }
    }, 2500);
  };

  const busy = status === 'processing';

  return (
    <div className="max-w-2xl mx-auto py-8 px-4">
      <div className="text-center mb-8">
        <div className="text-xs tracking-widest text-neutral-500 mb-2">02 · FACELESS VIDEO</div>
        <h1 className="text-3xl font-serif mb-2">make a faceless short</h1>
        <p className="text-neutral-400 text-sm">
          A topic becomes a captioned vertical video — AI script, local voiceover, stock footage. No camera, no paid API.
        </p>
      </div>

      <label className="block text-sm mb-1 text-neutral-300">Topic</label>
      <textarea
        value={topic}
        onChange={(e) => setTopic(e.target.value)}
        rows={2}
        disabled={busy}
        placeholder="e.g. why cats purr"
        className="w-full rounded-lg bg-neutral-900 border border-neutral-700 px-3 py-2 text-sm mb-2 resize-none focus:outline-none focus:border-orange-500"
      />
      <div className="flex flex-wrap gap-2 mb-5">
        {EXAMPLES.map((ex) => (
          <button key={ex} onClick={() => setTopic(ex)} disabled={busy}
            className="text-xs px-2 py-1 rounded-full bg-neutral-800 text-neutral-400 hover:text-white">
            {ex}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-2 gap-4 mb-6">
        <div>
          <label className="block text-sm mb-1 text-neutral-300">Beats: {beats}</label>
          <input type="range" min={3} max={8} value={beats} disabled={busy}
            onChange={(e) => setBeats(Number(e.target.value))} className="w-full accent-orange-500" />
        </div>
        <div>
          <label className="block text-sm mb-1 text-neutral-300 flex items-center gap-1">
            <Volume2 size={14} /> Voice
          </label>
          <select value={voice} onChange={(e) => setVoice(e.target.value)} disabled={busy}
            className="w-full rounded-lg bg-neutral-900 border border-neutral-700 px-2 py-1.5 text-sm">
            {voices.map((v) => <option key={v} value={v}>{v}</option>)}
          </select>
        </div>
      </div>

      <label className="flex items-center gap-2 text-sm mb-6 text-neutral-300 cursor-pointer">
        <input type="checkbox" checked={music} disabled={busy}
          onChange={(e) => setMusic(e.target.checked)} className="accent-orange-500" />
        <Music size={14} /> Background music (if a track is in assets/music/)
      </label>

      <button onClick={start} disabled={busy || !topic.trim()}
        className="w-full flex items-center justify-center gap-2 rounded-lg bg-orange-500 hover:bg-orange-400 disabled:opacity-40 text-black font-medium py-2.5 mb-6">
        {busy ? <Loader2 size={16} className="animate-spin" /> : <Sparkles size={16} />}
        {busy ? 'Generating…' : 'Generate faceless short'}
      </button>

      {(busy || logs.length > 0) && status !== 'completed' && (
        <div className="rounded-lg bg-black border border-neutral-800 p-3 font-mono text-xs text-neutral-400 max-h-64 overflow-y-auto mb-6">
          {logs.map((l, i) => <div key={i}>{l}</div>)}
        </div>
      )}

      {status === 'failed' && (
        <div className="text-sm text-red-400 mb-4">Generation failed — see log above.</div>
      )}

      {status === 'completed' && result && (
        <div className="rounded-xl border border-neutral-800 overflow-hidden">
          <video src={getApiUrl(result.video_url)} controls className="w-full bg-black max-h-[70vh]" />
          <div className="p-4">
            <div className="font-medium mb-1">{result.title}</div>
            <div className="text-sm text-neutral-400 mb-3">
              Hook: “{result.hook}” · {result.duration}s · built in {result.elapsed}s
            </div>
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
