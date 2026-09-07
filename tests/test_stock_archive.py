"""Internet Archive adapter.

FIRST-PARTY TEST.

The Archive is not a vetted stock library. Pexels and Pixabay review uploads;
Wikimedia Commons actively deletes copyright violations; the Archive reviews
nothing, and `licenseurl` is whatever the uploader typed into a form.

Probing this adapter before it shipped returned HD Disney cartoons tagged CC0,
uploaded from personal email addresses. Every test below exists because of
that, and the first one is the whole point of the provider's design.
"""

import pytest

import stock_media
from stock_media import Asset, acceptable, commercially_usable


def _doc(**kw):
    base = {
        "identifier": "nasa-item", "title": "A Rocket",
        "licenseurl": "https://creativecommons.org/publicdomain/zero/1.0/",
        "creator": "NASA", "downloads": 100, "collection": ["nasa"],
    }
    base.update(kw)
    return base


def _meta(**kw):
    base = {"files": [{"name": "clip.mp4", "format": "h.264",
                       "width": 1920, "height": 1080, "length": "254.4"}]}
    base.update(kw)
    return base


@pytest.fixture()
def archive(monkeypatch):
    """Serve one search document and one metadata blob."""
    state = {"doc": _doc(), "meta": _meta()}

    def fake_json(url, headers=None):
        if url.startswith(stock_media._ARCHIVE_SEARCH):
            return {"response": {"docs": [state["doc"]]}}
        return state["meta"]

    monkeypatch.setattr(stock_media, "_json", fake_json)
    return state


# --------------------------------------------------------------------------- #
# provenance — the reason this adapter is restricted at all
# --------------------------------------------------------------------------- #

def test_the_open_upload_bucket_is_refused_despite_a_valid_cc0_url(archive):
    """The failure this whole design exists to prevent.

    opensource_movies is the Archive's anonymous upload form. A Disney cartoon
    posted there with a CC0 URL is not CC0, and the URL is perfectly well
    formed, so licence checking alone accepts it.
    """
    archive["doc"] = _doc(identifier="disney-scrooge-mc-duck-1080p",
                          title="Scrooge McDuck",
                          collection=["opensource_movies"],
                          licenseurl="https://creativecommons.org/publicdomain/zero/1.0/")
    assert stock_media._archive("cartoon") == []


def test_collection_is_rechecked_after_the_search(archive):
    """The query restricts the collection and so does the parser. A change in
    the Archive's search syntax must not silently reopen the open bucket - the
    failure would be invisible, since the results look like ordinary footage."""
    archive["doc"] = _doc(collection=["opensource_movies", "somethingelse"])
    assert stock_media._archive("x") == []


def test_membership_of_any_trusted_collection_is_enough(archive):
    archive["doc"] = _doc(collection=["television", "prelinger"])
    assert len(stock_media._archive("x")) == 1


def test_a_string_collection_is_handled_like_a_single_member_list(archive):
    """The Archive returns a bare string when an item is in one collection."""
    archive["doc"] = _doc(collection="nasa")
    assert len(stock_media._archive("x")) == 1


def test_an_item_with_no_collection_is_refused(archive):
    archive["doc"] = _doc(collection=None)
    assert stock_media._archive("x") == []


def test_opensource_movies_is_not_in_the_allow_list():
    """Pinned as a constant, not just absent by accident."""
    assert "opensource_movies" not in stock_media._ARCHIVE_COLLECTIONS


# --------------------------------------------------------------------------- #
# licence
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("url,expected", [
    ("https://creativecommons.org/publicdomain/zero/1.0/", "cc0"),
    ("https://creativecommons.org/publicdomain/mark/1.0/", "pdm"),
    ("https://creativecommons.org/licenses/by/4.0/", "cc by 4.0"),
    ("https://creativecommons.org/licenses/by/2.0/", "cc by 2.0"),
])
def test_licence_urls_map_to_the_short_names_the_gate_matches(url, expected):
    """commercially_usable() matches short names and treats the URL as
    corroboration. Putting the URL in both fields fails every check silently:
    the asset looks fetched and licensed, and is dropped at the last gate."""
    assert stock_media._archive_license_name(url) == expected


