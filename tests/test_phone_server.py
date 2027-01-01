"""The page phones download through (phone_server.py)."""

import html
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

import i18n
import media_tools
import phone_server
import settings as settings_store
import urls
from phone_server import PhoneDownloads, PhoneServer
from results import ItemResult, ItemStatus

LINK = "https://example.com/watch"


class FakeManager:
    """Stands in for DownloadManager; ``hold`` keeps a download running until it is cancelled."""

    def __init__(self):
        self.info = {"title": "Clip", "webpage_url": LINK, "formats": [{}]}
        self.calls = []
        self.error = None
        self.hold = False

    def fetch_info(self, url, cancel_event=None):
        return dict(self.info)

    def ensure_tools(self):
        return media_tools.ToolStatus(True, ffmpeg="/missing/ffmpeg", ffprobe="/missing/ffprobe")

    def download_video(self, url, options, hook, title=None, cancel_event=None, info=None):
        self.calls.append((url, options, info))
        if self.error:
            return ItemResult(url, title, ItemStatus.FAILED, error=self.error)
        hook({"status": "downloading", "downloaded_bytes": 5, "total_bytes": 10})
        if self.hold:
            cancel_event.wait(10)
            return ItemResult(url, title, ItemStatus.CANCELLED)
        os.makedirs(options["save_path"], exist_ok=True)
        path = os.path.join(options["save_path"], "Şarkı.mp4")
        with open(path, "wb") as f:
            f.write(b"0123456789")
        return ItemResult(url, title, ItemStatus.COMPLETED, path=path)


@pytest.fixture
def manager():
    return FakeManager()


@pytest.fixture
def server(manager, tmp_path):
    server = PhoneServer(PhoneDownloads(manager, str(tmp_path / "phone")), phone_server.new_token(), port=0,
                         host="127.0.0.1")
    yield server
    server.close()


def get(server, path, **headers):
    request = urllib.request.Request(server.address("127.0.0.1") + path, headers=headers)
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=5)


def post(server, path, visitor="me", **data):
    request = urllib.request.Request(server.address("127.0.0.1") + path,
                                     json.dumps({"visitor": visitor, **data}).encode())
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=5) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as e:
        return json.load(e)


def wait(condition, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


def finished(server, visitor="me"):
    jobs = server.downloads.list(visitor)
    return bool(jobs) and all(j["status"] in ("ready", "failed") for j in jobs)


def test_a_link_is_downloaded_and_saved_by_the_phone(server, manager):
    assert post(server, "api/add", text="Look: " + LINK, kind="video", choice="720p") == {"ok": True}
    assert wait(lambda: finished(server))
    job, = json.load(get(server, "api/jobs?v=me"))
    assert (job["title"], job["status"], job["size"]) == ("Clip", "ready", 10)
    _url, options, info = manager.calls[0]
    assert (options["format"], options["quality"], options["iphone"]) == ("mp4", "720p", True)
    assert info is not None  # the analysis is not repeated
    with get(server, "file/" + job["id"]) as answer:
        assert answer.read() == b"0123456789"
        assert answer.headers["Content-Type"] == "video/mp4"
        assert answer.headers["Content-Disposition"].startswith("attachment;")
        assert urllib.parse.quote("Şarkı.mp4") in answer.headers["Content-Disposition"]
    with get(server, "file/" + job["id"], Range="bytes=2-4") as answer:
        assert (answer.status, answer.read()) == (206, b"234")
        assert answer.headers["Content-Range"] == "bytes 2-4/10"


def test_audio_keeps_its_format(server, manager):
    post(server, "api/add", text=LINK, kind="audio", choice="mp3")
    assert wait(lambda: finished(server))
    options = manager.calls[0][1]
    assert (options["mode"], options["format"], options["iphone"]) == ("Audio Only", "mp3", False)


def test_without_the_secret_there_is_nothing(server):
    for address in ("/", "/wrong/", "/wrong/api/jobs?v=me", f"/{server.token}"):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                f"http://127.0.0.1:{server.port}{address}", timeout=5)
        assert e.value.code == 404


def test_public_addresses_are_refused(server, monkeypatch):
    monkeypatch.setattr(phone_server, "is_home_address", lambda text: False)
    with pytest.raises(urllib.error.HTTPError) as e:
        get(server, "")
    assert e.value.code == 404


