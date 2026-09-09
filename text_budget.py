"""text_budget.py — one creator must not spend everyone's daily tokens.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

The narration provider has had a three-tier ceiling since it was built: a
lifetime total, a daily figure, and a PER-USER daily figure. The text provider
had none of the three, and the consequence showed up the first time this was
used seriously - a single account's renders consumed the whole free tier's
two hundred thousand tokens for the day, and every other user's script
generation failed until the window rolled.

This gives the text side the same shape, on the same ledger. No new table:
`UsageOperation` is provider-independent by design and already carries user,
provider, model, unit, usage and time, with an index on (user, created_at)
that is exactly the query this needs.

WHY IT COUNTS TOKENS AND NOT REQUESTS
-------------------------------------
Because the provider does. A seven-beat script is roughly six thousand tokens
and a three-beat one is half that; a request cap would either starve the long
ones or leave the short ones paying for headroom they never use.

WHAT IT DOES NOT DO
-------------------
It does not charge anybody, price anything, or decide who is entitled to
what. It answers one question - has this account already had its share today
- and the tier that sets the numbers is configuration above it.
"""

from __future__ import annotations

import os
from datetime import timedelta

from sqlalchemy import case, func, select

from db import UsageOperation, uid, utcnow

PROVIDER = "text_llm"
OPERATION = "script_generation"
UNIT = "tokens"


class TextBudgetExceeded(Exception):
    """Static codes only, never a provider response.

    `scope` says WHICH ceiling was reached, because "you have used your
    allowance for today" and "the service has used its allowance for today"
    need completely different things said to the person reading them.
    """

    def __init__(self, scope: str, used: int, limit: int):
        super().__init__(scope)
        self.scope = scope
        self.used = used
        self.limit = limit

    def message(self) -> str:
        if self.scope == "user_daily":
            return ("You have used today's script allowance. It resets in a "
                    "few hours, or a paid plan raises it.")
        return ("Script generation has reached today's shared limit. It "
                "resets in a few hours.")


