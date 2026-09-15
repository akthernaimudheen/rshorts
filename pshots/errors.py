"""errors.py — the engine's failure vocabulary.

FIRST-PARTY MODULE (Pshots). PromptToShort's worker decides retry and credit
settlement from `code` and `retryable`, so this mapping is contract, not an
implementation detail.

Only two failures are worth retrying. Everything else is deterministic: the
same plan and the same inputs fail the same way, so a retry costs a render and
changes nothing.
"""

ERROR_CODES = {
    "plan_invalid": False,        # validate_plan found problems
    "input_missing": False,       # a referenced hash was not supplied, or is not a file
    "input_invalid": False,       # supplied, hash matches, but it is not usable media
    "input_changed": False,       # content differs from the plan, or moved during the render
    "output_conflict": False,     # out_dir already holds render outputs; nothing is replaced
    "render_failed": False,       # deterministic execution failure
    "validation_failed": False,   # the output failed a gate; it is quarantined, not promoted
    "cancelled": False,           # the caller asked to stop
    "deadline_exceeded": True,    # ran out of time
    "environment": True,          # missing tool, disk full, permission denied
}


class EngineError(Exception):
    """A failure `render` or `verify` reports.

    `detail` is safe to log and never shown to a creator verbatim. `problems`
    carries validate_plan's findings for `plan_invalid`; `result` carries the
    VerifyResult for `validation_failed`.
    """

    def __init__(self, code: str, detail: str = "", *, problems: tuple = (), result=None):
        if code not in ERROR_CODES:
            raise ValueError(f"unknown engine error code {code!r}")
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.retryable = ERROR_CODES[code]
        self.detail = detail
        self.problems = tuple(problems)
        self.result = result
