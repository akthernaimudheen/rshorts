/**
 * StoryStudio — brief, story, then voice and render.
 *
 * Polished, high-performance creation studio with Motion transitions,
 * one-click starter prompts, and elevated visual hierarchy.
 */

import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowLeft, ArrowRight, Check,
  Loader2 as LoaderCircle,
  Mic, Pencil, Play, RefreshCw, ShieldCheck, Sparkles, Square, Volume2, Wand2, Lightbulb
} from 'lucide-react';
// `motion` is used as <motion.form>/<motion.div> below. It was once removed
// from this import because the lint config did not count a JSX member
// expression as a use of the binding and reported it as unused - and that
// "fix" crashed the whole Studio with `ReferenceError: motion is not
// defined` for every creator.
import { AnimatePresence, motion } from 'motion/react';
import { Button } from './UIControls';
import { api } from './api';
import './studio.css';

const STEPS = [
  { id: 'brief', label: 'Brief', hint: 'Topic and look' },
  { id: 'story', label: 'Story', hint: 'Read it, tweak it' },
  { id: 'render', label: 'Voice & render', hint: 'Narrator and cost' },
];

const SUGGESTIONS = [
  { title: "What happens if the sun disappears?", icon: "☀️" },
  { title: "Why the deep ocean is terrifying", icon: "🌊" },
  { title: "The grandfather paradox of time travel", icon: "⏳" },
  { title: "What happens during sleep paralysis?", icon: "🧠" },
  { title: "The secret underground city of Derinkuyu", icon: "🏛️" },
];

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

const COMPOSING_STAGES = [
  'Reading your brief',
  'Structuring the hook',
  'Writing scene beats',
  'Polishing pacing',
];

