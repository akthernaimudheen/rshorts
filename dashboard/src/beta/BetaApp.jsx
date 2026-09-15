import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowRight,
  ArrowLeft,
  Captions,
  Check,
  ChevronDown,
  Clock3,
  Download,
  Film,
  Gauge,
  HardDrive,
  Globe,
  LayoutGrid,
  Library,
  Loader2 as LoaderCircle,
  LockKeyhole,
  LogOut,
  Menu,
  Play,
  Scissors,
  Search,
  ShieldCheck,
  Sparkles,
  UploadCloud,
  Volume2,
  VolumeX,
  Wand2 as WandSparkles,
  X,
  Youtube,
} from 'lucide-react';
import { api, clipDownloadUrl, clipPreviewUrl, clipExportUrl, setCsrfToken } from './api';
import './beta-premium.css';
import CreationPanel from './CreationPanel';
import StoryStudio from './StoryStudio';
import ProcessingMonitor from './ProcessingMonitor';
import CommandPalette from './CommandPalette';
import { AnimatePresence } from 'motion/react';
import RankingReview from './RankingReview';
import QualityReview from './QualityReview';
import SceneReviewNotice from './SceneReviewNotice';
import SceneInspector from './SceneInspector';
/* SceneReviewQueue is NOT imported here. It is the operator's tool and lives on
   the Administration screen, which only an admin role can open. Importing it
   into the creator shell was dead code that read as though a creator could
   reach it - and a creator releasing their own held export is exactly what the
   gate exists to prevent. */
import { AdminScreen, ApplicationScreen, RecoveryScreen } from './ApprovalScreens';
import LandingPage from '../landing/LandingPage';
import { Button, Tabs, TabsList, TabsTrigger, TabsContent } from './UIControls';
import * as Dialog from '@radix-ui/react-dialog';

const TERMINAL = new Set(['succeeded', 'failed', 'cancelled']);

const STATUS_META = {
  queued: { label: 'In queue', tone: 'queued' },
  claimed: { label: 'Starting', tone: 'active' },
  running: { label: 'Processing', tone: 'active' },
  succeeded: { label: 'Ready', tone: 'ready' },
  failed: { label: 'Needs attention', tone: 'failed' },
  cancelled: { label: 'Cancelled', tone: 'muted' },
};

// Measured on this host: a clip job takes roughly five to seven minutes, and
// only one runs at a time. The estimate is deliberately coarse and always
// hedged - a precise-looking ETA that slips is worse than an honest range.
const MINUTES_PER_JOB_AHEAD = 6;

function queueLine(position) {
  if (!position || position < 1) return null;
  if (position === 1) return 'Next to start';
  const ahead = position - 1;
  const wait = ahead * MINUTES_PER_JOB_AHEAD;
  return `Position ${position} in the queue - roughly ${wait} min, ${ahead} ${ahead === 1 ? 'video' : 'videos'} ahead`;
}

const STAGE_LABELS = {
  quality_review: 'Reviewing video quality',
  awaiting_review: 'Review selected moments',
  queued: 'Waiting for a worker',
  validating: 'Checking your source',
  probing: 'Reading video details',
  transcribing: 'Building the transcript',
  selecting: 'Finding moments and creating clips',
  reframing: 'Following the subject',
  captioning: 'Styling captions',
  encoding: 'Rendering your clips',
  storing: 'Preparing private exports',
  completed: 'Exports ready',
  failed: 'Processing stopped',
  cancelled: 'Job cancelled',
};

function classNames(...values) {
  return values.filter(Boolean).join(' ');
}

function formatBytes(value = 0) {
  if (!Number.isFinite(value) || value <= 0) return '0 MB';
  if (value >= 1024 ** 3) return `${(value / 1024 ** 3).toFixed(1)} GB`;
  return `${(value / 1024 ** 2).toFixed(1)} MB`;
}

function formatDuration(value) {
  if (!Number.isFinite(value) || value <= 0) return null;
  const minutes = Math.floor(value / 60);
  const seconds = Math.round(value % 60);
  return minutes ? `${minutes}m ${seconds}s` : `${seconds}s`;
}

function formatDate(value) {
  if (!value) return 'Just now';
  return new Intl.DateTimeFormat(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(value));
}

function shortId(value = '') {
  return value.slice(0, 8).toUpperCase();
}

function clipTitle(clip) {
  return clip.title || clip.name?.replace(/\.[a-z0-9]+$/i, '').replace(/_/g, ' ') || 'Vertical export';
}

function displayProductName(name) {
  const configured = name?.replace(/[-\s]?beta$/i, '').trim();
  // Keep the new identity visible while an existing local API awaits restart.
  return !configured || configured.startsWith('[') || /^shortsmith$/i.test(configured)
    ? 'Prompt to Short' : configured;
}

function ProductMark({ name, compact = false }) {
  const productName = displayProductName(name);
  return (
    <div className={classNames('product-mark', compact && 'product-mark--compact')}>
      <span className="product-mark__glyph" aria-hidden="true">
        <span />
        <span />
        <span />
      </span>
      <span className="product-mark__word">{productName}</span>
      <span className="product-mark__edition">beta</span>
    </div>
  );
}

function Notice({ kind = 'info', children, onDismiss }) {
  if (!children) return null;
  return (
    <div className={classNames('notice', `notice--${kind}`)} role={kind === 'error' ? 'alert' : 'status'}>
      <span className="notice__icon" aria-hidden="true">
        {kind === 'error' ? <X size={15} /> : <Check size={15} />}
      </span>
      <span>{children}</span>
      {onDismiss && (
        <button type="button" onClick={onDismiss} aria-label="Dismiss message">
          <X size={15} />
        </button>
      )}
    </div>
  );
}

