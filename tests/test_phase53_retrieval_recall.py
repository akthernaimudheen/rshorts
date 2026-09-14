import pytest
from stock_media import Asset, relevance_score, classify_failure
import stock_media
import visual_intelligence
import scene_vision
import render_trace


def _test_asset(**kw):
    provider = kw.get("provider", "pexels")
    lic = "Pexels License" if provider == "pexels" else ("Pixabay Content License" if provider == "pixabay" else "CC0")
    lic_url = "https://www.pexels.com/license/" if provider == "pexels" else "https://pixabay.com/service/license/"
    base = dict(
        provider=provider, media_type="video", asset_id="1",
        title="ocean vent hydrothermal", source_url="https://example.com/a",
        attribution_url="https://example.com/a",
        download_url="https://example.com/a.mp4",
        author="alice", license=lic,
        license_url=lic_url,
        width=1080, height=1920, duration=10.0,
        verified_standalone_rights=True,
    )
    base.update(kw)
    return Asset(**base)


def test_deterministic_query_ensemble():
    """Directive 2: Query A authoritative, Query B (subject + setting), Query C (action + setting)."""
    must_show = scene_vision.MustShow(
        subject="frozen ground",
        action="freezing solid",
        setting="subzero winter atmosphere",
        mode="literal"
    )
    primary = "air freezing solid"
    queries = visual_intelligence.generate_query_ensemble(primary, must_show)

    assert len(queries) == 3
    # Query A is identical to primary
    assert queries[0] == primary
    # Query B emphasizes subject + setting
    assert "frozen ground" in queries[1]
    assert "subzero winter" in queries[1]
    # Query C emphasizes action + setting
    assert "freezing solid" in queries[2]
    assert "subzero winter" in queries[2]


def test_visual_interpretation_queries_property():
    """VisualInterpretation exposes queries property containing the 3-query ensemble."""
    must_show = scene_vision.MustShow(
        subject="hydrothermal vent",
        action="black smoke plume erupting",
        setting="deep dark abyss",
        mode="literal"
    )
    interp = visual_intelligence.VisualInterpretation(
        query="hydrothermal vent erupting",
        evidence_type="DIRECT",
        must_show=must_show
    )
    assert len(interp.queries) == 3
    assert interp.queries[0] == "hydrothermal vent erupting"
    assert "hydrothermal vent" in interp.queries[1]
    assert "black smoke" in interp.queries[2]
    assert "deep dark" in interp.queries[2]


def test_candidate_merging_and_deduplication(monkeypatch, tmp_path):
    """Directive 5: Merging candidates across queries and deduplicating by provider asset ID."""
    calls = []
    def fake_search(provider, adapter, query, cache_dir):
        calls.append((provider, query))
        # Return asset-1 for both query A and query B to test deduplication
        return [
            _test_asset(provider=provider, asset_id="shared-1", title=f"hydrothermal vent {query}"),
            _test_asset(provider=provider, asset_id=f"unique-{query}", title=f"deep sea {query}")
        ]

    monkeypatch.setattr(stock_media, "_search_cached", fake_search)
    monkeypatch.setattr(stock_media, "download_cached", lambda a, q, c, variant="full": (f"/tmp/{a.asset_id}.mp4", {"provider": a.provider, "asset_id": a.asset_id, "query": q, "variant": variant}))

    # Mock inspect to accept the first candidate
    def fake_inspect(path, prov):
        return scene_vision.Verdict(
            state=scene_vision.VERIFIED, confidence=0.9,
            shows_subject=True, setting_ok=True, crop_safe=True, contradicts=False
        )

    queries = ["hydrothermal vent", "deep ocean vent", "volcanic ocean smoke"]
    found = stock_media.fetch(
        queries, 3.0, str(tmp_path), log=lambda x: None,
        inspect=fake_inspect, inspect_budget=5, safe_fallback=True
    )
    assert found is not None
    path, credit, source = found
    assert credit["verified"] is True
    # Diagnostics must record multi-query ensemble stats
    diag = credit["retrievalDiagnostics"]
    assert "queries" in diag
    assert len(diag["queries"]) == 3
    assert diag["unique_candidates"] > 0


def test_two_tier_gemini_budget(monkeypatch, tmp_path):
    """Directive 3: Inspect Batch 1 (up to 3). If all fail, inspect Batch 2 (up to 2). Max 5."""
    inspections = []

    def fake_search(provider, adapter, query, cache_dir):
        # 3 distinct candidates per provider
        return [
            _test_asset(provider=provider, asset_id=f"asset-{provider}-{i}", title="dark space planet drifting")
            for i in range(1, 4)
        ]

    monkeypatch.setattr(stock_media, "_search_cached", fake_search)
    monkeypatch.setattr(stock_media, "download_cached", lambda a, q, c, variant="full": (f"/tmp/{a.asset_id}.mp4", {"provider": a.provider, "asset_id": a.asset_id, "query": q, "variant": variant}))

    # Reject first 3 (Batch 1), accept candidate 4 (Batch 2)
    def fake_inspect(path, prov):
        inspections.append(prov["asset_id"])
        if len(inspections) <= 3:
            return scene_vision.Verdict(
                state=scene_vision.REJECTED, confidence=0.8,
                shows_subject=False, setting_ok=True, crop_safe=True, contradicts=False,
                reason="content_mismatch"
            )
        return scene_vision.Verdict(
            state=scene_vision.VERIFIED, confidence=0.95,
            shows_subject=True, setting_ok=True, crop_safe=True, contradicts=False
        )

    found = stock_media.fetch(
        ["planet earth space"], 3.0, str(tmp_path), log=lambda x: None,
        inspect=fake_inspect, inspect_budget=5, safe_fallback=True
    )
    assert found is not None
    assert len(inspections) == 4  # 3 in Batch 1 rejected, 1 in Batch 2 accepted!