export default function StoryStudio({ capability, entitlements, activeJobs, busy, onCreate, onBack }) {
  const [step, setStep] = useState('brief');
  const [topic, setTopic] = useState('');
  const [beats, setBeats] = useState(6);
  const [style, setStyle] = useState('');
  const [voice, setVoice] = useState('');
  const [playingVoice, setPlayingVoice] = useState(null);
  const audioRef = useRef(null);
  const [acknowledged, setAcknowledged] = useState(false);
  const [story, setStory] = useState(null);
  const [working, setWorking] = useState('');
  const [composingStage, setComposingStage] = useState(0);
  const [error, setError] = useState(null);
  const [editing, setEditing] = useState(false);
  const [drafts, setDrafts] = useState({});
  const attempt = useRef(null);
  const liveRef = useRef(null);

  const styles = capability?.styles || [];
  const chosenStyle = style || capability?.defaultStyle || '';
  const _styleInfo = styles.find((item) => item.id === chosenStyle);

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

  useEffect(() => {
    if (voice || !capability?.defaultVoice) return;
    setVoice(capability.defaultVoice);
  }, [capability?.defaultVoice, voice]);

  useEffect(() => {
    return () => {
      if (audioRef.current) {
        audioRef.current.pause();
        audioRef.current = null;
      }
    };
  }, []);

  const toggleVoicePreview = (voiceId, e) => {
    if (e) e.stopPropagation();
    if (playingVoice === voiceId) {
      if (audioRef.current) {
        audioRef.current.pause();
        audioRef.current = null;
      }
      setPlayingVoice(null);
      return;
    }

    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current = null;
    }

    const audio = new Audio(`/api/voices/${voiceId}/preview`);
    audio.volume = 1.0;
    audioRef.current = audio;
    setPlayingVoice(voiceId);
    audio.onended = () => {
      setPlayingVoice(null);
      audioRef.current = null;
    };
    audio.onerror = (err) => {
      console.warn('Audio play error for voice:', voiceId, err);
      setPlayingVoice(null);
      audioRef.current = null;
    };
    audio.play().catch((err) => {
      console.warn('Audio play error:', err);
      setPlayingVoice(null);
      audioRef.current = null;
    });
  };

  const pending = Boolean(working);

  // Cycle the composing stages while the script request is in flight.
  useEffect(() => {
    if (!pending || working === 'saving') { setComposingStage(0); return undefined; }
    const t = setInterval(() => {
      setComposingStage((s) => Math.min(s + 1, COMPOSING_STAGES.length - 1));
    }, 2600);
    return () => clearInterval(t);
    }, [pending, working]);

  async function writeStory(direction = '') {
    setError(null);
    setWorking(direction || 'writing');
    try {
      const body = direction && story?.draftId
        ? { draft_id: story.draftId, direction }
        : { topic: topic.trim(), beats, style: chosenStyle, content_mode: 'auto' };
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
      {onBack && (
        <button className="studio__back" type="button" onClick={onBack}>
          <ArrowLeft size={15} /> Back to dashboard
        </button>
      )}

      <div className="studio__layout">
        <nav className="studio__rail" aria-label="Creation steps">
          <h2 id="studio-title" className="studio__title">PromptToShort Studio</h2>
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
                      {state === 'done' ? <Check size={14} /> : index + 1}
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
            <ShieldCheck size={18} />
            <p><strong>Private exports</strong><br />Kept for {entitlements?.retentionHours || 24}h</p>
          </div>
        </nav>

        <div className="studio__stage">
          <p className="sr-only" role="status" aria-live="polite" ref={liveRef}>
            {pending ? 'Writing your story…' : story ? `Story ready, ${story.beats.length} scenes` : ''}
          </p>

          {error && <p className="notice notice--error" role="alert">{error}</p>}

          <AnimatePresence>
            {pending && working !== 'saving' && (
              <motion.div
                key="composing"
                className="composing"
                initial={{ opacity: 0, y: 10, height: 0 }}
                animate={{ opacity: 1, y: 0, height: 'auto' }}
                exit={{ opacity: 0, y: -6, height: 0 }}
                transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}
                role="status"
              >
                <div className="composing__orbits" aria-hidden="true">
                  <span /><span /><span />
                </div>
                <div className="composing__body">
                  <p className="composing__title">
                    {working && working !== 'writing'
                      ? `Rewriting with direction: ${working}…`
                      : 'Writing your script…'}
                  </p>
                  <ul className="composing__stages">
                    {COMPOSING_STAGES.map((s, i) => (
                      <li
                        key={s}
                        className={`composing__stage${i <= composingStage ? ' is-done' : ''}${i === composingStage ? ' is-active' : ''}`}
                      >
                        {i < composingStage ? <Check size={13} aria-hidden="true" /> : <Sparkles size={13} aria-hidden="true" />}
                        {s}
                      </li>
                    ))}
                  </ul>
                </div>
              </motion.div>
            )}
          </AnimatePresence>

          <AnimatePresence mode="wait">
            {step === 'brief' && (
              <motion.form
                key="step-brief"
                className="studio__panel"
                onSubmit={(event) => { event.preventDefault(); writeStory(); }}
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
              >
                <header className="studio__panelHead">
                  <div>
                    <h3>What idea do you want to turn into a Short?</h3>
                    <p>Enter a compelling claim or curiosity. Specific questions perform best.</p>
                  </div>
                </header>

                <div className="studio__suggestions">
                  <span className="studio__suggestionsLabel">
                    <Lightbulb size={13} style={{ display: 'inline', marginRight: 4, verticalAlign: -2 }} />
                    Starter Ideas
                  </span>
                  <div className="studio__suggestionsList">
                    {SUGGESTIONS.map((item) => (
                      <button
                        key={item.title}
                        type="button"
                        className="studio__suggestionPill"
                        onClick={() => setTopic(item.title)}
                        disabled={pending}
                      >
                        <span>{item.icon}</span>
                        <span>{item.title}</span>
                      </button>
                    ))}
                  </div>
                </div>

                <label className="studio__field">
                  <span>Topic or Hook</span>
                  <textarea
                    value={topic}
                    onChange={(event) => setTopic(event.target.value)}
                    rows={3}
                    maxLength={300}
                    required
                    disabled={pending}
                    placeholder="e.g. What would happen if the Earth stopped spinning for 5 seconds?"
                  />
                </label>

                <fieldset className="studio__styles">
                  <legend>Visual Tone</legend>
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
                        <small className="studio__styleLen">~{Math.round(item.targetSeconds)}s duration</small>
                      </span>
                    </label>
                  ))}
                </fieldset>

                <fieldset className="studio__voices">
                  <legend>
                    <Mic size={15} />
                    <span>Narration Voice</span>
                    <span className="studio__voicesSub">Studio-quality Deepgram Aura-2 models</span>
                  </legend>
                  <div className="studio__voicesGrid" role="radiogroup" aria-label="Narration Voice">
                    {voices.map((item) => {
                      const isChosen = chosenVoice === item.id;
                      const isPlaying = playingVoice === item.id;
                      return (
                        <div
                          key={item.id}
                          className={`studio__voiceCard${isChosen ? ' is-chosen' : ''}`}
                          onClick={() => !pending && setVoice(item.id)}
                          role="radio"
                          aria-checked={isChosen}
                          tabIndex={0}
                          onKeyDown={(e) => {
                            if (e.key === ' ' || e.key === 'Enter') {
                              e.preventDefault();
                              if (!pending) setVoice(item.id);
                            }
                          }}
                        >
                          <div className="studio__voiceTop">
                            <div className="studio__voiceNameRow">
                              <span className="studio__voiceName">{item.label}</span>
                              {item.default && <span className="studio__voiceBadge">Default</span>}
                            </div>
                            {isChosen && (
                              <span className="studio__voiceCheck">
                                <Check size={12} strokeWidth={3} />
                              </span>
                            )}
                          </div>
                          <div className="studio__voiceBadges">
                            {item.gender && (
                              <span className={`studio__voiceBadge studio__voiceBadge--${item.gender.toLowerCase()}`}>
                                {item.gender}
                              </span>
                            )}
                            {item.accent && (
                              <span className="studio__voiceBadge">
                                {item.accent}
                              </span>
                            )}
                            {item.localTestOnly && (
                              <span className="studio__voiceBadge" style={{ background: 'rgba(239, 68, 68, 0.15)', color: '#F87171' }}>
                                Test
                              </span>
                            )}
                          </div>
                          <p className="studio__voiceDesc">{item.description || 'Clear natural speech.'}</p>
                          <button
                            type="button"
                            className={`studio__voicePreviewBtn${isPlaying ? ' is-playing' : ''}`}
                            onClick={(e) => toggleVoicePreview(item.id, e)}
                            title={`Preview ${item.label}'s voice`}
                          >
                            {isPlaying ? (
                              <>
                                <Square size={12} fill="currentColor" />
                                <span>Playing</span>
                                <span className="studio__audioWaves">
                                  <i className="studio__audioWave" />
                                  <i className="studio__audioWave" />
                                  <i className="studio__audioWave" />
                                  <i className="studio__audioWave" />
                                </span>
                              </>
                            ) : (
                              <>
                                <Play size={12} fill="currentColor" />
                                <span>Listen preview</span>
                              </>
                            )}
                          </button>
                        </div>
                      );
                    })}
                  </div>
                </fieldset>

                <label className="studio__field studio__field--inline">
                  <span>Number of Scenes</span>
                  <select
                    value={beats}
                    onChange={(event) => setBeats(Number(event.target.value))}
                    disabled={pending}
                  >
                    {[3, 4, 5, 6, 7, 8].map((count) => (
                      <option key={count} value={count}>{count} scenes (~{count * 9}s)</option>
                    ))}
                  </select>
                </label>

                <p className="studio__hint">
                  Drafting the narrative is completely free. You can review, refine, and edit each scene before rendering.
                </p>

                <div className="studio__actions">
                  <Button type="submit" className="action-button" disabled={!topic.trim() || pending}>
                    {pending ? <><LoaderCircle size={16} className="spin" /> Generating Script…</>
                      : <>Generate Script & Scenes <ArrowRight size={16} /></>}
                  </Button>
                </div>
              </motion.form>
            )}

            {step === 'story' && story && (
              <motion.div
                key="step-story"
                className="studio__panel"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
              >
                <header className="studio__panelHead">
                  <div>
                    <h3>{story.title}</h3>
                    <p>
                      {story.styleLabel} · {story.beats.length} scenes ·
                      {' '}about {Math.round(story.estimatedSeconds)}s narration
                    </p>
                  </div>
                  {quality && (
                    <span className={`studio__score studio__score--${scoreTone(quality.overall)}`}>
                      <Sparkles size={14} aria-hidden="true" />
                      Score {quality.overall.toFixed(1)}<small>/10</small>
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
                  <span className="studio__label">On-screen Hook</span>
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
                          <span className="studio__role">{beat.roleLabel || `Scene ${beat.index + 1}`}</span>
                          <span className="studio__words">
                            {beat.words} words
                            {beat.targetWords ? <small> · target {beat.targetWords}</small> : null}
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
                        {beat.visualIntent && (
                          <small className="studio__visual">{beat.visualIntent}</small>
                        )}
                        {stale && (
                          <small className="studio__staleTag">
                            Edited — stock footage will be matched dynamically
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
                    {editing ? 'Save changes' : 'Edit scenes'}
                  </button>
                </div>

                <p className="studio__hint">
                  Refining or editing text costs 0 credits. Each AI rewrite regenerates the sequence.
                </p>

                <div className="studio__actions">
                  <Button type="button" className="ghost-button" onClick={() => setStep('brief')}>
                    <ArrowLeft size={16} /> Edit brief
                  </Button>
                  <Button
                    type="button"
                    className="action-button"
                    onClick={() => setStep('render')}
                    disabled={pending || editing}
                  >
                    Proceed to Voice & Render <ArrowRight size={16} />
                  </Button>
                </div>
              </motion.div>
            )}

            {step === 'render' && story && (
              <motion.form
                key="step-render"
                className="studio__panel"
                onSubmit={submit}
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
              >
                <header className="studio__panelHead">
                  <div>
                    <h3>Voice & Render</h3>
                    <p>{story.title} · {story.beats.length} scenes · {story.styleLabel}</p>
                  </div>
                </header>

                <fieldset className="studio__voices">
                  <legend>
                    <Mic size={15} />
                    <span>Narration Voice</span>
                    <span className="studio__voicesSub">Choose your final narrator</span>
                  </legend>
                  <div className="studio__voicesGrid" role="radiogroup" aria-label="Narration Voice">
                    {voices.map((item) => {
                      const isChosen = chosenVoice === item.id;
                      const isPlaying = playingVoice === item.id;
                      return (
                        <div
                          key={item.id}
                          className={`studio__voiceCard${isChosen ? ' is-chosen' : ''}`}
                          onClick={() => !busy && setVoice(item.id)}
                          role="radio"
                          aria-checked={isChosen}
                          tabIndex={0}
                          onKeyDown={(e) => {
                            if (e.key === ' ' || e.key === 'Enter') {
                              e.preventDefault();
                              if (!busy) setVoice(item.id);
                            }
                          }}
                        >
                          <div className="studio__voiceTop">
                            <div className="studio__voiceNameRow">
                              <span className="studio__voiceName">{item.label}</span>
                              {item.default && <span className="studio__voiceBadge">Default</span>}
                            </div>
                            {isChosen && (
                              <span className="studio__voiceCheck">
                                <Check size={12} strokeWidth={3} />
                              </span>
                            )}
                          </div>
                          <div className="studio__voiceBadges">
                            {item.gender && (
                              <span className={`studio__voiceBadge studio__voiceBadge--${item.gender.toLowerCase()}`}>
                                {item.gender}
                              </span>
                            )}
                            {item.accent && (
                              <span className="studio__voiceBadge">
                                {item.accent}
                              </span>
                            )}
                          </div>
                          <p className="studio__voiceDesc">{item.description || 'Clear natural speech.'}</p>
                          <button
                            type="button"
                            className={`studio__voicePreviewBtn${isPlaying ? ' is-playing' : ''}`}
                            onClick={(e) => toggleVoicePreview(item.id, e)}
                            title={`Preview ${item.label}'s voice`}
                          >
                            {isPlaying ? (
                              <>
                                <Square size={12} fill="currentColor" />
                                <span>Playing</span>
                                <span className="studio__audioWaves">
                                  <i className="studio__audioWave" />
                                  <i className="studio__audioWave" />
                                  <i className="studio__audioWave" />
                                  <i className="studio__audioWave" />
                                </span>
                              </>
                            ) : (
                              <>
                                <Play size={12} fill="currentColor" />
                                <span>Listen preview</span>
                              </>
                            )}
                          </button>
                        </div>
                      );
                    })}
                  </div>
                </fieldset>

                {deepgram && selectedVoice?.description && (
                  <p className="studio__hint">
                    Selected: <strong>{selectedVoice.label}</strong> ({selectedVoice.description}). Narration is fully included in your credits.
                  </p>
                )}

                {story.staleNotice && (
                  <p className="notice notice--info" role="status">{story.staleNotice}</p>
                )}

                <label className="rights-check" style={{ display: 'flex', alignItems: 'center', gap: 8, margin: '8px 0', fontSize: '13px' }}>
                  <input
                    type="checkbox"
                    checked={acknowledged}
                    onChange={(event) => setAcknowledged(event.target.checked)}
                    disabled={busy}
                    required
                  />
                  <span>I confirm this video is for my private channel/use.</span>
                </label>

                {concurrentLimit && (
                  <p className="notice notice--error" role="status">
                    An active job is currently running on your account. Please wait for it to complete.
                  </p>
                )}
                {insufficient && (
                  <p className="notice notice--error" role="status">
                    Requires {cost} credits. Please top up your balance.
                  </p>
                )}

                <div className="studio__actions studio__actions--submit">
                  <Button type="button" className="ghost-button" onClick={() => setStep('story')}>
                    <ArrowLeft size={16} /> Back to story
                  </Button>
                  <span className="studio__cost">
                    {cost} credits <small>Refunded automatically on failure</small>
                  </span>
                  <Button
                    type="submit"
                    className="action-button"
                    disabled={!ready || !acknowledged || busy || concurrentLimit || insufficient}
                  >
                    {busy ? <><LoaderCircle size={16} className="spin" /> Sending to engine…</> : <>Render Video <ArrowRight size={16} /></>}
                  </Button>
                </div>
              </motion.form>
            )}
          </AnimatePresence>
        </div>
      </div>
    </section>
  );
}
