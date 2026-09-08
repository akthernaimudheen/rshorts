"""Judge on a small rendition; spend a bounded amount across the whole job.

FIRST-PARTY TEST.

Downloads were 41-45% of render time in the instrumented samples, and most of
that was spent fetching full-quality clips that were then rejected. Inspecting
a preview first only works if the verdict genuinely transfers to the file that
ships, which is what most of this file is about.
"""

import pytest

import job_budget
import scene_vision
import stock_media
from job_budget import JobBudget
from scene_vision import Verdict
from stock_media import Asset


def _asset(asset_id="a", preview=True):
    return Asset(
        provider="pexels", media_type="video", asset_id=asset_id,
        title=asset_id, source_url="https://example.com/a",
        attribution_url="https://example.com/a",
        download_url="https://example.com/full.mp4",
        preview_url="https://example.com/small.mp4" if preview else "",
        preview_width=640, preview_height=360,
        author="A", license="Pexels License",
        license_url="https://www.pexels.com/license/",
        width=1080, height=1920, duration=30.0,
        verified_standalone_rights=True)


def _verified():
    return Verdict(state=scene_vision.VERIFIED, confidence=0.9,
                   shows_subject=True, setting_ok=True, crop_safe=True,
                   detail="the action is visible", start=3.0, end=8.0)


def _rejected():
    return Verdict(state=scene_vision.REJECTED,
                   reason=scene_vision.CONTENT_MISMATCH,
                   detail="an empty corridor", shows_subject=False)


@pytest.fixture()
def library(tmp_path, monkeypatch):
    fetched = []

    def fake_download(asset, query, cache_dir, variant="full"):
        fetched.append(variant)
        return (str(tmp_path / f"{asset.asset_id}-{variant}.mp4"),
                {"asset_id": asset.asset_id, "provider": asset.provider,
                 "media_type": "video", "query": query, "variant": variant})

    monkeypatch.setattr(stock_media, "_search_cached",
                        lambda p, a, q, c: [_asset()])
    monkeypatch.setattr(stock_media, "cached_for_query", lambda *a, **k: None)
    monkeypatch.setattr(stock_media, "download_cached", fake_download)
    monkeypatch.setattr(stock_media, "acceptable", lambda a, s=0.0: True)
    # Renditions agree unless a test says otherwise.
    monkeypatch.setattr(stock_media, "_renditions_agree",
                        lambda a, b, tolerance=0.75: (True, True))
    monkeypatch.setattr(stock_media, "enabled",
                        lambda name, default=False: name == "pexels")
    monkeypatch.setenv("PEXELS_API_KEY", "x")
    return {"fetched": fetched, "dir": str(tmp_path)}


# --------------------------------------------------------------------------- #
# two-stage selection
# --------------------------------------------------------------------------- #

def test_the_preview_is_inspected_before_the_full_file_is_fetched(library):
    stock_media.fetch(["q"], 5.0, library["dir"],
                      inspect=lambda p, prov: _verified(), inspect_budget=3)
    assert library["fetched"][0] == "preview", \
        "the full rendition was fetched before anything had been judged"


def test_a_rejected_candidate_never_costs_a_full_download(library):
    """The saving. Most candidates are rejected; paying full price for each
    before looking at it is where the time went.

    Scoped to the window where inspection is still happening: once the budget
    is spent the pipeline stops inspecting and does need a real file to ship,
    so a later full download is correct rather than waste.
    """
    stock_media.fetch(["q"], 5.0, library["dir"],
                      inspect=lambda p, prov: _rejected(), inspect_budget=1)
    inspected_window = library["fetched"][:1]
    assert inspected_window == ["preview"], \
        "a candidate was fetched at full quality before being judged"


def test_a_winner_is_upgraded_to_the_full_rendition(library):
    result = stock_media.fetch(["q"], 5.0, library["dir"],
                               inspect=lambda p, prov: _verified(),
                               inspect_budget=3)
    assert library["fetched"] == ["preview", "full"]
    assert result[1]["variant"] == "full", "the preview must not be what ships"


