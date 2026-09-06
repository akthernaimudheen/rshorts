import { useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, Mic, ShieldCheck } from 'lucide-react';
import { Button } from './UIControls';

export default function CreationPanel({ kind, capability, entitlements, activeJobs, busy, onCreate, onBack }) {
  const faceless = kind === 'faceless';
  const [topic, setTopic] = useState('');
  const [beats, setBeats] = useState(5);
  const [links, setLinks] = useState('');
  const [criterion, setCriterion] = useState('Most surprising');
  const [narrate, setNarrate] = useState(false);
  const [voice, setVoice] = useState('');
  const [acknowledged, setAcknowledged] = useState(false);
  const attempt = useRef(null);
  const narration = faceless ? capability : capability?.narration;
  const voices = narration?.voices || [];
  const chosen = voice || narration?.defaultVoice || 'amy';
  const selected = voices.find((item) => item.id === chosen);
  const usesVoice = faceless || narrate;
  const deepgram = faceless && capability?.premiumNarrationIncluded;
  const urls = links.split('\n').map((url) => url.trim()).filter(Boolean);
  const cost = faceless ? beats * (capability?.creditsPerBeat || 1)
    : urls.length * (capability?.creditsPerSource || 2);
  const concurrentLimit = activeJobs >= (entitlements?.maxConcurrentJobs || 1);
  const insufficient = cost > (entitlements?.creditsRemaining || 0);
  const ready = capability?.available && (!usesVoice || deepgram || selected?.available);
  const valid = faceless ? topic.trim().length > 0 : urls.length >= 2 && urls.length <= 6 && criterion.trim();

  const submit = async (event) => {
    event.preventDefault();
    if (!ready || !valid || !acknowledged || busy || concurrentLimit || insufficient) return;
    const body = faceless ? { topic, beats, voice: chosen }
      : { urls, criterion, narrate, voice: chosen };
    const signature = JSON.stringify(body);
    if (attempt.current?.signature !== signature) {
      attempt.current = { signature, key: crypto.randomUUID() };
    }
    const done = await onCreate(kind, { ...body, idempotency_key: attempt.current.key });
    if (done) attempt.current = null;
  };

  return (
    <section className="creation-workspace" aria-labelledby="creation-title">
      <button className="text-button" type="button" onClick={onBack}><ArrowLeft size={15} /> All tools</button>
      <div className="studio-grid">
        <form className="upload-panel creation-form" onSubmit={submit}>
          <div className="panel-heading">
            <div>
              <h2 id="creation-title">{faceless ? 'Describe your video' : 'Choose your sources'}</h2>
              <p className="panel-description">{faceless ? 'A clear, specific topic works best.' : 'Choose videos you have permission to use.'}</p>
            </div>
            <Mic size={20} />
          </div>
          {!capability && <p role="status">Checking tool availability…</p>}
          {capability && !capability.available && (
            <p className="notice notice--error" role="status">
              {faceless && capability.reason === 'voice' ? selected?.reason || 'Narration is not available.'
                : 'The script provider is not configured. Ask the studio owner to connect it.'}
            </p>
          )}
          {faceless ? (
            <label className="creation-field">
              <span>What is your short about?</span>
              <textarea value={topic} onChange={(event) => setTopic(event.target.value)} maxLength={300}
                placeholder="Why the sky changes colour at sunset" rows={4} required disabled={busy} />
              {topic.length > 260 && <small>{300 - topic.length} characters remaining</small>}
            </label>
          ) : (
            <>
              <label className="creation-field">
                <span>YouTube sources</span>
                <textarea value={links} onChange={(event) => setLinks(event.target.value)} rows={5}
                  placeholder="Paste 2–6 video links, one per line" maxLength={12288} required disabled={busy} />
                <small>{urls.length} / 6 sources · No playlists or live streams</small>
              </label>
              <label className="creation-field">
                <span>Rank them by</span>
                <input value={criterion} onChange={(event) => setCriterion(event.target.value)}
                  maxLength={120} required disabled={busy} />
              </label>
              <label className="rights-check">
                <input type="checkbox" checked={narrate} onChange={(event) => setNarrate(event.target.checked)}
                  disabled={busy || !narration?.available} />
                <span>Add Amy narration <small>Private testing only · Off by default</small></span>
              </label>
              {!narration?.available && <p className="creation-hint">{selected?.reason || 'Narration is not available.'} You can still create a countdown without it.</p>}
            </>
          )}
          <div className="creation-options">
            {faceless && (
              <label className="creation-field">
                <span>Scenes</span>
                <select value={beats} onChange={(event) => setBeats(Number(event.target.value))} disabled={busy}>
                  {[3, 4, 5, 6, 7, 8].map((count) => <option key={count} value={count}>{count} scenes</option>)}
                </select>
              </label>
            )}
            {usesVoice && (
              <label className="creation-field">
                <span>{deepgram ? 'Local fallback voice' : 'Narration voice'}</span>
                <select value={chosen} onChange={(event) => setVoice(event.target.value)} disabled={busy}>
                  {voices.length ? voices.map((item) => <option key={item.id} value={item.id} disabled={!deepgram && !item.available}>{item.label}</option>)
                    : <option value="amy">Amy · Private test voice</option>}
                </select>
              </label>
            )}
          </div>
          {deepgram && <p className="creation-hint">Deepgram AI narration is included within the studio’s usage budget. If it is unavailable, we use your permitted local fallback. Check the export for the voice used.</p>}
          {usesVoice && <p className="creation-hint">Amy is commercially unverified. Exports that use Amy are for private testing, not a cleared commercial release.{' '}
            {selected?.modelCard && <a href={selected.modelCard} target="_blank" rel="noreferrer">Read the model card ↗</a>}
          </p>}
          <label className="rights-check">
            <input type="checkbox" checked={acknowledged} onChange={(event) => setAcknowledged(event.target.checked)} disabled={busy} required />
            <span>{faceless ? 'I understand this is a private voice test.' : 'I own these videos or have permission to process them.'}</span>
          </label>
          {concurrentLimit && <p className="creation-hint" role="status">Your account already has an active job. Let it finish, or cancel it from Studio. Adding credits does not clear the queue.</p>}
          {insufficient && <p className="creation-hint" role="status">This needs {cost} credits. Ask the studio owner for a beta top-up.</p>}
          <div className="creation-submit">
            <span>{cost} credits <small>Returned if processing fails</small></span>
            <Button type="submit" className="action-button" disabled={!ready || !valid || !acknowledged || busy || concurrentLimit || insufficient}>
              {busy ? 'Sending to studio…' : faceless ? 'Create private short' : 'Create countdown'} <ArrowRight size={16} />
            </Button>
          </div>
        </form>
        <aside className="credit-panel creation-notes">
          <h2>Your video</h2>
          <p>{faceless ? 'A narrated vertical short, with captions and a scene for each story beat.' : usesVoice ? 'One vertical countdown with rank badges, labels and narration captions.' : 'One vertical countdown with rank badges, labels and the source audio. Narration captions are off.'}</p>
          {faceless && <div className="caption-sample" aria-label="Caption style: fixed text with colour highlighting"><div className="caption-sample__scene"><span>See the world<br /><em>a little differently.</em></span></div><span>Clean captions</span><small>Fixed text · Colour highlight · No bounce</small></div>}
          <ul className="output-features">
            <li>{faceless ? 'Write the script' : 'Read and rank your sources'}</li>
            <li>{usesVoice ? deepgram ? 'Generate Deepgram narration, with a local fallback' : 'Record Amy’s narration' : 'Use the source audio'}</li>
            <li>Assemble scenes and captions</li>
            <li>Render a private MP4</li>
          </ul>
          {faceless && <p className="creation-hint">{capability?.stockFootage
            ? 'Stock footage is requested where available. Missing matches use generated cards.'
            : 'No stock provider is connected. This test uses generated visual cards, not stock footage.'}</p>}
          <div className="retention-note"><ShieldCheck size={16} /><p>Owner-only downloads<br />Kept for {entitlements?.retentionHours || 24} hours</p></div>
        </aside>
      </div>
    </section>
  );
}
