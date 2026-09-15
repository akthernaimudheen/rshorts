import { useCallback, useEffect, useState } from 'react';
import { Loader2 as LoaderCircle, RefreshCw, ShieldAlert } from 'lucide-react';
import { api } from './api';

/*
 * The operator side of the gate.
 *
 * Everything the owner is NOT shown lives here: what the verifier saw, which
 * check failed, how many candidates were rejected before this one shipped,
 * what the render spent, and what the money is currently doing. An operator
 * cannot judge a scene from a count, and a customer cannot act on a model's
 * reasoning - so the two views are different on purpose rather than the same
 * view with fields hidden.
 *
 * Release stays disabled until every flagged scene has a decision. A queue
 * whose only button is "approve" trains whoever is holding it to approve.
 */

function Scene({ clip, shot, onAccept, onReplace, busy }) {
  const [query, setQuery] = useState(shot.query || '');
  const decision = shot.decision;
  const settled = Boolean(decision);

  return (
    <li className={`scene-row${settled ? ' scene-row--settled' : ''}`}>
      <div className="scene-row__head">
        <strong>Beat {shot.beat}{shot.shot > 1 ? ` · shot ${shot.shot}` : ''}</strong>
        <span className={`scene-row__status scene-row__status--${shot.status}`}>
          {shot.status.replace(/_/g, ' ')}
        </span>
      </div>
      <p className="scene-row__query">
        searched <code>{shot.query}</code>
        {shot.provider && <> · {shot.provider}</>}
        {shot.sourceUrl && (
          <> · <a href={shot.sourceUrl} target="_blank" rel="noreferrer">source</a></>
        )}
      </p>
      {shot.saw && <p className="scene-row__saw">the checker saw: {shot.saw}</p>}
      {shot.forcedFallback && (
        <p className="scene-row__saw">
          shipped unchecked after {shot.rejectedBefore} rejection
          {shot.rejectedBefore === 1 ? '' : 's'} — the query itself may be the problem
        </p>
      )}

      {settled ? (
        <p className="scene-row__decision">
          {decision.decision === 'accepted'
            ? `accepted by an operator${decision.note ? ` — ${decision.note}` : ''}`
            : `replaced with ${decision.provider}:${decision.assetId}` +
              `${decision.verified ? ' (verified)' : ' (still unverified)'}` +
              `${decision.applied ? '' : ' — needs a re-render'}`}
        </p>
      ) : (
        <div className="scene-row__actions">
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="try a different search"
            maxLength={100}
            aria-label={`Replacement search for beat ${shot.beat}`}
          />
          <button type="button" disabled={busy || !clip.canReplace}
                  onClick={() => onReplace(shot, query)}
                  title={clip.canReplace ? 'Search again and verify'
                    : 'This render’s inputs were not retained, so it cannot be re-rendered'}>
            Replace
          </button>
          <button type="button" disabled={busy} onClick={() => onAccept(shot)}>
            Looks fine
          </button>
        </div>
      )}
    </li>
  );
}