def test_no_preview_available_falls_back_to_the_old_path(library, monkeypatch):
    monkeypatch.setattr(stock_media, "_search_cached",
                        lambda p, a, q, c: [_asset(preview=False)])
    result = stock_media.fetch(["q"], 5.0, library["dir"],
                               inspect=lambda p, prov: _verified(),
                               inspect_budget=3)
    assert library["fetched"] == ["full"]
    assert result is not None


def test_without_an_inspector_the_full_file_is_fetched_directly(library):
    """No inspection means no reason to pay for two downloads."""
    stock_media.fetch(["q"], 5.0, library["dir"])
    assert library["fetched"] == ["full"]


# --------------------------------------------------------------------------- #
# the verdict has to actually transfer
# --------------------------------------------------------------------------- #

def test_a_different_duration_forces_a_recheck(library, monkeypatch):
    """The source interval is in SECONDS. A provider serving a trimmed
    preview would hand back an offset pointing somewhere else in the real
    file."""
    monkeypatch.setattr(stock_media, "_renditions_agree",
                        lambda a, b, tolerance=0.75: (False, True))
    looked = []
    stock_media.fetch(["q"], 5.0, library["dir"],
                      inspect=lambda p, prov: looked.append(prov["variant"])
                      or _verified(), inspect_budget=3)
    assert looked == ["preview", "full"], \
        "a length mismatch must be re-judged on the full rendition"


def test_a_different_aspect_ratio_forces_a_recheck(library, monkeypatch):
    """Crop safety was judged on the preview's framing. A rendition that is
    letterboxed or cropped differently is a different picture."""
    monkeypatch.setattr(stock_media, "_renditions_agree",
                        lambda a, b, tolerance=0.75: (True, False))
    looked = []
    stock_media.fetch(["q"], 5.0, library["dir"],
                      inspect=lambda p, prov: looked.append(prov["variant"])
                      or _verified(), inspect_budget=3)
    assert looked == ["preview", "full"]


def test_a_recheck_that_fails_rejects_the_clip(library, monkeypatch):
    monkeypatch.setattr(stock_media, "_renditions_agree",
                        lambda a, b, tolerance=0.75: (False, False))
    # Passes on the preview, fails once re-judged on the real file.
    def judge(path, provenance):
        return _verified() if provenance["variant"] == "preview" else _rejected()

    result = stock_media.fetch(["q"], 5.0, library["dir"],
                               inspect=judge, inspect_budget=6)
    assert result is None or result[1]["verificationState"] != scene_vision.VERIFIED


def test_a_failed_full_download_keeps_the_preview_rather_than_nothing(
        library, monkeypatch):
    """A preview that passed is still the right footage. Losing the scene
    because the larger file 404'd would be worse than shipping it small."""
    def flaky(asset, query, cache_dir, variant="full"):
        if variant == "full":
            raise OSError("full rendition unavailable")
        return (str(library["dir"] + "/p.mp4"),
                {"asset_id": asset.asset_id, "provider": asset.provider,
                 "media_type": "video", "query": query, "variant": "preview"})
    monkeypatch.setattr(stock_media, "download_cached", flaky)

    result = stock_media.fetch(["q"], 5.0, library["dir"],
                               inspect=lambda p, prov: _verified(),
                               inspect_budget=3)
    assert result is not None
    assert result[1]["variant"] == "preview"


# --------------------------------------------------------------------------- #
# choosing the preview rendition
# --------------------------------------------------------------------------- #

def test_a_useless_thumbnail_is_not_chosen_as_the_preview():
    """A 240-line thumbnail is cheap and the model cannot judge it."""
    variants = [{"link": "tiny", "width": 426, "height": 240},
                {"link": "small", "width": 640, "height": 360},
                {"link": "big", "width": 1920, "height": 1080}]
    assert stock_media._smallest_usable(variants, "link")["link"] == "small"


def test_the_cheapest_adequate_rendition_wins():
    variants = [{"link": "a", "width": 1280, "height": 720},
                {"link": "b", "width": 640, "height": 360},
                {"link": "c", "width": 3840, "height": 2160}]
    assert stock_media._smallest_usable(variants, "link")["link"] == "b"