function AuthPanel({ config, onSignedIn }) {
  const [mode, setMode] = useState('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const brand = config?.brand;

  // Why the last Google sign-in did not finish.
  //
  // The callback is a top-level navigation, so its failures cannot be caught
  // by a fetch: the browser simply goes there. It used to answer with JSON,
  // which rendered as a blank page - a sign-in that had only timed out looked
  // like a dead site. The server now bounces back here with a code and this
  // turns the code into a sentence. Codes only; nothing the provider said.
  useEffect(() => {
    const code = new URLSearchParams(window.location.search).get('signin');
    if (!code) return;
    setError({
      expired: 'That sign-in took too long. Please try again.',
      unverified: 'Google sign-in could not be verified. Please try again.',
      email_exists: 'This email already has an account. Sign in with your password instead.',
      closed: 'The beta is not taking new accounts right now.',
      unavailable: 'This account is not available.',
    }[code] || 'Something interrupted that sign-in. Please try again.');
    // Cleared from the address bar so a refresh does not repeat a message
    // about something that happened once.
    window.history.replaceState({}, '', window.location.pathname);
  }, []);

  const submit = async (event) => {
    event.preventDefault();
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      if (mode === 'register') {
        const out = await api.register(email, password, code);
        setNotice(out.verificationRequired ? 'Check your inbox to verify your email, then sign in.' : 'Sign in to continue.');
        setMode('login');
        setCode('');
      } else {
        await api.login(email, password);
        await onSignedIn();
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="auth-shell">
      <div className="auth-shell__texture" aria-hidden="true" />
      <section className="auth-story" aria-label="Product introduction">
        <ProductMark name={brand?.productName} />
        <div className="auth-story__copy">
          <p className="kicker"><span /> Private creator beta</p>
          <h1>Your next video<br />starts here.</h1>
          <p className="auth-story__lede">
            Create clips, narrated videos and countdowns in one workspace.
          </p>
        </div>

        <div className="frame-study" aria-hidden="true">
          <div className="frame-study__counter">From recording to short</div>
          <div className="frame-study__wide">
            <span className="frame-study__subject" />
            <span className="frame-study__scan" />
            <span className="frame-study__caption">THE MOMENT<br />LANDS HERE</span>
          </div>
          <div className="frame-study__vertical">
            <span className="frame-study__subject" />
            <span className="frame-study__safe-area" />
            <span className="frame-study__caption">THE MOMENT<br />LANDS HERE</span>
          </div>
          <div className="frame-study__rail">
            <span className="active" />
            <span />
            <span />
            <span />
          </div>
        </div>

        <div className="auth-story__proof">
          <span><LockKeyhole size={14} /> Private files</span>
          <span><Scissors size={14} /> Clips & narrated shorts</span>
          <span><Clock3 size={14} /> {config?.retentionHours || 24}h retention</span>
        </div>
      </section>

      <section className="auth-access" aria-label="Account access">
        <div className="auth-access__topline">
          <span>Studio access</span>
          <span className="system-state">Private beta</span>
        </div>

        <div className="auth-card">
          <div className="auth-card__header">
            <h2>{mode === 'login' ? 'Welcome back' : 'Create your account'}</h2>
            <p>
              {mode === 'login'
                ? `Sign in to your ${displayProductName(config?.brand?.productName)} workspace.`
                : 'Use the email address attached to your invitation.'}
            </p>
          </div>
          <button type="button" disabled={busy || !email} onClick={async () => {
            setBusy(true); setError(null);
            try { await api.request('/api/auth/request-password-reset', { method: 'POST', body: { email } }); setNotice('If this account exists, check your inbox for a recovery link.'); }
            catch (err) { setError(err.message); } finally { setBusy(false); }
          }}>Send password recovery email</button>

          <div className="auth-switch" role="group" aria-label="Account access mode">
            {config?.googleOAuthEnabled && <a className="button" href="/api/auth/google/start">Continue with Google</a>}
            <button
              type="button"
              className={mode === 'login' ? 'active' : ''}
              aria-pressed={mode === 'login'}
              onClick={() => { setMode('login'); setError(null); setNotice(null); }}
            >
              Sign in
            </button>
            <button
              type="button"
              className={mode === 'register' ? 'active' : ''}
              hidden={config?.approvalBetaEnabled}
              aria-pressed={mode === 'register'}
              onClick={() => { setMode('register'); setError(null); setNotice(null); }}
            >
              Use invitation
            </button>
          </div>

          <Notice kind="error">{error}</Notice>
          <Notice>{notice}</Notice>

          <form onSubmit={submit} className="auth-form">
            <label>
              <span>Email address</span>
              <input
                type="email"
                required
                autoComplete="email"
                value={email}
                placeholder="you@studio.com"
                onChange={(event) => setEmail(event.target.value)}
              />
            </label>
            <label>
              <span>Password</span>
              <input
                type="password"
                required
                minLength={12}
                autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                value={password}
                placeholder="12 characters minimum"
                onChange={(event) => setPassword(event.target.value)}
              />
            </label>
            {mode === 'register' && (
              <label>
                <span>Invitation code</span>
                <input
                  required
                  value={code}
                  placeholder="Paste your private code"
                  onChange={(event) => setCode(event.target.value)}
                />
              </label>
            )}
            <Button type="submit" className="action-button action-button--wide" disabled={busy}>
              {busy ? <LoaderCircle size={17} className="spin" /> : <ArrowRight size={17} />}
              {busy ? 'Signing in…' : mode === 'register' ? 'Create account' : 'Sign in'}
            </Button>
          </form>

          <p className="auth-card__foot">
            <ShieldCheck size={15} />
            Access stays limited during the private beta.
          </p>
          <nav className="auth-legal-links" aria-label="Legal information">
            <a href="/privacy">Privacy</a>
            <a href="/terms">Terms</a>
          </nav>
        </div>
      </section>
    </main>
  );
}

function StatusBadge({ status }) {
  const meta = STATUS_META[status] || { label: status || 'Unknown', tone: 'muted' };
  return (
    <span className={classNames('status-badge', `status-badge--${meta.tone}`)}>
      <i /> {meta.label}
    </span>
  );
}

function ClipCard({ clip, onChanged, onInspectScenes, sceneEditingEnabled }) {
  const previewButtonRef = useRef(null);
  const videoRef = useRef(null);
  const [autoplayMuted, setAutoplayMuted] = useState(false);
  const title = clipTitle(clip);
  const [previewUrl, setPreviewUrl] = useState(null);
  const [previewing, setPreviewing] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [exportingFormat, setExportingFormat] = useState(null);
  const [exportMenuOpen, setExportMenuOpen] = useState(false);
  const [releasing, setReleasing] = useState(false);
  const [error, setError] = useState(null);

  const exportNLE = async (format) => {
    setError(null);
    setExportingFormat(format);
    try {
      const url = await clipExportUrl(clip.id, format);
      const ext = format === 'premiere' ? 'xml' : format;
      const baseName = (clip.name || 'clip').replace(/\.[^/.]+$/, '');
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `${baseName}_${format}.${ext}`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setError(err.message || 'Export failed.');
    } finally {
      setExportingFormat(null);
      setExportMenuOpen(false);
    }
  };

  // Taking a held video is the moment the credits are actually charged, so
  // the list is refreshed afterwards rather than patched locally: the balance
  // the creator then reads is the server's, not this component's guess at it.
  const release = async (target) => {
    setError(null);
    setReleasing(true);
    try {
      await api.releaseOwnClip(target.id);
      await onChanged?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setReleasing(false);
    }
  };

  const closePreview = () => {
    setPreviewUrl(null);
    setAutoplayMuted(false);
  };

  useEffect(() => () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
  }, [previewUrl]);

  const preview = async () => {
    setError(null);
    setPreviewing(true);
    try {
      setPreviewUrl(await clipPreviewUrl(clip.id));
    } catch (err) {
      setError(err.message);
    } finally {
      setPreviewing(false);
    }
  };

  const download = async () => {
    setError(null);
    setDownloading(true);
    try {
      const url = await clipDownloadUrl(clip.id);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = clip.name || 'clip.mp4';
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setError(err.message);
    } finally {
      setDownloading(false);
    }
  };

  // The server withholds both paths for an export that is not deliverable, so
  // the card has nothing to link to. Reading THAT rather than re-deriving the
  // rule here is what keeps the interface from drifting out of step with the
  // gate: if the server would refuse, there is no control to press. A
  // disabled button beside an explanation still reads as "ready but broken";
  // no control at all reads as "not ready yet", which is the true statement.
  const withheld = clip.held || !clip.downloadPath;

  return (
    <>
      <article className={`clip-card${withheld ? ' clip-card--withheld' : ''}`}>
        {withheld ? (
          <div className="clip-card__visual clip-card__visual--withheld">
            <span className="clip-card__frame-lines" aria-hidden="true" />
            <span className="clip-card__ratio">9:16</span>
          </div>
        ) : (
        <button ref={previewButtonRef} type="button" className="clip-card__visual" onClick={preview} disabled={previewing} aria-label={`Preview ${title}`}>
          <span className="clip-card__frame-lines" aria-hidden="true" />
          <span className="clip-card__play" aria-hidden="true">
            {previewing ? <LoaderCircle size={20} className="spin" /> : <Play size={19} fill="currentColor" />}
          </span>
          <span className="clip-card__ratio">9:16</span>
          {clip.score && <span className="clip-card__score">{clip.score} score</span>}
        </button>
        )}
        <div className="clip-card__body">
          <div>
            <p className="clip-card__name">{title}</p>
            <p className="clip-card__meta">
              {[formatDuration(clip.durationSeconds), formatBytes(clip.sizeBytes)].filter(Boolean).join(' · ')}
            </p>
          </div>
          {!withheld && (
            <div className="clip-card__actions" style={{ display: 'flex', alignItems: 'center', gap: '6px', position: 'relative' }}>
              <button
                type="button"
                className="icon-button"
                onClick={download}
                disabled={downloading}
                title="Download MP4 video"
                aria-label="Download clip"
              >
                {downloading ? <LoaderCircle size={17} className="spin" /> : <Download size={17} />}
              </button>

              <div style={{ position: 'relative' }}>
                <button
                  type="button"
                  className="icon-button"
                  onClick={() => setExportMenuOpen(prev => !prev)}
                  disabled={Boolean(exportingFormat)}
                  title="Export to Professional NLE (DaVinci Resolve, Premiere Pro)"
                  style={{ color: exportMenuOpen ? '#3b82f6' : 'inherit', background: exportMenuOpen ? 'rgba(59,130,246,0.15)' : undefined }}
                  aria-label="Export to NLE"
                >
                  {exportingFormat ? <LoaderCircle size={16} className="spin" /> : <Scissors size={16} />}
                </button>

                {exportMenuOpen && (
                  <div
                    style={{
                      position: 'absolute',
                      bottom: '100%',
                      right: 0,
                      marginBottom: '8px',
                      background: '#181b22',
                      border: '1px solid rgba(255,255,255,0.12)',
                      borderRadius: '8px',
                      padding: '4px',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: '2px',
                      minWidth: '180px',
                      boxShadow: '0 8px 24px rgba(0,0,0,0.5)',
                      zIndex: 30,
                    }}
                  >
                    <div style={{ padding: '6px 8px', fontSize: '10px', textTransform: 'uppercase', letterSpacing: '0.05em', color: 'var(--ink3, #888)', fontWeight: 600 }}>
                      Pro NLE Export
                    </div>
                    <button
                      type="button"
                      onClick={() => exportNLE('fcpxml')}
                      disabled={Boolean(exportingFormat)}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: '8px',
                        padding: '6px 10px',
                        background: 'transparent',
                        border: 'none',
                        color: 'var(--ink1, #eee)',
                        fontSize: '12px',
                        borderRadius: '6px',
                        cursor: 'pointer',
                        textAlign: 'left',
                        width: '100%',
                      }}
                      onMouseEnter={e => e.currentTarget.style.background = 'rgba(255,255,255,0.06)'}
                      onMouseLeave={e => e.currentTarget.style.background = 'transparent'}
                    >
                      <span>🎬</span>
                      <span>DaVinci Resolve (.fcpxml)</span>
                    </button>

                    <button
                      type="button"
                      onClick={() => exportNLE('premiere')}
                      disabled={Boolean(exportingFormat)}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: '8px',
                        padding: '6px 10px',
                        background: 'transparent',
                        border: 'none',
                        color: 'var(--ink1, #eee)',
                        fontSize: '12px',
                        borderRadius: '6px',
                        cursor: 'pointer',
                        textAlign: 'left',
                        width: '100%',
                      }}
                      onMouseEnter={e => e.currentTarget.style.background = 'rgba(255,255,255,0.06)'}
                      onMouseLeave={e => e.currentTarget.style.background = 'transparent'}
                    >
                      <span>🎥</span>
                      <span>Premiere Pro (.xml)</span>
                    </button>

                    <button
                      type="button"
                      onClick={() => exportNLE('edl')}
                      disabled={Boolean(exportingFormat)}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: '8px',
                        padding: '6px 10px',
                        background: 'transparent',
                        border: 'none',
                        color: 'var(--ink1, #eee)',
                        fontSize: '12px',
                        borderRadius: '6px',
                        cursor: 'pointer',
                        textAlign: 'left',
                        width: '100%',
                      }}
                      onMouseEnter={e => e.currentTarget.style.background = 'rgba(255,255,255,0.06)'}
                      onMouseLeave={e => e.currentTarget.style.background = 'transparent'}
                    >
                      <span>📋</span>
                      <span>CMX EDL (.edl)</span>
                    </button>
                  </div>
                )}
              </div>

              {sceneEditingEnabled && (
                <button
                  type="button"
                  className="icon-button"
                  onClick={() => onInspectScenes?.(clip)}
                  title="Inspect visual scenes"
                  aria-label="Inspect visual scenes"
                >
                  <Film size={16} />
                </button>
              )}
            </div>
          )}
        </div>
        <SceneReviewNotice clip={clip} onRelease={release} busy={releasing} onInspectScenes={onInspectScenes} sceneEditingEnabled={sceneEditingEnabled} />
        {clip.expiresAt && (
          <p className="clip-card__expiry"><Clock3 size={12} /> Kept until {formatDate(clip.expiresAt)}</p>
        )}
        {/* Reported from the export's own record of what spoke, not from
            what was requested - those differ whenever something fell back. */}
        {clip.narrationProvider === 'deepgram' && clip.voice && (
          <p className="clip-card__expiry">Narrated by {clip.voice}</p>)}
        {clip.voiceCommercialStatus === 'unverified' && clip.narrationProvider !== 'deepgram' && (
          <p className="clip-card__expiry">Local test narration · Commercial use unverified</p>)}
        <QualityReview review={clip.qualityReview} clipId={clip.id} />
        {clip.narration?.some((item) => item.provider === 'deepgram') && <p className="clip-card__expiry">AI-generated narration · Deepgram · Provider terms apply</p>}
        {clip.attribution?.length > 0 && (
          <details className="clip-card__credits">
            <summary>Visual credits</summary>
            <ol>
              {clip.attribution.map((item, index) => (
                <li key={`${item.provider}-${item.asset_id}-${index}`}>
                  <strong>{item.provider === 'rshorts-generated'
                    ? 'Generated visual'
                    : item.provider === 'cloudflare' ? 'AI-generated image (beta)' : item.provider}</strong>
                  {item.author && <span> by {item.author}</span>}
                  {item.license && <small>{item.license}</small>}
                  {item.changes && <small>{item.changes}</small>}
                  {item.license_url && <a href={item.license_url} target="_blank" rel="noreferrer">License</a>}
                  {item.attribution_url && (
                    <a href={item.attribution_url} target="_blank" rel="noreferrer">Source</a>
                  )}
                </li>
              ))}
            </ol>
          </details>
        )}
        {error && <p className="inline-error" role="alert">{error}</p>}
      </article>

      <Dialog.Root open={Boolean(previewUrl)} onOpenChange={(open) => { if (!open) closePreview(); }}>
        <Dialog.Portal>
          <Dialog.Overlay className="preview-modal__backdrop" />
          <Dialog.Content className="preview-modal__panel" aria-describedby={undefined}
            onCloseAutoFocus={(event) => { event.preventDefault(); previewButtonRef.current?.focus(); }}>
            <div className="preview-modal__bar">
              <div>
                <span className="section-index">PRIVATE PREVIEW</span>
                <Dialog.Title>{title}</Dialog.Title>
              </div>
              <button type="button" className="icon-button" onClick={closePreview} aria-label="Close preview">
                <X size={18} />
              </button>
            </div>
            <div style={{ position: 'relative', width: '100%', display: 'flex', flexDirection: 'column', alignItems: 'center', background: '#000', borderRadius: '12px', overflow: 'hidden' }}>
              <video
                ref={videoRef}
                src={previewUrl}
                controls
                playsInline
                preload="auto"
                style={{ maxHeight: '72vh', width: 'auto', display: 'block', borderRadius: '8px' }}
                onLoadedMetadata={(e) => {
                  e.currentTarget.muted = false;
                  e.currentTarget.volume = 1.0;
                  // Attempt unmuted playback; if browser requires user gesture, stay paused without forcing mute
                  const p = e.currentTarget.play();
                  if (p !== undefined) {
                    p.catch(() => {
                      if (videoRef.current) {
                        videoRef.current.muted = false;
                        videoRef.current.volume = 1.0;
                      }
                      setAutoplayMuted(true);
                    });
                  }
                }}
                onPlay={(e) => {
                  e.currentTarget.muted = false;
                  e.currentTarget.volume = 1.0;
                  setAutoplayMuted(false);
                }}
              />
              {autoplayMuted && (
                <div
                  style={{
                    position: 'absolute',
                    inset: 0,
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    justifyContent: 'center',
                    background: 'rgba(0, 0, 0, 0.45)',
                    backdropFilter: 'blur(2px)',
                    zIndex: 15,
                    cursor: 'pointer',
                  }}
                  onClick={() => {
                    if (videoRef.current) {
                      videoRef.current.muted = false;
                      videoRef.current.volume = 1.0;
                      videoRef.current.play().catch(() => {});
                    }
                    setAutoplayMuted(false);
                  }}
                >
                  <button
                    type="button"
                    style={{
                      padding: '12px 24px',
                      borderRadius: '30px',
                      background: 'linear-gradient(135deg, #2563eb 0%, #1d4ed8 100%)',
                      border: '1px solid rgba(255, 255, 255, 0.3)',
                      color: '#fff',
                      fontSize: '15px',
                      fontWeight: 700,
                      cursor: 'pointer',
                      display: 'flex',
                      alignItems: 'center',
                      gap: '8px',
                      boxShadow: '0 8px 24px rgba(37, 99, 235, 0.5)',
                      transition: 'transform 0.15s ease',
                    }}
                  >
                    <Play size={18} fill="#fff" /> Play Short (with Audio)
                  </button>
                  <span style={{ marginTop: '8px', fontSize: '12px', color: 'rgba(255,255,255,0.75)' }}>
                    Browser audio policy requires click to activate sound
                  </span>
                </div>
              )}
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}

