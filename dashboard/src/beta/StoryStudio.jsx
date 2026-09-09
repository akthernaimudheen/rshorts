/**
 * StoryStudio — brief, story, then voice and render.
 *
 * FIRST-PARTY. Replaces the one-shot faceless form for cinematic drafts.
 *
 * The form it replaces asked for a topic and produced a finished video several
 * minutes later. The story was written inside the render, so the first time
 * anybody read it, the narration had been bought and the credits spent. A
 * story that opened badly cost exactly as much as a good one.
 *
 * Here the story comes first and costs nothing. A creator reads the hook, asks
 * for a different angle, edits a line, and only then commits.
 *
 * WHAT THIS COMPONENT DOES NOT DECIDE
 * -----------------------------------
 * Anything that matters. The style, the price, which beats need their footage
 * checked again, and whether the story may be rendered at all are the server's
 * answers; this shows them. In particular the script is never held here in
 * full - only the fields a creator may change come down, so only those can go
 * back up.
 */

import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowLeft, ArrowRight, Check,
  // This lucide version has not renamed it yet; BetaApp aliases it the same
  // way, so the two files use one name for one spinner.
  Loader2 as LoaderCircle,
  Pencil, RefreshCw, ShieldCheck, Sparkles,
} from 'lucide-react';
import { Button } from './UIControls';
import { api } from './api';
import './studio.css';

const STEPS = [
  { id: 'brief', label: 'Brief', hint: 'Topic and look' },
  { id: 'story', label: 'Story', hint: 'Read it, change it' },
  { id: 'render', label: 'Voice & render', hint: 'Narrator and cost' },
];

// The five revision controls. Ids match the server's `storyDirections`; the
// wording of the instruction itself lives server-side, so these are labels
// only and a change to what "more suspenseful" means is one edit, there.
const DIRECTIONS = [
  { id: 'stronger_hook', label: 'Stronger hook' },
  { id: 'more_suspense', label: 'More suspenseful' },
  { id: 'different_angle', label: 'Different angle' },
  { id: 'shorter', label: 'Shorter' },
  { id: 'expand', label: 'Expand' },
];

function scoreTone(value) {
  if (value >= 7.5) return 'good';
  if (value >= 5.5) return 'fair';
  return 'weak';
}