def test_when_nothing_clears_the_floor_the_smallest_is_still_returned():
    variants = [{"link": "tiny", "width": 320, "height": 180},
                {"link": "less-tiny", "width": 426, "height": 240}]
    assert stock_media._smallest_usable(variants, "link") is not None


def test_renditions_without_dimensions_are_ignored():
    assert stock_media._smallest_usable([{"link": "x"}], "link") is None


# --------------------------------------------------------------------------- #
# the job budget
# --------------------------------------------------------------------------- #

def test_a_fresh_budget_permits_work():
    budget = JobBudget()
    assert budget.exhausted() is None
    assert budget.can_inspect() and budget.can_download()


@pytest.mark.parametrize("field,limit,expected", [
    ("vision_calls", "max_vision_calls", "vision_calls"),
    ("downloads", "max_downloads", "downloads"),
    ("downloaded_bytes", "max_bytes", "bytes"),
    ("retries", "max_retries", "retries"),
])
def test_each_ceiling_names_itself(field, limit, expected):
    """An operator has to be told WHICH budget stopped a job, not left to
    infer it from timings."""
    budget = JobBudget()
    setattr(budget, field, getattr(budget, limit))
    assert budget.exhausted() == expected


def test_the_time_ceiling_is_checked_first():
    """Elapsed time is the ceiling that matters when a job is stuck, and it is
    the one no counter would catch."""
    budget = JobBudget(max_seconds=0.0)
    assert budget.exhausted() == "time"


def test_spending_is_refused_once_exhausted():
    budget = JobBudget(max_vision_calls=1)
    budget.note_vision()
    assert budget.can_inspect() is False


def test_a_download_that_would_breach_the_byte_ceiling_is_refused():
    """Checked BEFORE spending, so the job stops at the limit rather than one
    large download past it."""
    budget = JobBudget(max_bytes=1000)
    budget.note_download(600)
    assert budget.can_download(500) is False
    assert budget.can_download(300) is True


def test_the_first_ceiling_reached_is_remembered():
    budget = JobBudget(max_downloads=1, max_vision_calls=1)
    budget.note_download(1)
    budget.note_vision()
    assert budget.stopped_by == "downloads"


def test_the_snapshot_reports_both_spend_and_ceiling():
    budget = JobBudget()
    budget.note_vision()
    budget.note_download(2048)
    snapshot = budget.snapshot()
    assert snapshot["visionCalls"] == 1
    assert snapshot["downloadedBytes"] == 2048
    assert snapshot["maxVisionCalls"] == budget.max_vision_calls
    assert "elapsedSeconds" in snapshot


@pytest.mark.parametrize("name,attribute", [
    ("JOB_MAX_VISION_CALLS", "max_vision_calls"),
    ("JOB_MAX_DOWNLOADS", "max_downloads"),
    ("JOB_MAX_RETRIES", "max_retries"),
])
def test_ceilings_are_configurable_but_capped(monkeypatch, name, attribute):
    monkeypatch.setenv(name, "999999")
    value = getattr(JobBudget.from_env(), attribute)
    assert value < 999999, "an environment variable must not remove the cap"


@pytest.mark.parametrize("value", ["", "nonsense", "0", "-5"])
def test_a_bad_ceiling_falls_back_to_the_default(monkeypatch, value):
    monkeypatch.setenv("JOB_MAX_DOWNLOADS", value)
    assert JobBudget.from_env().max_downloads >= 1


def test_remaining_time_never_goes_negative():
    assert JobBudget(max_seconds=0.0).remaining_seconds() == 0.0


# --------------------------------------------------------------------------- #
# metadata is not evidence of content
# --------------------------------------------------------------------------- #

