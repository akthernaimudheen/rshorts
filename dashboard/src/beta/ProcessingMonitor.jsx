import { useEffect, useState } from 'react';
import { motion as Motion, AnimatePresence } from 'motion/react';
import {
  Mic, Film, Type, Sparkles, Check, AlertCircle, RefreshCw,
  Clock, X, ArrowRight, Play, CheckCircle2, ChevronRight, Zap, Loader2
} from 'lucide-react';
import { Button } from './UIControls';

const STAGES = [
  { id: 'script', label: 'Script & Hooks', desc: 'Crafting narrative beats with Gemini', minProgress: 0, icon: Sparkles },
  { id: 'voice', label: 'Voiceover', desc: 'Synthesizing studio voice with Deepgram Aura', minProgress: 20, icon: Mic },
  { id: 'visuals', label: 'Footage Match', desc: 'Matching contextual high-definition scenes', minProgress: 40, icon: Film },
  { id: 'captions', label: 'Dynamic Captions', desc: 'Styling kinetic word-level subtitles', minProgress: 65, icon: Type },
  { id: 'render', label: 'Final Composition', desc: 'Encoding 9:16 vertical short — typically 4–8 min total', minProgress: 85, icon: Zap },
];

export default function ProcessingMonitor({ activeJob, recentFailedJob, onCancel, onRetry, onDismiss }) {
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    if (!activeJob) return;
    const start = activeJob.createdAt ? new Date(activeJob.createdAt).getTime() : Date.now();
    const interval = setInterval(() => {
      const now = Date.now();
      setElapsed(Math.max(0, Math.floor((now - start) / 1000)));
    }, 1000);
    return () => clearInterval(interval);
  }, [activeJob]);

  const formatElapsed = (sec) => {
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return m > 0 ? `${m}m ${s}s` : `${s}s`;
  };

  if (!activeJob && !recentFailedJob) return null;

  if (!activeJob && recentFailedJob) {
    const errorMsg = recentFailedJob.error?.message || recentFailedJob.errorMessage || 'Video generation stopped. Your credits were preserved.';
    return (
      <Motion.div
        className="job-alert job-alert--failed"
        initial={{ opacity: 0, y: -8 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: -8 }}
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          background: 'linear-gradient(180deg, rgba(239, 68, 68, 0.12) 0%, rgba(16, 19, 24, 0.95) 100%), #101318',
          border: '1px solid rgba(239, 68, 68, 0.4)',
          borderRadius: 14,
          padding: '16px 20px',
          marginBottom: 24,
          boxShadow: '0 8px 30px rgba(0, 0, 0, 0.5), 0 0 20px rgba(239, 68, 68, 0.15)',
          gap: 16,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
          <div style={{
            width: 36, height: 36, borderRadius: 10,
            background: 'rgba(239, 68, 68, 0.15)', border: '1px solid rgba(239, 68, 68, 0.4)',
            color: '#F87171', display: 'grid', placeItems: 'center', flexShrink: 0
          }}>
            <AlertCircle size={20} />
          </div>
          <div>
            <strong style={{ display: 'block', fontSize: 13.5, color: '#FFFFFF', fontWeight: 600 }}>
              Previous job interrupted · Credits safe
            </strong>
            <p style={{ margin: '2px 0 0', fontSize: 12.5, color: 'var(--studio-muted)' }}>
              {errorMsg} System quotas have been refreshed.
            </p>
          </div>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexShrink: 0 }}>
          {onRetry && (
            <Button type="button" className="secondary-button" onClick={onRetry} style={{ height: 34, fontSize: 12 }}>
              <RefreshCw size={13} /> Refresh status
            </Button>
          )}
          {onDismiss && (
            <button
              type="button"
              className="icon-button"
              onClick={onDismiss}
              aria-label="Dismiss message"
              style={{ width: 32, height: 32, color: 'var(--studio-dim)' }}
            >
              <X size={16} />
            </button>
          )}
        </div>
      </Motion.div>
    );
  }

  const isQueued = activeJob.status === 'queued';
  const progress = isQueued
    ? 5
    : Math.min(100, Math.max(8, Math.round(activeJob.progress || 0)));

  // Calculate current stage index
  const currentStageIndex = isQueued
    ? 0
    : STAGES.reduce((acc, stage, idx) => {
        return progress >= stage.minProgress ? idx : acc;
      }, 0);

  const activeStage = STAGES[currentStageIndex];

  return (
    <Motion.div
      className="processing-hero"
      initial={{ opacity: 0, scale: 0.98 }}
      animate={{ opacity: 1, scale: 1 }}
      transition={{ duration: 0.3 }}
    >
      <div className="processing-hero__head">
        <div className="processing-hero__title-row">
          <div className="processing-hero__pulse-badge">
            <span className="processing-pulse-dot" />
            <span>{isQueued ? 'IN QUEUE' : 'CREATING SHORT'}</span>
          </div>
          <span className="processing-hero__timer">
            <Clock size={13} /> {formatElapsed(elapsed)} elapsed
          </span>
        </div>
        <h3>{activeJob.title || 'Generating Faceless Video'}</h3>
        <p className="processing-hero__stage-text">
          {isQueued ? (
            <>
              {activeJob.queuePosition ? `Queue position #${activeJob.queuePosition} · ` : ''}
              <strong>Waiting for worker</strong> — Background render worker will start processing momentarily
            </>
          ) : (
            <>
              Stage {currentStageIndex + 1} of 5: <strong>{activeStage.label}</strong> — {activeStage.desc}
            </>
          )}
        </p>
      </div>

      {/* Modern Stage Rail / Cards */}
      <div className="stage-slides">
        {STAGES.map((stage, idx) => {
          const Icon = stage.icon;
          const isDone = !isQueued && idx < currentStageIndex;
          const isCurrent = !isQueued ? idx === currentStageIndex : idx === 0;
          return (
            <div
              key={stage.id}
              className={`stage-slide ${isDone ? 'is-done' : ''} ${isCurrent ? 'is-current' : ''}`}
            >
              <div className="stage-slide__icon">
                {isDone ? <Check size={16} /> : isCurrent && !isQueued ? <Icon size={16} /> : <Icon size={16} />}
              </div>
              <div className="stage-slide__info">
                <strong>{stage.label}</strong>
                <small>
                  {isDone ? 'Completed' : isCurrent ? (isQueued ? 'Queued' : 'In progress…') : 'Pending'}
                </small>
              </div>
              {isCurrent && <span className="stage-slide__glow" />}
            </div>
          );
        })}
      </div>

      {/* Progress Track */}
      <div className="processing-hero__progress">
        <div className="processing-hero__progress-head">
          <span>{activeJob.cancelRequested ? 'Cancelling safely…' : isQueued ? 'Waiting in background worker queue…' : activeStage.desc}</span>
          <strong className="processing-hero__percent">{isQueued ? 'Queued' : `${progress}%`}</strong>
        </div>
        <div className="processing-hero__track">
          <Motion.div
            className="processing-hero__bar"
            initial={{ width: 0 }}
            animate={{ width: `${progress}%` }}
            transition={{ ease: [0.16, 1, 0.3, 1], duration: 0.5 }}
          />
        </div>
      </div>

      <div className="processing-hero__foot">
        <span className="processing-hero__note">
          ✨ Video rendering runs in the background. You can safely stay on this page or check My exports.
        </span>
        {onCancel && (
          <button
            type="button"
            className="text-button text-button--danger"
            onClick={() => onCancel(activeJob.id)}
            disabled={activeJob.cancelRequested}
          >
            {activeJob.cancelRequested ? 'Stopping…' : 'Cancel render'}
          </button>
        )}
      </div>
    </Motion.div>
  );
}
