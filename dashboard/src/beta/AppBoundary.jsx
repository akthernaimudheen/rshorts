import { Component } from 'react';

/**
 * Catches a render error anywhere in the application.
 *
 * Without one, a single bad property access unmounts the entire React tree and
 * the user is left looking at a blank page: no message, no navigation, nothing
 * in the network log, and no way to tell a client bug from a dead server. That
 * happened on the administration screen, and the same failure mode was
 * available everywhere else.
 *
 * Deliberately plain: this renders when the styled application has already
 * failed, so it depends on nothing but inline styles and cannot itself break
 * for the same reason.
 */
export class AppBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { failed: null };
  }

  static getDerivedStateFromError(error) {
    return { failed: error };
  }

  componentDidCatch(error, info) {
    // Left in the browser console on purpose. There is no error-reporting
    // service wired up, so the console is the only place a report can come
    // from when a beta tester says "the page went blank".
    console.error('Unhandled render error', error, info?.componentStack);
  }

  render() {
    if (!this.state.failed) return this.props.children;

    const wrap = {
      minHeight: '100vh', display: 'grid', placeItems: 'center',
      padding: '2rem', background: '#0d1117', color: '#e6edf3',
      fontFamily: 'system-ui, -apple-system, Segoe UI, sans-serif',
    };
    const card = {
      maxWidth: '32rem', display: 'grid', gap: '.9rem', textAlign: 'left',
    };
    const button = {
      justifySelf: 'start', padding: '.6rem 1.1rem', borderRadius: '8px',
      border: '1px solid #30363d', background: '#21262d', color: '#e6edf3',
      cursor: 'pointer', fontSize: '.95rem',
    };
    const detail = {
      fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
      fontSize: '.8rem', color: '#8b949e', background: '#161b22',
      border: '1px solid #30363d', borderRadius: '6px', padding: '.6rem .75rem',
      overflowX: 'auto', margin: 0,
    };

    return (
      <div style={wrap}>
        <div style={card}>
          <h1 style={{ margin: 0, fontSize: '1.4rem' }}>Something broke on this page</h1>
          <p style={{ margin: 0, color: '#8b949e' }}>
            Your videos and credits are unaffected — this is a display fault, not
            a lost job. Reloading usually clears it.
          </p>
          <pre style={detail}>
            {String(this.state.failed?.message || this.state.failed)}
          </pre>
          <button type="button" style={button} onClick={() => window.location.reload()}>
            Reload
          </button>
          <p style={{ margin: 0, fontSize: '.85rem', color: '#8b949e' }}>
            If it keeps happening, the browser console has the detail worth
            sending on.
          </p>
        </div>
      </div>
    );
  }
}
