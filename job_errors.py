"""job_errors.py — classify a processing failure and shape what the user sees.

FIRST-PARTY MODULE. Replaces the classification that lived in the deleted
`cloud/` package's alerting code. That implementation was not read or copied;
this is written against the pipeline's own log vocabulary and against what the
worker needs, which is a different question: the old code answered "which
subsystem should we page about", this answers "should we retry, and what may
the customer be told".

Two decisions come out of every failure:

* **transient or permanent.** Retrying a permanent failure — a corrupt file, a
  video with no audio — burns the customer's time and our compute to reach the
  same answer. Retrying a transient one — a provider blip, a timeout — is the
  whole point of having attempts.
* **what the user is told.** Never the raw log. Subprocess output carries
  absolute paths, and provider errors carry keys and request ids. The mapping
  below is the complete set of sentences a customer can see.
"""

import re

# --------------------------------------------------------------------------- #
# categories
# --------------------------------------------------------------------------- #

TRANSIENT = "transient"
PERMANENT = "permanent"

# (code, category, user-facing message). Order matters: first match wins, so
# the more specific patterns come first.
_RULES = [
    ("narration_unavailable", PERMANENT,
     "Narration could not be created. Ask the studio owner to check the voice setup. "
     "Your credits were not charged.",
     [r"narration unavailable", r"piper failed", r"refusing to start: piper"]),
    # -- permanent: something about the input cannot be fixed by retrying ----
    ("youtube_access_blocked", PERMANENT,
     "YouTube blocked this server request. Try the link later or upload the "
     "video file instead. Your credits were not charged.",
     [r"sign in to confirm you.?re not a bot", r"youtube.*bot challenge"]),
    ("insufficient_credits", PERMANENT,
     "This video needs more credits than your account has available.",
     [r"not enough credits", r"insufficient[_ ]credits"]),
    ("live_source", PERMANENT,
     "Live streams cannot be processed. Use a finished YouTube video.",
     [r"live streams? cannot be processed"]),
    ("source_too_long", PERMANENT,
     "That video is longer than your current source limit.",
     [r"video is longer than the .* minute limit"]),
    ("no_audio", PERMANENT,
     "This video has no audio track, so there is nothing to caption.",
     [r"no[_ ]audio", r"has no audio", r"does not contain any stream"]),
    ("unreadable_media", PERMANENT,
     "That file could not be read as a video.",
     [r"invalid data found", r"moov atom not found", r"could not find codec",
      r"unknown format", r"corrupt"]),
    ("too_short", PERMANENT,
     "That video is too short to make clips from.",
     [r"too short", r"min_source_seconds", r"duration too small"]),
    ("no_speech", PERMANENT,
     "We could not find any speech in that video.",
     [r"no speech", r"empty transcript", r"no words in range"]),

    # -- transient: worth another attempt -----------------------------------
    ("provider_unavailable", TRANSIENT,
     "A processing service was temporarily unavailable. We will retry.",
     [r"\b429\b", r"\b50[0234]\b", r"rate limit", r"quota", r"temporarily",
      r"unavailable", r"empty response body"]),
    ("timeout", TRANSIENT,
     "Processing timed out. We will retry.",
     [r"timed out", r"timeout", r"deadline exceeded"]),
    ("network", TRANSIENT,
     "A network problem interrupted processing. We will retry.",
     [r"connection reset", r"connection refused", r"temporary failure in name",
      r"ssl", r"broken pipe"]),
    ("out_of_memory", TRANSIENT,
     "Processing ran out of resources. We will retry.",
     [r"out of memory", r"cannot allocate", r"oom", r"killed"]),
]

_COMPILED = [(code, kind, msg, [re.compile(p, re.I) for p in pats])
             for code, kind, msg, pats in _RULES]

# Everything unmatched. Transient by default: an unrecognised failure is more
# often a blip than a permanent property of the file, and the attempt cap stops
# it looping forever.
DEFAULT = ("processing_failed", TRANSIENT, "Processing failed. We will retry.")
DEFAULT_FINAL = ("processing_failed", PERMANENT,
                 "Processing failed. Your credits were not charged.")


def classify(text: str | None) -> tuple[str, str, str]:
    """(code, category, user_message) for a raw error or log excerpt."""
    if not text:
        return DEFAULT
    for code, kind, message, patterns in _COMPILED:
        if any(p.search(text) for p in patterns):
            return code, kind, message
    return DEFAULT


def is_retryable(text: str | None) -> bool:
    return classify(text)[1] == TRANSIENT


def user_message(text: str | None, *, attempts_remaining: bool = True) -> str:
    """What the customer is shown.

    Once retries are exhausted the message must stop promising another attempt
    and say what actually happened to their credits."""
    code, kind, message = classify(text)
    if kind == TRANSIENT and not attempts_remaining:
        return "Processing failed. Your credits were not charged."
    return message


# --------------------------------------------------------------------------- #
# redaction
# --------------------------------------------------------------------------- #

# Applied to anything stored in internal_error or written to logs. The user
# never sees these fields, but a support engineer pasting one into a ticket
# should not be leaking a provider key.
_REDACTIONS = [
    # Hyphen as well as underscore. OpenAI's own format is "sk-…" and
    # "sk-proj-…", so the underscore-only version matched none of the keys
    # most likely to be echoed back inside a provider error.
    (re.compile(r"\b(sk|gsk|pk|rk)[-_][A-Za-z0-9_\-]{8,}", re.I),
     "[redacted-key]"),
    # Credentials in a URL query string. Not covered by the key=value rule
    # further down, which requires the word "api" in front of "key" - and
    # Pixabay's API is called as "?key=…", which the stock search prints on
    # every request. Harmless while pipeline output was thrown away; not
    # harmless now that a successful render's log is kept on disk.
    (re.compile(r"(?i)([?&](?:key|api_?key|apikey|token|access_token|auth|"
                r"password|secret|signature)=)[^&\s\"']+"), r"\1[redacted]"),
    (re.compile(r"\bAIza[A-Za-z0-9_\-]{10,}"), "[redacted-key]"),
    # Google OAuth-style tokens (AQ.Ab8..., ya29....). This is the shape a
    # Gemini API key can take, and a provider error will echo it straight
    # back at you — the incident that motivated this was a key of exactly
    # this form sitting outside every pattern we had.
    (re.compile(r"\bAQ\.[A-Za-z0-9_\-]{10,}"), "[redacted-key]"),
    (re.compile(r"\bya29\.[A-Za-z0-9_\-]{10,}"), "[redacted-key]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[redacted-key]"),
    # The optional scheme word matters: "Authorization: Bearer <token>" would
    # otherwise redact only "Bearer" and leave the credential in place.
    (re.compile(r"(?i)\b(authorization|api[-_ ]?key|token|password|secret)"
                r"\s*[:=]\s*(?:bearer|basic|token)?\s*\S+"), r"\1=[redacted]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
     "[redacted-email]"),
]


def redact(text: str | None, limit: int = 4000) -> str | None:
    """Strip credentials from operator-facing text and bound its size."""
    if not text:
        return None
    out = str(text)
    for pattern, replacement in _REDACTIONS:
        out = pattern.sub(replacement, out)
    if len(out) > limit:
        out = out[:limit] + f"… [{len(out) - limit} more chars]"
    return out