function JobCard({ job, onCancel, onInspectScenes, sceneEditingEnabled }) {
  const [clips, setClips] = useState([]);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState(null);
  const active = !TERMINAL.has(job.status);

  const load = useCallback(async () => {
    try {
      const out = await api.status(job.id);
      setClips(out.clips || []);
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, [job.id]);

  useEffect(() => {
    if (open || job.status === 'succeeded') load();
  }, [open, load, job.status]);

  const meta = STATUS_META[job.status] || STATUS_META.queued;
  const toolStages = job.kind === 'faceless'
    ? { selecting: 'Writing your script', transcribing: 'Recording narration', reframing: 'Building visual scenes' }
    : job.kind === 'ranking' ? { selecting: 'Ranking your sources', reframing: 'Assembling the countdown' } : {};
  // While queued the position is the only informative thing to say; the stage
  // is "waiting" by definition and repeating that explains nothing.
  const queued = queueLine(job.queuePosition);
  const stage = queued
    || toolStages[job.stage] || STAGE_LABELS[job.stage]
    || (active ? 'Preparing your clips' : meta.label);

  return (
    <article className={classNames('job-card', active && 'job-card--active')}>
      <div className="job-card__accent" aria-hidden="true" />
      <div className="job-card__main">
        <div className="job-card__identity">
          <div className="job-card__reel" aria-hidden="true">
            <Film size={19} />
          </div>
          <div>
            <div className="job-card__title-row">
              <h3>{clips[0] ? clipTitle(clips[0]) : job.title || (job.kind === 'faceless' ? 'Faceless video' : job.kind === 'ranking' ? 'Countdown video' : 'Video clips')}</h3>
              <StatusBadge status={job.status} />
            </div>
            <p>{formatDate(job.createdAt)}</p>
          </div>
        </div>

        <div className="job-card__actions">
          {active && (
            <button type="button" className="text-button text-button--danger" onClick={() => onCancel(job.id)}>
              Cancel
            </button>
          )}
          <button type="button" className="text-button" onClick={() => setOpen((value) => !value)} aria-expanded={open}>
            {open ? 'Close' : job.status === 'succeeded' ? 'View clips' : 'Details'}
            <ChevronDown size={15} className={open ? 'rotate' : ''} />
          </button>
        </div>
      </div>

      {active && <div className="job-progress">
        <div className="job-progress__copy">
          <span>{job.cancelRequested && active ? 'Stopping after this stage' : stage}</span>
          <strong>{Math.round(job.progress || 0)}%</strong>
        </div>
        <div className="job-progress__track" aria-label={`Job progress ${Math.round(job.progress || 0)} percent`}>
          <span style={{ width: `${job.progress || 0}%` }} />
        </div>
        <div className="pipeline-steps" aria-hidden="true">
          {[
            { id: 'prep', name: 'Draft' },
            { id: 'voice', name: 'Voice' },
            { id: 'stock', name: 'Visuals' },
            { id: 'subs', name: 'Subtitles' },
            { id: 'render', name: 'Render' },
          ].map((item, sIdx) => {
            const progress = job.progress || 0;
            const currentIdx = progress >= 85 ? 4 : progress >= 60 ? 3 : progress >= 35 ? 2 : progress >= 15 ? 1 : 0;
            const isPast = sIdx < currentIdx;
            const isCurrent = sIdx === currentIdx;
            return (
              <div key={item.id} className={`pipeline-step ${isPast ? 'is-past' : ''} ${isCurrent ? 'is-current' : ''}`}>
                <span className="pipeline-step__bullet">{isPast ? <Check size={10} /> : sIdx + 1}</span>
                <span className="pipeline-step__label">{item.name}</span>
              </div>
            );
          })}
        </div>
      </div>}

      {job.status === 'failed' && (
        <Notice kind="error">{job.error?.message || 'Processing stopped before your clips were ready.'}</Notice>
      )}
      {job.status === 'cancelled' && (
        <p className="job-card__message">The credit hold has been released.</p>
      )}

      {open && (
        <div className="job-card__drawer">
          <p className="job-reference">Reference {shortId(job.id)} · Attempt {Math.max(job.attempts || 1, 1)}</p>
          {clips.length ? (
            <div className="clip-grid">
              {clips.map((clip) => <ClipCard key={clip.id} clip={clip} onChanged={load} onInspectScenes={onInspectScenes} sceneEditingEnabled={sceneEditingEnabled} />)}
            </div>
          ) : (
            <div className="drawer-empty">
              {active ? <LoaderCircle size={18} className="spin" /> : <Film size={18} />}
              <span>{active ? 'Clips will appear after the render.' : 'No exports were created.'}</span>
            </div>
          )}
          {error && <p className="inline-error" role="alert">{error}</p>}
        </div>
      )}
    </article>
  );
}

function UploadPanel({ config, entitlements, busy, onCreate, sourceIntent }) {
  const [file, setFile] = useState(null);
  const [sourceMode, setSourceMode] = useState('file');
  const [youtubeUrl, setYoutubeUrl] = useState('');
  const [rightsConfirmed, setRightsConfirmed] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [targetClips, setTargetClips] = useState(3);
  const [duration, setDuration] = useState('15-45');
  const inputRef = useRef(null);
  const [minSeconds, maxSeconds] = duration.split('-').map(Number);

  useEffect(() => {
    if (sourceIntent === 'youtube' && config?.youtubeIngestionEnabled) {
      setSourceMode('youtube');
    }
  }, [config?.youtubeIngestionEnabled, sourceIntent]);

  const choose = (nextFile) => {
    if (nextFile) setFile(nextFile);
  };

  const submit = async () => {
    if (sourceMode === 'file' && !file) {
      inputRef.current?.click();
      return;
    }
    if (sourceMode === 'youtube' && (!youtubeUrl.trim() || !rightsConfirmed)) return;
    const source = sourceMode === 'youtube'
      ? { type: 'youtube', url: youtubeUrl.trim(), acknowledged: rightsConfirmed }
      : { type: 'file', file };
    const created = await onCreate(source, {
      targetClips,
      clipMinSeconds: minSeconds,
      clipMaxSeconds: maxSeconds,
    });
    if (created) {
      setFile(null);
      setYoutubeUrl('');
      setRightsConfirmed(false);
      if (inputRef.current) inputRef.current.value = '';
    }
  };

  return (
    <section className="upload-panel" aria-labelledby="new-cut-title">
      <div className="panel-heading">
        <div>
          <h2 id="new-cut-title">Create clips</h2>
          <p className="panel-description">Choose a video to get started.</p>
        </div>
        <span className="panel-heading__mark"><WandSparkles size={18} /></span>
      </div>

      <Tabs value={sourceMode} onValueChange={setSourceMode}>
      <TabsList aria-label="Video source">
        <TabsTrigger value="file" disabled={busy}>
          <UploadCloud size={15} /> Upload file
        </TabsTrigger>
        {config?.youtubeIngestionEnabled && (
          <TabsTrigger value="youtube" disabled={busy}>
            <Youtube size={16} /> YouTube link
          </TabsTrigger>
        )}
      </TabsList>

      <TabsContent value={sourceMode}>
      {sourceMode === 'file' ? (
        <div
          className={classNames('drop-zone', dragging && 'drop-zone--dragging', file && 'drop-zone--selected')}
          onDragEnter={(event) => { event.preventDefault(); setDragging(true); }}
          onDragOver={(event) => event.preventDefault()}
          onDragLeave={() => setDragging(false)}
          onDrop={(event) => {
            event.preventDefault();
            setDragging(false);
            choose(event.dataTransfer.files?.[0]);
          }}
        >
          <input
            ref={inputRef}
            type="file"
            accept="video/*"
            onChange={(event) => choose(event.target.files?.[0])}
            disabled={busy}
            tabIndex={-1}
          />
          <button type="button" className="drop-zone__target" onClick={() => inputRef.current?.click()} disabled={busy}>
            <span className="drop-zone__icon"><UploadCloud size={24} /></span>
            {file ? (
              <>
                <strong>{file.name}</strong>
                <span>{formatBytes(file.size)} · Click to replace</span>
              </>
            ) : (
              <>
                <strong>Drop a video here</strong>
                <span>or choose a file from your computer</span>
              </>
            )}
          </button>
          <div className="drop-zone__film" aria-hidden="true">
            {Array.from({ length: 6 }).map((_, index) => <i key={index} />)}
          </div>
        </div>
      ) : (
        <div className="youtube-source">
          <div className="youtube-source__mark" aria-hidden="true">
            <Youtube size={31} />
            <span>Import from YouTube</span>
          </div>
          <label>
            <span>YouTube video URL</span>
            <input
              type="url"
              value={youtubeUrl}
              placeholder="https://www.youtube.com/watch?v=..."
              onChange={(event) => setYoutubeUrl(event.target.value)}
              disabled={busy}
            />
          </label>
          <label className="rights-check">
            <input
              type="checkbox"
              checked={rightsConfirmed}
              onChange={(event) => setRightsConfirmed(event.target.checked)}
            />
            <span>I own this video or have permission to process it.</span>
          </label>
          <p>One video per link. Channels, playlists, live streams and non-YouTube URLs stay blocked.</p>
        </div>
      )}
      </TabsContent>
      </Tabs>

      <div className="cut-controls">
        <label>
          <span>Number of clips</span>
          <select value={targetClips} onChange={(event) => setTargetClips(Number(event.target.value))}>
            {[1, 2, 3, 4, 5].map((value) => <option key={value} value={value}>{value} clip{value > 1 ? 's' : ''}</option>)}
          </select>
        </label>
        <label>
          <span>Clip length</span>
          <select value={duration} onChange={(event) => setDuration(event.target.value)}>
            <option value="10-30">10 to 30 sec</option>
            <option value="15-45">15 to 45 sec</option>
            <option value="30-60">30 to 60 sec</option>
          </select>
        </label>
        <Button
          type="button"
          className="action-button"
          onClick={submit}
          disabled={busy || (sourceMode === 'youtube' && (!youtubeUrl.trim() || !rightsConfirmed))}
        >
          {busy ? <LoaderCircle size={17} className="spin" /> : <Sparkles size={17} />}
          {busy
            ? 'Sending to studio'
            : sourceMode === 'youtube'
              ? 'Cut YouTube video'
              : file ? 'Create clips' : 'Choose source'}
        </Button>
      </div>

      <div className="upload-panel__fineprint">
        <span><ShieldCheck size={14} /> You confirm you can process this video.</span>
        <span>{entitlements ? `${formatBytes(entitlements.maxUploadBytes)} max` : 'Loading upload limit…'}</span>
      </div>
    </section>
  );
}

function CreditPanel({ entitlements, activeJobs, onReset, busy }) {
  const remaining = entitlements?.creditsRemaining;
  const held = entitlements?.creditsHeld;

  return (
    <aside className="credit-panel" aria-labelledby="credit-title">
      <div className="panel-heading panel-heading--compact">
        <div>
          <h2 id="credit-title">Your plan</h2>
          <p className="panel-description">Private beta</p>
        </div>
        <Gauge size={19} />
      </div>

      <div className="credit-orbit">
        <div>
          <strong>{remaining ?? '…'}</strong>
          <span>available credits</span>
        </div>
      </div>

      <div className="capacity-list">
        <div>
          <span>Reserved for jobs</span>
          <strong>{held ?? '…'}</strong>
        </div>
        <div>
          <span>Active jobs</span>
          <strong>{entitlements ? activeJobs : '…'}</strong>
        </div>
        <div>
          <span>Concurrent jobs</span>
          <strong>{entitlements?.maxConcurrentJobs ?? '…'}</strong>
        </div>
      </div>

      <div className="retention-note">
        <Clock3 size={16} />
        <p>
          <strong>{entitlements?.retentionHours || 24} hour private storage</strong>
          <span>Download finished clips before they expire.</span>
        </p>
      </div>
      {onReset && <button type="button" className="text-button credit-topup" disabled={busy} onClick={onReset}>Top up test credits to 200 <ArrowRight size={14} /></button>}
    </aside>
  );
}

function EmptyQueue({ onStart }) {
  return (
    <div className="empty-queue">
      <div className="empty-queue__art" aria-hidden="true">
        <Sparkles size={24} />
      </div>
      <div>
        <h3>Your workspace is ready</h3>
        <p>Start with an AI-generated faceless video or upload an existing recording to extract viral clips.</p>
        <div style={{ display: 'flex', gap: 10, justifyContent: 'center', marginTop: 16, flexWrap: 'wrap' }}>
          <button type="button" className="action-button" onClick={() => onStart && onStart('faceless')}>
            <Captions size={15} /> Create Faceless Short
          </button>
          <button type="button" className="secondary-button" onClick={() => onStart && onStart('studio')}>
            <Scissors size={15} /> Upload Recording
          </button>
        </div>
      </div>
    </div>
  );
}

const TOOL_CATALOG = [
  {
    id: 'clips', name: 'Clip Generator', icon: Scissors,
  Search,
    status: 'Ready', tone: 'ready', active: true, mode: 'file',
    copy: 'Find moments in a recording and export captioned vertical clips.',
  },
  {
    id: 'youtube', name: 'YouTube Link', icon: Youtube,
    status: 'New', tone: 'new', active: true, mode: 'youtube',
    copy: 'Create clips from a YouTube video you have permission to use.',
  },
  {
    id: 'faceless', name: 'Faceless Video', icon: Captions,
    status: 'Private test', tone: 'testing', active: true, mode: 'faceless',
    copy: 'Build a narrated stock-footage short from a topic and visual direction.',
  },
  {
    id: 'ranking', name: 'Ranking Video', icon: LayoutGrid,
    status: 'Ready', tone: 'ready', active: true, mode: 'ranking',
    copy: 'Rank authorised YouTube videos with original audio. Review the selected moments before rendering.',
  },
  {
    id: 'ai-shorts', name: 'AI Shorts', icon: Sparkles,
    status: 'Not enabled', tone: 'testing',
    copy: 'Create product-led shorts with generated scripts, visuals and voice.',
  },
  {
    id: 'youtube-studio', name: 'YouTube Studio', icon: Film,
    status: 'Not enabled', tone: 'testing',
    copy: 'Develop titles, descriptions and thumbnail directions from one source.',
  },
  {
    id: 'editor', name: 'Clip Editor', icon: WandSparkles,
    status: 'Not enabled', tone: 'testing',
    copy: 'Refine captions, framing and hook treatments before download.',
  },
];

function ToolSuite({ onOpen, onUnavailable, capabilities }) {
  return (
    <section className="tools-section" aria-labelledby="tools-title">
      <div className="section-heading tools-heading">
        <div>
          <h2 id="tools-title">Create something new</h2>
        </div>
      </div>
      <div className="tool-grid">
        {TOOL_CATALOG.map((tool) => {
          const Icon = tool.icon;
          return (
            <button
              type="button"
              key={tool.id}
              className={classNames('tool-card', tool.active && 'tool-card--active')}
              onClick={() => tool.active ? onOpen(tool.mode) : onUnavailable(tool.name)}
            >
              <span className="tool-card__top">
                <span className="tool-card__icon"><Icon size={22} /></span>
                <span className={classNames('tool-card__status', `tool-card__status--${tool.tone}`)}>
                  <i /> {capabilities[tool.id]?.available === false ? 'Setup needed' : tool.status}
                </span>
              </span>
              <strong>{tool.name}</strong>
              <span className="tool-card__copy">{tool.copy}</span>
              <span className="tool-card__action">
                {tool.active ? <>Open tool <ArrowRight size={14} /></> : <>Not available in this beta <LockKeyhole size={13} /></>}
              </span>
            </button>
          );
        })}
      </div>
      <div className="tool-migration-note">
        <ShieldCheck size={18} />
        <div>
          <strong>Some tools need setup before you can use them.</strong>
          <p>Voice exports keep their private-test restrictions. Check each tool for availability.</p>
        </div>
      </div>
    </section>
  );
}

function WorkspaceSidebar({ config, user, view, changeView, signOut, onClose, facelessOnly, activeJobs = 0, clipsCount = 0 }) {
  const items = [
    { view: 'studio', label: 'Create clips', icon: Scissors },
    { view: 'faceless', label: 'Prompt to Short', icon: Sparkles },
    { view: 'ranking', label: 'Ranking video', icon: LayoutGrid },
    { view: 'exports', label: 'My exports', icon: Library },
    { view: 'tools', label: 'All tools', icon: WandSparkles },
  ].filter((item) => !facelessOnly
    || ['faceless', 'exports'].includes(item.view));
  return <>
    <div className="studio-sidebar__head">
      <ProductMark name={config?.brand?.productName} compact />
      {onClose && <button type="button" className="icon-button" onClick={onClose} aria-label="Close navigation"><X size={18} /></button>}
    </div>
    <div className="workspace-label"><span className="workspace-avatar">r</span><div>Your workspace<small>Private beta</small></div></div>
    <nav aria-label="Studio navigation">
      <p className="nav-label">Workspace</p>
      {items.map((item) => {
        const Icon = item.icon;
        const showActiveDot = item.view === 'studio' && activeJobs > 0;
        const showCount = item.view === 'exports' && clipsCount > 0;
        return <button type="button" key={item.view}
          className={view === item.view ? 'active' : ''} aria-current={view === item.view ? 'page' : undefined}
          onClick={() => { changeView(item.view); if (onClose) onClose(); }}>
          <Icon size={18} />
          <span>{item.label}</span>
          {showActiveDot && <span className="nav-badge nav-badge--active">{activeJobs}</span>}
          {showCount && <span className="nav-badge">{clipsCount}</span>}
        </button>;
      })}
    </nav>
    <div className="sidebar-note"><ShieldCheck size={18} /><strong>Keep your work private</strong><p>Only you can preview and download your exports.</p></div>
    <div className="studio-sidebar__foot">
      <div className="user-chip"><span>{user.email.slice(0, 1).toUpperCase()}</span><div><strong>{user.email}</strong><small>{user.role === 'admin' ? 'Workspace owner' : 'Beta member'}</small></div></div>
      <a href="/" className="sidebar-landing-link" style={{ display: "flex", alignItems: "center", gap: "8px", padding: "8px 12px", fontSize: "13px", color: "var(--ink2)", textDecoration: "none", borderRadius: "6px", marginBottom: "4px" }}><Globe size={16} /> <span>Product Overview</span></a>
      <button type="button" className="signout-button" onClick={signOut}><LogOut size={16} /> Sign out</button>
    </div>
  </>;
}

function LaunchPlanCard({ launch, config }) {
  if (!launch) return null;
  const brand = config?.brand || {};
  const support = brand.supportEmail && !brand.supportEmail.startsWith('[')
    ? brand.supportEmail : null;
  const price = launch.priceMonthly ?? 9;
  return (
    <section className="launch-plan" aria-label="Plan and pricing">
      <div className="launch-plan__card">
        <div className="launch-plan__tier">
          <span className="launch-plan__kicker">Free</span>
          <p><strong>{launch.dailyCredits ?? 0} credits refreshed daily</strong> — roughly one narrated short a day, on us. Your balance tops up automatically.</p>
        </div>
        <div className="launch-plan__tier launch-plan__tier--paid">
          <span className="launch-plan__kicker">Launch offer</span>
          <p className="launch-plan__price"><strong>${price}</strong>/month</p>
          <p>The launch price is locked for early creators.</p>
          {support && (
            <a className="launch-plan__cta"
               href={`mailto:${support}?subject=${encodeURIComponent(`Launch plan — $${price}/mo`)}`}>
              Claim the launch price <ArrowRight size={14} />
            </a>
          )}
        </div>
      </div>
    </section>
  );
}

function ProjectQueueSection({ jobs, filteredJobs, projectFilter, setProjectFilter, cancel, changeView, onInspectScenes, sceneEditingEnabled }) {
  return (
    <section className="queue-section" aria-labelledby="queue-title">
      <div className="section-heading">
        <div>
          <h2 id="queue-title">Recent projects & queue</h2>
        </div>
        <button type="button" className="text-button" onClick={() => changeView('exports')}>
          View all exports <ArrowRight size={14} />
        </button>
      </div>
      <Tabs value={projectFilter} onValueChange={setProjectFilter}>
        <TabsList aria-label="Filter projects">
          <TabsTrigger value="all">All projects ({jobs.length})</TabsTrigger>
          <TabsTrigger value="active">Processing ({jobs.filter(j => !TERMINAL.has(j.status)).length})</TabsTrigger>
          <TabsTrigger value="ready">Ready ({jobs.filter(j => j.status === 'succeeded').length})</TabsTrigger>
        </TabsList>
        <TabsContent value={projectFilter}>
          {filteredJobs.length ? (
            <div className="job-list">
              {filteredJobs.map((job) => <JobCard key={job.id} job={job} onCancel={cancel} onInspectScenes={onInspectScenes} sceneEditingEnabled={sceneEditingEnabled} />)}
            </div>
          ) : jobs.length ? (
            <div className="empty-filter">
              <Film size={22} />
              <p>{projectFilter === 'active' ? 'No videos are currently processing.' : 'No finished videos in this filter.'}</p>
            </div>
          ) : (
            <EmptyQueue onStart={changeView} />
          )}
        </TabsContent>
      </Tabs>
    </section>
  );
}

function StudioShell({ config, user, onSignedOut, launch }) {
  const [entitlements, setEntitlements] = useState(null);
  const [jobs, setJobs] = useState([]);
  const [clips, setClips] = useState([]);
  // Launch posture: when only the faceless tool is open, the studio opens on
  // it, and the clip/ranking views resolve to it no matter what an old tab
  // or a stale link asks for.
  const facelessOnly = Boolean(launch?.facelessOnly);
  const [view, setView] = useState(facelessOnly ? 'faceless' : 'studio');
  const [sourceIntent, setSourceIntent] = useState('file');
  const [menuOpen, setMenuOpen] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [capabilities, setCapabilities] = useState({});
  const [projectFilter, setProjectFilter] = useState('all');
  const [commandOpen, setCommandOpen] = useState(false);
  const [dismissedFailures, setDismissedFailures] = useState(() => new Set());
  const sceneEditingEnabled = Boolean(launch?.sceneLevelEditing || config?.sceneLevelEditingEnabled);
  const [inspectingClip, setInspectingClip] = useState(null);

  useEffect(() => {
    const handleKeyDown = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
        e.preventDefault();
        setCommandOpen((open) => !open);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  const refresh = useCallback(async () => {
    try {
      const results = await Promise.allSettled([
        api.entitlements(),
        api.jobs(),
        api.clips(),
        api.toolCapability('faceless'),
        // Under the faceless-only launch posture the server removes the
        // ranking routes from its allow-list, so asking for its capability
        // returned a 404 on EVERY refresh and filled the console. The posture
        // arrives on /api/auth/me for exactly this reason: the client should
        // not ask about a tool the server has already said does not exist.
        facelessOnly ? Promise.resolve(null) : api.toolCapability('ranking'),
      ]);
      const expired = results.find(result => result.status === 'rejected' && result.reason?.status === 401);
      if (expired) throw expired.reason;
      const [nextEntitlements, nextJobs, nextClips, faceless, ranking] = results.map(result => result.status === 'fulfilled' ? result.value : null);
      if (nextEntitlements) setEntitlements(nextEntitlements);
      if (nextJobs) setJobs(nextJobs.jobs || []);
      if (nextClips) setClips(nextClips.clips || []);
      setCapabilities({ faceless, ranking });
      const failed = results.slice(0, 3).find(result => result.status === 'rejected');
      if (failed && !entitlements) setError(failed.reason?.message || 'Failed to load account details.');
    } catch (err) {
      if (err.status === 401) onSignedOut();
      else setError(err.message);
    }
  }, [onSignedOut, facelessOnly]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  // Every poll is four authenticated requests, and each one opens a fresh
  // database connection (~0.5-1s from this host) and writes the session's
  // last-seen time. At a flat 5s an idle tab made ~48 of those a minute, which
  // is most of the API's traffic. So: 5s only while a video is actually being
  // made, 30s otherwise, and nothing at all from a hidden tab - it catches up
  // the moment it is looked at again.
  const hasActiveJob = (entitlements?.activeJobCount ?? 0) > 0
    || jobs.some((job) => !TERMINAL.has(job.status));
  useEffect(() => {
    const whenVisible = () => { if (!document.hidden) refresh(); };
    const pollId = setInterval(whenVisible, hasActiveJob ? 5000 : 30000);
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', whenVisible);
    return () => {
      clearInterval(pollId);
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', whenVisible);
    };
  }, [refresh, hasActiveJob]);

  const create = async (source, options) => {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      if (source.type === 'file' && entitlements && source.file.size > entitlements.maxUploadBytes) {
        throw new Error(`That file is larger than your ${formatBytes(entitlements.maxUploadBytes)} limit.`);
      }
      const upload = source.type === 'youtube'
        ? await api.youtubeSource(source.url, source.acknowledged)
        : await api.upload(source.file);
      await api.createJob(upload.uploadId, `${upload.uploadId}:1`, options);
      setNotice('Your video is queued. You can follow its progress below.');
      await refresh();
      return true;
    } catch (err) {
      setError(err.message);
      await refresh();
      return false;
    } finally {
      setBusy(false);
    }
  };

  const cancel = async (id) => {
    setError(null);
    try {
      await api.cancel(id);
      setNotice('The worker will stop after its current stage.');
      await refresh();
    } catch (err) {
      setError(err.message);
    }
  };

  const createTool = async (kind, body) => {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await api.createTool(kind, body);
      setNotice('Your video is in the queue. Follow its progress below.');
      setView('studio');
      await refresh();
      return true;
    } catch (err) {
      setError(err.message);
      await refresh();
      return false;
    } finally { setBusy(false); }
  };

  const resetCredits = async () => {
    setError(null);
    setBusy(true);
    try {
      const result = await api.resetOwnCredits();
      setNotice(`Added ${result.granted} test credits. Available balance: ${result.balance}. Active jobs were kept.`);
      await refresh();
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  };

  const signOut = async () => {
    try {
      await api.logout();
    } finally {
      onSignedOut();
    }
  };

  const activeJobs = entitlements?.activeJobCount ?? jobs.filter((job) => !TERMINAL.has(job.status)).length;
  const currentActiveJob = jobs.find((job) => !TERMINAL.has(job.status));
  const recentFailedJob = jobs.find((job) => 
    job.status === 'failed' && 
    !dismissedFailures.has(job.id) &&
    job.createdAt && (Date.now() - new Date(job.createdAt).getTime() < 3600 * 1000)
  );

  const dismissFailure = useCallback((id) => {
    setDismissedFailures((prev) => {
      const next = new Set(prev);
      next.add(id);
      return next;
    });
  }, []);

  const viewTitles = { studio: 'Create clips', tools: 'All tools', faceless: 'Prompt to Short', ranking: 'Ranking video', exports: 'My exports' };
  const filteredJobs = jobs.filter((job) => projectFilter === 'all' || (projectFilter === 'active' ? !TERMINAL.has(job.status) : job.status === 'succeeded'));
  const activeView = facelessOnly && ['studio', 'tools', 'ranking'].includes(view) ? 'faceless' : view;

  const changeView = (nextView, nextSourceIntent) => {
    if (nextSourceIntent) setSourceIntent(nextSourceIntent);
    setView(nextView);
    setMenuOpen(false);
    window.scrollTo({ top: 0, behavior: 'instant' });
  };

  return (
    <div className="studio-shell">
      <a className="skip-link" href="#studio-main">Skip to workspace</a>
      <aside className="studio-sidebar">
        <WorkspaceSidebar {...{ config, user, view: activeView, changeView, signOut, facelessOnly, activeJobs, clipsCount: clips.length }} />
      </aside>

      <main className="studio-main" id="studio-main">
        <header className="studio-topbar">
          <Dialog.Root open={menuOpen} onOpenChange={setMenuOpen}>
            <Dialog.Trigger asChild><button type="button" className="menu-button" aria-label="Open navigation"><Menu size={20} /></button></Dialog.Trigger>
            <Dialog.Portal>
              <Dialog.Overlay className="mobile-scrim" />
              <Dialog.Content className="mobile-sidebar" aria-describedby={undefined}>
                <Dialog.Title className="sr-only">Workspace navigation</Dialog.Title>
                <WorkspaceSidebar {...{ config, user, view: activeView, changeView, signOut, facelessOnly, activeJobs, clipsCount: clips.length }} onClose={() => setMenuOpen(false)} />
              </Dialog.Content>
            </Dialog.Portal>
          </Dialog.Root>
          <div className="topbar-state">
            <span>Workspace</span>
            <span className="topbar-state__rule" />
            <span>{viewTitles[activeView]}</span>
          </div>

          <div className="topbar-center">
            <button
              type="button"
              className="topbar-search-trigger"
              onClick={() => setCommandOpen(true)}
              aria-label="Search actions or topics"
            >
              <Search size={14} />
              <span>Search or jump to...</span>
              <kbd>⌘K</kbd>
            </button>
            {activeJobs > 0 && (
              <button
                type="button"
                className="topbar-active-job"
                onClick={() => { changeView('studio'); setProjectFilter('active'); }}
                title="View active rendering job"
              >
                <span className="topbar-active-pulse" />
                <span>{activeJobs} processing</span>
              </button>
            )}
          </div>

          <div className="topbar-account">
            <Button
              type="button"
              className="action-button topbar-create-cta"
              onClick={() => changeView('faceless')}
            >
              <Sparkles size={14} />
              <span>New Short</span>
            </Button>
            <span className="topbar-credit-badge">
              <i />
              {entitlements?.creditsRemaining ?? '—'} credits
            </span>
            <span className="topbar-email" title={user.email}>{user.email}</span>
            <span className="topbar-avatar" title={user.email}>{user.email.slice(0, 1).toUpperCase()}</span>
          </div>
        </header>

        <div className="studio-content">
          <div className="studio-intro">
            <div>
              <h1>{activeView === 'studio' ? 'Make more from your videos' : viewTitles[activeView]}</h1>
              <p>
                {activeView === 'studio'
                  ? 'Create captioned clips from a recording or a YouTube link.'
                  : activeView === 'tools'
                    ? 'Choose a format for your next video.'
                    : activeView === 'faceless' ? 'Start with a topic. Create a narrated short with matching scenes.'
                    : activeView === 'ranking' ? 'Combine your sources into a captioned countdown.'
                    : 'Preview and download your finished videos before they expire.'}
              </p>
            </div>
            {activeView === 'studio' && <Button className="secondary-button" onClick={() => changeView('tools')}>Explore tools <ArrowRight size={16} /></Button>}
          </div>

          <div className="message-stack" aria-live="polite">
            {activeJobs > 0 && <Notice>{entitlements?.activeJobs?.map(job => `${job.kind}: ${STAGE_LABELS[job.stage] || job.stage || 'Queued'} (${job.progress}%)`).join(' · ')} · {activeJobs} of {entitlements?.maxConcurrentJobs || 1} job slots occupied.</Notice>}
            <Notice kind="error" onDismiss={() => setError(null)}>{error}</Notice>
            <Notice onDismiss={() => setNotice(null)}>{notice}</Notice>
          </div>

          {activeView === 'studio' ? (
            <>
              {jobs.filter(job => job.review).map(job => <RankingReview key={job.id} job={job} onDone={refresh} />)}
              <div className="quick-tools" aria-label="Other ways to create">
                <button type="button" onClick={() => changeView('faceless')}><span className="quick-tools__icon"><Captions size={20} /></span><span><strong>Faceless video</strong><small>Turn a topic into a narrated short</small></span><ArrowRight size={16} /></button>
                {!facelessOnly && <button type="button" onClick={() => changeView('ranking')}><span className="quick-tools__icon"><LayoutGrid size={20} /></span><span><strong>Ranking video</strong><small>Build a countdown from your sources</small></span><ArrowRight size={16} /></button>}
              </div>
              <ProcessingMonitor
                activeJob={currentActiveJob}
                recentFailedJob={recentFailedJob}
                onCancel={cancel}
                onRetry={refresh}
                onDismiss={recentFailedJob ? () => dismissFailure(recentFailedJob.id) : undefined}
              />
              <div className="studio-grid">
                <UploadPanel config={config} entitlements={entitlements} busy={busy} onCreate={create} sourceIntent={sourceIntent} />
                <CreditPanel entitlements={entitlements} activeJobs={activeJobs} busy={busy} onReset={user.role === 'admin' ? resetCredits : undefined} />
              </div>
              <ProjectQueueSection
                jobs={jobs}
                filteredJobs={filteredJobs}
                projectFilter={projectFilter}
                setProjectFilter={setProjectFilter}
                cancel={cancel}
                changeView={changeView}
                onInspectScenes={setInspectingClip}
                sceneEditingEnabled={sceneEditingEnabled}
              />
            </>
          ) : activeView === 'tools' ? (
            <ToolSuite
              capabilities={capabilities}
              onOpen={(mode) => ['faceless', 'ranking'].includes(mode) ? changeView(mode) : changeView('studio', mode)}
              onUnavailable={(name) => setNotice(`${name} is not available in this beta yet.`)}
            />
          ) : activeView === 'faceless' ? (
            <>
              {facelessOnly && <LaunchPlanCard launch={launch} />}
              <ProcessingMonitor
                activeJob={currentActiveJob}
                recentFailedJob={recentFailedJob}
                onCancel={cancel}
                onRetry={refresh}
                onDismiss={recentFailedJob ? () => dismissFailure(recentFailedJob.id) : undefined}
              />
              <StoryStudio key={activeView} capability={capabilities[activeView]} entitlements={entitlements}
                activeJobs={activeJobs} busy={busy} onCreate={createTool} onBack={facelessOnly ? undefined : () => changeView('tools')} />
              <ProjectQueueSection
                jobs={jobs}
                filteredJobs={filteredJobs}
                projectFilter={projectFilter}
                setProjectFilter={setProjectFilter}
                cancel={cancel}
                changeView={changeView}
                onInspectScenes={setInspectingClip}
                sceneEditingEnabled={sceneEditingEnabled}
              />
            </>
          ) : activeView === 'ranking' ? (
            <CreationPanel key={view} kind={view} capability={capabilities[view]} entitlements={entitlements}
              activeJobs={activeJobs} busy={busy} onCreate={createTool} onBack={() => changeView('tools')} />
          ) : (
            <section className="library-section" aria-labelledby="library-title">
              <div className="section-heading">
                <div>
                  <h2 id="library-title">Finished videos</h2>
                </div>
                <span>{clips.length} file{clips.length === 1 ? '' : 's'}</span>
              </div>
              {clips.length ? (
                <div className="library-grid">
                  {clips.map((clip) => <ClipCard key={clip.id} clip={clip} onChanged={refresh} onInspectScenes={setInspectingClip} sceneEditingEnabled={sceneEditingEnabled} />)}
                </div>
              ) : (
                <div className="library-empty">
                  <Film size={26} />
                  <h3>No exports yet.</h3>
                  <p>Finished clips will collect here.</p>
                  {!facelessOnly && (
                    <button type="button" className="text-button" onClick={() => changeView('studio')}>
                      Create clips <ArrowRight size={15} />
                    </button>
                  )}
                </div>
              )}
            </section>
          )}

          <footer className="studio-footer">
            <span><LockKeyhole size={13} /> Private workspace</span>
            <span><HardDrive size={13} /> {entitlements?.retentionHours || 24}h retention</span>
            <a href="/privacy">Privacy</a>
            <a href="/terms">Terms</a>
            <a href="/ui-licenses.txt" target="_blank" rel="noreferrer">Open-source UI</a>
          </footer>
        </div>
      </main>
      <SceneInspector
        clip={inspectingClip}
        open={Boolean(inspectingClip)}
        onClose={() => setInspectingClip(null)}
      />
      <CommandPalette
        open={commandOpen}
        onOpenChange={setCommandOpen}
        changeView={changeView}
        onStartTopic={(_topic) => {
          changeView('faceless');
        }}
      />
    </div>
  );
}

function LoadingScreen() {
  return (
    <div className="loading-screen">
      <span className="loading-screen__mark"><Scissors size={22} /></span>
      <span className="loading-screen__line"><i /></span>
      <p>Opening studio</p>
    </div>
  );
}

const LEGAL_COPY = {
  privacy: {
    eyebrow: 'Your data',
    title: 'Privacy notice',
    intro: 'This notice explains the information {product} uses to operate the private beta.',
    sections: [
      ['Information we handle', 'We store your account email, beta application, sign-in records, credit history, job details, uploaded source information and generated files. Security records may include a one-way hash derived from an IP address.'],
      ['How we use it', 'We use this information to authenticate you, review beta access, process videos, provide downloads, account for credits, prevent abuse and support the service.'],
      ['Processing providers', 'A job may send video, audio, transcript or prompt data to the providers enabled for that tool, including Google Gemini, Deepgram and selected stock-media services. The available tool and its interface identify relevant provider use.'],
      ['Retention and deletion', 'Generated files follow the retention period shown in the Studio. Account, credit, audit and security records may be kept longer when needed to operate and protect the beta. Contact the operator to request access, correction or deletion.'],
      ['Cookies', '{product} uses a secure session cookie to keep you signed in. The private beta does not require advertising cookies.'],
    ],
  },
  terms: {
    eyebrow: 'Private beta',
    title: 'Terms of use',
    intro: 'These terms govern access to the {product} private beta.',
    sections: [
      ['Beta access', 'Access is application-based and may be approved, rejected or suspended by the operator. The service may change or be unavailable while the beta is being tested.'],
      ['Your content', 'Only upload or link to content you own or have permission to process. You remain responsible for your source material, instructions and any output you publish.'],
      ['Acceptable use', 'Do not use the service for unlawful content, impersonation, abuse, rights infringement, malware, security testing without permission, or attempts to bypass account and usage limits.'],
      ['Credits', 'Beta credits measure permitted processing. They are not money, cannot be transferred or redeemed for cash, and may be reserved while a job runs. Administrative adjustments are recorded in the credit history.'],
      ['Generated output', 'Automated selections, captions, narration and quality reviews can be wrong. Review every export before publishing or relying on it.'],
      ['Ending access', 'You may stop using the beta at any time. The operator may suspend access to protect users, providers or the service, or when these terms are breached.'],
    ],
  },
};

function LegalPage({ config, page }) {
  const copy = LEGAL_COPY[page];
  const brand = config?.brand || {};
  const product = displayProductName(brand.productName);
  const operator = brand.operator && !brand.operator.startsWith('[')
    ? brand.operator : `the ${product} operator`;
  const support = brand.supportEmail && !brand.supportEmail.startsWith('[') ? brand.supportEmail : null;
  // The product name is configuration, so the legal copy carries a placeholder
  // rather than a brand. Renaming the product must not leave a privacy notice
  // describing a company the reader has never heard of.
  const named = (text) => String(text).replaceAll('{product}', product);

  return (
    <main className="legal-shell">
      <div className="legal-shell__glow" aria-hidden="true" />
      <header className="legal-header">
        <ProductMark name={product} compact />
        <a className="legal-back" href="/"><ArrowLeft size={15} /> Back to Studio</a>
      </header>
      <article className="legal-document">
        <p className="kicker"><span /> {copy.eyebrow}</p>
        <h1>{copy.title}</h1>
        <p className="legal-intro">{named(copy.intro)}</p>
        <p className="legal-date">Effective September 7, 2026</p>
        <div className="legal-sections">
          {copy.sections.map(([title, body]) => (
            <section key={title}>
              <h2>{title}</h2>
              <p>{named(body)}</p>
            </section>
          ))}
        </div>
        <footer className="legal-contact">
          <strong>{product}</strong> is operated by {operator}.
          {support && <> Questions: <a href={`mailto:${support}`}>{support}</a>.</>}
        </footer>
      </article>
    </main>
  );
}

export default function BetaApp() {
  const [adminOpen, setAdminOpen] = useState(false);
  const [config, setConfig] = useState(null);
  const [user, setUser] = useState(null);
  const [launch, setLaunch] = useState(null);
  const [ready, setReady] = useState(false);

  const loadSession = useCallback(async () => {
    try {
      const me = await api.me();
      const { csrfToken } = await api.csrf();
      setCsrfToken(csrfToken);
      setUser(me.user);
      setLaunch(me.launch || null);
    } catch {
      setCsrfToken(null);
      setUser(null);
      setLaunch(null);
    } finally {
      setReady(true);
    }
  }, []);

  useEffect(() => {
    api.config().then(setConfig).catch(() => {});
    loadSession();
  }, [loadSession]);

  useEffect(() => {
    const name = config?.brand?.productName;
    document.title = `${displayProductName(name)} · Private beta`;
  }, [config]);

  // While an application is pending, approval happens somewhere else entirely
  // — in the operator's admin panel — and nothing pushes that back here. Left
  // alone, the applicant sits on "awaiting review" with zero credits until
  // they happen to reload, which reads as "my approval did not work".
  //
  // Only 'pending' is polled. 'application_required' waits on the applicant,
  // not the operator, and rejected or suspended accounts are not going to
  // change under them in the next few seconds.
  const pendingReview = Boolean(
    user && config?.approvalBetaEnabled && user.betaStatus === 'pending',
  );

  useEffect(() => {
    if (!pendingReview) return undefined;

    // A hidden tab left open all day should not keep polling a single-worker
    // box; checking on the way back covers that case for free and faster.
    const check = () => { if (!document.hidden) loadSession(); };
    const timer = setInterval(check, 20000);
    const onVisible = () => { if (!document.hidden) loadSession(); };
    document.addEventListener('visibilitychange', onVisible);
    window.addEventListener('focus', onVisible);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener('focus', onVisible);
    };
  }, [pendingReview, loadSession]);

  const [currentHash, setCurrentHash] = useState(window.location.hash);
  useEffect(() => {
    const onHashChange = () => setCurrentHash(window.location.hash);
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  if (!ready) return <LoadingScreen />;
  if (window.location.pathname === '/privacy') return <LegalPage config={config} page="privacy" />;
  if (window.location.pathname === '/terms') return <LegalPage config={config} page="terms" />;
  if (currentHash.startsWith('#recovery?')) return <RecoveryScreen />;
  if (user && config?.approvalBetaEnabled) {
    if (user.betaStatus !== 'approved') return <ApplicationScreen onRefresh={loadSession} onSignOut={async () => { await api.logout(); setUser(null); }} />;
    if (user.role === 'admin' && adminOpen) return <AdminScreen onClose={() => setAdminOpen(false)} />;
  }

  const isAppRoute = window.location.pathname === '/app' || window.location.pathname === '/app/';

  // /app route: authenticated users enter the creation studio
  if (isAppRoute) {
    if (user) {
      return (
        <>
          <StudioShell config={config} user={user} launch={launch} onSignedOut={() => { setUser(null); window.location.href = '/'; }} />
          {config?.approvalBetaEnabled && user.role === 'admin' && (
            <button className="approval-entry" onClick={() => setAdminOpen(true)}>Administration</button>
          )}
        </>
      );
    }
    // Not logged in but at /app: show auth panel
    return <AuthPanel config={config} onSignedIn={loadSession} />;
  }

  // Hash-based auth fallback (legacy links)
  if (!user && (currentHash === '#login' || currentHash === '#auth')) {
    return <AuthPanel config={config} onSignedIn={loadSession} />;
  }

  // All other routes: always render the public landing page
  return (
    <LandingPage
      user={user}
      config={config}
      onSignedIn={loadSession}
      onOpenStudio={() => {
        window.location.href = '/app';
      }}
    />
  );
}