@pytest.mark.parametrize("url", [
    "https://creativecommons.org/licenses/by-sa/4.0/",   # share-alike
    "https://creativecommons.org/licenses/by-nc/4.0/",   # non-commercial
    "https://creativecommons.org/licenses/by-nd/4.0/",   # no derivatives
    "http://creativecommons.org/licenses/by/4.0/",       # not https
    "https://example.com/licenses/by/4.0/",              # not creativecommons
    "https://creativecommons.org/licenses/by/5.0/",      # no such version
    "",
])
def test_unusable_licences_produce_no_name(url):
    assert stock_media._archive_license_name(url) == ""


def test_an_accepted_asset_passes_the_shared_licence_gate(archive):
    """The adapter must not need an exception carved into commercially_usable."""
    asset = stock_media._archive("rocket")[0]
    assert commercially_usable(asset)
    assert acceptable(asset, 6.0)


# --------------------------------------------------------------------------- #
# file selection
# --------------------------------------------------------------------------- #

def test_the_largest_rendition_is_chosen(archive):
    """Choosing by format name reliably returned the small derivative, which
    then failed the resolution floor and lost a usable item."""
    archive["meta"] = _meta(files=[
        {"name": "small.mp4", "format": "512Kb MPEG4", "width": 640, "height": 360, "length": "60"},
        {"name": "big.mp4", "format": "h.264", "width": 1920, "height": 1080, "length": "60"},
    ])
    assert stock_media._archive("x")[0].download_url.endswith("big.mp4")


def test_a_rendition_without_dimensions_is_skipped(archive):
    """Without width and height the ranker cannot tell portrait from landscape
    and the resolution floor cannot be enforced."""
    archive["meta"] = _meta(files=[
        {"name": "unknown.mp4", "format": "h.264", "length": "60"}])
    assert stock_media._archive("x") == []


def test_non_mp4_renditions_are_ignored(archive):
    archive["meta"] = _meta(files=[
        {"name": "clip.ogv", "format": "Ogg Video", "width": 1920, "height": 1080}])
    assert stock_media._archive("x") == []


@pytest.mark.parametrize("value,expected", [
    ("254.4", 254.4),
    ("00:04:14", 254.0),
    ("1:00:00", 3600.0),
    ("", 0.0),
    ("nonsense", 0.0),
    (None, 0.0),
])
def test_length_is_read_as_seconds_or_as_a_clock(value, expected):
    """The Archive writes length both ways depending on the derivative."""
    assert stock_media._archive_seconds(value) == pytest.approx(expected)


# --------------------------------------------------------------------------- #
# shape
# --------------------------------------------------------------------------- #

def test_urls_are_https_and_point_at_the_details_page(archive):
    asset = stock_media._archive("rocket")[0]
    assert asset.download_url.startswith("https://archive.org/download/")
    assert asset.source_url.startswith("https://archive.org/details/")
    assert asset.attribution_url == asset.source_url


def test_an_identifier_with_a_path_separator_is_refused(archive):
    """It is interpolated into a URL path."""
    archive["doc"] = _doc(identifier="../../etc/passwd")
    assert stock_media._archive("x") == []


def test_a_list_valued_creator_is_flattened(archive):
    archive["doc"] = _doc(creator=["NASA", "JPL"])
    assert stock_media._archive("x")[0].author == "NASA, JPL"


def test_the_adapter_is_registered_and_enabled_by_default(monkeypatch):
    monkeypatch.delenv("STOCK_ARCHIVE_ENABLED", raising=False)
    assert stock_media.ADAPTERS["archive"] is stock_media._archive
    assert stock_media.enabled("archive", True) is True