def _int(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default
    return max(0, min(value, maximum))


def enabled() -> bool:
    return (os.environ.get("TEXT_BUDGET_ENABLED", "true").strip().lower()
            in {"1", "true", "yes", "on"})


def limits() -> dict:
    """The ceilings, in tokens.

    The daily default sits deliberately under the free tier's two hundred
    thousand: a ceiling equal to the provider's own leaves no room for the
    request that discovers it, and a refusal we issue is a clear message
    while a refusal the provider issues is a stack trace.

    The per-user figure is about six seven-beat scripts. Enough that nobody
    hits it in normal use, low enough that one account cannot take the day.
    """
    return {
        "user_daily": _int("TEXT_MAX_TOKENS_USER_DAILY", 40_000, 10 ** 9),
        "daily": _int("TEXT_MAX_TOKENS_DAILY", 180_000, 10 ** 9),
        "total": _int("TEXT_MAX_TOKENS_TOTAL", 5_000_000, 10 ** 12),
    }


def _used(session, *, user_id=None, since=None) -> int:
    """Tokens spent, counting the estimate when the actual is larger.

    Same rule the narration budget uses, and for the same reason: a request
    whose receipt never arrived may still have cost the provider, so it stays
    in the budget at whatever figure is higher.
    """
    quantity = case(
        (UsageOperation.actual_usage > UsageOperation.estimated_usage,
         UsageOperation.actual_usage),
        else_=UsageOperation.estimated_usage)
    conditions = [UsageOperation.provider == PROVIDER]
    if user_id:
        conditions.append(UsageOperation.user_id == user_id)
    if since is not None:
        conditions.append(UsageOperation.created_at >= since)
    row = session.execute(
        select(func.coalesce(func.sum(quantity), 0)).where(*conditions)).one()
    return int(row[0] or 0)


def _midnight():
    return utcnow().replace(hour=0, minute=0, second=0, microsecond=0)


def check(session, *, user_id: str, estimated_tokens: int) -> None:
    """Raise if this request would break a ceiling. Never charges."""
    if not enabled() or not user_id:
        return
    bounds = limits()
    today = _midnight()
    for scope, used, limit in (
        ("user_daily", _used(session, user_id=user_id, since=today),
         bounds["user_daily"]),
        ("daily", _used(session, since=today), bounds["daily"]),
        ("total", _used(session), bounds["total"]),
    ):
        if limit and used + max(0, estimated_tokens) > limit:
            raise TextBudgetExceeded(scope, used, limit)


def record(session, *, user_id: str, project_id: str | None, model: str,
           estimated_tokens: int, actual_tokens: int | None = None) -> None:
    """Write one row for a text call. Never raises.

    Written whether or not the call succeeded, because a provider that
    answered and then failed to parse has still spent the tokens - and a
    budget that only counts successes is a budget that undercounts exactly
    when things are going wrong.

    Recorded as already settled: this is provider accounting, not a credit
    reservation, and leaving it open would put it in front of the project
    settlement sweep that has no idea what to do with it.
    """
    if not enabled() or not user_id:
        return
    try:
        session.add(UsageOperation(
            user_id=user_id,
            project_id=str(project_id) if project_id else None,
            operation_id=f"text-{uid()}",
            provider=PROVIDER,
            provider_model=str(model or "unknown")[:120],
            operation_type=OPERATION,
            usage_unit=UNIT,
            estimated_usage=max(0, int(estimated_tokens)),
            actual_usage=(max(0, int(actual_tokens))
                          if actual_tokens is not None else None),
            credits_reserved=0,
            status="succeeded",
            completed_at=utcnow(),
        ))
        session.commit()
    except Exception:
        session.rollback()


def snapshot(session, *, user_id: str | None = None) -> dict:
    """What is left, for an operator and for the interface.

    The interface needs this to say "three more videos today" BEFORE somebody
    types a topic, rather than after they have waited for a refusal.
    """
    bounds = limits()
    today = _midnight()
    personal = _used(session, user_id=user_id, since=today) if user_id else 0
    return {
        "userDailyUsed": personal,
        "userDailyLimit": bounds["user_daily"],
        "userDailyRemaining": max(0, bounds["user_daily"] - personal),
        "dailyUsed": _used(session, since=today),
        "dailyLimit": bounds["daily"],
        "resetsAt": (today + timedelta(days=1)).isoformat(),
    }


class Meter:
    """One job's text-token accounting, with the session held here.

    `faceless_local` knows nothing about databases, users or providers, and
    should not start: it builds a prompt and validates what comes back. So
    the meter carries the session and the identity, and the script writer only
    has to say "I am about to spend this much" and "I spent this much".
    """

    def __init__(self, session_factory, user_id: str,
                 project_id: str | None = None, log=None):
        self._sessions = session_factory
        self.user_id = user_id
        self.project_id = project_id
        self._say = log or (lambda message: None)
        self._pending = 0

    def check(self, prompt_chars: int, output_ceiling: int) -> None:
        """Refuse before the call if this would break a ceiling."""
        self._pending = estimate(prompt_chars, output_ceiling)
        with self._sessions() as session:
            check(session, user_id=self.user_id,
                  estimated_tokens=self._pending)

    def spent(self, actual_tokens: int | None, model=None) -> None:
        """Record what the call cost, actual figure when the provider gave one."""
        with self._sessions() as session:
            record(session, user_id=self.user_id, project_id=self.project_id,
                   model=model or "unknown",
                   estimated_tokens=self._pending,
                   actual_tokens=actual_tokens)
        if actual_tokens:
            self._say(f"   🎫 {actual_tokens} text tokens")


def estimate(prompt_chars: int, output_ceiling: int) -> int:
    """A conservative token estimate for a request not yet made.

    Four characters to a token is the usual rule for English, and the output
    ceiling is what the provider itself reserves. Deliberately an
    over-estimate: the row is corrected with the real figure the moment the
    provider reports one, and a budget that guesses low is a budget that
    lets the last request through and then fails.
    """
    return int(prompt_chars / 4) + int(max(0, output_ceiling))
