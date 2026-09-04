// Beta console.
//
// FIRST-PARTY. Minimal on purpose: Phase 2 is about proving the API contract,
// not designing the product. It demonstrates exactly the loop the beta sells —
// invitation registration, sign in/out, upload, credit balance, job list with
// progress, private clip preview/download, and clear failed/cancelled states.
//
// Branding comes from /api/config, which reads the centralised placeholders,
// so the rebrand is a config change rather than an edit here.

import { useCallback, useEffect, useRef, useState } from 'react';
import { api, clipDownloadUrl, clipPreviewUrl, setCsrfToken } from './api';

const TERMINAL = new Set(['succeeded', 'failed', 'cancelled']);

function Banner({ kind = 'info', children }) {
  if (!children) return null;
  const tone = {
    error: 'bg-red-950 border-red-800 text-red-200',
    warn: 'bg-amber-950 border-amber-800 text-amber-200',
    info: 'bg-neutral-900 border-neutral-700 text-neutral-300',
  }[kind];
  return (
    <div className={`border rounded-lg px-3 py-2 text-sm mb-4 ${tone}`}>{children}</div>
  );
}

function StatusPill({ status }) {
  const tone = {
    queued: 'bg-neutral-700 text-neutral-200',
    claimed: 'bg-blue-900 text-blue-200',
    running: 'bg-blue-900 text-blue-200',
    succeeded: 'bg-emerald-900 text-emerald-200',
    failed: 'bg-red-900 text-red-200',
    cancelled: 'bg-neutral-800 text-neutral-400',
  }[status] || 'bg-neutral-800 text-neutral-300';
  return <span className={`text-xs px-2 py-0.5 rounded-full ${tone}`}>{status}</span>;
}

// --------------------------------------------------------------------------- //
// auth
// --------------------------------------------------------------------------- //

