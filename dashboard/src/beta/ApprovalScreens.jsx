import { Component, useEffect, useState } from 'react';
import { api } from './api';
import SceneReviewQueue from './SceneReviewQueue';
import './approval.css';

export function ApplicationScreen({ onRefresh, onSignOut }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.request('/api/beta/application').then(setData).catch(e => setError(e.message)); }, []);
  async function submit(event) {
    event.preventDefault(); setBusy(true); setError('');
    const form = new FormData(event.currentTarget);
    try {
      await api.request('/api/beta/application', { method: 'POST', body: {
        name: form.get('name'), intended_use: form.get('use'), link: form.get('link') || null,
      } });
      await onRefresh();
      setData(await api.request('/api/beta/application'));
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  }
  const status = data?.application?.status;
  const messages = { pending: 'Your application is awaiting review.', rejected: 'Your application was not approved for this intake.', suspended: 'Your beta access is suspended.' };
  return <main className="beta-admin"><header><span className="kicker">Prompt to Short / Beta access</span><button onClick={onSignOut}>Sign out</button></header>
    <h1>{status ? 'Your application' : 'Apply for the creator beta'}</h1>
    {error && <p role="alert">{error}</p>}
    {status ? <section><h2>{status}</h2><p>{messages[status] || 'Your account is approved.'}</p>{status === 'pending' && <p className="admin-hint">This page checks for a decision automatically — you can leave it open.</p>}<button onClick={onRefresh}>Check status</button></section>
      : data?.registrationOpen ? <form onSubmit={submit}><p>Tell us what you plan to create. Approval includes 30 credits once.</p>
        <label>Name<input name="name" required maxLength={120}/></label>
        <label>What will you use Prompt to Short for?<textarea name="use" required minLength={10} maxLength={2000}/></label>
        <label>Creator or business link (optional)<input name="link" type="url" maxLength={2048}/></label>
        <button disabled={busy}>{busy ? 'Submitting…' : 'Submit application'}</button></form>
      : <p>{data ? 'First beta intake closed.' : 'Loading application…'}</p>}
  </main>;
}

// A render error anywhere below unmounts the whole React tree, and the app had
// no boundary at all: the operator saw an entirely black page with no message,
// no navigation and nothing in the network log to explain it. A boundary turns
// that into a legible failure with a way out.
class AdminBoundary extends Component {
  constructor(props) { super(props); this.state = { failed: null }; }
  static getDerivedStateFromError(error) { return { failed: error }; }
  componentDidCatch(error) { console.error('Administration screen failed', error); }
  render() {
    if (!this.state.failed) return this.props.children;
    return <main className="beta-admin"><header><span className="kicker">Prompt to Short / Administration</span>
      <button onClick={this.props.onClose}>Back to Studio</button></header>
      <h1>This screen could not be displayed</h1>
      <p role="alert">{String(this.state.failed?.message || this.state.failed)}</p>
      <p>The rest of the beta is unaffected. Reload to try again.</p>
      <button onClick={() => this.setState({ failed: null })}>Retry</button>
    </main>;
  }
}

const sections = ['Overview', 'Applications', 'Scenes', 'Users', 'Credits', 'Jobs', 'Controls', 'Audit'];
export function AdminScreen(props) {
  return <AdminBoundary onClose={props.onClose}><AdminPanel {...props} /></AdminBoundary>;
}