def test_matching_metadata_is_not_accepted_as_matching_content(monkeypatch, tmp_path):
    """Same length and same shape is exactly what a DIFFERENT cut of the same
    reel looks like from ffprobe. The pixels have to agree too."""
    monkeypatch.setattr(stock_media, "_frames_match", lambda a, b, d: False)

    def probe_same(path):
        return (1920, 1080, 10.0)
    monkeypatch.setattr(stock_media, "_thumbprint", lambda p, t: b"\x00" * 256)

    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: type("R", (), {
        "stdout": "1920\n1080\n10.0\n"})())
    assert stock_media._renditions_agree("a.mp4", "b.mp4") == (False, False)


def test_agreeing_frames_are_required_at_several_points(monkeypatch):
    """A shot can open on a matching establishing frame and diverge after, so
    one sample would pass footage that is not the same."""
    seen = []

    def thumb(path, at):
        seen.append(round(at, 2))
        return b"\x00" * 256
    monkeypatch.setattr(stock_media, "_thumbprint", thumb)
    assert stock_media._frames_match("a.mp4", "b.mp4", 10.0) is True
    assert len(seen) == 2 * len(stock_media.FRAME_PROBE_POINTS)


def test_an_unreadable_frame_is_not_treated_as_a_match(monkeypatch):
    monkeypatch.setattr(stock_media, "_thumbprint", lambda p, t: None)
    assert stock_media._frames_match("a.mp4", "b.mp4", 10.0) is False


def test_visibly_different_frames_fail(monkeypatch):
    values = iter([b"\x00" * 256, b"\xff" * 256])
    monkeypatch.setattr(stock_media, "_thumbprint", lambda p, t: next(values))
    assert stock_media._frames_match("a.mp4", "b.mp4", 10.0) is False


def test_compression_differences_are_tolerated(monkeypatch):
    """Two renditions of the same footage differ slightly from scaling and
    codec; that must not read as different content."""
    values = iter([bytes([100] * 256), bytes([104] * 256)] * 3)
    monkeypatch.setattr(stock_media, "_thumbprint", lambda p, t: next(values))
    assert stock_media._frames_match("a.mp4", "b.mp4", 10.0) is True


# --------------------------------------------------------------------------- #
# nothing ships at preview quality
# --------------------------------------------------------------------------- #

def test_a_budget_exhausted_clip_is_upgraded_before_shipping(library):
    """Caught by a pre-delivery check on a real render: five of eight shots
    shipped at preview size. The salvage paths hold whatever file was
    downloaded for inspection, and that is the small one."""
    result = stock_media.fetch(["q"], 5.0, library["dir"],
                               inspect=lambda p, prov: _rejected(),
                               inspect_budget=1)
    assert result is not None
    assert result[1]["variant"] == "full",         "a preview rendition reached the export"


def test_a_rejected_salvage_is_upgraded_too(library):
    result = stock_media.fetch(["q"], 5.0, library["dir"],
                               inspect=lambda p, prov: _rejected(),
                               inspect_budget=9)
    assert result is not None
    assert result[1]["variant"] == "full"


def test_a_failed_upgrade_marks_the_scene_as_a_draft(library, monkeypatch):
    """The clip is still used - it is the right footage and a blank scene is
    worse - but the creator is told it needs replacing rather than finding out
    in the export."""
    def preview_only(asset, query, cache_dir, variant="full"):
        if variant == "full":
            raise OSError("export rendition unavailable")
        return (str(library["dir"] + "/p.mp4"),
                {"asset_id": asset.asset_id, "provider": asset.provider,
                 "media_type": "video", "query": query, "variant": "preview"})
    monkeypatch.setattr(stock_media, "download_cached", preview_only)

    result = stock_media.fetch(["q"], 5.0, library["dir"],
                               inspect=lambda p, prov: _rejected(),
                               inspect_budget=1)
    assert result is not None
    assert result[1]["draftQuality"] is True
    assert result[1]["needsReview"] is True
    assert "replace" in result[1]["reviewReason"].lower()


def test_a_verified_clip_was_already_full_quality(library):
    result = stock_media.fetch(["q"], 5.0, library["dir"],
                               inspect=lambda p, prov: _verified(),
                               inspect_budget=3)
    assert result[1]["variant"] == "full"
    assert not result[1].get("draftQuality")
