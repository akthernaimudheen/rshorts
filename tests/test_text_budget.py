"""One creator must not spend everyone's daily tokens.

FIRST-PARTY TEST.

The narration provider has had a total / daily / per-user-daily ceiling since
it was built. The text provider had none of the three, and the first serious
use proved why that matters: a single account's renders consumed the whole
free tier's two hundred thousand tokens for the day, and everybody else's
script generation failed until the window rolled.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import db as dbmod
import text_budget


@pytest.fixture()
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("TEXT_BUDGET_ENABLED", "true")
    monkeypatch.delenv("TEXT_MAX_TOKENS_USER_DAILY", raising=False)
    monkeypatch.delenv("TEXT_MAX_TOKENS_DAILY", raising=False)
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'t.sqlite3'}",
                           future=True)
    dbmod.Base.metadata.create_all(engine)
    Maker = sessionmaker(bind=engine, expire_on_commit=False, future=True)

    def user(email):
        with Maker() as session:
            row = dbmod.User(email=email, email_normalised=email.lower(),
                             password_hash="x")
            session.add(row)
            session.commit()
            return row.id
    return {"Maker": Maker, "user": user}


def _spend(ledger, user_id, tokens):
    with ledger["Maker"]() as session:
        text_budget.record(session, user_id=user_id, project_id=None,
                           model="test", estimated_tokens=tokens,
                           actual_tokens=tokens)


# --------------------------------------------------------------------------- #
# the ceilings
# --------------------------------------------------------------------------- #

def test_one_account_cannot_take_the_whole_day(ledger, monkeypatch):
    monkeypatch.setenv("TEXT_MAX_TOKENS_USER_DAILY", "10000")
    monkeypatch.setenv("TEXT_MAX_TOKENS_DAILY", "100000")
    greedy = ledger["user"]("greedy@example.com")
    _spend(ledger, greedy, 9000)

    with ledger["Maker"]() as session:
        with pytest.raises(text_budget.TextBudgetExceeded) as caught:
            text_budget.check(session, user_id=greedy, estimated_tokens=6000)
    assert caught.value.scope == "user_daily"


def test_another_account_is_unaffected_by_the_first(ledger, monkeypatch):
    """The whole point. One user's spending must not refuse everybody else."""
    monkeypatch.setenv("TEXT_MAX_TOKENS_USER_DAILY", "10000")
    monkeypatch.setenv("TEXT_MAX_TOKENS_DAILY", "100000")
    greedy = ledger["user"]("greedy2@example.com")
    quiet = ledger["user"]("quiet@example.com")
    _spend(ledger, greedy, 10_000)

    with ledger["Maker"]() as session:
        text_budget.check(session, user_id=quiet, estimated_tokens=6000)


def test_the_shared_daily_ceiling_still_applies(ledger, monkeypatch):
    """A per-user limit alone does not protect a shared pool: enough users
    each within their own allowance still empty it."""
    monkeypatch.setenv("TEXT_MAX_TOKENS_USER_DAILY", "10000")
    monkeypatch.setenv("TEXT_MAX_TOKENS_DAILY", "25000")
    for index in range(3):
        _spend(ledger, ledger["user"](f"u{index}@example.com"), 8000)

    fresh = ledger["user"]("late@example.com")
    with ledger["Maker"]() as session:
        with pytest.raises(text_budget.TextBudgetExceeded) as caught:
            text_budget.check(session, user_id=fresh, estimated_tokens=6000)
    assert caught.value.scope == "daily"


def test_the_daily_default_sits_under_the_providers_own(monkeypatch):
    """A ceiling equal to the provider's leaves no room for the request that
    discovers it - and our refusal is a sentence, theirs is a stack trace."""
    monkeypatch.delenv("TEXT_MAX_TOKENS_DAILY", raising=False)
    assert text_budget.limits()["daily"] < 200_000