function AdminPanel({ onClose }) {
  const [section, setSection] = useState('Overview');
  // The payload is kept together with the section it was fetched for. Storing
  // them apart meant that clicking a tab re-rendered immediately with the
  // PREVIOUS tab's data — the effect that cleared it only ran afterwards — so
  // Applications rendered against the Overview payload, called .map on
  // undefined, threw during render, and took the whole app down to a blank
  // page. The fetch never even started, which is what made it look like a
  // dead backend rather than a client bug.
  const [loaded, setLoaded] = useState({ section: null, data: null });
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState('');
  const data = loaded.section === section ? loaded.data : null;
  async function load() {
    const target = section;
    // The scene queue owns its own data and has no admin/beta endpoint,
    // so there is nothing to fetch and nothing to wait for.
    if (target === 'Scenes') { setLoaded({ section: target, data: {} }); return; }
    const path = target === 'Users' ? '/api/admin/users' : `/api/admin/beta/${target === 'Controls' ? 'overview' : target.toLowerCase()}`;
    const body = await api.request(path);
    // Discard a response that arrived after the operator moved on, so a slow
    // request cannot repaint a tab they are no longer looking at.
    setLoaded((prev) => (target === section ? { section: target, data: body } : prev));
  }
  useEffect(() => { setError(''); load().catch(e => setError(e.message)); }, [section]); // eslint-disable-line react-hooks/exhaustive-deps
  async function mutate(path, body) {
    setBusy(true); setError('');
    try { await api.request(path, { method: 'POST', body }); await load(); }
    catch (e) { setError(e.message); } finally { setBusy(false); }
  }
  return <main className="beta-admin"><header><span className="kicker">Prompt to Short / Administration</span><button onClick={onClose}>Back to Studio</button></header>
    <h1>{section}</h1><nav aria-label="Administration">{sections.map(s => <button key={s} aria-current={s === section ? 'page' : undefined} onClick={() => setSection(s)}>{s}</button>)}</nav>
    {error && <p role="alert">{error}</p>}
    {section === 'Scenes' && <SceneReviewQueue />}
    {!data ? <p>Loading…</p> : <>
      {section === 'Overview' && <div className="admin-metrics">{Object.entries(data).map(([key, value]) => <section key={key}><h2>{key.replace(/([A-Z])/g, ' $1')}</h2><p>{String(value)}</p></section>)}</div>}
      {section === 'Applications' && <><label>Review reason (required, min 3 characters &mdash; recorded in the audit log)<input value={reason} onChange={e => setReason(e.target.value)} maxLength={500} placeholder="why this decision"/></label>{reason.trim().length < 3 && <p className="admin-hint">Enter a reason to enable the decision buttons.</p>}{(data.applications || []).map(a => <section key={a.userId}><h2>{a.name}</h2><p>{a.intendedUse}</p><p>{a.status} · {a.counted ? 'New applicant' : 'Existing account'}</p>{a.link && <a href={a.link} target="_blank" rel="noreferrer">Creator link</a>}<div className="admin-actions">{['approved', 'rejected', 'suspended', 'pending'].map(status => <button key={status} disabled={busy || reason.trim().length < 3 || a.status === status} onClick={() => mutate(`/api/admin/beta/applications/${a.userId}`, { status, reason })}>{status}</button>)}</div></section>)}</>}
      {section === 'Controls' && <section><h2>Registration and generation</h2><p>{data.completedRegistrations} of 40 registrations used. Closing or rejecting applications does not free intake slots.</p><label>Reason (required, min 3 characters &mdash; recorded in the audit log)<input value={reason} onChange={e => setReason(e.target.value)} maxLength={500} placeholder="why this change"/></label>{reason.trim().length < 3 && <p className="admin-hint">Enter a reason to enable these controls.</p>}<div className="admin-actions"><button disabled={busy || reason.trim().length < 3 || (!data.registrationOpen && data.completedRegistrations >= 40)} onClick={() => mutate('/api/admin/beta/controls', { registration_open: !data.registrationOpen, generation_enabled: data.generationEnabled, reason })}>{data.registrationOpen ? 'Close registration' : 'Open registration'}</button><button disabled={busy || reason.trim().length < 3} onClick={() => mutate('/api/admin/beta/controls', { registration_open: data.registrationOpen, generation_enabled: !data.generationEnabled, reason })}>{data.generationEnabled ? 'Emergency generation pause' : 'Resume generation'}</button></div></section>}
      {section === 'Credits' && <form onSubmit={e => { e.preventDefault(); const f = new FormData(e.currentTarget); mutate('/api/admin/credits/grant', { user_id: f.get('user'), credits: Number(f.get('credits')), reason: f.get('reason'), idempotency_key: crypto.randomUUID() }); }}><h2>Add credits</h2><label>User ID<input name="user" required/></label><label>Credits<input name="credits" type="number" min="1" max="100000" required/></label><label>Reason<input name="reason" required minLength={3} maxLength={200}/></label><button disabled={busy}>Record credit grant</button></form>}
      {['Users', 'Credits', 'Jobs', 'Audit'].includes(section) && Array.isArray(Object.values(data)[0]) && <div className="admin-table"><table><thead><tr>{Object.keys(Object.values(data)[0]?.[0] || {}).map(k => <th key={k}>{k}</th>)}</tr></thead><tbody>{Object.values(data)[0]?.map((row, i) => <tr key={row.id || i}>{Object.values(row).map((v, j) => <td key={j}>{typeof v === 'object' ? JSON.stringify(v) : String(v ?? '')}</td>)}</tr>)}</tbody></table>{!Object.values(data)[0]?.length && <p>No records yet.</p>}</div>}
    </>}
  </main>;
}

export function RecoveryScreen() {
  const params = new URLSearchParams(window.location.hash.split('?')[1]);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  return <main className="beta-admin"><h1>Account recovery</h1><p role="status">{message}</p><form onSubmit={async e => {
    e.preventDefault(); setBusy(true);
    try {
      const verify = params.get('purpose') === 'verify';
      await api.request(verify ? '/api/auth/verify-email' : '/api/auth/reset-password', { method: 'POST', body: { token: params.get('token'), ...(verify ? {} : { new_password: new FormData(e.currentTarget).get('password') }) } });
      window.history.replaceState(null, '', '/'); setMessage('Done. Return to sign in.');
    } catch (error) { setMessage(error.message); } finally { setBusy(false); }
  }}>{params.get('purpose') !== 'verify' && <label>New password<input name="password" type="password" minLength={12} maxLength={1024} required/></label>}<button disabled={busy}>Continue</button></form><a href="/">Return to sign in</a></main>;
}
