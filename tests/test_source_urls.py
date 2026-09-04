import pytest

from source_urls import SourceUrlError, canonical_youtube_url, youtube_video_id


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://youtube.com/shorts/dQw4w9WgXcQ",
    "https://m.youtube.com/live/dQw4w9WgXcQ",
    "https://youtu.be/dQw4w9WgXcQ",
    "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ",
])
def test_supported_youtube_links_canonicalise(url):
    assert youtube_video_id(url) == "dQw4w9WgXcQ"
    assert canonical_youtube_url(url) == \
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.mark.parametrize("url", [
    "",
    "http://youtube.com/watch?v=dQw4w9WgXcQ",
    "https://youtube.com.example.org/watch?v=dQw4w9WgXcQ",
    "https://127.0.0.1/watch?v=dQw4w9WgXcQ",
    "https://www.youtube.com/playlist?list=PL123",
    "https://www.youtube.com/@creator",
    "https://www.youtube.com/watch?v=too-short",
    "file:///etc/passwd",
    "https://user:password@youtube.com/watch?v=dQw4w9WgXcQ",
    "https://youtube.com:8443/watch?v=dQw4w9WgXcQ",
    "https://youtube.com:not-a-port/watch?v=dQw4w9WgXcQ",
])
def test_non_video_or_unsafe_links_are_rejected(url):
    with pytest.raises(SourceUrlError):
        canonical_youtube_url(url)