@pytest.mark.parametrize("address, home", [
    ("192.168.1.5", True), ("10.0.0.2", True), ("100.101.102.103", True), ("127.0.0.1", True),
    ("::ffff:192.168.1.5", True), ("8.8.8.8", False), ("100.128.0.1", False), ("example.com", False),
])
def test_home_addresses(address, home):
    assert phone_server.is_home_address(address) is home


@pytest.mark.parametrize("link", ["http://192.168.1.1/admin", "http://localhost:8080/x", "http://nas.local/video"])
def test_a_phone_cannot_reach_the_home_network(server, link):
    assert "home network" in post(server, "api/add", text=link)["error"]
    assert server.downloads.list("me") == []


def test_bad_requests_are_answered(server):
    assert post(server, "api/add", text="")["error"] == i18n.tr("url.empty")
    assert post(server, "api/add", visitor="", text=LINK)["error"]


def test_each_phone_sees_and_removes_only_its_own(server):
    post(server, "api/add", text=LINK)
    assert wait(lambda: finished(server))
    job, = server.downloads.list("me")
    folder = os.path.join(server.downloads.folder, job["id"])
    assert server.downloads.list("friend") == []
    assert post(server, "api/remove", visitor="friend", id=job["id"]) == {"ok": False}
    assert os.path.isdir(folder)
    assert post(server, "api/remove", id=job["id"]) == {"ok": True}
    assert not os.path.exists(folder) and server.downloads.list("me") == []


def test_removing_a_running_download_stops_it(server, manager):
    manager.hold = True
    post(server, "api/add", text=LINK)
    assert wait(lambda: any(j["percent"] == 50 for j in server.downloads.list("me")))
    job, = server.downloads.list("me")
    post(server, "api/remove", id=job["id"])
    manager.hold = False
    post(server, "api/add", text=LINK)
    assert wait(lambda: finished(server))
    assert [j["status"] for j in server.downloads.list("me")] == ["ready"]


def test_a_failure_is_explained_and_tried_twice(server, manager):
    manager.error = "HTTP Error 404: Not Found"
    post(server, "api/add", text=LINK)
    assert wait(lambda: finished(server))
    job, = server.downloads.list("me")
    assert (job["status"], job["error"]) == ("failed", i18n.tr("error.not_found"))
    assert [info is None for _u, _o, info in manager.calls] == [False, True]


def test_a_playlist_becomes_one_download_per_entry(server, manager):
    manager.info = {"_type": "playlist", "title": "List", "entries": [
        {"url": f"{LINK}?v={i}", "title": f"Video {i}"} for i in range(phone_server.MAX_ENTRIES + 5)]}
    post(server, "api/add", text=LINK)
    assert wait(lambda: finished(server) and len(server.downloads.list("me")) == phone_server.MAX_ENTRIES)
    assert [j["title"] for j in server.downloads.list("me")[:3]] == ["Video 0", "Video 1", "Video 2"]
    assert [url for url, _o, _i in manager.calls[:3]] == [f"{LINK}?v={i}" for i in range(3)]


def test_files_are_deleted_after_a_day(server):
    post(server, "api/add", text=LINK)
    assert wait(lambda: finished(server))
    server.downloads.delete_old()
    assert len(server.downloads.list("me")) == 1
    server.downloads.delete_old(now=time.time() + phone_server.KEEP_SECONDS + 60)
    assert server.downloads.list("me") == [] and os.listdir(server.downloads.folder) == []


def test_waiting_downloads_are_limited(server, monkeypatch):
    monkeypatch.setattr(phone_server, "MAX_WAITING", 0)
    with pytest.raises(urls.UrlError):
        server.downloads.add("me", LINK, "video", "Best")


@pytest.mark.parametrize("header, expected", [
    (None, None), ("bytes=0-", (0, 9)), ("bytes=3-5", (3, 5)), ("bytes=-4", (6, 9)), ("bytes=5-99", (5, 9)),
    ("bytes=10-", False), ("bytes=-", None), ("items=1-2", None),
])
def test_ranges(header, expected):
    assert phone_server.parse_range(header, 10) == expected


