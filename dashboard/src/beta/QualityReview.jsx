const labels = {
  hook_feedback: 'Hook', context_feedback: 'Cold-viewer clarity',
  pacing_feedback: 'Pacing', ending_feedback: 'Payoff and ending',
  visual_feedback: 'Visuals', audio_feedback: 'Audio',
  caption_feedback: 'Captions', editing_naturalness: 'Editing naturalness',
};

export default function QualityReview({ review, clipId }) {
  if (!review) return <p className="clip-card__expiry">Quality review not run for this export.</p>;
  const result = review.result;
  if (!result) return <p className="clip-card__expiry">{review.reason || 'Quality review unavailable.'}</p>;
  const verdict = { APPROVE: 'Ready', REVISE: 'Needs revision', REJECT: 'Reject' }[result.verdict] || 'Needs human review';
  const revisions = result.required_revisions;
  const download = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `quality-review-${clipId}.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return <details className="clip-card__credits">
    <summary>Quality review · {verdict}{result.quality_score != null ? ` · ${result.quality_score}/100` : ' · Not fully scored'}</summary>
    <p>Advisory review. Your video has not been changed.</p>
    {review.status === 'incomplete' && <p>{review.reason}</p>}
    <p>Confidence: {Math.round(result.confidence * 100)}%. Times refer to the rendered export.</p>
    {result.disqualifying_reasons?.length > 0 && <ul>{result.disqualifying_reasons.map((reason, i) => <li key={i}>{reason}</li>)}</ul>}
    {Object.entries(result.critique).map(([key, item]) => <section key={key}>
      <strong>{labels[key]} · {item.score == null ? 'Not assessed' : `${item.score}/100`}</strong>
      {item.problem && <p>{item.problem}</p>}
      <p>{item.evidence} ({Math.round(item.confidence * 100)}% confidence)</p>
    </section>)}
    <strong>Suggested corrections</strong>
    {result.revision_priority?.length > 0 && <ol>{result.revision_priority.map((item, i) => <li key={i}>{item}</li>)}</ol>}
    {['adjusted_start', 'adjusted_end'].map(key => {
      const change = revisions[key];
      return change?.recommended != null && change.recommended !== change.current
        ? <p key={key}>{key === 'adjusted_start' ? 'Start' : 'End'}: {change.current}s → {change.recommended}s. {change.reason}</p> : null;
    })}
    {revisions.silence_cuts.map((cut, i) => <p key={`silence-${i}`}>Remove pause {cut.start}–{cut.end}s: {cut.reason} ({Math.round(cut.confidence * 100)}% confidence)</p>)}
    {revisions.punch_in_changes.map((cut, i) => <p key={`punch-${i}`}>{cut.action} crop at {cut.time}s for {cut.duration}s, {cut.scale}×: {cut.reason}</p>)}
    {revisions.caption_changes.map((change, i) => <p key={`caption-${i}`}>Move captions by {change.y_offset}px vertically: {change.reason}</p>)}
    <button type="button" onClick={download}>Download review JSON</button>
  </details>;
}
