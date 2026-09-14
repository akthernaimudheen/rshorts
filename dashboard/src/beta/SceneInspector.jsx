import { useEffect, useLayoutEffect, useState, useRef } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import {
  X,
  ShieldCheck,
  ShieldAlert,
  Film,
  Layers,
  Mic,
  Eye,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  Loader2 as LoaderCircle,
  AlertTriangle,
  Info,
  Search,
} from 'lucide-react';
import { api, clipScenePreviewBlob, clipCandidatePreviewBlob } from './api';

const NO_MATCH_TITLE = 'No verified replacement found.';
const NO_MATCH_BODY = "We couldn't find footage that confidently matches this scene. Your current visual has not been changed.";

// A search that found nothing always says the same two sentences; the reason
// code only decides the optional next-step hint beneath them.
const NO_MATCH_HINTS = {
  no_match: 'Try describing the subject differently in the keywords box.',
  no_candidates: 'Try describing the subject differently in the keywords box.',
  budget_exhausted: 'Try more specific keywords so fewer clips need checking.',
  search_unavailable: 'The stock libraries did not respond. Try again in a few minutes.',
  verification_failed: 'Footage checking had a problem, so nothing could be confirmed. Try again later.',
};

function replacementErrorCopy(err, fallback) {
  switch (err?.code) {
    case 'candidate_expired':
      return 'This option has expired. Search again.';
    case 'verification_unavailable':
      return 'Footage checking is unavailable right now. Your current visual has not been changed. Try again in a few minutes.';
    case 'rate_limited':
      return "You've searched a lot in the last hour. Try again later - your current visual has not been changed.";
    case 'inputs_missing':
      return "This video's source files are no longer available, so its scenes can't be replaced.";
    default:
      return err?.message || fallback;
  }
}

const providerName = (provider) => (
  provider ? provider.charAt(0).toUpperCase() + provider.slice(1) : 'stock library'
);

function CandidateCard({ candidate, clipId, beat, shot, onCommit, isCommitting, disabled }) {
  const [blobUrl, setBlobUrl] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);

  useEffect(() => {
    let active = true;
    let createdUrl = null;
    setLoading(true);
    setError(false);

    clipCandidatePreviewBlob(clipId, beat, shot, candidate.candidateId)
      .then((url) => {
        if (active) {
          createdUrl = url;
          setBlobUrl(url);
          setLoading(false);
        } else {
          URL.revokeObjectURL(url);
        }
      })
      .catch(() => {
        if (active) {
          setError(true);
          setLoading(false);
        }
      });

    return () => {
      active = false;
      if (createdUrl) {
        URL.revokeObjectURL(createdUrl);
      }
    };
  }, [candidate.candidateId, clipId, beat, shot]);

  return (
    <div className="scene-inspector__candidate-card">
      <div className="scene-inspector__candidate-header">
        <div className="scene-inspector__candidate-tags">
          <span className="scene-inspector__badge scene-inspector__badge--verified">
            <ShieldCheck size={13} aria-hidden="true" /> Verified for this scene
          </span>
          <span className="scene-inspector__tab-dur">
            {providerName(candidate.provider)}
            {candidate.duration ? ` · ${Math.round(candidate.duration)}s` : ''}
          </span>
        </div>
      </div>

      <div className="scene-inspector__candidate-video-box">
        {loading ? (
          <div className="scene-inspector__media-loading">
            <LoaderCircle size={20} className="spin" />
            <span>Loading candidate preview…</span>
          </div>
        ) : error ? (
          <div className="scene-inspector__media-empty">
            <Film size={24} />
            <p>Could not load candidate preview.</p>
          </div>
        ) : blobUrl ? (
          <video
            src={blobUrl}
            controls
            playsInline
            preload="auto"
            className="scene-inspector__candidate-video"
          />
        ) : null}
      </div>

      <button
        type="button"
        className="scene-inspector__commit-btn"
        onClick={() => onCommit(candidate.candidateId)}
        disabled={disabled}
        aria-label="Use this visual for this scene"
      >
        {isCommitting ? (
          <>
            <LoaderCircle size={14} className="spin" /> Saving replacement…
          </>
        ) : (
          <>
            <CheckCircle2 size={14} /> Use this visual
          </>
        )}
      </button>
    </div>
  );
}

