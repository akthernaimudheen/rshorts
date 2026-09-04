import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRight,
  Captions,
  Check,
  ChevronDown,
  Clock3,
  Download,
  Film,
  Gauge,
  HardDrive,
  LayoutGrid,
  Library,
  Loader2 as LoaderCircle,
  LockKeyhole,
  LogOut,
  Menu,
  Play,
  Scissors,
  ShieldCheck,
  Sparkles,
  UploadCloud,
  Wand2 as WandSparkles,
  X,
  Youtube,
} from 'lucide-react';
import { api, clipDownloadUrl, clipPreviewUrl, setCsrfToken } from './api';
import './beta-premium.css';

const TERMINAL = new Set(['succeeded', 'failed', 'cancelled']);

const STATUS_META = {
  queued: { label: 'In queue', tone: 'queued' },
  claimed: { label: 'Starting', tone: 'active' },
  running: { label: 'In production', tone: 'active' },
  succeeded: { label: 'Ready', tone: 'ready' },
  failed: { label: 'Needs attention', tone: 'failed' },
  cancelled: { label: 'Cancelled', tone: 'muted' },
};

const STAGE_LABELS = {
  queued: 'Waiting for a worker',
  validating: 'Checking your source',
  probing: 'Reading video details',
  transcribing: 'Building the transcript',
  selecting: 'Finding strong moments',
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

function ProductMark({ name, compact = false }) {
  const productName = (name || 'ShortSmith').replace(/[-\s]?beta$/i, '');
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

  const submit = async (event) => {
    event.preventDefault();
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      if (mode === 'register') {
        const out = await api.register(email, password, code);
        if (out.devVerificationToken) {
          await api.verifyEmail(out.devVerificationToken);
          setNotice('Your studio is ready. Sign in with the password you chose.');
        } else {
          setNotice('Check your inbox to verify your email, then sign in.');
        }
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
          <h1>Find the cut<br />worth watching.</h1>
          <p className="auth-story__lede">
            Turn one long recording into vertical clips, tracked, captioned and ready to publish.
          </p>
        </div>

        <div className="frame-study" aria-hidden="true">
          <div className="frame-study__counter">SOURCE 01 / 03</div>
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
          <span><Scissors size={14} /> Upload-only beta</span>
          <span><Clock3 size={14} /> {config?.retentionHours || 24}h retention</span>
        </div>
      </section>

      <section className="auth-access" aria-label="Account access">
        <div className="auth-access__topline">
          <span>Studio access</span>
          <span className="system-state"><i /> Systems ready</span>
        </div>

        <div className="auth-card">
          <div className="auth-card__header">
            <p className="section-index">01 / ACCESS</p>
            <h2>{mode === 'login' ? 'Welcome back.' : 'Claim your seat.'}</h2>
            <p>
              {mode === 'login'
                ? 'Continue where your last cut left off.'
                : 'Use the email address attached to your invitation.'}
            </p>
          </div>

          <div className="auth-switch" role="group" aria-label="Account access mode">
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
            <button type="submit" className="action-button action-button--wide" disabled={busy}>
              {busy ? <LoaderCircle size={17} className="spin" /> : <ArrowRight size={17} />}
              {busy ? 'Opening studio' : mode === 'register' ? 'Create studio account' : 'Enter studio'}
            </button>
          </form>

          <p className="auth-card__foot">
            <ShieldCheck size={15} />
            Access stays limited during the private beta.
          </p>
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

function ClipCard({ clip }) {
  const [previewUrl, setPreviewUrl] = useState(null);
  const [previewing, setPreviewing] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState(null);

  const closePreview = () => setPreviewUrl(null);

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

  return (
    <>
      <article className="clip-card">
        <button type="button" className="clip-card__visual" onClick={preview} aria-label={`Preview ${clip.title || clip.name}`}>
          <span className="clip-card__frame-lines" aria-hidden="true" />
          <span className="clip-card__play" aria-hidden="true">
            {previewing ? <LoaderCircle size={20} className="spin" /> : <Play size={19} fill="currentColor" />}
          </span>
          <span className="clip-card__ratio">9:16</span>
          {clip.score && <span className="clip-card__score">{clip.score} score</span>}
        </button>
        <div className="clip-card__body">
          <div>
            <p className="clip-card__name">{clip.title || clip.name || 'Vertical export'}</p>
            <p className="clip-card__meta">
              {[formatDuration(clip.durationSeconds), formatBytes(clip.sizeBytes)].filter(Boolean).join(' · ')}
            </p>
          </div>
          <button type="button" className="icon-button" onClick={download} disabled={downloading} aria-label="Download clip">
            {downloading ? <LoaderCircle size={17} className="spin" /> : <Download size={17} />}
          </button>
        </div>
        {clip.expiresAt && (
          <p className="clip-card__expiry"><Clock3 size={12} /> Kept until {formatDate(clip.expiresAt)}</p>
        )}
        {error && <p className="inline-error" role="alert">{error}</p>}
      </article>

      {previewUrl && (
        <div className="preview-modal" role="dialog" aria-modal="true" aria-label="Clip preview">
          <button type="button" className="preview-modal__backdrop" onClick={closePreview} aria-label="Close preview" />
          <div className="preview-modal__panel">
            <div className="preview-modal__bar">
              <div>
                <span className="section-index">PRIVATE PREVIEW</span>
                <strong>{clip.title || clip.name}</strong>
              </div>
              <button type="button" className="icon-button" onClick={closePreview} aria-label="Close preview">
                <X size={18} />
              </button>
            </div>
            <video src={previewUrl} controls autoPlay playsInline />
          </div>
        </div>
      )}
    </>
  );
}

function JobCard({ job, onCancel }) {
  const [clips, setClips] = useState([]);
  const [open, setOpen] = useState(job.status === 'succeeded');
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
  const stage = STAGE_LABELS[job.stage] || (active ? 'Preparing your clips' : meta.label);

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
              <h3>Cut {shortId(job.id)}</h3>
              <StatusBadge status={job.status} />
            </div>
            <p>{formatDate(job.createdAt)} <span /> Attempt {Math.max(job.attempts || 1, 1)}</p>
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

      <div className="job-progress">
        <div className="job-progress__copy">
          <span>{job.cancelRequested && active ? 'Stopping after this stage' : stage}</span>
          <strong>{Math.round(job.progress || 0)}%</strong>
        </div>
        <div className="job-progress__track" aria-label={`Job progress ${Math.round(job.progress || 0)} percent`}>
          <span style={{ width: `${job.progress || 0}%` }} />
        </div>
      </div>

      {job.status === 'failed' && (
        <Notice kind="error">{job.error?.message || 'Processing stopped before your clips were ready.'}</Notice>
      )}
      {job.status === 'cancelled' && (
        <p className="job-card__message">The credit hold has been released.</p>
      )}

      {open && (
        <div className="job-card__drawer">
          {clips.length ? (
            <div className="clip-grid">
              {clips.map((clip) => <ClipCard key={clip.id} clip={clip} />)}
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
          <p className="section-index">01 / NEW CUT</p>
          <h2 id="new-cut-title">Bring in your source.</h2>
        </div>
        <span className="panel-heading__mark"><WandSparkles size={18} /></span>
      </div>

      <div className="source-switch" role="group" aria-label="Video source">
        <button
          type="button"
          className={sourceMode === 'file' ? 'active' : ''}
          aria-pressed={sourceMode === 'file'}
          onClick={() => setSourceMode('file')}
        >
          <UploadCloud size={15} /> Upload file
        </button>
        {config?.youtubeIngestionEnabled && (
          <button
            type="button"
            className={sourceMode === 'youtube' ? 'active' : ''}
            aria-pressed={sourceMode === 'youtube'}
            onClick={() => setSourceMode('youtube')}
          >
            <Youtube size={16} /> YouTube link <span>New</span>
          </button>
        )}
      </div>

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
            <span>LINK / CUT / EXPORT</span>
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
        <button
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
        </button>
      </div>

      <div className="upload-panel__fineprint">
        <span><ShieldCheck size={14} /> You confirm you can process this video.</span>
        <span>{formatBytes(entitlements?.maxUploadBytes)} max</span>
      </div>
    </section>
  );
}

function CreditPanel({ entitlements, activeJobs }) {
  const remaining = entitlements?.creditsRemaining ?? 0;
  const held = entitlements?.creditsHeld ?? 0;
  const total = Math.max(remaining + (entitlements?.creditsUsed || 0) + held, 1);
  const angle = Math.min(360, Math.max(24, (remaining / total) * 360));

  return (
    <aside className="credit-panel" aria-labelledby="credit-title">
      <div className="panel-heading panel-heading--compact">
        <div>
          <p className="section-index">02 / CAPACITY</p>
          <h2 id="credit-title">Beta allowance</h2>
        </div>
        <Gauge size={19} />
      </div>

      <div className="credit-orbit" style={{ '--credit-angle': `${angle}deg` }}>
        <div>
          <strong>{remaining}</strong>
          <span>credits left</span>
        </div>
      </div>

      <div className="capacity-list">
        <div>
          <span>In use</span>
          <strong>{held}</strong>
        </div>
        <div>
          <span>Active cuts</span>
          <strong>{activeJobs}</strong>
        </div>
        <div>
          <span>Parallel limit</span>
          <strong>{entitlements?.maxConcurrentJobs || 1}</strong>
        </div>
      </div>

      <div className="retention-note">
        <Clock3 size={16} />
        <p>
          <strong>{entitlements?.retentionHours || 24} hour private storage</strong>
          <span>Download finished clips before they expire.</span>
        </p>
      </div>
    </aside>
  );
}

function EmptyQueue() {
  return (
    <div className="empty-queue">
      <div className="empty-queue__art" aria-hidden="true">
        <span />
        <span />
        <span />
      </div>
      <div>
        <h3>Your first cut starts above.</h3>
        <p>Upload a recording and choose how many vertical clips you want.</p>
      </div>
    </div>
  );
}

const TOOL_CATALOG = [
  {
    id: 'clips', name: 'Clip Generator', index: '01', icon: Scissors,
    status: 'Ready', tone: 'ready', active: true, mode: 'file',
    copy: 'Turn an uploaded recording into tracked, captioned vertical cuts.',
  },
  {
    id: 'youtube', name: 'YouTube Link', index: '02', icon: Youtube,
    status: 'New', tone: 'new', active: true, mode: 'youtube',
    copy: 'Paste one authorised YouTube video and send it through the durable clip worker.',
  },
  {
    id: 'faceless', name: 'Faceless Video', index: '03', icon: Captions,
    status: 'Private test', tone: 'testing',
    copy: 'Build a narrated stock-footage short from a topic and visual direction.',
  },
  {
    id: 'ranking', name: 'Ranking Video', index: '04', icon: LayoutGrid,
    status: 'Private test', tone: 'testing',
    copy: 'Combine several clips into a narrated countdown around one criterion.',
  },
  {
    id: 'ai-shorts', name: 'AI Shorts', index: '05', icon: Sparkles,
    status: 'Private test', tone: 'testing',
    copy: 'Create product-led shorts with generated scripts, visuals and voice.',
  },
  {
    id: 'youtube-studio', name: 'YouTube Studio', index: '06', icon: Film,
    status: 'Private test', tone: 'testing',
    copy: 'Develop titles, descriptions and thumbnail directions from one source.',
  },
  {
    id: 'editor', name: 'Clip Editor', index: '07', icon: WandSparkles,
    status: 'Private test', tone: 'testing',
    copy: 'Refine captions, framing and hook treatments before download.',
  },
];

function ToolSuite({ onOpen, onUnavailable }) {
  return (
    <section className="tools-section" aria-labelledby="tools-title">
      <div className="section-heading tools-heading">
        <div>
          <p className="section-index">01 / TOOL LIBRARY</p>
          <h2 id="tools-title">Creation suite</h2>
        </div>
        <span>7 modules preserved</span>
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
                <span className="tool-card__index">{tool.index}</span>
                <span className={classNames('tool-card__status', `tool-card__status--${tool.tone}`)}>
                  <i /> {tool.status}
                </span>
              </span>
              <span className="tool-card__icon"><Icon size={22} /></span>
              <strong>{tool.name}</strong>
              <span className="tool-card__copy">{tool.copy}</span>
              <span className="tool-card__action">
                {tool.active ? <>Open tool <ArrowRight size={14} /></> : <>Securing for beta <LockKeyhole size={13} /></>}
              </span>
            </button>
          );
        })}
      </div>
      <div className="tool-migration-note">
        <ShieldCheck size={18} />
        <div>
          <strong>The original modules are still in the codebase.</strong>
          <p>The private-test tools return as their routes gain account isolation, durable jobs and cleared providers.</p>
        </div>
      </div>
    </section>
  );
}

function StudioShell({ config, user, onSignedOut }) {
  const [entitlements, setEntitlements] = useState(null);
  const [jobs, setJobs] = useState([]);
  const [clips, setClips] = useState([]);
  const [view, setView] = useState('studio');
  const [sourceIntent, setSourceIntent] = useState('file');
  const [menuOpen, setMenuOpen] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [nextEntitlements, nextJobs, nextClips] = await Promise.all([
        api.entitlements(),
        api.jobs(),
        api.clips(),
      ]);
      setEntitlements(nextEntitlements);
      setJobs(nextJobs.jobs || []);
      setClips(nextClips.clips || []);
    } catch (err) {
      if (err.status === 401) onSignedOut();
      else setError(err.message);
    }
  }, [onSignedOut]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  useEffect(() => {
    if (!jobs.some((job) => !TERMINAL.has(job.status))) return undefined;
    const pollId = setInterval(refresh, 3000);
    return () => clearInterval(pollId);
  }, [jobs, refresh]);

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
      setNotice('Your source is in the queue. The studio will keep this page current.');
      await refresh();
      return true;
    } catch (err) {
      setError(err.message);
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

  const signOut = async () => {
    try {
      await api.logout();
    } finally {
      onSignedOut();
    }
  };

  const activeJobs = useMemo(() => jobs.filter((job) => !TERMINAL.has(job.status)).length, [jobs]);
  const displayName = user.email.split('@')[0].replace(/[._-]+/g, ' ');

  const changeView = (nextView, nextSourceIntent) => {
    if (nextSourceIntent) setSourceIntent(nextSourceIntent);
    setView(nextView);
    setMenuOpen(false);
  };

  return (
    <div className="studio-shell">
      <a className="skip-link" href="#studio-main">Skip to workspace</a>
      <div className="studio-shell__texture" aria-hidden="true" />

      <aside className={classNames('studio-sidebar', menuOpen && 'studio-sidebar--open')}>
        <div className="studio-sidebar__head">
          <ProductMark name={config?.brand?.productName} compact />
          <button type="button" className="sidebar-close" onClick={() => setMenuOpen(false)} aria-label="Close navigation">
            <X size={19} />
          </button>
        </div>

        <nav aria-label="Studio navigation">
          <button type="button" className={view === 'studio' ? 'active' : ''} onClick={() => changeView('studio')}>
            <LayoutGrid size={18} />
            <span>Studio</span>
            <kbd>01</kbd>
          </button>
          <button type="button" className={view === 'tools' ? 'active' : ''} onClick={() => changeView('tools')}>
            <Sparkles size={18} />
            <span>Tools</span>
            <kbd>07</kbd>
          </button>
          <button type="button" className={view === 'exports' ? 'active' : ''} onClick={() => changeView('exports')}>
            <Library size={18} />
            <span>Exports</span>
            <kbd>{String(clips.length).padStart(2, '0')}</kbd>
          </button>
        </nav>

        <div className="studio-sidebar__process">
          <p className="section-index">THE CUTTING ROOM</p>
          <ol>
            <li className="done"><span><Check size={12} /></span> Upload</li>
            <li className={activeJobs ? 'active' : ''}><span>2</span> Find moments</li>
            <li><span>3</span> Reframe</li>
            <li><span>4</span> Export</li>
          </ol>
        </div>

        <div className="studio-sidebar__foot">
          <div className="user-chip">
            <span>{user.email.slice(0, 1).toUpperCase()}</span>
            <div>
              <strong>{user.email}</strong>
              <small>{user.role === 'admin' ? 'Studio owner' : 'Beta member'}</small>
            </div>
          </div>
          <button type="button" className="signout-button" onClick={signOut}>
            <LogOut size={16} /> Sign out
          </button>
        </div>
      </aside>

      {menuOpen && <button type="button" className="mobile-scrim" onClick={() => setMenuOpen(false)} aria-label="Close navigation" />}

      <main className="studio-main" id="studio-main">
        <header className="studio-topbar">
          <button type="button" className="menu-button" onClick={() => setMenuOpen(true)} aria-label="Open navigation">
            <Menu size={20} />
          </button>
          <div className="topbar-state">
            <span><i /> Studio connected</span>
            <span className="topbar-state__rule" />
            <span>Private beta</span>
          </div>
          <div className="topbar-account">
            <span>{entitlements?.creditsRemaining ?? '—'} credits</span>
            <span className="topbar-avatar">{user.email.slice(0, 1).toUpperCase()}</span>
          </div>
        </header>

        <div className="studio-content">
          <div className="studio-intro">
            <div>
              <p className="kicker"><span /> {view === 'studio' ? 'Production desk' : view === 'tools' ? 'Creation suite' : 'Private library'}</p>
              <h1>{view === 'studio' ? `Good to see you, ${displayName}.` : view === 'tools' ? 'Choose your next tool.' : 'Your finished cuts.'}</h1>
              <p>
                {view === 'studio'
                  ? 'Upload a source or paste an authorised YouTube link. We will shape the strongest moments for a vertical feed.'
                  : view === 'tools'
                    ? 'The complete ShortSmith workspace, with each module returning through the protected beta architecture.'
                    : 'Preview each clip here, then download it before the retention window closes.'}
              </p>
            </div>
            <div className="studio-intro__stamp" aria-hidden="true">
              <Scissors size={24} />
              <span>9:16<br />STUDIO</span>
            </div>
          </div>

          <div className="message-stack" aria-live="polite">
            <Notice kind="error" onDismiss={() => setError(null)}>{error}</Notice>
            <Notice onDismiss={() => setNotice(null)}>{notice}</Notice>
          </div>

          {view === 'studio' ? (
            <>
              <div className="studio-grid">
                <UploadPanel config={config} entitlements={entitlements} busy={busy} onCreate={create} sourceIntent={sourceIntent} />
                <CreditPanel entitlements={entitlements} activeJobs={activeJobs} />
              </div>

              <section className="queue-section" aria-labelledby="queue-title">
                <div className="section-heading">
                  <div>
                    <p className="section-index">03 / PRODUCTION</p>
                    <h2 id="queue-title">Recent cuts</h2>
                  </div>
                  <span>{jobs.length} project{jobs.length === 1 ? '' : 's'}</span>
                </div>
                {jobs.length ? (
                  <div className="job-list">
                    {jobs.map((job) => <JobCard key={job.id} job={job} onCancel={cancel} />)}
                  </div>
                ) : <EmptyQueue />}
              </section>
            </>
          ) : view === 'tools' ? (
            <ToolSuite
              onOpen={(mode) => changeView('studio', mode)}
              onUnavailable={(name) => setNotice(`${name} is preserved and moving through the protected beta migration.`)}
            />
          ) : (
            <section className="library-section" aria-labelledby="library-title">
              <div className="section-heading">
                <div>
                  <p className="section-index">01 / EXPORTS</p>
                  <h2 id="library-title">Download room</h2>
                </div>
                <span>{clips.length} file{clips.length === 1 ? '' : 's'}</span>
              </div>
              {clips.length ? (
                <div className="library-grid">
                  {clips.map((clip) => <ClipCard key={clip.id} clip={clip} />)}
                </div>
              ) : (
                <div className="library-empty">
                  <Film size={26} />
                  <h3>No exports yet.</h3>
                  <p>Finished clips will collect here.</p>
                  <button type="button" className="text-button" onClick={() => changeView('studio')}>
                    Start a cut <ArrowRight size={15} />
                  </button>
                </div>
              )}
            </section>
          )}

          <footer className="studio-footer">
            <span><LockKeyhole size={13} /> Authenticated private files</span>
            <span><HardDrive size={13} /> {entitlements?.retentionHours || 24}h retention</span>
            <span><Captions size={13} /> Caption-ready output</span>
          </footer>
        </div>
      </main>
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

export default function BetaApp() {
  const [config, setConfig] = useState(null);
  const [user, setUser] = useState(null);
  const [ready, setReady] = useState(false);

  const loadSession = useCallback(async () => {
    try {
      const me = await api.me();
      const { csrfToken } = await api.csrf();
      setCsrfToken(csrfToken);
      setUser(me.user);
    } catch {
      setCsrfToken(null);
      setUser(null);
    } finally {
      setReady(true);
    }
  }, []);

  useEffect(() => {
    api.config().then(setConfig).catch(() => {});
    loadSession();
  }, [loadSession]);

  useEffect(() => {
    if (config?.brand?.productName) document.title = config.brand.productName;
  }, [config]);

  if (!ready) return <LoadingScreen />;

  return user
    ? <StudioShell config={config} user={user} onSignedOut={() => setUser(null)} />
    : <AuthPanel config={config} onSignedIn={loadSession} />;
}