function AuthPanel({ brand, onSignedIn }) {
  const [mode, setMode] = useState('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setError(null); setNotice(null); setBusy(true);
    try {
      if (mode === 'register') {
        const out = await api.register(email, password, code);
        // No mail transport in this phase; the API returns the token outside
        // production so the loop can be completed locally.
        if (out.devVerificationToken) {
          await api.verifyEmail(out.devVerificationToken);
          setNotice('Account created and verified. You can sign in now.');
        } else {
          setNotice('Account created. Check your email to verify it.');
        }
        setMode('login');
      } else {
        await api.login(email, password);
        onSignedIn();
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="max-w-sm mx-auto py-16 px-4">
      <h1 className="text-2xl mb-1">{brand?.productName || 'Beta'}</h1>
      <p className="text-sm text-neutral-400 mb-6">{brand?.tagline}</p>

      <div className="flex gap-2 mb-4 text-sm">
        <button onClick={() => setMode('login')}
          className={mode === 'login' ? 'text-white' : 'text-neutral-500'}>Sign in</button>
        <span className="text-neutral-700">·</span>
        <button onClick={() => setMode('register')}
          className={mode === 'register' ? 'text-white' : 'text-neutral-500'}>
          Redeem invitation
        </button>
      </div>

      <Banner kind="error">{error}</Banner>
      <Banner kind="info">{notice}</Banner>

      <form onSubmit={submit} className="space-y-3">
        <input type="email" required value={email} placeholder="you@example.com"
          onChange={(e) => setEmail(e.target.value)}
          className="w-full rounded-lg bg-neutral-900 border border-neutral-700 px-3 py-2 text-sm" />
        <input type="password" required value={password} placeholder="Password"
          onChange={(e) => setPassword(e.target.value)}
          className="w-full rounded-lg bg-neutral-900 border border-neutral-700 px-3 py-2 text-sm" />
        {mode === 'register' && (
          <input required value={code} placeholder="Invitation code"
            onChange={(e) => setCode(e.target.value)}
            className="w-full rounded-lg bg-neutral-900 border border-neutral-700 px-3 py-2 text-sm" />
        )}
        <button type="submit" disabled={busy}
          className="w-full rounded-lg bg-orange-500 hover:bg-orange-400 disabled:opacity-40 text-black font-medium py-2">
          {busy ? 'Working…' : mode === 'register' ? 'Create account' : 'Sign in'}
        </button>
      </form>

      <p className="text-xs text-neutral-500 mt-6">
        Registration is invitation-only during the beta.
      </p>
    </div>
  );
}

// --------------------------------------------------------------------------- //
// clips
// --------------------------------------------------------------------------- //

function ClipRow({ clip }) {
  const [previewUrl, setPreviewUrl] = useState(null);
  const [error, setError] = useState(null);

  // Revoke the object URL on unmount; a Blob URL holds the whole clip in memory
  // until it is released.
  useEffect(() => () => { if (previewUrl) URL.revokeObjectURL(previewUrl); },
    [previewUrl]);

  const preview = async () => {
    try { setPreviewUrl(await clipPreviewUrl(clip.id)); }
    catch (e) { setError(e.message); }
  };

  const download = async () => {
    try {
      const url = await clipDownloadUrl(clip.id);
      const a = document.createElement('a');
      a.href = url; a.download = clip.name || 'clip.mp4';
      document.body.appendChild(a); a.click(); a.remove();
      URL.revokeObjectURL(url);
    } catch (e) { setError(e.message); }
  };

  return (
    <div className="border border-neutral-800 rounded-lg p-3">
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="text-sm truncate">{clip.title || clip.name}</div>
          <div className="text-xs text-neutral-500">
            {(clip.sizeBytes / 1e6).toFixed(1)} MB
            {clip.expiresAt && ` · expires ${new Date(clip.expiresAt).toLocaleString()}`}
          </div>
        </div>
        <div className="flex gap-2 shrink-0">
          <button onClick={preview} className="text-xs px-2 py-1 rounded bg-neutral-800">Preview</button>
          <button onClick={download} className="text-xs px-2 py-1 rounded bg-neutral-800">Download</button>
        </div>
      </div>
      {error && <div className="text-xs text-red-400 mt-2">{error}</div>}
      {previewUrl && (
        <video src={previewUrl} controls className="w-full mt-3 rounded max-h-[60vh] bg-black" />
      )}
    </div>
  );
}

function JobCard({ job, onCancel, onRefresh }) {
  const [clips, setClips] = useState([]);
  const [open, setOpen] = useState(false);

  const load = useCallback(async () => {
    const out = await api.status(job.id);
    setClips(out.clips || []);
  }, [job.id]);

  useEffect(() => { if (open) load(); }, [open, load, job.status]);

  const active = !TERMINAL.has(job.status);

  return (
    <div className="border border-neutral-800 rounded-lg p-3 mb-3">
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <StatusPill status={job.status} />
            {job.cancelRequested && !TERMINAL.has(job.status) && (
              <span className="text-xs text-amber-400">cancelling…</span>
            )}
          </div>
          <div className="text-xs text-neutral-500 mt-1 font-mono truncate">{job.id}</div>
        </div>
        <div className="flex gap-2 shrink-0">
          {active && (
            <button onClick={() => onCancel(job.id)}
              className="text-xs px-2 py-1 rounded bg-neutral-800">Cancel</button>
          )}
          <button onClick={() => setOpen((v) => !v)}
            className="text-xs px-2 py-1 rounded bg-neutral-800">
            {open ? 'Hide' : 'Clips'}
          </button>
        </div>
      </div>

      {active && (
        <div className="mt-2 h-1 bg-neutral-800 rounded overflow-hidden">
          <div className="h-full bg-orange-500 transition-all"
            style={{ width: `${job.progress || 0}%` }} />
        </div>
      )}

      {job.status === 'failed' && job.error && (
        <Banner kind="error">{job.error.message}</Banner>
      )}
      {job.status === 'cancelled' && (
        <div className="text-xs text-neutral-400 mt-2">
          Cancelled. Reserved credits were returned.
        </div>
      )}

      {open && (
        <div className="mt-3 space-y-2">
          {clips.length === 0
            ? <div className="text-xs text-neutral-500">No clips yet.</div>
            : clips.map((c) => <ClipRow key={c.id} clip={c} />)}
        </div>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------- //
// console
// --------------------------------------------------------------------------- //

function Console({ brand, user, onSignedOut }) {
  const [ent, setEnt] = useState(null);
  const [jobs, setJobs] = useState([]);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef(null);
  const pollRef = useRef(null);

  const refresh = useCallback(async () => {
    try {
      const [e, j] = await Promise.all([api.entitlements(), api.jobs()]);
      setEnt(e); setJobs(j.jobs || []);
    } catch (err) {
      if (err.status === 401) onSignedOut(); else setError(err.message);
    }
  }, [onSignedOut]);

  useEffect(() => {
    refresh();
    // Poll only while something is in flight; a finished list does not need it.
    pollRef.current = setInterval(() => {
      setJobs((current) => {
        if (current.some((j) => !TERMINAL.has(j.status))) refresh();
        return current;
      });
    }, 3000);
    return () => clearInterval(pollRef.current);
  }, [refresh]);

  const upload = async (file) => {
    if (!file) return;
    setError(null); setBusy(true);
    try {
      const up = await api.upload(file);
      // Idempotency key so a double click or a retried request cannot create a
      // second job or a second credit reservation.
      await api.createJob(up.uploadId, `${up.uploadId}:1`);
      await refresh();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const cancel = async (id) => {
    try { await api.cancel(id); await refresh(); }
    catch (err) { setError(err.message); }
  };

  const signOut = async () => { await api.logout(); onSignedOut(); };

  return (
    <div className="max-w-2xl mx-auto py-8 px-4">
      <header className="flex items-start justify-between gap-4 mb-6">
        <div>
          <h1 className="text-xl">{brand?.productName || 'Beta'}</h1>
          <p className="text-xs text-neutral-500">{user.email}</p>
        </div>
        <button onClick={signOut} className="text-xs px-2 py-1 rounded bg-neutral-800">
          Sign out
        </button>
      </header>

      {ent && (
        <div className="border border-neutral-800 rounded-lg p-3 mb-6 text-sm">
          <div className="flex justify-between">
            <span className="text-neutral-400">Credits remaining</span>
            <span>{ent.creditsRemaining}</span>
          </div>
          {ent.creditsHeld > 0 && (
            <div className="flex justify-between text-xs text-neutral-500 mt-1">
              <span>held by running jobs</span><span>{ent.creditsHeld}</span>
            </div>
          )}
          <div className="text-xs text-neutral-500 mt-2">
            Up to {ent.maxConcurrentJobs} job at a time ·
            uploads to {(ent.maxUploadBytes / 1024 ** 3).toFixed(0)} GB ·
            files kept {ent.retentionHours}h
          </div>
        </div>
      )}

      <Banner kind="error">{error}</Banner>

      <div className="border border-dashed border-neutral-700 rounded-lg p-6 text-center mb-8">
        <input ref={fileRef} type="file" accept="video/*" disabled={busy}
          onChange={(e) => upload(e.target.files?.[0])}
          className="text-sm text-neutral-400" />
        <p className="text-xs text-neutral-500 mt-2">
          Upload a video you own or are authorised to process.
        </p>
      </div>

      <h2 className="text-sm text-neutral-400 mb-2">Your jobs</h2>
      {jobs.length === 0
        ? <p className="text-sm text-neutral-500">Nothing yet.</p>
        : jobs.map((j) => <JobCard key={j.id} job={j} onCancel={cancel} onRefresh={refresh} />)}
    </div>
  );
}

// --------------------------------------------------------------------------- //

export default function BetaApp() {
  const [brand, setBrand] = useState(null);
  const [user, setUser] = useState(null);
  const [ready, setReady] = useState(false);

  const loadSession = useCallback(async () => {
    try {
      const me = await api.me();
      // Re-arm CSRF after a page reload: the session cookie survives, the
      // in-memory token does not.
      const { csrfToken } = await api.csrf();
      setCsrfToken(csrfToken);
      setUser(me.user);
    } catch {
      setUser(null);
    } finally {
      setReady(true);
    }
  }, []);

  useEffect(() => {
    api.config().then((c) => setBrand(c.brand)).catch(() => {});
    loadSession();
  }, [loadSession]);

  useEffect(() => {
    if (brand?.productName) document.title = brand.productName;
  }, [brand]);

  if (!ready) return <div className="p-8 text-sm text-neutral-500">Loading…</div>;

  return user
    ? <Console brand={brand} user={user} onSignedOut={() => setUser(null)} />
    : <AuthPanel brand={brand} onSignedIn={loadSession} />;
}