def test_the_message_says_whose_limit_it_was():
    personal = text_budget.TextBudgetExceeded("user_daily", 1, 2).message()
    shared = text_budget.TextBudgetExceeded("daily", 1, 2).message()
    assert "You have used" in personal
    assert "You have used" not in shared
    assert personal != shared


def test_the_budget_can_be_switched_off(ledger, monkeypatch):
    monkeypatch.setenv("TEXT_BUDGET_ENABLED", "false")
    monkeypatch.setenv("TEXT_MAX_TOKENS_USER_DAILY", "1")
    person = ledger["user"]("off@example.com")
    with ledger["Maker"]() as session:
        text_budget.check(session, user_id=person, estimated_tokens=999_999)


# --------------------------------------------------------------------------- #
# accounting
# --------------------------------------------------------------------------- #

def test_a_failed_call_is_still_counted(ledger, monkeypatch):
    """A provider that answered and then failed to parse has spent the
    tokens. A budget that only counts successes undercounts exactly when
    things are going wrong."""
    monkeypatch.setenv("TEXT_MAX_TOKENS_USER_DAILY", "10000")
    person = ledger["user"]("failed@example.com")
    with ledger["Maker"]() as session:
        text_budget.record(session, user_id=person, project_id=None,
                           model="test", estimated_tokens=9000,
                           actual_tokens=None)
    with ledger["Maker"]() as session:
        with pytest.raises(text_budget.TextBudgetExceeded):
            text_budget.check(session, user_id=person, estimated_tokens=2000)


def test_the_larger_of_estimate_and_actual_is_charged(ledger, monkeypatch):
    monkeypatch.setenv("TEXT_MAX_TOKENS_USER_DAILY", "10000")
    person = ledger["user"]("bigger@example.com")
    with ledger["Maker"]() as session:
        text_budget.record(session, user_id=person, project_id=None,
                           model="test", estimated_tokens=1000,
                           actual_tokens=8000)
    with ledger["Maker"]() as session:
        assert text_budget._used(session, user_id=person) == 8000


def test_recording_never_raises(ledger):
    """A budget that can fail a render is worse than no budget."""
    class _Broken:
        def add(self, _row):
            raise RuntimeError("db gone")

        def commit(self):
            raise RuntimeError("db gone")

        def rollback(self):
            pass
    text_budget.record(_Broken(), user_id="u", project_id=None, model="m",
                       estimated_tokens=1)


def test_the_snapshot_tells_the_interface_what_is_left(ledger, monkeypatch):
    """So a creator is told "three more today" BEFORE typing a topic, rather
    than after waiting for a refusal."""
    monkeypatch.setenv("TEXT_MAX_TOKENS_USER_DAILY", "10000")
    person = ledger["user"]("snap@example.com")
    _spend(ledger, person, 4000)
    with ledger["Maker"]() as session:
        state = text_budget.snapshot(session, user_id=person)
    assert state["userDailyUsed"] == 4000
    assert state["userDailyRemaining"] == 6000
    assert state["resetsAt"]


def test_the_estimate_is_conservative():
    """A budget that guesses low lets the last request through and then
    fails."""
    assert text_budget.estimate(8000, 2500) >= 2500 + 2000


# --------------------------------------------------------------------------- #
# it does not disturb the credit ledger
# --------------------------------------------------------------------------- #

def test_a_text_row_is_settled_and_reserves_no_credits(ledger):
    from sqlalchemy import select

    from db import UsageOperation
    person = ledger["user"]("clean@example.com")
    _spend(ledger, person, 1234)
    with ledger["Maker"]() as session:
        row = session.execute(select(UsageOperation)).scalar_one()
    assert row.credits_reserved == 0
    # Not in a state `settle_project` would try to settle.
    assert row.status == "succeeded"
    assert row.operation_type != "generation"
    assert row.usage_unit == "tokens"


def test_the_service_turns_the_limit_into_a_message_not_a_crash():
    import inspect

    import faceless_service
    source = inspect.getsource(faceless_service.run)
    assert "text_budget.TextBudgetExceeded" in source
    assert "raise FacelessError(exc.message())" in source