def test_explicit_ranking_formula():
    """Directive 4: Ranking prioritizes contradiction absence > evidence tier > semantic relevance."""
    must_show = scene_vision.MustShow(
        subject="frozen ground", action="freezing ice", setting="subzero arctic",
        forbidden=("summer", "liquid", "beverage"), mode="literal"
    )

    clean_asset = _test_asset(
        provider="pixabay", asset_id="clean1",
        title="subzero frozen ground arctic ice", tags="frozen, ground, arctic, ice"
    )
    contra_asset = _test_asset(
        provider="pexels", asset_id="contra1",
        title="pouring beverage summer drink", tags="beverage, liquid, summer"
    )

    score_clean = relevance_score(clean_asset, "frozen ground", 3.0, evidence_type="DIRECT", must_show=must_show)
    score_contra = relevance_score(contra_asset, "frozen ground", 3.0, evidence_type="DIRECT", must_show=must_show)

    # Clean must heavily outrank contradictory
    assert score_clean > score_contra
    assert score_clean[0] == 4  # DIRECT evidence tier
    assert score_contra[0] == -100  # Contradiction penalty


def test_failure_taxonomy_classification():
    """Directive 6: Distinguish QUERY_FAILURE, PROVIDER_FAILURE, FILTER_FAILURE, VISION_REJECTION, etc."""
    # 1. Provider failure: timeouts and 0 raw
    d1 = {"provider_timeouts": {"pexels": "timeout"}, "cheap_filtered": 0}
    assert classify_failure(d1, rejected_count=0, total_raw=0, total_unique=0, budget_exhausted=False) == "PROVIDER_FAILURE"

    # 2. Query failure: 0 raw without timeouts
    d2 = {"provider_timeouts": {}, "cheap_filtered": 0}
    assert classify_failure(d2, rejected_count=0, total_raw=0, total_unique=0, budget_exhausted=False) == "QUERY_FAILURE"

    # 3. Filter failure: raw retrieved, but all filtered
    d3 = {"provider_timeouts": {}, "cheap_filtered": 10}
    assert classify_failure(d3, rejected_count=0, total_raw=10, total_unique=0, budget_exhausted=False) == "FILTER_FAILURE"

    # 4. Vision rejection: candidates inspected and rejected
    d4 = {"provider_timeouts": {}, "cheap_filtered": 2}
    assert classify_failure(d4, rejected_count=3, total_raw=10, total_unique=8, budget_exhausted=False) == "VISION_REJECTION"

    # 5. Candidate pool shortage
    d5 = {"provider_timeouts": {}, "cheap_filtered": 0}
    assert classify_failure(d5, rejected_count=0, total_raw=4, total_unique=4, budget_exhausted=False) == "CANDIDATE_POOL_SHORTAGE"

    # 6. Budget exhaustion
    d6 = {"provider_timeouts": {}, "cheap_filtered": 0}
    assert classify_failure(d6, rejected_count=0, total_raw=10, total_unique=10, budget_exhausted=True) == "BUDGET_EXHAUSTION"


def test_useful_visual_coverage_metric():
    """Directive 5: useful_visual_coverage = verified final shots / total shots."""
    traces = [
        render_trace.ShotTrace(beat=1, shot=1, verification_status="verified"),
        render_trace.ShotTrace(beat=1, shot=2, verification_status="fallback_unverified"),
        render_trace.ShotTrace(beat=2, shot=1, verification_status="verified"),
        render_trace.ShotTrace(beat=2, shot=2, verification_status="fallback_unverified"),
    ]
    summary = render_trace.summarise(traces)
    assert summary.shots == 4
    assert summary.verified == 2
    assert summary.useful_visual_coverage == 0.5


def test_immutable_safe_fallback_no_match(monkeypatch, tmp_path):
    """Directive 7: When no candidate passes verification, safe_fallback MUST return None."""
    def fake_search(provider, adapter, query, cache_dir):
        return [
            _test_asset(provider=provider, asset_id="id1", title="some clip")
        ]

    monkeypatch.setattr(stock_media, "_search_cached", fake_search)
    monkeypatch.setattr(stock_media, "download_cached", lambda a, q, c, variant="full": ("/tmp/a.mp4", {"provider": a.provider, "asset_id": a.asset_id, "query": q, "variant": variant}))

    def reject_all(path, prov):
        return scene_vision.Verdict(
            state=scene_vision.REJECTED, confidence=0.9,
            shows_subject=False, setting_ok=False, crop_safe=True, contradicts=True,
            reason="semantic_contradiction"
        )

    result = stock_media.fetch(
        ["some query"], 3.0, str(tmp_path), log=lambda x: None,
        inspect=reject_all, inspect_budget=3, safe_fallback=True
    )
    # MUST be None under safe_fallback!
    assert result is None
