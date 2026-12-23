"""Instagram stories are read from the story page (instagram_stories.py).

yt-dlp's own request for them (feed/reels_media) no longer answers, so a
signed-in user got "You need to log in to access this content".
"""

import json

import pytest
from yt_dlp.extractor.instagram import InstagramStoryIE

import browser_cookies
import i18n
import instagram_stories
import logic
import playlist

USER = {"username": "ayse", "full_name": "Ayşe", "pk": "77"}
FIRST, PHOTO, LAST = "4058521838127730683", "4058521838127730684", "4058521838127730685"
LINK = f"https://www.instagram.com/stories/ayse/{FIRST}?utm_source=ig_story_item_share&igsh=abc=="


def video(pk):
    return {"pk": pk, "id": f"{pk}_77", "taken_at": 1766500000, "video_duration": 12.5, "original_width": 720,
            "original_height": 1280, "has_audio": True, "image_versions2": {"candidates": []},
            "video_versions": [{"type": 101, "url": f"https://cdn.example/{pk}.mp4?a=1"},
                               {"type": 102, "url": f"https://cdn.example/{pk}-small.mp4?a=1"}]}


def photo(pk):
    return {"pk": pk, "id": f"{pk}_77", "video_versions": None, "image_versions2": {"candidates": []}}


REEL = {"id": "77", "user": USER, "items": [video(FIRST), photo(PHOTO), video(LAST)]}
OTHER = {"id": "5", "user": {"username": "someone"}, "items": [video("111")]}


def story_page(reels, key="xdt_api__v1__feed__reels_media"):
    data = {"edges": [{"node": r} for r in reels]} if key.endswith("connection") else {"reels_media": reels}
    blob = {"require": [["RelayPrefetchedStreamCache", {"__bbox": {"result": {"data": {key: data}}}}]]}
    return ('<html><script type="application/json">{"user":{"pk":"1"}}</script>'
            f'<script type="application/json" data-sjs>{json.dumps(blob)}</script></html>')


@pytest.fixture
def site(monkeypatch):
    """Serves ``site.page`` as every web page; the old API answers nothing, as Instagram's does."""
    class Site:
        page = ""
        signed_in = True
        api_calls = 0

    def api(self, *args, **kwargs):
        Site.api_calls += 1
        return False
    monkeypatch.setattr(InstagramStoryIE, "_download_webpage", lambda self, *a, **k: Site.page)
    monkeypatch.setattr(InstagramStoryIE, "_download_json", api)
    monkeypatch.setattr(InstagramStoryIE, "_is_logged_in", property(lambda self: Site.signed_in))
    yield Site
    logic.set_reddit_sign_in(None)


def fetch(url):
    return logic.DownloadManager().fetch_info(url)


def test_a_shared_story_is_that_story_alone(site):
    site.page = story_page([OTHER, REEL])
    info = fetch(LINK)
    assert "error" not in info and info.get("_type", "video") == "video"
    assert info["title"] == "Story by ayse" and info["uploader"] == "Ayşe" and info["duration"] == 12.5
    assert {f["url"] for f in info["formats"]} == {f"https://cdn.example/{FIRST}.mp4?a=1",
                                                   f"https://cdn.example/{FIRST}-small.mp4?a=1"}
    assert max(f.get("height") or 0 for f in info["formats"]) == 1280
    assert site.api_calls == 0
    found = playlist.analyze(info, LINK)
    assert [i.url for i in found.items] == [LINK] and not found.is_playlist


def test_all_stories_of_an_account_have_their_own_links(site):
    site.page = story_page([REEL])
    found = playlist.analyze(fetch("https://www.instagram.com/stories/ayse/"), "")
    assert found.is_playlist and found.title == "Story by ayse"
    assert [i.url for i in found.items] == [f"https://www.instagram.com/stories/ayse/{pk}/" for pk in (FIRST, LAST)]
    assert [i.title for i in found.items] == ["Story by ayse (1)", "Story by ayse (2)"]
    assert LAST in fetch(found.items[1].url)["formats"][0]["url"]


def test_a_highlight_lists_its_stories(site):
    site.page = story_page([{**REEL, "id": "highlight:180909", "title": "Rare"}],
                           key="xdt_api__v1__feed__reels_media__connection")
    found = playlist.analyze(fetch("https://www.instagram.com/stories/highlights/180909/"), "")
    assert found.title == "Rare" and len(found.items) == 2
    one = fetch(found.items[1].url)
    assert one.get("_type", "video") == "video" and LAST in one["formats"][0]["url"]


@pytest.mark.parametrize("reels, link, message", [
    ([REEL], LINK.replace(FIRST, "999"), instagram_stories.STORY_GONE),
    ([], LINK, instagram_stories.STORY_GONE),
    ([REEL], LINK.replace(FIRST, PHOTO), instagram_stories.STORY_PHOTO),
])
def test_a_story_that_cannot_be_downloaded_says_why(site, reels, link, message):
    site.page = story_page(reels)
    assert fetch(link)["error"] == message
    i18n.set_language("tr")
    try:
        assert i18n.tr_message(message) != message
    finally:
        i18n.set_language("en")


def test_without_story_data_yt_dlps_own_way_runs(site):
    site.page = '<html>{"user":{"pk":"77"}}</html>'
    logic.set_reddit_sign_in(browser_cookies.AppSignIn(["Instagram"]))
    assert fetch(LINK)["error"] == logic.SIGN_IN_REFUSED.format(site="Instagram")
    assert site.api_calls == 1
    logic.set_reddit_sign_in(None)
    site.signed_in = False
    assert logic.sign_in_offer(fetch(LINK)["error"]) == "Instagram"


def test_unexpected_page_data_falls_back(site):
    site.page = story_page([{"user": {"username": "ayse"}, "items": [{"pk": FIRST, "video_versions": 5}]}])
    logic.set_reddit_sign_in(browser_cookies.AppSignIn(["Instagram"]))
    assert "error" in fetch(LINK)
    assert instagram_stories.page_reels('"xdt_api__v1__feed__reels_media":{broken') is None


def test_installing_twice_changes_nothing():
    before = InstagramStoryIE._real_extract
    instagram_stories.install()
    assert InstagramStoryIE._real_extract is before