export default function SceneInspector({ clip, open, onClose }) {
  const [manifest, setManifest] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [selectedIndex, setSelectedIndex] = useState(0);

  // Phase 6.3 Replacement state
  const [searchQuery, setSearchQuery] = useState('');
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState(null);
  const [candidates, setCandidates] = useState(null);
  const [noMatchReason, setNoMatchReason] = useState(null);
  const [committingId, setCommittingId] = useState(null);
  const [commitMessage, setCommitMessage] = useState(null);
  // The scene a search or save was started for. A reply that lands after the
  // creator has moved to another scene must not show its footage - or its
  // "Replacement saved" - under the wrong scene.
  const activeSceneRef = useRef(null);

  // Selected shot preview blob state
  const [previewBlobUrl, setPreviewBlobUrl] = useState(null);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [previewError, setPreviewError] = useState(false);
  const closeButtonRef = useRef(null);

  // Load manifest when dialog opens for this clip
  useEffect(() => {
    if (!open || !clip?.id) {
      setManifest(null);
      setSelectedIndex(0);
      return;
    }

    let active = true;
    setLoading(true);
    setError(null);

    api.clipScenes(clip.id)
      .then((data) => {
        if (active) {
          setManifest(data);
          setSelectedIndex(0);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (active) {
          setError(err.message || 'Could not load scenes for this clip.');
          setLoading(false);
        }
      });

    return () => {
      active = false;
    };
  }, [open, clip?.id]);

  const shots = manifest?.shots || [];
  const currentShot = shots[selectedIndex] || null;

  // Load preview blob for current shot if previewAvailable is true
  useEffect(() => {
    setPreviewBlobUrl(null);
    setPreviewError(false);

    if (!currentShot || !currentShot.previewAvailable || !clip?.id) {
      setLoadingPreview(false);
      return undefined;
    }

    let active = true;
    let activeBlobUrl = null;
    setLoadingPreview(true);

    clipScenePreviewBlob(clip.id, currentShot.beat, currentShot.shot)
      .then((blobUrl) => {
        if (active) {
          activeBlobUrl = blobUrl;
          setPreviewBlobUrl(blobUrl);
          setLoadingPreview(false);
        } else {
          URL.revokeObjectURL(blobUrl);
        }
      })
      .catch(() => {
        if (active) {
          setPreviewError(true);
          setLoadingPreview(false);
        }
      });

    return () => {
      active = false;
      if (activeBlobUrl) {
        URL.revokeObjectURL(activeBlobUrl);
      }
    };
  }, [currentShot, clip?.id]);

  const sceneKey = open && clip?.id && currentShot
    ? `${clip.id}:${currentShot.beat}:${currentShot.shot}` : null;

  // Reset replacement state the moment the scene in view changes. Done during
  // render rather than in an effect: an effect runs after paint, so for one
  // frame the previous scene's candidates were mounted under the new scene -
  // shown, and asking the server for previews with the wrong scene's address.
  const [stateScene, setStateScene] = useState(sceneKey);
  if (stateScene !== sceneKey) {
    setStateScene(sceneKey);
    setSearchQuery('');
    setSearching(false);
    setSearchError(null);
    setCandidates(null);
    setNoMatchReason(null);
    setCommittingId(null);
    setCommitMessage(null);
  }
  // Layout effect: settled before any network reply can resolve.
  useLayoutEffect(() => {
    activeSceneRef.current = sceneKey;
  }, [sceneKey]);

  if (!open) return null;

  const handleSearchReplacements = (e) => {
    if (e) e.preventDefault();
    if (!currentShot || !clip?.id || searching || committingId) return;

    const requestedFor = sceneKey;
    setSearching(true);
    setSearchError(null);
    setCandidates(null);
    setNoMatchReason(null);
    setCommitMessage(null);

    api.proposeSceneReplacement(clip.id, currentShot.beat, currentShot.shot, searchQuery)
      .then((data) => {
        if (activeSceneRef.current !== requestedFor) return;
        setCandidates(data?.candidates || []);
        setNoMatchReason(data?.reason || null);
        setSearching(false);
      })
      .catch((err) => {
        if (activeSceneRef.current !== requestedFor) return;
        setSearchError(replacementErrorCopy(err, 'Could not search for footage. Your current visual has not been changed.'));
        setSearching(false);
      });
  };

  const handleCommitReplacement = (candidateId) => {
    if (!currentShot || !clip?.id || committingId || searching) return;

    const requestedFor = sceneKey;
    const clipId = clip.id;
    setCommittingId(candidateId);
    setSearchError(null);

    api.commitSceneReplacement(clipId, currentShot.beat, currentShot.shot, candidateId)
      .then((res) => {
        if (activeSceneRef.current !== requestedFor) return;
        setCommittingId(null);
        setCommitMessage(res?.message || "Your current video hasn't changed.");
        setCandidates(null);
        // Refresh the scene list so the badge reads "Replacement Saved". The
        // save already succeeded and is shown from the reply above, so a
        // failed refresh is ignored rather than reported as a failed save.
        api.clipScenes(clipId)
          .then((newManifest) => {
            if (newManifest && activeSceneRef.current === requestedFor) setManifest(newManifest);
          })
          .catch(() => {});
      })
      .catch((err) => {
        if (activeSceneRef.current !== requestedFor) return;
        setCommittingId(null);
        if (err?.code === 'candidate_expired') {
          // Every offer from that search came from the same short-lived set;
          // leaving them on screen invites a second click that fails the same way.
          setCandidates(null);
          setNoMatchReason(null);
        }
        setSearchError(replacementErrorCopy(err, 'Could not save this replacement. Your current visual has not been changed.'));
      });
  };

  const handlePrev = () => {
    if (selectedIndex > 0) setSelectedIndex(selectedIndex - 1);
  };

  const handleNext = () => {
    if (selectedIndex < shots.length - 1) setSelectedIndex(selectedIndex + 1);
  };

  const renderStatusBadge = (status) => {
    switch (status) {
      case 'verified':
        return (
          <span className="scene-inspector__badge scene-inspector__badge--verified">
            <ShieldCheck size={13} aria-hidden="true" /> Verified
          </span>
        );
      case 'needs_review':
        return (
          <span className="scene-inspector__badge scene-inspector__badge--review">
            <ShieldAlert size={13} aria-hidden="true" /> Needs Review
          </span>
        );
      case 'card_fallback':
        return (
          <span className="scene-inspector__badge scene-inspector__badge--fallback">
            <Layers size={13} aria-hidden="true" /> Card Fallback
          </span>
        );
      case 'accepted_override':
        return (
          <span className="scene-inspector__badge scene-inspector__badge--override">
            <CheckCircle2 size={13} aria-hidden="true" /> Overridden
          </span>
        );
      case 'replaced':
        return (
          <span className="scene-inspector__badge scene-inspector__badge--replaced">
            <CheckCircle2 size={13} aria-hidden="true" /> Replacement Saved
          </span>
        );
      default:
        return (
          <span className="scene-inspector__badge scene-inspector__badge--unverified">
            <Info size={13} aria-hidden="true" /> Unverified
          </span>
        );
    }
  };

  const renderProvenanceLabel = (prov) => {
    switch (prov) {
      case 'VERIFIED_STOCK':
        return 'Stock Footage (Verified)';
      case 'VERIFIED_REAL_SOURCE':
        return 'Documentary / Real Archive (Verified)';
      case 'VERIFIED_AI':
        return 'Generative AI Visual (Verified)';
      case 'VERIFIED_PROCEDURAL':
        return 'Procedural Typography Card';
      default:
        return 'Unverified Sourcing';
    }
  };

  return (
    <Dialog.Root open={open} onOpenChange={(val) => { if (!val) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="scene-inspector__backdrop" />
        <Dialog.Content
          className="scene-inspector__panel"
          aria-describedby={undefined}
          onCloseAutoFocus={(e) => {
            e.preventDefault();
            closeButtonRef.current?.focus();
          }}
        >
          {/* Header */}
          <div className="scene-inspector__header">
            <div className="scene-inspector__title-area">
              <div className="scene-inspector__kicker-row">
                <span className="section-index">SCENE INSPECTOR</span>
                {manifest && (
                  <span className={`scene-inspector__clip-state scene-inspector__clip-state--${manifest.state}`}>
                    {manifest.state === 'needs_review' ? '⚠ Held for Review' : '✓ Delivered / Ready'}
                  </span>
                )}
              </div>
              <Dialog.Title className="scene-inspector__title">
                {manifest?.title || clip?.name || 'Clip Scenes'}
              </Dialog.Title>
              {manifest && (
                <p className="scene-inspector__stats">
                  {shots.length} scene{shots.length === 1 ? '' : 's'} · {manifest.totalDuration}s total
                  {manifest.unresolvedCount > 0 && (
                    <span className="scene-inspector__unresolved-tag">
                      {manifest.unresolvedCount} unconfirmed
                    </span>
                  )}
                </p>
              )}
            </div>
            <button
              ref={closeButtonRef}
              type="button"
              className="icon-button scene-inspector__close"
              onClick={onClose}
              aria-label="Close scene inspector"
            >
              <X size={20} />
            </button>
          </div>

          {/* Body */}
          <div className="scene-inspector__content">
            {loading ? (
              <div className="scene-inspector__state scene-inspector__state--loading">
                <LoaderCircle size={28} className="spin" />
                <p>Loading scene manifest…</p>
              </div>
            ) : error ? (
              <div className="scene-inspector__state scene-inspector__state--error">
                <AlertTriangle size={28} />
                <p>{error}</p>
                <button
                  type="button"
                  className="scene-inspector__retry-btn"
                  onClick={() => {
                    setLoading(true);
                    setError(null);
                    api.clipScenes(clip.id)
                      .then((d) => { setManifest(d); setLoading(false); })
                      .catch((e) => { setError(e.message); setLoading(false); });
                  }}
                >
                  Try again
                </button>
              </div>
            ) : shots.length === 0 ? (
              <div className="scene-inspector__state">
                <Film size={28} />
                <p>No scene data available for this clip.</p>
              </div>
            ) : (
              <>
                {/* Timeline Strip / Shot Tabs */}
                <div
                  className="scene-inspector__timeline"
                  role="tablist"
                  aria-label="Video visual scenes"
                >
                  {shots.map((shot, idx) => {
                    const isSelected = idx === selectedIndex;
                    return (
                      <button
                        key={shot.sceneId}
                        type="button"
                        role="tab"
                        aria-selected={isSelected}
                        className={`scene-inspector__tab ${isSelected ? 'scene-inspector__tab--selected' : ''}`}
                        onClick={() => setSelectedIndex(idx)}
                      >
                        <div className="scene-inspector__tab-top">
                          <span className="scene-inspector__tab-idx">
                            Scene {shot.sceneId}
                          </span>
                          <span className="scene-inspector__tab-dur">
                            {shot.seconds}s
                          </span>
                        </div>
                        <div className="scene-inspector__tab-indicator">
                          {renderStatusBadge(shot.status)}
                        </div>
                        <p className="scene-inspector__tab-intent">
                          {shot.visualIntent || shot.narration || 'Scene visual'}
                        </p>
                      </button>
                    );
                  })}
                </div>

                {/* Shot Detail Area */}
                {currentShot && (
                  <div className="scene-inspector__detail-grid">
                    {/* Visual Preview Column */}
                    <div className="scene-inspector__preview-pane">
                      <div className="scene-inspector__media-box">
                        {currentShot.previewAvailable ? (
                          loadingPreview ? (
                            <div className="scene-inspector__media-loading">
                              <LoaderCircle size={24} className="spin" />
                              <span>Loading scene footage…</span>
                            </div>
                          ) : previewError ? (
                            <div className="scene-inspector__media-empty">
                              <Film size={32} />
                              <p>Footage preview could not be loaded.</p>
                            </div>
                          ) : previewBlobUrl ? (
                            <video
                              key={previewBlobUrl}
                              src={previewBlobUrl}
                              controls
                              playsInline
                              preload="auto"
                              className="scene-inspector__video"
                            />
                          ) : null
                        ) : (
                          <div className="scene-inspector__media-empty">
                            <Layers size={36} className="scene-inspector__empty-icon" />
                            <p className="scene-inspector__empty-title">
                              Preview unavailable — this visual is not retained separately.
                            </p>
                            <p className="scene-inspector__empty-desc">
                              {currentShot.status === 'card_fallback'
                                ? 'Procedural typography cards are generated directly during video compilation.'
                                : 'The original footage file for this scene is no longer stored, so it cannot be played here.'}
                            </p>
                          </div>
                        )}
                      </div>

                      {/* Scene navigation beneath player */}
                      <div className="scene-inspector__nav-bar">
                        <button
                          type="button"
                          className="scene-inspector__nav-btn"
                          onClick={handlePrev}
                          disabled={selectedIndex === 0}
                          aria-label="Previous scene"
                        >
                          <ChevronLeft size={16} /> Previous
                        </button>
                        <span className="scene-inspector__nav-counter">
                          Scene {selectedIndex + 1} of {shots.length}
                        </span>
                        <button
                          type="button"
                          className="scene-inspector__nav-btn"
                          onClick={handleNext}
                          disabled={selectedIndex === shots.length - 1}
                          aria-label="Next scene"
                        >
                          Next <ChevronRight size={16} />
                        </button>
                      </div>
                    </div>

                    {/* Metadata & Requirements Column */}
                    <div className="scene-inspector__meta-pane">
                      {/* Shot Identity Card */}
                      <div className="scene-inspector__card">
                        <div className="scene-inspector__card-header">
                          <div>
                            <span className="scene-inspector__card-kicker">SCENE {currentShot.sceneId}</span>
                            <h3 className="scene-inspector__card-title">
                              Shot {selectedIndex + 1} of {shots.length}
                            </h3>
                          </div>
                          {renderStatusBadge(currentShot.status)}
                        </div>
                        <p className="scene-inspector__summary-text">
                          {currentShot.verificationSummary}
                        </p>
                      </div>

                      {/* Narration */}
                      <div className="scene-inspector__card">
                        <div className="scene-inspector__section-header">
                          <Mic size={14} className="scene-inspector__section-icon" />
                          <h4>Voiceover Narration</h4>
                        </div>
                        <p className="scene-inspector__narration-text">
                          "{currentShot.narration || 'No spoken narration in this beat.'}"
                        </p>
                      </div>

                      {/* Visual Intent & Provenance */}
                      <div className="scene-inspector__card">
                        <div className="scene-inspector__section-header">
                          <Eye size={14} className="scene-inspector__section-icon" />
                          <h4>Visual Sourcing</h4>
                        </div>
                        <div className="scene-inspector__field">
                          <span className="scene-inspector__field-label">Visual Query</span>
                          <span className="scene-inspector__field-value">
                            {currentShot.visualIntent || 'Default scene visual'}
                          </span>
                        </div>
                        <div className="scene-inspector__field">
                          <span className="scene-inspector__field-label">Provenance</span>
                          <span className="scene-inspector__field-value">
                            {renderProvenanceLabel(currentShot.provenance)}
                          </span>
                        </div>
                        <div className="scene-inspector__field">
                          <span className="scene-inspector__field-label">Provider</span>
                          <span className="scene-inspector__field-value scene-inspector__field-value--code">
                            {currentShot.provider || 'unknown'}
                          </span>
                        </div>
                        {currentShot.sourceUrl && (
                          <div className="scene-inspector__field">
                            <span className="scene-inspector__field-label">Source Asset</span>
                            <a
                              href={currentShot.sourceUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="scene-inspector__link"
                            >
                              View source media <ExternalLink size={12} />
                            </a>
                          </div>
                        )}
                      </div>

                      {/* Scene Requirements (MustShow) */}
                      {(currentShot.mustShow?.subject || currentShot.mustShow?.action) && (
                        <div className="scene-inspector__card">
                          <div className="scene-inspector__section-header">
                            <CheckCircle2 size={14} className="scene-inspector__section-icon" />
                            <h4>Scene Requirements</h4>
                          </div>
                          {currentShot.mustShow.subject && (
                            <div className="scene-inspector__field">
                              <span className="scene-inspector__field-label">Required Subject</span>
                              <span className="scene-inspector__field-value">
                                {currentShot.mustShow.subject}
                              </span>
                            </div>
                          )}
                          {currentShot.mustShow.action && (
                            <div className="scene-inspector__field">
                              <span className="scene-inspector__field-label">Required Action</span>
                              <span className="scene-inspector__field-value">
                                {currentShot.mustShow.action}
                              </span>
                            </div>
                          )}
                          {currentShot.mustShow.setting && (
                            <div className="scene-inspector__field">
                              <span className="scene-inspector__field-label">Required Setting</span>
                              <span className="scene-inspector__field-value">
                                {currentShot.mustShow.setting}
                              </span>
                            </div>
                          )}
                          {currentShot.mustShow.forbidden?.length > 0 && (
                            <div className="scene-inspector__field scene-inspector__field--col">
                              <span className="scene-inspector__field-label">Disallowed Substitutions</span>
                              <div className="scene-inspector__tags">
                                {currentShot.mustShow.forbidden.map((item, idx) => (
                                  <span key={idx} className="scene-inspector__tag scene-inspector__tag--forbidden">
                                    ✕ {item}
                                  </span>
                                ))}
                              </div>
                            </div>
                          )}
                        </div>
                      )}

                      {/* Phase 6.3: Scene Replacement Card */}
                      {manifest?.canReplace && (
                        <div className="scene-inspector__card scene-inspector__replace-card">
                          <div className="scene-inspector__section-header">
                            <Search size={14} className="scene-inspector__section-icon" />
                            <h4>Replace Scene Footage</h4>
                          </div>

                          {/* Saved replacement alert if committed */}
                          {(currentShot.status === 'replaced' || currentShot.decision?.decision === 'replaced' || commitMessage) && (
                            <div className="scene-inspector__replace-notice">
                              <div className="scene-inspector__replace-notice-title">
                                <CheckCircle2 size={15} /> Replacement saved
                              </div>
                              <p className="scene-inspector__replace-notice-text">
                                {commitMessage || currentShot.decision?.message || "Your current video hasn't changed."}
                              </p>
                              {currentShot.decision?.provider && (
                                <p className="scene-inspector__replace-notice-text">
                                  Verified stock footage from {providerName(currentShot.decision.provider)}
                                </p>
                              )}
                            </div>
                          )}

                          {/* Search Form */}
                          <form onSubmit={handleSearchReplacements} className="scene-inspector__search-bar">
                            <input
                              type="text"
                              className="scene-inspector__search-input"
                              placeholder="Add search keywords (optional)..."
                              value={searchQuery}
                              onChange={(e) => setSearchQuery(e.target.value)}
                              maxLength={100}
                              disabled={searching || !!committingId}
                              aria-label="Optional keywords to refine the footage search"
                            />
                            <button
                              type="submit"
                              className="scene-inspector__search-btn"
                              disabled={searching || !!committingId}
                            >
                              {searching ? (
                                <>
                                  <LoaderCircle size={15} className="spin" /> Searching…
                                </>
                              ) : (
                                <>
                                  <Search size={15} /> Find better footage
                                </>
                              )}
                            </button>
                          </form>

                          {/* Searching indicator */}
                          {searching && (
                            <div className="scene-inspector__replace-status" role="status">
                              <LoaderCircle size={14} className="spin" />
                              <span>Finding footage that matches this scene... This can take up to a minute.</span>
                            </div>
                          )}

                          {/* Error message */}
                          {searchError && (
                            <div className="scene-inspector__state scene-inspector__state--error" role="alert" style={{ padding: '8px 12px' }}>
                              <AlertTriangle size={16} />
                              <p style={{ fontSize: '12px' }}>{searchError}</p>
                            </div>
                          )}

                          {/* Candidates list or empty state */}
                          {candidates !== null && !searching && (
                            candidates.length === 0 ? (
                              <div className="scene-inspector__replace-empty" role="status">
                                <strong>{NO_MATCH_TITLE}</strong>
                                <p>{NO_MATCH_BODY}</p>
                                {NO_MATCH_HINTS[noMatchReason] && <p>{NO_MATCH_HINTS[noMatchReason]}</p>}
                              </div>
                            ) : (
                              <div className="scene-inspector__candidates-grid">
                                {candidates.map((cand) => (
                                  <CandidateCard
                                    key={cand.candidateId}
                                    candidate={cand}
                                    clipId={clip.id}
                                    beat={currentShot.beat}
                                    shot={currentShot.shot}
                                    onCommit={handleCommitReplacement}
                                    isCommitting={committingId === cand.candidateId}
                                    disabled={!!committingId}
                                  />
                                ))}
                              </div>
                            )
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