export default function StoryStudio({ capability, entitlements, activeJobs, busy, onCreate, onBack }) {
  const [step, setStep] = useState('brief');
  const [topic, setTopic] = useState('');
  const [beats, setBeats] = useState(6);
  const [style, setStyle] = useState('');
  const [voice, setVoice] = useState('');
  const [acknowledged, setAcknowledged] = useState(false);
  const [story, setStory] = useState(null);
  const [working, setWorking] = useState('');
  const [error, setError] = useState(null);
  const [editing, setEditing] = useState(false);
  const [drafts, setDrafts] = useState({});           // local, unsaved edits
  const attempt = useRef(null);
  const liveRef = useRef(null);

  const styles = capability?.styles || [];
  // Explicit from the first render, never left to the server to assume: the
  // style the creator was shown is the style that gets sent back.
  const chosenStyle = style || capability?.defaultStyle || '';
  const styleInfo = styles.find((item) => item.id === chosenStyle);

  const voices = capability?.voices || [];
  const chosenVoice = voice || capability?.defaultVoice || voices[0]?.id || '';
  const selectedVoice = voices.find((item) => item.id === chosenVoice);
  const deepgram = capability?.premiumNarrationIncluded;

  const cost = (story?.beats?.length || beats) * (capability?.creditsPerBeat || 1);
  const concurrentLimit = activeJobs >= (entitlements?.maxConcurrentJobs || 1);
  const insufficient = cost > (entitlements?.creditsRemaining || 0);
  const ready = capability?.available && (deepgram || selectedVoice?.available);

  const stepIndex = STEPS.findIndex((item) => item.id === step);

  useEffect(() => {
    if (style || !capability?.defaultStyle) return;
    setStyle(capability.defaultStyle);
  }, [capability?.defaultStyle, style]);

  const pending = Boolean(working);

  async function writeStory(direction = '') {
    setError(null);
    setWorking(direction || 'writing');
    try {
      const body = direction && story?.draftId
        ? { draft_id: story.draftId, direction }
        : { topic: topic.trim(), beats, style: chosenStyle, content_mode: 'realistic' };
      const out = await api.storyDraft(body);
      setStory(out.story);
      setDrafts({});
      setStep('story');
    } catch (err) {
      setError(err.message);
    } finally {
      setWorking('');
    }
  }

  async function saveEdits() {
    if (!story?.draftId) return;
    const changed = Object.entries(drafts);
    if (!changed.length) { setEditing(false); return; }
    setError(null);
    setWorking('saving');
    try {
      const body = { beats: [] };
      changed.forEach(([key, value]) => {
        if (key.startsWith('beat:')) {
          body.beats.push({ index: Number(key.slice(5)), narration: value });
        } else if (key === 'headline') body.headline = value;
        else if (key === 'hook') body.hook = value;
      });
      const out = await api.storyEdit(story.draftId, body);
      setStory(out.story);
      setDrafts({});
      setEditing(false);
    } catch (err) {
      setError(err.message);
    } finally {
      setWorking('');
    }
  }

  async function submit(event) {
    event.preventDefault();
    if (!ready || !story || !acknowledged || busy || concurrentLimit || insufficient) return;
    const body = {
      topic: story.topic || topic.trim(),
      beats: story.beats.length,
      voice: chosenVoice,
      style: story.style,
      draft_id: story.draftId,
    };
    const signature = JSON.stringify({ ...body, revision: story.revision });
    if (attempt.current?.signature !== signature) {
      attempt.current = { signature, key: crypto.randomUUID() };
    }
    const done = await onCreate('faceless', { ...body, idempotency_key: attempt.current.key });
    if (done) attempt.current = null;
  }

  const quality = story?.quality;
  const notes = useMemo(() => (quality?.notes || []).slice(0, 4), [quality]);

  return (
    <section className="studio" aria-labelledby="studio-title">
      <button className="text-button" type="button" onClick={onBack}>
        <ArrowLeft size={15} /> All tools
      </button>

      <div className="studio__layout">
        <nav className="studio__rail" aria-label="Creation steps">
          <h2 id="studio-title" className="studio__title">Faceless video</h2>
          <ol>
            {STEPS.map((item, index) => {
              const state = index === stepIndex ? 'current'
                : index < stepIndex ? 'done' : 'todo';
              const reachable = index <= stepIndex || (index === 1 && story);
              return (
                <li key={item.id} className={`studio__step studio__step--${state}`}>
                  <button
                    type="button"
                    onClick={() => reachable && setStep(item.id)}
                    disabled={!reachable}
                    aria-current={state === 'current' ? 'step' : undefined}
                  >
                    <span className="studio__stepMark" aria-hidden="true">
                      {state === 'done' ? <Check size={13} /> : index + 1}
                    </span>
                    <span>
                      <strong>{item.label}</strong>
                      <small>{item.hint}</small>
                    </span>
                  </button>
                </li>
              );
            })}
          </ol>
          <div className="studio__retention">
            <ShieldCheck size={16} />
            <p>Owner-only downloads<br />Kept for {entitlements?.retentionHours || 24} hours</p>
          </div>
        </nav>

        <div className="studio__stage">
          {/* Every step change and every story rewrite is announced, so a
              screen reader is told the story was rewritten rather than
              silently landing in different content. */}
          <p className="visually-hidden" role="status" aria-live="polite" ref={liveRef}>
            {pending ? 'Writing your story…' : story ? `Story ready, ${story.beats.length} scenes` : ''}
          </p>

          {error && <p className="notice notice--error" role="alert">{error}</p>}

          {step === 'brief' && (
            <form
              className="studio__panel"
              onSubmit={(event) => { event.preventDefault(); writeStory(); }}
            >
              {/* The heading and its note are ONE flex item, wrapped. Left as
                  two siblings they became two columns, and the note - which
                  cannot shrink below its own text - pushed the panel wider
                  than its grid track and cut off the right-hand edge. */}
              <header className="studio__panelHead">
                <div>
                  <h3>What is your short about?</h3>
                  <p>A specific claim works better than a subject. “Why ice floats” beats “water”.</p>
                </div>
              </header>

              <label className="studio__field">
                <span>Topic</span>
                <textarea
                  value={topic}
                  onChange={(event) => setTopic(event.target.value)}
                  rows={3}
                  maxLength={300}
                  required
                  disabled={pending}
                  placeholder="Why the sky changes colour at sunset"
                />
              </label>

              <fieldset className="studio__styles">
                <legend>Style</legend>
                {styles.map((item) => (
                  <label
                    key={item.id}
                    className={`studio__style${chosenStyle === item.id ? ' is-chosen' : ''}`}
                  >
                    <input
                      type="radio"
                      name="style"
                      value={item.id}
                      checked={chosenStyle === item.id}
                      onChange={() => setStyle(item.id)}
                      disabled={pending}
                    />
                    <span>
                      <strong>{item.label}</strong>
                      <small>{item.description}</small>
                      <small className="studio__styleLen">~{Math.round(item.targetSeconds)}s</small>
                    </span>
                  </label>
                ))}
              </fieldset>

              <label className="studio__field studio__field--inline">
                <span>Scenes</span>
                <select
                  value={beats}
                  onChange={(event) => setBeats(Number(event.target.value))}
                  disabled={pending}
                >
                  {[3, 4, 5, 6, 7, 8].map((count) => (
                    <option key={count} value={count}>{count} scenes</option>
                  ))}
                </select>
              </label>

              <p className="studio__hint">
                Writing the story costs no credits. You will read it, and can change it,
                before anything is rendered.
              </p>

              <div className="studio__actions">
                <Button type="submit" className="action-button" disabled={!topic.trim() || pending}>
                  {pending ? <><LoaderCircle size={16} className="spin" /> Writing…</>
                    : <>Write the story <ArrowRight size={16} /></>}
                </Button>
              </div>
            </form>
          )}

          {step === 'story' && story && (
            <div className="studio__panel">
              <header className="studio__panelHead">
                <div>
                  <h3>{story.title}</h3>
                  <p>
                    {story.styleLabel} · {story.beats.length} scenes ·
                    {' '}about {Math.round(story.estimatedSeconds)}s spoken
                  </p>
                </div>
                {quality && (
                  <span className={`studio__score studio__score--${scoreTone(quality.overall)}`}>
                    <Sparkles size={14} aria-hidden="true" />
                    {quality.overall.toFixed(1)}<small>/10</small>
                  </span>
                )}
              </header>

              {notes.length > 0 && (
                <ul className="studio__notes">
                  {notes.map((note) => <li key={note}>{note}</li>)}
                </ul>
              )}

              {story.staleNotice && (
                <p className="notice notice--info" role="status">{story.staleNotice}</p>
              )}

              <div className="studio__headline">
                <span className="studio__label">On screen</span>
                {editing ? (
                  <input
                    value={drafts.headline ?? story.headline}
                    onChange={(event) => setDrafts({ ...drafts, headline: event.target.value })}
                    maxLength={120}
                    aria-label="On-screen headline"
                  />
                ) : <p>{story.headline || <em>No headline</em>}</p>}
              </div>

              <ol className="studio__beats">
                {story.beats.map((beat) => {
                  const key = `beat:${beat.index}`;
                  const stale = story.staleBeats?.includes(beat.index + 1);
                  return (
                    <li key={beat.index} className={stale ? 'is-stale' : undefined}>
                      <div className="studio__beatHead">
                        <span className="studio__role">{beat.roleLabel}</span>
                        <span className="studio__words">
                          {beat.words} words
                          {beat.targetWords ? <small> · aiming for {beat.targetWords}</small> : null}
                        </span>
                      </div>
                      {editing ? (
                        <textarea
                          value={drafts[key] ?? beat.narration}
                          onChange={(event) => setDrafts({ ...drafts, [key]: event.target.value })}
                          rows={3}
                          maxLength={600}
                          aria-label={`Scene ${beat.index + 1} narration, ${beat.roleLabel}`}
                        />
                      ) : <p>{beat.narration}</p>}
                      <small className="studio__visual">Scene: {beat.visualIntent}</small>
                      {stale && (
                        <small className="studio__staleTag">
                          Edited — footage will be found and checked again
                        </small>
                      )}
                    </li>
                  );
                })}
              </ol>

              <div className="studio__directions" role="group" aria-label="Rewrite this story">
                {DIRECTIONS.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className="studio__chip"
                    onClick={() => writeStory(item.id)}
                    disabled={pending || editing}
                  >
                    {working === item.id
                      ? <LoaderCircle size={13} className="spin" />
                      : <RefreshCw size={13} aria-hidden="true" />}
                    {item.label}
                  </button>
                ))}
                <button
                  type="button"
                  className="studio__chip"
                  onClick={() => (editing ? saveEdits() : setEditing(true))}
                  disabled={pending}
                >
                  <Pencil size={13} aria-hidden="true" />
                  {editing ? 'Save changes' : 'Edit manually'}
                </button>
              </div>

              <p className="studio__hint">
                Rewriting and editing cost no credits. Every rewrite replaces this story.
              </p>

              <div className="studio__actions">
                <Button type="button" className="ghost-button" onClick={() => setStep('brief')}>
                  <ArrowLeft size={16} /> Change the brief
                </Button>
                <Button
                  type="button"
                  className="action-button"
                  onClick={() => setStep('render')}
                  disabled={pending || editing}
                >
                  Use this story <ArrowRight size={16} />
                </Button>
              </div>
            </div>
          )}

          {step === 'render' && story && (
            <form className="studio__panel" onSubmit={submit}>
              <header className="studio__panelHead">
                <div>
                  <h3>Voice and render</h3>
                  <p>{story.title} · {story.beats.length} scenes · {story.styleLabel}</p>
                </div>
              </header>

              <label className="studio__field">
                <span>Narration voice</span>
                <select
                  value={chosenVoice}
                  onChange={(event) => setVoice(event.target.value)}
                  disabled={busy}
                >
                  {voices.map((item) => (
                    <option
                      key={item.id}
                      value={item.id}
                      disabled={!deepgram && item.available === false}
                    >
                      {item.label}{item.localTestOnly ? ' · local test only' : ''}
                    </option>
                  ))}
                </select>
              </label>

              {deepgram && selectedVoice?.description && (
                <p className="studio__hint">
                  {selectedVoice.label}: {selectedVoice.description} Narration is included
                  in your credits.
                  {capability?.providerRequired
                    ? ' If narration is unavailable we will tell you and your credits will not be charged.'
                    : ' Check the export for the voice used.'}
                </p>
              )}

              {story.staleNotice && (
                <p className="notice notice--info" role="status">{story.staleNotice}</p>
              )}

              {!capability?.licensedMusic && (
                <p className="studio__hint">
                  The music bed is a development track, not a cleared production one.
                </p>
              )}

              <label className="rights-check">
                <input
                  type="checkbox"
                  checked={acknowledged}
                  onChange={(event) => setAcknowledged(event.target.checked)}
                  disabled={busy}
                  required
                />
                <span>I understand this is a private voice test.</span>
              </label>

              {concurrentLimit && (
                <p className="studio__hint" role="status">
                  Your account already has an active job. Let it finish, or cancel it from
                  Studio. Adding credits does not clear the queue.
                </p>
              )}
              {insufficient && (
                <p className="studio__hint" role="status">
                  This needs {cost} credits. Ask the studio owner for a beta top-up.
                </p>
              )}

              <div className="studio__actions studio__actions--submit">
                <Button type="button" className="ghost-button" onClick={() => setStep('story')}>
                  <ArrowLeft size={16} /> Back to the story
                </Button>
                <span className="studio__cost">
                  {cost} credits <small>Returned if processing fails</small>
                </span>
                <Button
                  type="submit"
                  className="action-button"
                  disabled={!ready || !acknowledged || busy || concurrentLimit || insufficient}
                >
                  {busy ? 'Sending to studio…' : 'Render this story'} <ArrowRight size={16} />
                </Button>
              </div>
            </form>
          )}
        </div>
      </div>
    </section>
  );
}
