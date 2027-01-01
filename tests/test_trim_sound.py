"""Trimmed downloads whose sound (or picture) connection is lost partway.

FFmpeg reads the sound and the picture of a trimmed part over separate
connections. When the sound's was dropped, the file used to be saved as
completed with the sound missing from there on.
"""

import http.server
import os
import subprocess
import threading

import pytest

import logic
import media_tools
import results
from results import ItemStatus

TOOLS = media_tools.find_tools()
needs_ffmpeg = pytest.mark.skipif(not TOOLS.ok, reason=f"needs FFmpeg: {TOOLS.error}")


def check(monkeypatch, tmp_path, *lengths, duration=100):
    """Run one TrimCheck over files of these ``lengths``; the outcome of each check."""
    answers = iter(lengths)
    monkeypatch.setattr(logic, "track_lengths", lambda path, ffprobe: next(answers))
    checker = logic.TrimCheck((10, 47), duration, "ffprobe")
    path = tmp_path / "part.mp4"
    outcomes = []
    for _ in lengths:
        path.write_bytes(b"x")
        try:
            checker.check(str(path))
            outcomes.append("kept")
        except logic.ShortTrackError:
            assert not path.exists()
            outcomes.append("short")
    return outcomes


def test_complete_and_unmeasured_files_are_kept(monkeypatch, tmp_path):
    assert check(monkeypatch, tmp_path, {"video": 36.9, "audio": 36.0}) == ["kept"]
    assert check(monkeypatch, tmp_path, {}) == ["kept"]


def test_short_track_is_refused_until_it_repeats(monkeypatch, tmp_path):
    # Different each time: a lost connection. The same again: the source's own sound ends there.
    assert check(monkeypatch, tmp_path, {"video": 37, "audio": 18}, {"video": 37, "audio": 24}) == ["short", "short"]
    assert check(monkeypatch, tmp_path, {"video": 37, "audio": 18}, {"video": 37, "audio": 18.1}) == ["short", "kept"]
    assert check(monkeypatch, tmp_path, {"audio": 18}) == ["short"]  # Audio Only


def test_unknown_source_length_compares_the_tracks(monkeypatch, tmp_path):
    assert check(monkeypatch, tmp_path, {"video": 20, "audio": 20}, duration=None) == ["kept"]
    assert check(monkeypatch, tmp_path, {"video": 20, "audio": 9}, duration=None) == ["short"]


def test_reconnect_only_for_web_inputs():
    assert logic.web_inputs_only({"url": "https://a/x.mp4"})
    assert not logic.web_inputs_only({"requested_formats": [{"url": "https://a/x.mp4"}, {"url": "rtmp://a/y"}]})


def test_track_lengths_without_ffprobe():
    assert results.track_lengths("x.mp4", None) == {}


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    folder = tmp_path_factory.mktemp("trim")

    def make(name, *args):
        subprocess.run([TOOLS.ffmpeg, "-loglevel", "error", "-y", *args, str(folder / name)], check=True)

    make("v.mp4", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=10", "-t", "60", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-g", "20", "-movflags", "+faststart")
    # 60 s of sound, and one whose sound really ends at 30 s.
    make("a.m4a", "-f", "lavfi", "-i", "anoisesrc=r=44100", "-t", "60", "-c:a", "aac", "-b:a", "128k",
         "-movflags", "+faststart")
    make("ends.m4a", "-f", "lavfi", "-i", "anoisesrc=r=44100", "-t", "30", "-c:a", "aac", "-b:a", "128k",
         "-movflags", "+faststart")
    return folder


@pytest.fixture
def site(media, monkeypatch):
    """A range server that cuts the sound's connection after each of ``drops`` bytes in turn."""
    class Handler(http.server.BaseHTTPRequestHandler):
        drops: list = []
        requests: list = []

        def log_message(self, *args):
            pass

        def do_GET(self):
            path = media / self.path.strip("/")
            size = path.stat().st_size
            first, _, last = (self.headers.get("Range") or "bytes=0-")[6:].partition("-")
            start, end = int(first), int(last) if last else size - 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            self.end_headers()
            data = path.read_bytes()[start:end + 1]
            if path.suffix == ".m4a":
                Handler.requests.append(start)
                if start > 100_000 and Handler.drops:  # the read of the part, after the seek
                    data = data[:Handler.drops.pop(0)]
                    self.close_connection = True
            try:
                self.wfile.write(data)
            except OSError:
                pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    Handler.url = f"http://127.0.0.1:{server.server_port}"
    yield Handler
    server.shutdown()
    server.server_close()


def trim(site, tmp_path, sound="a.m4a", **options):
    media_tools.activate(TOOLS)
    info = {"id": "x", "title": "part", "extractor": "test", "extractor_key": "Generic", "webpage_url": site.url,
            "duration": 60, "formats": [
                {"format_id": "a", "url": f"{site.url}/{sound}", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2",
                 "abr": 128, "protocol": "http"},
                {"format_id": "v", "url": f"{site.url}/v.mp4", "ext": "mp4", "vcodec": "avc1.64", "acodec": "none",
                 "width": 160, "height": 90, "vbr": 100, "protocol": "http"}]}
    lines = []
    result = logic.DownloadManager(tools=TOOLS).download_video(
        site.url, {"save_path": str(tmp_path), "trim_start": "20", "trim_end": "50", **options}, info=info,
        log_callback=lines.append)
    return result, lines


@needs_ffmpeg
@pytest.mark.parametrize("options", [{"format": "mp4"}, {"format": "webm"}, {"mode": "Audio Only", "format": "mp3"}])
def test_dropped_sound_connection_is_picked_up_again(site, tmp_path, options):
    site.drops, site.requests = [150_000], []
    result, lines = trim(site, tmp_path, **options)
    assert result.status is ItemStatus.COMPLETED, result.error
    assert site.drops == []  # it really was dropped
    assert all(length > 29 for length in results.track_lengths(result.path, TOOLS.ffprobe).values())
    assert not any("incomplete" in line for line in lines)  # FFmpeg reconnected; no second download


@needs_ffmpeg
def test_lost_sound_is_downloaded_again(site, tmp_path, monkeypatch):
    monkeypatch.setattr(logic, "RECONNECT_ARGS", ())
    site.drops, site.requests = [150_000], []
    result, lines = trim(site, tmp_path, format="mp4")
    assert result.status is ItemStatus.COMPLETED, result.error
    assert results.track_lengths(result.path, TOOLS.ffprobe)["audio"] > 29
    assert any("downloading it again" in line for line in lines)
    assert os.listdir(os.path.dirname(result.path)) == [os.path.basename(result.path)]


@needs_ffmpeg
def test_sound_lost_twice_fails_instead_of_completing(site, tmp_path, monkeypatch):
    monkeypatch.setattr(logic, "RECONNECT_ARGS", ())
    site.drops, site.requests = [150_000, 300_000], []
    result, _ = trim(site, tmp_path, format="mp4")
    assert result.status is ItemStatus.FAILED and result.error == results.DAMAGED
    assert [f for _, _, files in os.walk(tmp_path) for f in files] == []


@needs_ffmpeg
def test_sound_that_ends_early_in_the_source_is_kept(site, tmp_path):
    site.drops, site.requests = [], []
    result, lines = trim(site, tmp_path, sound="ends.m4a", format="mp4")
    assert result.status is ItemStatus.COMPLETED, result.error
    assert results.track_lengths(result.path, TOOLS.ffprobe)["audio"] == pytest.approx(10, abs=0.5)
    assert any("in the source itself" in line for line in lines)