export default function SceneReviewQueue() {
  const [clips, setClips] = useState([]);
  // Delivered and already charged, with scenes nobody checked (holds off).
  // Counted for the operator, never listed as something to act on.
  const [deliveredUnchecked, setDeliveredUnchecked] = useState(0);
  const [openId, setOpenId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);

  // Whether this account may review at all, as opposed to whether anything is
  // waiting. Two different facts, and they used to render together as an empty
  // queue under the word "Not permitted." - which reads as a broken page
  // rather than as "you are signed in as the wrong account".
  const [permitted, setPermitted] = useState(true);

  const load = useCallback(async () => {
    setError(null);
    try {
      const out = await api.heldClips();
      setClips(out.clips || []);
      setDeliveredUnchecked(out.deliveredUnchecked || 0);
      setPermitted(true);
    } catch (err) {
      // The server refuses an admin surface with a deliberately bare message,
      // because it must not confirm to a stranger that the surface exists.
      // Inside the operator screen the reader is not a stranger and needs to
      // know it is their account, not the queue.
      if (err.status === 403) {
        setPermitted(false);
        setError('This account is not an operator. Scene review needs the '
          + 'operator role — a creator cannot release their own held videos.');
      } else {
        setError(err.message);
      }
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const open = async (clip) => {
    setOpenId(clip.id);
    setDetail(null);
    try {
      setDetail(await api.reviewClip(clip.id));
    } catch (err) {
      setError(err.message);
    }
  };

  const run = async (work) => {
    setBusy(true);
    setError(null);
    try {
      const out = await work();
      if (out?.shots) setDetail(out);
      await load();
      return out;
    } catch (err) {
      setError(err.message);
      return null;
    } finally {
      setBusy(false);
    }
  };

  const clip = detail?.clip;

  return (
    <section className="scene-queue">
      <header className="scene-queue__head">
        <h2><ShieldAlert size={16} /> Scene review</h2>
        <button type="button" className="icon-button" onClick={load} aria-label="Refresh">
          <RefreshCw size={15} />
        </button>
      </header>
      {error && <p className="scene-queue__error" role="alert">{error}</p>}
      {notice && <p className="scene-queue__notice" role="status">{notice}</p>}

      {/* Only when we actually looked. An account that was refused has not
          been told the queue is empty - it has been told nothing at all, and
          claiming "nothing is waiting" there is a statement we cannot make. */}
      {permitted && clips.length === 0 && (
        <p className="scene-queue__empty">Nothing is waiting.</p>
      )}
      {permitted && deliveredUnchecked > 0 && (
        <p className="scene-queue__notice" role="status">
          {deliveredUnchecked} delivered video{deliveredUnchecked === 1 ? ' has' : 's have'} unchecked
          scenes. {deliveredUnchecked === 1 ? 'It was' : 'They were'} delivered and charged
          (holds are off), so {deliveredUnchecked === 1 ? 'it is' : 'they are'} not waiting here
          and cannot be rejected.
        </p>
      )}

      <ul className="scene-queue__list">
        {clips.map((row) => (
          <li key={row.id}>
            <button type="button" className="scene-queue__item" onClick={() => open(row)}>
              <strong>{row.title || row.name}</strong>
              <span>
                {row.unresolvedSceneCount} unconfirmed ·
                {' '}credits {row.reservation}
                {row.renderBudget && <> · {row.renderBudget.visionCalls} vision calls</>}
              </span>
            </button>

            {openId === row.id && clip && (
              <div className="scene-queue__detail">
                <ul className="scene-queue__shots">
                  {(detail.shots || []).map((shot) => (
                    <Scene
                      key={`${shot.beat}:${shot.shot}`}
                      clip={clip}
                      shot={shot}
                      busy={busy}
                      onAccept={(target) => run(() => api.acceptScene(
                        clip.id, target.beat, target.shot, 'reviewed by operator'))}
                      onReplace={(target, query) => run(async () => {
                        const out = await api.replaceScene(
                          clip.id, target.beat, target.shot, query);
                        setNotice(out.result?.found
                          ? `Found ${out.result.provider}:${out.result.assetId}` +
                            `${out.result.verified ? ', verified' : ', still unverified'}`
                          : 'Nothing usable came back for that search.');
                        return out;
                      })}
                    />
                  ))}
                </ul>

                <div className="scene-queue__decide">
                  {/* Re-render before release, or the replacement changed a
                      record and not the picture. */}
                  <button type="button" disabled={busy}
                          onClick={() => run(async () => {
                            const out = await api.rerenderClip(clip.id);
                            setNotice(`Rebuilt with ${out.result.replaced} replacement(s).`);
                            setDetail(await api.reviewClip(clip.id));
                            return null;
                          })}>
                    Re-render with replacements
                  </button>
                  <button type="button" disabled={busy || !clip.canRelease}
                          title={clip.canRelease ? 'Deliver and charge'
                            : `${clip.outstandingScenes.length} scene(s) still need a decision`}
                          onClick={() => run(async () => {
                            await api.releaseClip(clip.id);
                            setNotice('Released. The owner can download it and has been charged.');
                            setOpenId(null);
                            return null;
                          })}>
                    Release
                  </button>
                  <button type="button" className="scene-queue__reject"
                          disabled={busy || clip.state === 'delivered_unchecked'}
                          title={clip.state === 'delivered_unchecked'
                            ? 'Already delivered and charged. Rejecting would take the video '
                              + 'away and keep the charge; grant credits if a refund is due.'
                            : 'Withhold the video and return the credits'}
                          onClick={() => run(async () => {
                            await api.rejectClip(clip.id, 'footage did not match the narration');
                            setNotice('Rejected. The owner keeps their credits.');
                            setOpenId(null);
                            return null;
                          })}>
                    Reject and refund
                  </button>
                </div>
                {busy && <p className="scene-queue__busy"><LoaderCircle size={14} className="spin" /> working…</p>}
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
