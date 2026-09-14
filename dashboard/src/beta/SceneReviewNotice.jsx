import { ShieldAlert, ShieldCheck, ShieldX, Film } from 'lucide-react';

/*
 * What the owner is told about a scene review.
 *
 * A count and a sentence. Deliberately nothing else: which model looked, what
 * it thought it saw, which check failed, how many candidates were rejected
 * first and what the render spent are facts about how we work, not about this
 * customer's video - and none of them is something they can act on. The
 * operator view carries all of it.
 *
 * The card renders this INSTEAD of the preview and download controls, not
 * beside them. A disabled download button next to an explanation still reads
 * as "the video is ready and something is broken"; no control at all reads as
 * "it is not ready yet", which is the true statement.
 */
export default function SceneReviewNotice({ clip, onRelease, busy, onInspectScenes, sceneEditingEnabled }) {
  const state = clip?.state;
  if (!state || state === 'verified') return null;

  if (state === 'released') {
    // Worth saying once. Somebody looked at this and let it through, which is
    // a better fact for the owner than silence about a check they never knew
    // was running.
    return (
      <p className="scene-review scene-review--released">
        <ShieldCheck size={13} aria-hidden="true" />
        <span>Reviewed and approved</span>
      </p>
    );
  }

  if (state === 'rejected') {
    return (
      <div className="scene-review scene-review--rejected" role="status">
        <ShieldX size={15} aria-hidden="true" />
        <div>
          <strong>Not delivered</strong>
          <p>{clip.heldReason}</p>
        </div>
      </div>
    );
  }

  const count = clip.unresolvedSceneCount || 0;
  return (
    <div className="scene-review scene-review--held" role="status">
      <ShieldAlert size={15} aria-hidden="true" />
      <div>
        <strong>
          {count > 0
            ? `${count} scene${count === 1 ? '' : 's'} we could not confirm`
            : 'Some scenes could not be confirmed'}
        </strong>
        <p>{clip.heldReason}</p>
        {/* No claim that anybody is looking at it. The previous copy said the
            video was "with a reviewer", which was untrue whenever no reviewer
            had claimed it - and the decision is the creator's now anyway. */}
        <p className="scene-review__note">
          We check that each scene's footage matches what the narration says.
          These ones we could not confirm. Take the video as it is, or make
          another. You are charged only when you take it.
        </p>
        <div className="scene-review__actions">
          {sceneEditingEnabled && onInspectScenes && (
            <button
              type="button"
              className="scene-review__inspect-btn"
              onClick={() => onInspectScenes(clip)}
            >
              <Film size={14} aria-hidden="true" /> Review scenes
            </button>
          )}
          {onRelease && (
            <button
              type="button"
              className="scene-review__take"
              onClick={() => onRelease(clip)}
              disabled={busy}
            >
              {busy ? 'Taking…' : 'Take it anyway'}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
