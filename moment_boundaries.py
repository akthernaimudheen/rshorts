"""Finish spoken moments using timestamped sentences and pauses."""
import math


def complete_moment(start, end, transcript, duration, *, extension=8.0):
    duration, start, end = float(duration), float(start), float(end)
    if not all(math.isfinite(v) for v in (duration, start, end)) or duration <= 0:
        raise ValueError('Invalid media timing')
    start = max(0.0, min(start, max(0, duration - .1)))
    end = min(duration, max(start + .1, end))
    segments = transcript.get('segments') or []
    warnings = []
    # Whisper segments include sentence text; a pause is also a natural boundary.
    clean = sorted([s for s in segments if isinstance(s, dict) and
                    isinstance(s.get('start'), (int, float)) and isinstance(s.get('end'), (int, float))], key=lambda s: s['start'])
    for segment in clean:
        if segment['start'] <= start < segment['end'] and start - segment['start'] <= 3:
            start = max(0, segment['start'] - .15)
            break
    endings = []
    for index, segment in enumerate(clean):
        text = str(segment.get('text', '')).rstrip()
        pause = index + 1 == len(clean) or clean[index + 1]['start'] - segment['end'] >= .5
        if text.endswith(('.', '!', '?', '。', '！', '？')) or pause:
            endings.append(float(segment['end']))
    candidates = [t for t in endings if end <= t <= min(duration, end + extension)]
    if candidates:
        boundary = min(candidates)
        following = [s['start'] for s in clean if s['start'] >= boundary]
        tail = min(.3, max(0, min(following) - boundary) / 2) if following else .3
        end = min(duration, boundary + tail)
    elif end < duration - .3:
        warnings.append('No clear sentence ending nearby. Review the action and ending before rendering.')
    if not clean:
        warnings = ['No timed speech available. Review the visual action before rendering.']
    return round(start, 3), round(end, 3), warnings


def timed_context(transcript):
    segments = transcript.get('segments') or []
    if not segments:
        return str(transcript.get('text') or '(no speech)')[:12000]
    # Sample across long sources rather than exposing only their first sentences.
    stride = max(1, math.ceil(len(segments) / 180))
    return '\n'.join(f"[{s.get('start', 0):.1f}-{s.get('end', 0):.1f}] {s.get('text', '')}" for s in segments[::stride])[:24000]