@pytest.mark.parametrize("code", sorted(i18n.LANGUAGES))
def test_page_in_every_language(code):
    i18n.set_language(code)
    text = phone_server.page()
    assert f'lang="{code}"' in text and i18n.tr("action.download") in text
    assert "%DATA%" not in text and "%TIP%" not in text


def test_the_home_screen_page_says_how_to_open_in_safari():
    # A web app on the Home Screen shows a file full screen, without a way back.
    text = phone_server.page()
    assert 'id="home" role="note" hidden>' + html.escape(i18n.tr("phone.web_home")) in text
    assert '$("home").hidden = !homeScreen;' in text


def _stream(codec, **values):
    return {"codec_type": "video", "codec_name": codec, "pix_fmt": "yuv420p", **values}


def test_what_an_iphone_plays_is_left_alone():
    aac, opus = {"codec_type": "audio", "codec_name": "aac"}, {"codec_type": "audio", "codec_name": "opus"}
    cover = _stream("mjpeg", disposition={"attached_pic": 1})
    args = phone_server.playable_arguments
    assert args([cover, _stream("h264"), aac]) is None
    assert args([_stream("h264")]) is None
    assert args([_stream("hevc", codec_tag_string="hvc1"), aac]) is None
    assert "hvc1" in args([_stream("hevc", codec_tag_string="hev1"), aac])
    assert args([_stream("h264"), opus])[:4] == ["-c:v", "copy", "-c:a", "aac"]
    assert "libx264" in args([_stream("vp9"), aac])
    assert "libx264" in args([_stream("h264", pix_fmt="yuv420p10le"), aac])


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs FFmpeg")
def test_converting_keeps_the_subtitles(tmp_path):
    import threading
    path, text = str(tmp_path / "clip.mp4"), tmp_path / "a.srt"
    text.write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=160x90:d=1:r=10", "-i", str(text),
                    "-c:v", "mpeg4", "-c:s", "mov_text", path], check=True)
    tools = media_tools.ToolStatus(True, ffmpeg=shutil.which("ffmpeg"), ffprobe=shutil.which("ffprobe"))
    assert phone_server.make_playable(path, tools, threading.Event()) is True
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", path], capture_output=True)
    assert [s["codec_name"] for s in json.loads(probe.stdout)["streams"]] == ["h264", "mov_text"]


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs FFmpeg")
def test_other_codecs_are_converted_for_the_iphone(tmp_path):
    import threading
    path = str(tmp_path / "clip.mp4")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=161x91:d=1:r=10", "-f", "lavfi",
                    "-i", "sine=d=1", "-c:v", "mpeg4", "-c:a", "libmp3lame", "-shortest", path], check=True)
    tools = media_tools.ToolStatus(True, ffmpeg=shutil.which("ffmpeg"), ffprobe=shutil.which("ffprobe"))
    assert phone_server.make_playable(path, tools, threading.Event()) is True
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", path], capture_output=True)
    streams = json.loads(probe.stdout)["streams"]
    assert [s["codec_name"] for s in streams] == ["h264", "aac"]
    assert phone_server.make_playable(path, tools, threading.Event()) is False
    assert os.listdir(tmp_path) == ["clip.mp4"]


def test_h264_comes_before_resolution(fake_ydl, tmp_path):
    import logic
    tools = media_tools.ToolStatus(True, directory="/fake")
    logic.DownloadManager(tools=tools).download_video(LINK, {"save_path": str(tmp_path), "iphone": True})
    assert fake_ydl.instances[0].opts["format_sort"][0] == "vcodec:h264"


def test_settings_keep_a_valid_secret_only(tmp_path):
    token = phone_server.new_token()
    fresh = settings_store.Settings(phone_token=token, phone_port=9000).normalized("x")
    assert (fresh.phone_token, fresh.phone_port, fresh.phone_access) == (token, 9000, False)
    bad = settings_store.Settings(phone_token="../x", phone_port=80).normalized("x")
    assert (bad.phone_token, bad.phone_port) == ("", 8765)


def test_diagnostics_leave_the_secret_out():
    import app_setup
    assert "sEcReT" not in app_setup.diagnostics(settings_store.Settings(phone_token="sEcReT-sEcReT-123"))
