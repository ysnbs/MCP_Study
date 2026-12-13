import pytest

from study_coach import videos


class FakeYDL:
    """Stands in for yt_dlp.YoutubeDL so tests don't need the internet."""

    result = None
    error = None
    last_search = None

    def __init__(self, options):
        self.options = options

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def extract_info(self, search, download=False):
        FakeYDL.last_search = search
        if FakeYDL.error:
            raise FakeYDL.error
        return FakeYDL.result


@pytest.fixture
def fake_ydl(monkeypatch):
    FakeYDL.result, FakeYDL.error, FakeYDL.last_search = None, None, None
    monkeypatch.setattr(videos.yt_dlp, "YoutubeDL", FakeYDL)
    return FakeYDL


def test_format_duration():
    assert videos.format_duration(754) == "12:34"
    assert videos.format_duration(59.0) == "0:59"
    assert videos.format_duration(3725) == "1:02:05"
    assert videos.format_duration(None) == ""


def test_parses_and_filters_results(fake_ydl):
    fake_ydl.result = {"entries": [
        {"id": "abc", "title": "Photosynthesis", "channel": "Bio Channel", "duration": 754.0,
         "url": "https://www.youtube.com/watch?v=abc"},
        {"id": "sh1", "title": "A short", "url": "https://www.youtube.com/shorts/sh1"},
        {"id": "live1", "title": "Live now", "live_status": "is_live"},
        {"title": "No id"},
        None,
        {"id": "xyz", "title": "No channel or duration", "uploader": "Someone"},
    ]}
    result = videos.search_videos("photosynthesis", 1)
    assert result == [
        {"title": "Photosynthesis", "channel": "Bio Channel", "duration": "12:34",
         "url": "https://www.youtube.com/watch?v=abc"},
        {"title": "No channel or duration", "channel": "Someone", "duration": "",
         "url": "https://www.youtube.com/watch?v=xyz"},
    ]


def test_lesson_changes_query_and_max_results_is_respected(fake_ydl):
    fake_ydl.result = {"entries": [{"id": str(i), "title": f"V{i}"} for i in range(10)]}
    assert len(videos.search_videos("calculus", 3, max_results=2)) == 2
    assert fake_ydl.last_search.endswith(":calculus full lecture advanced")
    videos.search_videos("calculus", 2)
    assert "tutorial with examples" in fake_ydl.last_search


def test_error_returns_empty_list(fake_ydl):
    fake_ydl.error = RuntimeError("no network")
    assert videos.search_videos("photosynthesis", 1) == []


def test_empty_answer_returns_empty_list(fake_ydl):
    fake_ydl.result = None
    assert videos.search_videos("photosynthesis", 1) == []


@pytest.mark.network
def test_real_search_finds_videos(capsys):
    result = videos.search_videos("photosynthesis", 1, max_results=3)
    assert 1 <= len(result) <= 3
    assert all(v["url"].startswith("https://www.youtube.com/watch?v=") for v in result)
    assert capsys.readouterr().out == ""  # nothing printed to stdout
