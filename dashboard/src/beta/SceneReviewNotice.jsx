import { ShieldAlert, ShieldCheck, ShieldX, Film, Sparkles } from 'lucide-react';

function plural(count, one, many) {
  return `${count} ${count === 1 ? one : many}`;
}

/*
 * What a delivered beta video is made of, in plain words. Shown instead of
 * the hold card when the server did NOT hold the export: the video is already
 * downloadable and paid for, so "waiting on a review" and "Take it anyway"
 * would both be untrue.
 */
function BetaVisualsNote({ clip }) {
  const visuals = clip.visuals || {};
  const parts = [];
  if (visuals.footage) parts.push(plural(visuals.footage, 'stock clip', 'stock clips'));
  if (visuals.aiImages) parts.push(plural(visuals.aiImages, 'AI-generated image', 'AI-generated images'));
  if (visuals.titleCards) parts.push(plural(visuals.titleCards, 'title card', 'title cards'));
  const made = parts.length
    ? `This video uses ${parts.join(', ').replace(/, ([^,]*)$/, ' and $1')}.`
    : 'The scenes in this video were picked automatically.';
  return (
    <div className="scene-review scene-review--beta" role="note">
      <Sparkles size={15} aria-hidden="true" />
      <div>
        <strong>Beta: scenes picked automatically</strong>
        <p>
          {made}{' '}
          {visuals.aiImages ? 'AI images fill lines where no stock footage fit. ' : ''}
          Scenes are not yet checked one by one against the narration, so a few may not match exactly.
        </p>
        <p className="scene-review__note">
          Coming next: automatic checks that every scene matches its line, and swapping any scene yourself.
        </p>
      </div>
    </div>
  );
}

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

  // Flagged but not held: the server delivered it (holds are off), so this is
  // information about a finished video, not a gate in front of one.
  if (!clip.held && clip.downloadPath) {
    return <BetaVisualsNote clip={clip} />;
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
