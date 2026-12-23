"""The Android app's UI-free parts: tool links, job worker, settings,
history, texts and staging.

The KivyMD screens themselves (android/app/main.py) run on a device, where
the emulator job in .github/workflows/android.yml covers them; one probe of
the Settings tab also runs on a desktop that has KivyMD and a display.
"""

import ast
import os
import re
import sys
import threading

import pytest

import events
import logic
from playlist import AnalysisResult, QueueItem
from results import ItemResult, ItemStatus

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "android", "app"))
sys.path.insert(0, os.path.join(ROOT, "android"))

import android_env  # noqa: E402
import app_settings  # noqa: E402
import history  # noqa: E402
import i18n  # noqa: E402
import stage  # noqa: E402
import texts  # noqa: E402
import worker  # noqa: E402


@pytest.fixture(autouse=True)
def reset_platform_options():
    yield
    logic.set_platform_options({})


# --- logic.set_platform_options ---------------------------------------------------


def test_platform_options_reach_every_ydl_instance():
    logic.set_platform_options({"js_runtimes": {"quickjs": {"path": "/x/qjs"}}})
    first = logic.base_ydl_options()
    assert first["js_runtimes"] == {"quickjs": {"path": "/x/qjs"}}
    # Each instance gets its own copy, so yt-dlp changing one leaves the next intact.
    first["js_runtimes"]["quickjs"]["path"] = "changed"
    assert logic.base_ydl_options()["js_runtimes"]["quickjs"]["path"] == "/x/qjs"


def test_platform_options_cannot_override_core_options():
    logic.set_platform_options({"socket_timeout": 1})
    assert logic.base_ydl_options()["socket_timeout"] == logic.SOCKET_TIMEOUT


@pytest.mark.parametrize("key", ["nocheckcertificate", "legacyserverconnect"])
def test_platform_options_refuse_disabling_https_checks(key):
    with pytest.raises(ValueError):
        logic.set_platform_options({key: True})
    assert key not in logic.base_ydl_options()


def test_no_platform_options_by_default():
    assert "js_runtimes" not in logic.base_ydl_options()


# --- android_env --------------------------------------------------------------------


def _fake_native_dir(tmp_path, names):
    native = tmp_path / "lib"
    native.mkdir()
    for name in names:
        (native / name).write_text("#!/bin/sh\n")
    return native


def test_link_tools_links_the_bundled_programs(tmp_path):
    native = _fake_native_dir(tmp_path, ["libffmpeg.so", "libffprobe.so", "libqjs.so"])
    links = android_env.link_tools(str(native), str(tmp_path / "tools"))
    assert set(links) == {"ffmpeg", "ffprobe", "qjs"}
    for name, link in links.items():
        assert os.path.basename(link) == name
        assert os.path.realpath(link) == str(native / android_env.TOOLS[name])


def test_link_tools_follows_a_moved_library_folder(tmp_path):
    # Android moves the native library folder when the app is updated.
    (tmp_path / "old").mkdir()
    (tmp_path / "new").mkdir()
    old = _fake_native_dir(tmp_path / "old", ["libffmpeg.so"])
    new = _fake_native_dir(tmp_path / "new", ["libffmpeg.so"])
    tools = str(tmp_path / "tools")
    android_env.link_tools(str(old), tools)
    links = android_env.link_tools(str(new), tools)
    assert os.path.realpath(links["ffmpeg"]) == str(new / "libffmpeg.so")


def test_link_tools_drops_links_to_missing_programs(tmp_path):
    native = _fake_native_dir(tmp_path, ["libffmpeg.so", "libffprobe.so", "libqjs.so"])
    tools = str(tmp_path / "tools")
    android_env.link_tools(str(native), tools)
    os.remove(native / "libqjs.so")
    links = android_env.link_tools(str(native), tools)
    assert "qjs" not in links
    assert not os.path.lexists(os.path.join(tools, "qjs"))


def test_js_runtime_options():
    assert android_env.js_runtime_options({"ffmpeg": "/t/ffmpeg"}) == {}
    assert android_env.js_runtime_options({"qjs": "/t/qjs"}) == {"js_runtimes": {"quickjs": {"path": "/t/qjs"}}}


def test_choose_download_dir_falls_back():
    refused = {"/public": "Cannot write to /public"}
    folder, errors = android_env.choose_download_dir([None, "/public", "/app"], refused.get)
    assert folder == "/app"
    assert errors == ["Cannot write to /public"]
    assert android_env.choose_download_dir(["/public"], refused.get) == (None, ["Cannot write to /public"])


@pytest.mark.parametrize("text, link", [
    ("https://youtu.be/abc", "https://youtu.be/abc"),
    ("Watch this on TikTok: https://vm.tiktok.com/ZM123/ #fyp", "https://vm.tiktok.com/ZM123/"),
    ("Look (https://www.instagram.com/reel/xyz/?igsh=1).", "https://www.instagram.com/reel/xyz/?igsh=1"),
    ("HTTP://Example.com/v, and more", "HTTP://Example.com/v"),
    ("no link here", None),
    ("", None),
    (None, None),
])
def test_find_link(text, link):
    assert android_env.find_link(text) == link


def test_library_path_env_puts_the_native_folder_first():
    environ = {"LD_LIBRARY_PATH": "/other:/native"}
    android_env.library_path_env("/native", environ)
    assert environ["LD_LIBRARY_PATH"] == "/native:/other"
    environ = {}
    android_env.library_path_env("/native", environ)
    assert environ["LD_LIBRARY_PATH"] == "/native"


def test_certificate_env(tmp_path):
    bundle = tmp_path / "cacert.pem"
    bundle.write_text("x")
    environ = {}
    android_env.certificate_env(str(tmp_path / "missing.pem"), environ)
    assert environ == {}
    android_env.certificate_env(str(bundle), environ)
    assert environ == {"SSL_CERT_FILE": str(bundle)}


def test_not_on_android_in_tests():
    assert not android_env.on_android()


# --- worker -------------------------------------------------------------------------


def test_build_options():
    video = worker.build_options(worker.VIDEO_AUDIO, "/dl", quality="720p")
    assert video == {"mode": "Video + Audio", "format": "mp4", "quality": "720p", "save_path": "/dl",
                     "trim_start": None, "trim_end": None}
    audio = worker.build_options(worker.AUDIO_ONLY, "/dl", fmt="m4a", quality="192 kbps")
    assert (audio["format"], audio["quality"]) == ("m4a", "192 kbps")
    # A choice from the other mode (or an old setting) falls back to the default.
    assert worker.build_options(worker.AUDIO_ONLY, "/dl", fmt="mp4", quality="720p")["format"] == "mp3"
    assert worker.build_options(worker.AUDIO_ONLY, "/dl", quality="720p")["quality"] == "Best"
    assert worker.build_options(worker.VIDEO_AUDIO, "/dl", fmt="opus")["format"] == "mp4"
    with pytest.raises(ValueError):
        worker.build_options("Video Only", "/dl")


def test_build_options_trim():
    options = worker.build_options(worker.VIDEO_AUDIO, "/dl", trim_start=" 0:10 ", trim_end="")
    assert (options["trim_start"], options["trim_end"]) == ("0:10", None)
    assert logic.parse_trim_range(options["trim_start"], options["trim_end"], 60) == (10.0, 60.0)


def test_offered_choices_are_valid_format_plans():
    import formats
    for quality in worker.VIDEO_QUALITIES:
        for fmt in worker.MODE_FORMATS[worker.VIDEO_AUDIO]:
            formats.build_format_plan(worker.VIDEO_AUDIO, fmt, quality)
    for quality in worker.AUDIO_QUALITIES:
        for fmt in worker.MODE_FORMATS[worker.AUDIO_ONLY]:
            formats.build_format_plan(worker.AUDIO_ONLY, fmt, quality)


def test_no_formats_that_need_encoders_the_apk_lacks():
    # The bundled FFmpeg has no VP9 or Opus encoder (see android/native/build_tools.sh).
    offered = {fmt for fmts in worker.MODE_FORMATS.values() for fmt in fmts}
    assert not offered & {"webm", "opus"}


class FakeManager:
    def __init__(self, info=None, fail=()):
        self.info = info or {"title": "Clip", "webpage_url": "https://example.com/v"}
        self.fail = set(fail)
        self.calls = []
        self.infos = []

    def fetch_info(self, url, log_callback=None, cancel_event=None, progress=None):
        log_callback("fetching")
        return self.info

    def download_video(self, url, options, progress_hook=None, log_callback=None, title=None, cancel_event=None,
                       info=None, pause_event=None):
        self.calls.append((url, options))
        self.infos.append(info)
        progress_hook({"status": "downloading", "downloaded_bytes": 5, "total_bytes": 10})
        progress_hook({"status": "started", "postprocessor": "Merger"})
        if url in self.fail:
            raise RuntimeError("boom")
        return ItemResult(url, title, ItemStatus.COMPLETED, path=f"/dl/{title}.mp4")


def _drain(queue):
    seen = []
    for kind in (events.LOG, events.ANALYSIS_DONE, events.ANALYSIS_FAILED, events.ITEM_STARTED,
                 events.PROGRESS, events.STAGE, events.ITEM_DONE, events.JOB_DONE):
        queue.register(kind, lambda _kind=kind, **payload: seen.append((_kind, payload)))
    queue.dispatch_pending(max_events=1000)
    return seen


def test_session_analyzes_a_link():
    queue = events.EventQueue()
    session = worker.Session(FakeManager(), queue)
    assert session.analyze("example.com/v")
    session.wait(5)
    seen = _drain(queue)
    assert seen[0] == (events.LOG, {"message": "fetching"})
    kind, payload = seen[-1]
    assert kind == events.ANALYSIS_DONE
    assert payload["url"] == "https://example.com/v"
    assert [item.title for item in payload["analysis"].items] == ["Clip"]


def test_session_reports_analysis_errors():
    queue = events.EventQueue()
    session = worker.Session(FakeManager(info={"error": "Private video", "error_type": "DownloadError"}), queue)
    session.analyze("https://example.com/v")
    session.wait(5)
    assert _drain(queue)[-1] == (events.ANALYSIS_FAILED, {"message": "Private video"})


def test_session_analysis_can_be_cancelled():
    import threading
    release = threading.Event()

    class Slow(FakeManager):
        def fetch_info(self, url, log_callback=None, cancel_event=None, progress=None):
            self.cancel_event = cancel_event
            release.wait(5)
            return self.info
    queue = events.EventQueue()
    manager = Slow()
    session = worker.Session(manager, queue)
    session.analyze("https://example.com/list")
    session.cancel_analysis()
    assert not session.busy  # a new job may start at once
    assert session.analyze("https://example.com/next")
    release.set()
    session.wait(5)
    assert manager.cancel_event is not None
    done = [p for kind, p in _drain(queue) if kind == events.ANALYSIS_DONE]
    assert [p["url"] for p in done] == ["https://example.com/next"]  # nothing from the cancelled one


def test_session_rejects_bad_links_before_any_work():
    import urls
    session = worker.Session(FakeManager(), events.EventQueue())
    with pytest.raises(urls.UrlError):
        session.analyze("not a link")
    assert not session.busy


def test_session_downloads_each_item_and_reports_results():
    queue = events.EventQueue()
    manager = FakeManager(fail={"u2"})
    analysis = AnalysisResult(title="List", is_playlist=True, items=[
        QueueItem(url="u1", title="One", index=1, playlist="List"),
        QueueItem(url="u2", title="Two", index=2, playlist="List"),
    ], skipped=[QueueItem(url="", title="Gone", index=3, playlist="List", skip_reason="private video")])
    session = worker.Session(manager, queue)
    assert session.download(analysis, worker.build_options(worker.VIDEO_AUDIO, "/dl"))
    session.wait(5)
    seen = _drain(queue)

    assert [c[1]["playlist_index"] for c in manager.calls] == [1, 2]
    assert all(c[1]["playlist_title"] == "List" for c in manager.calls)
    kinds = [kind for kind, _ in seen]
    assert events.PROGRESS in kinds and events.STAGE in kinds
    done = [payload["result"] for kind, payload in seen if kind == events.ITEM_DONE]
    assert [(r.title, r.status) for r in done] == [
        ("One", ItemStatus.COMPLETED), ("Two", ItemStatus.FAILED), ("Gone", ItemStatus.SKIPPED)]
    assert done[1].error == "boom"
    summary = seen[-1][1]["summary"]
    assert seen[-1][0] == events.JOB_DONE and len(summary.results) == 3


def test_session_cancel_marks_remaining_items_cancelled():
    queue = events.EventQueue()
    release = threading.Event()

    class SlowManager(FakeManager):
        def download_video(self, url, options, progress_hook=None, log_callback=None, title=None,
                           cancel_event=None, info=None, pause_event=None):
            release.wait(5)
            status = ItemStatus.CANCELLED if cancel_event.is_set() else ItemStatus.COMPLETED
            return ItemResult(url, title, status)

    analysis = AnalysisResult(title="List", is_playlist=True,
                              items=[QueueItem(url="u1", title="One"), QueueItem(url="u2", title="Two")])
    session = worker.Session(SlowManager(), queue)
    session.download(analysis, worker.build_options(worker.VIDEO_AUDIO, "/dl"))
    assert session.busy
    assert not session.download(analysis, {})  # one job at a time
    session.cancel()
    release.set()
    session.wait(5)
    done = [payload["result"].status for kind, payload in _drain(queue) if kind == events.ITEM_DONE]
    assert done == [ItemStatus.CANCELLED, ItemStatus.CANCELLED]


VIDEO_INFO = {"title": "Clip", "webpage_url": "https://example.com/v", "formats": [{"format_id": "18"}]}


def _analyse_and_download(manager, queue=None):
    queue = queue or events.EventQueue()
    session = worker.Session(manager, queue)
    session.analyze("https://example.com/v")
    session.wait(5)
    analysis = [p for k, p in _drain(queue) if k == events.ANALYSIS_DONE][0]["analysis"]
    session.download(analysis, worker.build_options(worker.VIDEO_AUDIO, "/dl"))
    session.wait(5)
    return session, analysis


def test_download_reuses_the_analysed_video():
    manager = FakeManager(info=VIDEO_INFO)
    _analyse_and_download(manager)
    assert manager.infos == [VIDEO_INFO]


def test_old_analysis_is_asked_again(monkeypatch):
    manager = FakeManager(info=VIDEO_INFO)
    clock = [1000.0]
    monkeypatch.setattr(worker.time, "monotonic", lambda: clock[0])
    queue = events.EventQueue()
    session = worker.Session(manager, queue)
    session.analyze("https://example.com/v")
    session.wait(5)
    analysis = [p for k, p in _drain(queue) if k == events.ANALYSIS_DONE][0]["analysis"]
    clock[0] += worker.REUSE_SECONDS + 1
    session.download(analysis, worker.build_options(worker.VIDEO_AUDIO, "/dl"))
    session.wait(5)
    assert manager.infos == [None]


def test_failed_download_with_saved_info_is_retried_fresh():
    class ExpiredLinks(FakeManager):
        def download_video(self, url, options, progress_hook=None, log_callback=None, title=None,
                           cancel_event=None, info=None, pause_event=None):
            self.infos.append(info)
            status = ItemStatus.FAILED if info is not None else ItemStatus.COMPLETED
            return ItemResult(url, title, status, error="HTTP Error 403")

    manager = ExpiredLinks(info=VIDEO_INFO)
    queue = events.EventQueue()
    session, _analysis = _analyse_and_download(manager, queue)
    assert manager.infos == [VIDEO_INFO, None]
    done = [p["result"] for k, p in _drain(queue) if k == events.ITEM_DONE]
    assert done[0].status is ItemStatus.COMPLETED
    assert session._analysed is None  # not reused again


def test_playlists_are_not_reused():
    manager = FakeManager(info={"_type": "playlist", "title": "List",
                                "entries": [{"url": "https://example.com/a", "title": "A"}]})
    _analyse_and_download(manager)
    assert manager.infos == [None]


def test_progress_reaches_the_screen_a_few_times_a_second(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(worker.time, "monotonic", lambda: clock[0])
    queue = events.EventQueue()
    session = worker.Session(FakeManager(), queue)
    for _ in range(20):  # 20 chunks within 0.2 s
        session._progress({"status": "downloading", "downloaded_bytes": 5, "total_bytes": 10})
        clock[0] += 0.01
    clock[0] += 1
    session._progress({"status": "downloading", "downloaded_bytes": 6, "total_bytes": 10})
    session._progress({"status": "finished"})
    progress = [p["fraction"] for k, p in _drain(queue) if k == events.PROGRESS]
    assert progress == [0.5, 0.6, 1.0]


def _png_header(path):
    """(width, height, colour type) of a PNG file."""
    import struct
    with open(path, "rb") as f:
        head = f.read(26)
    assert head[:8] == b"\x89PNG\r\n\x1a\n", path
    width, height = struct.unpack(">II", head[16:24])
    return width, height, head[25]


def test_icon_files_match_the_build_settings():
    spec = open(os.path.join(ROOT, "android", "buildozer.spec"), encoding="utf-8").read()
    for key in ("icon.filename", "icon.adaptive_foreground.filename", "icon.adaptive_background.filename",
                "presplash.filename"):
        path = re.search(rf"^{re.escape(key)} = (.+)$", spec, re.M).group(1).strip()
        assert _png_header(os.path.join(ROOT, "android", path))[:2] == (512, 512), key
    # The launcher draws the background; the foreground layer needs transparency.
    assert _png_header(os.path.join(ROOT, "android", "icon", "icon_fg.png"))[2] == 6  # RGBA
    colour = re.search(r"^android.presplash_color = (#\w+)$", spec, re.M).group(1)
    render = open(os.path.join(ROOT, "android", "icon", "render.py"), encoding="utf-8").read()
    assert f'SPLASH_COLOUR = "{colour}"' in render


def test_app_name_is_the_same_everywhere():
    spec = open(os.path.join(ROOT, "android", "buildozer.spec"), encoding="utf-8").read()
    name = re.search(r"^title = (.+)$", spec, re.M).group(1).strip()
    assert name == "Orbida"
    main = open(os.path.join(ROOT, "android", "app", "main.py"), encoding="utf-8").read()
    assert f'APP_NAME = "{name}"' in main
    render = open(os.path.join(ROOT, "android", "icon", "render.py"), encoding="utf-8").read()
    assert f'APP_NAME = "{name}"' in render  # written on the start screen
    assert android_env.DOWNLOAD_SUBFOLDER == name
    # The app id Android updates by; it must not change after 1.0.
    assert re.search(r"^package.name = orbida$", spec, re.M)


# --- UI speed ---------------------------------------------------------------------------


def test_lists_use_light_rows():
    # KivyMD's MDListItem costs 8-10 widgets and dozens of bindings a row;
    # Settings, History and the choice dialogs use lite.LiteRow instead.
    main = open(os.path.join(ROOT, "android", "app", "main.py"), encoding="utf-8").read()
    assert "MDListItem" not in main and "LiteRow(" in main
    assert "md_patches.disable_hover()" in main


_UI_PROBE = """
import json, os, sys
sys.path[:0] = [{app!r}, {root!r}]
from kivy.config import Config
Config.set("graphics", "width", "412")
Config.set("graphics", "height", "892")
import md_patches
md_patches.disable_hover()  # as on Android
import main
from kivy.clock import Clock
from kivy.core.window import Window
from lite import LiteRow

app = main.UniversalDownloaderApp()
result = {{}}

def probe(*_):
    app.go_to("settings")
    rows = [w for w in app.ids.settings_list.children if isinstance(w, LiteRow)]
    theme = next(r for r in rows if r.headline == app.t("settings.theme"))
    result["theme_before"] = theme.supporting
    result["reddit_row"] = any(r.headline == app.t("reddit_login.sign_in") for r in rows)
    result["instagram_row"] = any(r.headline == app.t("signin.sign_in", site="Instagram") for r in rows)
    app._on_analysis_failed(main.logic.REDDIT_SIGN_IN_OFF)  # off Android: no sign-in dialog
    result["reddit_message"] = app.ids.error_card.ids.error_text.text
    result["reddit_media_card"] = app.ids.media_title.text  # short: the reason stands once, in the error card
    observers = len(Window.get_property_observers("mouse_pos"))
    theme.dispatch("on_release")  # opens the choice dialog
    dialog = [w for w in Window.children if type(w).__name__ == "MDDialog"][0]
    choices = [w for w in dialog.walk() if isinstance(w, LiteRow)]
    result["choices"] = [c.headline for c in choices]
    result["widgets_per_choice"] = sum(1 for _ in choices[0].walk(restrict=True))
    choices[2].dispatch("on_release")  # Dark
    result["theme_after"] = theme.supporting
    result["saved"] = app.settings.theme
    result["same_row"] = theme in app.ids.settings_list.children  # updated in place, not rebuilt
    result["new_hover_observers"] = len(Window.get_property_observers("mouse_pos")) - observers
    # Pause, and Wi-Fi only pausing on mobile data (a stand-in session and network).
    class Paused:
        paused = False
        def pause(self): self.paused = True
        def resume(self): self.paused = False
        busy = False
    real_session, app.session = app.session, Paused()
    app.job = "download"
    app.set_busy(True)
    result["pause_shown"] = (app.ids.btn_pause.opacity, app.ids.btn_pause.disabled, app.ids.btn_pause.icon)
    app.toggle_pause()
    result["paused"] = (app.session.paused, app.ids.btn_pause.icon, app.ids.progress_detail.text)
    app.toggle_pause()
    metered = [True]
    main.android_env.is_metered = lambda: metered[0]
    app.settings.wifi_only = True
    app._watch_network()
    result["wifi_paused"] = (app.session.paused, app.ids.progress_detail.text)
    metered[0] = False
    app._watch_network()
    result["wifi_resumed"] = app.session.paused
    app.toggle_pause()  # the user's own pause is not undone by Wi-Fi
    app._watch_network()
    result["user_pause_kept"] = app.session.paused
    app.job = None
    app.set_busy(False)
    result["pause_hidden"] = (app.ids.btn_pause.opacity, app.ids.btn_pause.disabled)
    app.session = real_session
    app.settings.wifi_only = False
    result["wifi_row"] = any(getattr(r, "headline", None) == app.t("settings.wifi_only")
                             for r in app.ids.settings_list.children)
    app.go_to("history")
    result["history_built"] = len(app.ids.history_list.children) > 0
    print("UIPROBE " + json.dumps(result), flush=True)
    app.stop()

orig = app.on_start
def on_start():
    orig()
    Clock.schedule_once(probe, 2)
app.on_start = on_start
app.run()
"""


@pytest.mark.skipif(sys.platform == "win32" or not os.environ.get("DISPLAY"), reason="needs a Linux display")
def test_settings_choice_updates_its_row_in_place(tmp_path):
    import importlib.util
    import json
    import subprocess
    if importlib.util.find_spec("kivymd") is None:  # found, not imported: that would open a window here
        pytest.skip("KivyMD (the Android UI toolkit) is not installed")
    script = tmp_path / "probe.py"
    script.write_text(_UI_PROBE.format(app=os.path.join(ROOT, "android", "app"), root=ROOT))
    (tmp_path / "config").mkdir()
    env = dict(os.environ, KIVY_HOME=str(tmp_path / "kivy"), XDG_CONFIG_HOME=str(tmp_path / "config"),
               HOME=str(tmp_path), KIVY_NO_ARGS="1")
    out = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=120, env=env)
    line = next((x for x in out.stdout.splitlines() if x.startswith("UIPROBE ")), None)
    assert line, out.stdout[-3000:] + out.stderr[-3000:]
    result = json.loads(line[len("UIPROBE "):])
    themes = [texts.t("theme." + v) for v in app_settings.THEMES]
    assert result["choices"] == themes
    assert result["theme_before"] == themes[0]
    assert result["theme_after"] == themes[2] and result["saved"] == "dark"
    assert result["same_row"]
    assert result["widgets_per_choice"] <= 4  # row, icon, text box, one line (MDListItem: 10+)
    assert result["new_hover_observers"] == 0
    assert result["history_built"]
    assert result["reddit_row"] and result["instagram_row"] and result["wifi_row"]
    assert result["pause_shown"] == [1, False, "pause"]
    assert result["paused"] == [True, "play", i18n.tr("progress.paused")]
    assert result["wifi_paused"] == [True, texts.t("wifi.paused")]
    assert result["wifi_resumed"] is False and result["user_pause_kept"] is True
    assert result["pause_hidden"] == [0, True]
    assert "Reddit" in result["reddit_message"] and "--cookies" not in result["reddit_message"]
    assert result["reddit_media_card"] == i18n.tr("link.nothing_title")


# --- staging ------------------------------------------------------------------------


def test_stage_copies_app_and_shared_modules(tmp_path):
    dest = stage.stage(str(tmp_path / "src"))
    names = set(os.listdir(dest))
    assert {"main.py", "worker.py", "android_env.py", "layout.py", "whats_new.json", "texts_languages.json",
            "locales"} <= names
    assert set(stage.SHARED_MODULES) <= names
    assert "ui.py" not in names and "app_setup.py" not in names


def _imports(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.module.split(".")[0]


def test_staged_modules_import_only_what_is_packaged(tmp_path):
    dest = stage.stage(str(tmp_path / "src"))
    local = {name[:-3] for name in os.listdir(dest) if name.endswith(".py")}
    packaged = {"kivy", "kivymd", "jnius", "android", "yt_dlp", "certifi"}
    for name in os.listdir(dest):
        if not name.endswith(".py"):
            continue
        for module in _imports(os.path.join(dest, name)):
            assert module in local or module in packaged or module in sys.stdlib_module_names, (
                f"{name} imports {module}, which the APK does not contain")


# --- settings -----------------------------------------------------------------------


def test_settings_round_trip(tmp_path):
    path = str(tmp_path / "settings.json")
    assert app_settings.load(path) == app_settings.AppSettings()
    changed = app_settings.AppSettings(theme="dark", accent="Teal", language="tr", fragments=8,
                                       audio_format="flac", auto_paste=False)
    app_settings.save(path, changed)
    assert app_settings.load(path) == changed
    assert not os.path.exists(path + ".tmp")


def test_settings_repair_bad_values(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"theme": "neon", "fragments": 99, "auto_paste": "yes", "language": "xx",'
                    ' "video_container": "webm", "audio_format": "opus", "unknown": 1}')
    settings = app_settings.load(str(path))
    default = app_settings.AppSettings()
    assert settings.theme == default.theme
    assert settings.fragments == app_settings.FRAGMENTS_MAX
    assert settings.auto_paste is default.auto_paste
    assert settings.language == default.language
    assert (settings.video_container, settings.audio_format) == ("mp4", "mp3")


@pytest.mark.parametrize("content", ["", "not json", "[1, 2]", "null"])
def test_settings_survive_a_broken_file(tmp_path, content):
    path = tmp_path / "settings.json"
    path.write_text(content)
    assert app_settings.load(str(path)) == app_settings.AppSettings()


def test_settings_choices_match_the_worker():
    assert set(app_settings.VIDEO_CONTAINERS) == set(worker.MODE_FORMATS[worker.VIDEO_AUDIO])
    assert set(app_settings.AUDIO_FORMATS) == set(worker.MODE_FORMATS[worker.AUDIO_ONLY])
    default = app_settings.AppSettings()
    assert default.video_quality in worker.VIDEO_QUALITIES
    assert default.audio_quality in worker.AUDIO_QUALITIES


def test_download_speed_options_reach_yt_dlp():
    options = app_settings.download_speed_options(app_settings.AppSettings(fragments=6))
    logic.set_platform_options(options)
    ydl = logic.base_ydl_options()
    assert ydl["concurrent_fragment_downloads"] == 6
    assert ydl["http_chunk_size"] == 10 * 1024 * 1024
    assert "ratelimit" not in ydl
    limited = app_settings.download_speed_options(app_settings.AppSettings(speed_limit=2))
    assert limited["ratelimit"] == 2 * 1024 * 1024


def test_settings_keep_only_a_valid_speed_limit_and_proxy(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"speed_limit": 7, "proxy": "proxy.example", "subtitles": true}')
    settings = app_settings.load(str(path))
    assert (settings.speed_limit, settings.proxy, settings.subtitles) == (0, "", True)
    path.write_text('{"speed_limit": 10, "proxy": "10.0.0.1:3128"}')
    settings = app_settings.load(str(path))
    assert (settings.speed_limit, settings.proxy) == (10, "http://10.0.0.1:3128")


# --- history ------------------------------------------------------------------------


def test_history_newest_first_without_duplicates(tmp_path):
    path = str(tmp_path / "history.json")
    h = history.History(path)
    h.add("One", "/dl/one.mp4", now=1)
    h.add("Two", "/dl/two.mp3", kind="audio", now=2)
    h.add("One again", "/dl/one.mp4", now=3)
    assert [(e.title, e.time) for e in h.entries] == [("One again", 3), ("Two", 2)]
    reloaded = history.History(path)
    assert reloaded.entries == h.entries
    reloaded.remove("/dl/two.mp3")
    assert [e.path for e in history.History(path).entries] == ["/dl/one.mp4"]
    reloaded.clear()
    assert history.History(path).entries == []


def test_history_keeps_the_newest_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "LIMIT", 3)
    h = history.History(str(tmp_path / "history.json"))
    for n in range(5):
        h.add(f"T{n}", f"/dl/{n}.mp4", now=n)
    assert [e.title for e in h.entries] == ["T4", "T3", "T2"]


def test_history_existing_and_broken_files(tmp_path):
    kept = tmp_path / "kept.mp4"
    kept.write_text("x")
    h = history.History(str(tmp_path / "history.json"))
    h.add("Kept", str(kept))
    h.add("Gone", str(tmp_path / "gone.mp4"))
    assert [e.title for e in h.existing()] == ["Kept"]
    (tmp_path / "broken.json").write_text('[{"title": "x"}, "junk", {"title": "ok", "path": "/p"}]')
    assert [e.title for e in history.History(str(tmp_path / "broken.json")).entries] == ["ok"]


# --- texts and release notes ---------------------------------------------------------


def test_android_texts_exist_in_every_bundled_language():
    english = set(texts.TEXTS["en"])
    for code, catalog in texts.TEXTS.items():
        assert set(catalog) == english, f"{code} texts differ from English"
        assert code in i18n.LANGUAGES


def test_android_texts_fall_back_to_english_and_the_shared_catalog(monkeypatch):
    try:
        i18n.set_language("tr")
        assert texts.t("nav.settings") == "Ayarlar"
        i18n.set_language("de")
        assert texts.t("nav.settings") == "Einstellungen"
        monkeypatch.setattr(texts, "_more", {"de": {}})  # a text not translated yet
        assert texts.t("nav.settings") == "Settings"
        assert texts.t("link.analyze") == i18n.tr("link.analyze")  # shared key
        assert texts.t("settings.fragments_hint", count=3).startswith("3 ")
    finally:
        i18n.set_language("en")


def test_texts_used_by_the_app_exist():
    import re
    app = os.path.join(ROOT, "android", "app")
    source = "".join(open(os.path.join(app, name), encoding="utf-8").read()
                     for name in ("main.py", "layout.py"))
    for key in set(re.findall(r'\bt\("([a-z_]+\.[A-Za-z_]+)"', source)):
        assert key in texts.TEXTS["en"] or key in i18n.load_catalog("en"), key
    for key in set(re.findall(r'\btr\("([a-z_]+\.[A-Za-z_]+)"', source)):
        assert key in i18n.load_catalog("en"), key


def test_release_notes_cover_the_app_version():
    import json
    with open(os.path.join(ROOT, "android", "app", "whats_new.json"), encoding="utf-8") as f:
        notes = json.load(f)
    # One version for both apps (B5-8): buildozer.spec and main.py read version.py.
    spec = open(os.path.join(ROOT, "android", "buildozer.spec"), encoding="utf-8").read()
    assert not re.search(r"^version = ", spec, re.M)
    pattern = re.search(r"^version\.regex = (.+)$", spec, re.M).group(1)
    assert re.search(r"^version\.filename = \.build/src/version\.py$", spec, re.M)
    import version as shared_version
    source = open(os.path.join(ROOT, "version.py"), encoding="utf-8").read()
    version = re.search(pattern, source).group(1)
    assert version == shared_version.__version__
    main = open(os.path.join(ROOT, "android", "app", "main.py"), encoding="utf-8").read()
    assert "APP_VERSION = version.__version__" in main
    assert notes[0]["version"] == version
    for release in notes:
        assert release["en"] and len(release["tr"]) == len(release["en"])


@pytest.mark.skipif(sys.platform == "win32", reason="Android is POSIX")
def test_forward_native_stderr_catches_child_programs(tmp_path):
    # In a separate process, because it takes over file descriptor 2.
    import subprocess
    script = tmp_path / "probe.py"
    script.write_text(
        "import subprocess, sys, time\n"
        f"sys.path.insert(0, {os.path.join(ROOT, 'android', 'app')!r})\n"
        "import android_env\n"
        "seen = []\n"
        "android_env.forward_native_stderr(seen.append)\n"
        "subprocess.run([sys.executable, '-c', 'import sys; sys.stderr.write(\"boom\\\\n\\\\n\")'])\n"
        "for _ in range(50):\n"
        "    if seen: break\n"
        "    time.sleep(0.05)\n"
        "print(seen)\n")
    out = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip() == "['boom']"


# --- crash_report -----------------------------------------------------------------

def test_crash_report_is_empty_after_a_clean_run(tmp_path):
    import crash_report
    assert crash_report.CrashReport(str(tmp_path)).take_previous() == ""


def test_crash_report_keeps_python_errors_until_the_next_start(tmp_path):
    import crash_report
    report = crash_report.CrashReport(str(tmp_path / "data"))
    try:
        {}["missing"]
    except KeyError as e:
        text = report.record(e, where="main loop")
    assert "KeyError: 'missing'" in text and "main loop" in text
    again = crash_report.CrashReport(str(tmp_path / "data"))
    previous = again.take_previous()
    assert "KeyError: 'missing'" in previous
    assert again.take_previous() == ""  # shown once


@pytest.mark.skipif(sys.platform == "win32", reason="Android is POSIX")
def test_crash_report_catches_a_native_crash(tmp_path):
    # In a separate process, because the process has to die.
    import subprocess
    script = tmp_path / "probe.py"
    script.write_text(
        "import ctypes, sys\n"
        f"sys.path.insert(0, {os.path.join(ROOT, 'android', 'app')!r})\n"
        "import crash_report\n"
        f"crash_report.CrashReport({str(tmp_path)!r}).watch_native()\n"
        "def deep_in_a_library():\n"
        "    ctypes.string_at(0)\n"
        "deep_in_a_library()\n")
    out = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=30)
    assert out.returncode != 0
    import crash_report
    previous = crash_report.CrashReport(str(tmp_path)).take_previous()
    assert "Segmentation fault" in previous and "deep_in_a_library" in previous


def test_new_log_lines_starts_after_the_last_reported_line():
    import crash_report
    log = "--------- beginning of crash\nE one\nE two\nE three\n"
    assert crash_report.new_log_lines(log, "") == ("E one\nE two\nE three", "E three")
    assert crash_report.new_log_lines(log, "E two") == ("E three", "E three")
    assert crash_report.new_log_lines(log, "E three") == ("", "E three")
    assert crash_report.new_log_lines(log, "gone from the buffer") == ("E one\nE two\nE three", "E three")
    assert crash_report.new_log_lines("", "E three") == ("", "E three")


def test_system_crashes_are_reported_once(tmp_path):
    import crash_report
    report = crash_report.CrashReport(str(tmp_path))
    assert report.new_system_crashes("F libc: Fatal signal 11") == "F libc: Fatal signal 11"
    assert report.new_system_crashes("F libc: Fatal signal 11") == ""
    assert report.new_system_crashes("F libc: Fatal signal 11\nE AndroidRuntime: FATAL EXCEPTION") == \
        "E AndroidRuntime: FATAL EXCEPTION"
    assert "FATAL EXCEPTION" in report.take_previous(extra="E AndroidRuntime: FATAL EXCEPTION")
    assert crash_report.tail("a\nb\nc", 2) == "b\nc"


def test_diagnostics_put_the_app_log_first_without_unpacking_noise():
    import crash_report
    android = "\n".join([f"09-26 16:26:26.914 1 2 V python  : extracting _python_bundle/x{i}.pyc"
                          for i in range(5000)] + ["09-26 16:27:00.000 1 2 I python  : UDSELFTEST tools ok"])
    text = crash_report.diagnostics("0.2.5", ["Fetching...", "Sign in to confirm you're not a bot"], android)
    assert text.startswith("Orbida 0.2.5\n\nApp log:\nFetching...")
    assert "extracting" not in text
    assert text.rstrip().endswith("UDSELFTEST tools ok")



# --- YouTube sign-in ----------------------------------------------------------------

SIGNED_IN = "PREF=f6=40000000; SID=abc; SAPISID=xyz/123; __Secure-3PAPISID=xyz/123; LOGIN_INFO=AFm:QUQ="


def test_youtube_cookie_header_is_parsed():
    import youtube_login
    cookies = youtube_login.parse_cookie_header(SIGNED_IN)
    assert cookies["SAPISID"] == "xyz/123" and cookies["LOGIN_INFO"] == "AFm:QUQ="
    assert youtube_login.signed_in(cookies)
    assert not youtube_login.signed_in(youtube_login.parse_cookie_header("PREF=1; VISITOR_INFO1_LIVE=x"))
    assert youtube_login.parse_cookie_header(None) == {}


def test_youtube_cookies_are_saved_for_yt_dlp(tmp_path):
    import http.cookiejar
    import youtube_login
    assert youtube_login.saved(str(tmp_path)) is None
    assert youtube_login.save(str(tmp_path), SIGNED_IN)
    path = youtube_login.saved(str(tmp_path))
    jar = http.cookiejar.MozillaCookieJar(path)
    jar.load()  # the format yt-dlp's cookiefile reads
    values = {c.name: (c.value, c.domain, c.secure) for c in jar}
    assert values["SAPISID"] == ("xyz/123", ".youtube.com", True)
    assert len(values) == 5
    youtube_login.forget(str(tmp_path))
    assert youtube_login.saved(str(tmp_path)) is None


def test_signed_out_session_is_not_saved(tmp_path):
    import youtube_login
    assert not youtube_login.save(str(tmp_path), "PREF=1; YSC=abc")
    assert not os.path.exists(youtube_login.cookie_path(str(tmp_path)))


def test_cookie_file_reaches_yt_dlp(tmp_path, fake_ydl, manager):
    import youtube_login
    youtube_login.save(str(tmp_path), SIGNED_IN)
    logic.set_platform_options({"cookiefile": youtube_login.saved(str(tmp_path))})
    manager.fetch_info("https://youtu.be/abc")
    assert fake_ydl.instances[0].opts["cookiefile"].endswith(youtube_login.COOKIE_FILE)


# --- Reddit sign-in (NSFW posts) ----------------------------------------------------

REDDIT_SIGNED_IN = "loid=abc; reddit_session=eyJ; token_v2=t; csv=2"


def test_reddit_cookies_are_saved_for_yt_dlp_next_to_youtube(tmp_path):
    import http.cookiejar
    import youtube_login
    folder = str(tmp_path)
    assert youtube_login.cookie_file(folder) is None
    assert not youtube_login.save(folder, "loid=abc; csv=2", youtube_login.REDDIT)  # signed out
    assert youtube_login.save(folder, REDDIT_SIGNED_IN, youtube_login.REDDIT)
    assert youtube_login.saved(folder) is None  # YouTube stays signed out
    path = youtube_login.cookie_file(folder)
    assert path == youtube_login.saved(folder, youtube_login.REDDIT)
    jar = http.cookiejar.MozillaCookieJar(path)
    jar.load()
    assert {(c.domain, c.name) for c in jar} >= {(".reddit.com", "reddit_session")}

    youtube_login.save(folder, SIGNED_IN)  # both signed in: one file holds both
    jar = http.cookiejar.MozillaCookieJar(youtube_login.cookie_file(folder))
    jar.load()
    assert {c.domain for c in jar} == {".reddit.com", ".youtube.com"}

    youtube_login.forget(folder, youtube_login.REDDIT)
    assert youtube_login.cookie_file(folder) == youtube_login.saved(folder)


def test_reddit_refusal_points_to_the_sign_in_unless_signed_in():
    import browser_cookies
    message = "[Reddit] 1xbqytb: Account authentication is required. Use --cookies-from-browser or --cookies"
    try:
        assert logic.explain_site_error(message) == logic.REDDIT_SIGN_IN_OFF
        logic.set_reddit_sign_in(browser_cookies.AppSignIn())
        assert logic.explain_site_error(message) == logic.SIGN_IN_REFUSED.format(site="Reddit")
        assert "cookiesfrombrowser" not in logic.base_ydl_options()  # the cookie file carries them
    finally:
        logic.set_reddit_sign_in(None)


def test_instagram_is_signed_in_in_the_app_too(tmp_path):
    import http.cookiejar
    import youtube_login
    folder = str(tmp_path)
    assert youtube_login.site_named("Instagram") is youtube_login.INSTAGRAM
    assert youtube_login.site_named("TikTok") is None
    assert not youtube_login.save(folder, "csrftoken=x; mid=y", youtube_login.INSTAGRAM)
    assert youtube_login.save(folder, "csrftoken=x; sessionid=s; ds_user_id=1", youtube_login.INSTAGRAM)
    assert youtube_login.save(folder, REDDIT_SIGNED_IN, youtube_login.REDDIT)
    jar = http.cookiejar.MozillaCookieJar(youtube_login.cookie_file(folder))
    jar.load()
    assert {c.domain for c in jar} == {".reddit.com", ".instagram.com"}


def test_an_instagram_refusal_points_to_the_in_app_sign_in():
    import browser_cookies
    import texts
    message = ("ERROR: [Instagram] DQ1abc: Requested content is not available, rate-limit reached or login "
               "required. Use --cookies, --cookies-from-browser")
    try:
        explained = logic.explain_site_error(message)
        assert logic.sign_in_offer(explained) == "Instagram"
        logic.set_reddit_sign_in(browser_cookies.AppSignIn(["Reddit"]))  # signed in to Reddit only
        assert logic.sign_in_offer(logic.explain_site_error(message)) == "Instagram"
        logic.set_reddit_sign_in(browser_cookies.AppSignIn(["Reddit", "Instagram"]))
        assert logic.explain_site_error(message) == logic.SIGN_IN_REFUSED.format(site="Instagram")
    finally:
        logic.set_reddit_sign_in(None)
    for key in ("signin.needed", "signin.not_here", "signin.ask_body", "signin.sign_in", "signin.signed_in",
                "signin.ok", "signin.signed_out", "instagram.sign_in_hint"):
        assert texts.TEXTS["en"].get(key) and texts.TEXTS["tr"].get(key), key


def test_session_download_can_be_paused_and_resumed():
    queue = events.EventQueue()
    seen, started, go = [], threading.Event(), threading.Event()

    class PausingManager(FakeManager):
        def download_video(self, url, options, progress_hook=None, log_callback=None, title=None,
                           cancel_event=None, info=None, pause_event=None):
            seen.append(pause_event)
            started.set()
            go.wait(5)
            logic.wait_while_paused(pause_event, cancel_event)  # as at each progress update
            return ItemResult(url, title, ItemStatus.COMPLETED, path="/x")

    session = worker.Session(PausingManager(), queue)
    analysis = AnalysisResult(title="A", items=[QueueItem(url="u1", title="One")])
    session.pause()  # from a job before: a new download starts unpaused
    session.download(analysis, worker.build_options(worker.VIDEO_AUDIO, "/dl"))
    assert not session.paused
    assert started.wait(5)
    session.pause()
    go.set()
    session.wait(0.5)
    assert session.busy and session.paused
    session.resume()
    session.wait(5)
    assert not session.busy and seen and seen[0] is session._pause


def test_android_texts_exist_in_every_language():
    import json
    with open(texts.LANGUAGES_FILE, encoding="utf-8") as f:
        more = json.load(f)
    assert set(more) | {"en", "tr"} == set(i18n.LANGUAGES)
    english = texts.TEXTS["en"]
    assert set(texts.TEXTS["tr"]) == set(english)
    for language, catalog in more.items():
        assert list(catalog) == list(english), language  # same keys, same order
        for key, text in catalog.items():
            assert text.strip(), (language, key)
            assert set(re.findall(r"\{\w+\}", text)) == set(re.findall(r"\{\w+\}", english[key])), (language, key)
    try:
        i18n.set_language("de")
        assert texts.t("settings.wifi_only") == "Nur über WLAN herunterladen"
        assert texts.t("signin.sign_in", site="Instagram") == "Bei Instagram anmelden"
        i18n.set_language("ja")
        assert texts.t("nav.settings") == i18n.tr("top.settings")
    finally:
        i18n.set_language("en")


def test_reddit_sign_in_texts_exist_in_english_and_turkish():
    import texts
    for key in ("reddit_login.section", "reddit_login.sign_in", "reddit_login.sign_in_hint",
                "reddit_login.signed_in", "reddit_login.ok", "reddit_login.signed_out",
                "reddit_login.ask_title", "reddit_login.ask_body"):
        assert texts.TEXTS["en"].get(key) and texts.TEXTS["tr"].get(key), key


# --- browser_route: YouTube through the phone's browser engine -----------------------


class FakeBridge:
    """Answers like BrowserFetch.java would, without a WebView."""

    def __init__(self, status=200, body=b"<html>ok</html>", headers=None, token="TOKEN"):
        self.status, self.body, self.token = status, body, token
        self.headers = headers or {"content-type": "text/html", "content-encoding": "gzip"}
        self.requests, self.bindings = [], []

    def fetch(self, method, url, headers, body_base64, timeout, credentials="include"):
        import base64
        import json
        self.requests.append((method, url, headers, body_base64, credentials))
        return [str(self.status), json.dumps(self.headers), base64.b64encode(self.body).decode(), url]

    def mint(self, binding, timeout):
        self.bindings.append(binding)
        return ["1", self.token] if self.token else ["0", "mint: BotGuard did not load"]


@pytest.fixture
def route():
    import browser_route
    yield browser_route
    browser_route.disable()


def test_route_takes_only_youtube_pages_and_api(route):
    assert route.wants("https://www.youtube.com/watch?v=abc")
    assert route.wants("https://www.youtube.com/youtubei/v1/player?prettyPrint=false")
    assert not route.wants("https://www.youtube.com/s/player/abc/player_ias.vflset/en_US/base.js")
    assert not route.wants("https://rr3---sn-abc.googlevideo.com/videoplayback?id=1")
    assert not route.wants("https://m.youtube.com/watch?v=abc")
    assert not route.wants("http://www.youtube.com/watch?v=abc")


def test_route_leaves_browser_headers_to_the_browser(route):
    headers = route.browser_headers({"User-Agent": "yt-dlp", "Cookie": "a=b", "Origin": "https://www.youtube.com",
                                     "Sec-Fetch-Mode": "navigate", "X-YouTube-Client-Name": "1",
                                     "Content-Type": "application/json"})
    assert headers == {"X-YouTube-Client-Name": "1", "Content-Type": "application/json"}
    assert route.response_headers('{"content-encoding": "br", "content-length": "9", "x-a": "1"}') == {"x-a": "1"}


def test_route_fetches_the_watch_page_without_old_cookies(route):
    assert route.credentials("https://www.youtube.com/watch?v=abc&bpctr=1") == "omit"
    assert route.credentials("https://www.youtube.com/youtubei/v1/player") == "include"


def test_desktop_user_agent_keeps_the_webview_version(route):
    agent = ("Mozilla/5.0 (Linux; Android 13; 22111317PG Build/TKQ1; wv) AppleWebKit/537.36 (KHTML, like Gecko) "
             "Version/4.0 Chrome/129.0.6668.100 Mobile Safari/537.36")
    desktop = route.desktop_user_agent(agent)
    assert "Chrome/129.0.6668.100" in desktop and "Android" not in desktop and "Mobile" not in desktop
    assert "Chrome/" in route.desktop_user_agent(None)


def test_yt_dlp_sends_youtube_requests_through_the_route_only_when_enabled(route):
    import yt_dlp
    from yt_dlp.networking import Request
    bridge = FakeBridge()
    with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
        route.enable(bridge)
        before = route.request_count()
        with ydl.urlopen(Request("https://www.youtube.com/youtubei/v1/player", data=b'{"videoId": "abc"}',
                                 headers={"User-Agent": "x", "X-YouTube-Client-Name": "1"})) as response:
            assert response.read() == b"<html>ok</html>"
            assert response.status == 200
            assert "content-encoding" not in {k.lower() for k in response.headers.keys()}
        method, url, headers, body, credentials = bridge.requests[0]
        assert method == "POST" and url.endswith("/youtubei/v1/player")
        assert headers.get("X-Youtube-Client-Name", headers.get("X-YouTube-Client-Name")) == "1"
        assert not any(name.lower() == "user-agent" for name in headers)
        assert body == "eyJ2aWRlb0lkIjogImFiYyJ9" and credentials == "include"
        assert route.request_count() == before + 1
        route.disable()
        handler = ydl._request_director.handlers["UDBrowser"]
        with pytest.raises(Exception):
            handler.validate(Request("https://www.youtube.com/watch?v=abc"))
    assert len(bridge.requests) == 1


def test_route_reports_http_errors_like_yt_dlp_does(route):
    import yt_dlp
    from yt_dlp.networking.exceptions import HTTPError
    route.enable(FakeBridge(status=429, body=b"slow down"))
    with yt_dlp.YoutubeDL({"quiet": True}) as ydl, pytest.raises(HTTPError) as error:
        ydl.urlopen("https://www.youtube.com/watch?v=abc")
    assert error.value.status == 429


def test_route_failure_is_a_transport_error(route):
    import yt_dlp
    from yt_dlp.networking.exceptions import TransportError

    class Broken(FakeBridge):
        def fetch(self, *args, **kwargs):
            return ["0", "fetch: TypeError: Failed to fetch"]

    route.enable(Broken())
    with yt_dlp.YoutubeDL({"quiet": True}) as ydl, pytest.raises(TransportError, match="Failed to fetch"):
        ydl.urlopen("https://www.youtube.com/watch?v=abc")


def _pot_request(route, client="WEB", video_id="dQw4w9WgXcQ"):
    from yt_dlp.extractor.youtube.pot.provider import PoTokenContext, PoTokenRequest
    return PoTokenRequest(context=PoTokenContext.GVS, innertube_context={"client": {"clientName": client}},
                          video_id=video_id, visitor_data="Cgt2aXNpdG9y", _gvs_bind_to_video_id=True)


def _provider(route):
    return route.BrowserPTP(ie=None, logger=None, settings={})


def test_po_tokens_come_from_the_browser_page_uncached(route):
    bridge = FakeBridge(token="MlTOKEN")
    route.enable(bridge)
    provider = _provider(route)
    assert provider.is_available()
    response = provider._real_request_pot(_pot_request(route))
    assert response.po_token == "MlTOKEN" and response.expires_at == 0
    assert bridge.bindings == ["dQw4w9WgXcQ"]


def test_po_token_provider_is_off_without_the_route_and_reports_failures(route):
    from yt_dlp.extractor.youtube.pot.provider import PoTokenProviderError
    provider = _provider(route)
    assert not provider.is_available()
    route.enable(FakeBridge(token=None))
    with pytest.raises(PoTokenProviderError, match="BotGuard"):
        provider._real_request_pot(_pot_request(route))


def test_browser_page_defines_what_the_bridges_call(route):
    for name in ("window.__udFetch", "window.__udMint", "UdBridge.done", "UdBridge.fail", "GenerateIT"):
        assert name in route.PAGE_HTML
    assert route.PAGE_HTML.startswith("<!doctype html>")


def test_browser_fetch_java_matches_the_python_side(route):
    java = open(os.path.join(ROOT, "android", "java", "io", "github", "dordeorz", "universaldownloader",
                             "BrowserFetch.java"), encoding="utf-8").read()
    assert "package io.github.dordeorz.universaldownloader;" in java
    assert '"UdBridge"' in java and "@JavascriptInterface" in java
    assert "public static boolean start(" in java and "public static String[] run(" in java
    assert "onRenderProcessGone" in java  # a lost page process must not take the app down
    spec = open(os.path.join(ROOT, "android", "buildozer.spec"), encoding="utf-8").read()
    assert re.search(r"^android\.add_src = java$", spec, re.M)
    assert "io.github.dordeorz.universaldownloader.BrowserFetch" in open(
        os.path.join(ROOT, "android", "app", "browser_route.py"), encoding="utf-8").read()


def test_browser_route_texts_are_translated():
    for language in ("en", "tr"):
        table = texts.TEXTS[language]
        for key in ("youtube.via_browser", "youtube.browser_count", "youtube.ok_button"):
            assert table[key]
        assert "{count}" in table["youtube.browser_count"]


def test_webview_minidump_does_not_push_the_crash_out_of_the_report():
    import crash_report
    log = "\n".join(["09-26 17:54:06.100  6423  6423 E AndroidRuntime: FATAL EXCEPTION: main",
                     "09-26 17:54:07.188  6423  6423 F crashpad: -----BEGIN CRASHPAD MINIDUMP-----"]
                    + ["09-26 17:54:07.206  6423  6423 F crashpad: )iyJD'EEst-x1NwT~jeR&N7T$ut]4(O7"] * 500
                    + ["09-26 17:54:07.300  6423  6423 F crashpad: -----END CRASHPAD MINIDUMP-----"])
    new, last = crash_report.new_log_lines(log, "")
    assert "FATAL EXCEPTION" in crash_report.tail(new, 150)
    assert len(new.splitlines()) == 3 and "END CRASHPAD" in last


# --- updates: new versions from GitHub releases ------------------------------------


def _release(tag, apk=True, draft=False, prerelease=False, digest=None, size=10):
    assets = [{"name": "Orbida-setup.exe", "browser_download_url": "https://x/setup.exe", "size": 5}]
    if apk:
        version = tag.split("-v")[-1]
        asset = {"name": f"Orbida-{version}.apk", "size": size,
                 "browser_download_url": f"https://x/{version}.apk"}
        if digest:
            asset["digest"] = digest
        assets.append(asset)
    return {"tag_name": tag, "draft": draft, "prerelease": prerelease, "body": "## New\n- **Faster**",
            "html_url": f"https://x/{tag}", "assets": assets}


def test_update_versions_are_parsed_from_tags():
    import self_update as updates
    assert updates.parse_version("orbida-v1.2.10") == (1, 2, 10)
    assert updates.parse_version("1.0.0") == (1, 0, 0)
    assert updates.parse_version("v1.0.2") == (1, 0, 2)
    assert updates.parse_version("android-preview-57") is None
    assert updates.parse_version("") is None


def test_update_requests_use_the_proxy_set_for_downloads(monkeypatch):
    import logic
    import self_update as updates
    opened = []
    monkeypatch.setattr(logic, "open_through_proxy", lambda url, headers, timeout: opened.append((url, headers)))
    logic.set_network_options("socks5://127.0.0.1:1080")
    try:
        updates._open("https://api.github.com/x", 5, accept="application/json")
    finally:
        logic.set_network_options("")
    assert opened == [("https://api.github.com/x", {"User-Agent": updates.USER_AGENT, "Accept": "application/json"})]


def test_update_picks_the_newest_published_release_with_an_apk():
    import self_update as updates
    releases = [
        _release("orbida-v1.3.0", draft=True),
        _release("orbida-v1.2.5", prerelease=True),
        _release("orbida-v1.2.0", apk=False),       # APK still being built
        _release("orbida-v1.1.0", digest="sha256:ABC"),
        _release("orbida-v1.0.1"),
        _release("v1.0.9"),                          # the old Windows app's tags
        {"tag_name": "android-preview-57", "assets": []},
        "not a release",
    ]
    update = updates.pick(releases, "1.0.0")
    assert update.version == "1.1.0" and update.tag == "orbida-v1.1.0"
    assert update.url == "https://x/1.1.0.apk" and update.name == "Orbida-1.1.0.apk"
    assert update.sha256 == "abc" and update.size == 10
    assert updates.pick(releases, "1.1.0") is None
    assert updates.pick([], "1.0.0") is None


def test_update_accepts_the_published_apk_names():
    import self_update as updates
    for name in ("Orbida-1.0.0.apk", "Orbida-1.0.0-android-arm64-v8a.apk"):
        assert updates.APK_NAME.match(name)
    for name in ("Orbida-Setup-1.0.0.exe", "UniversalDownloader-android-preview-arm64-v8a.apk", "SHA256SUMS.txt"):
        assert not updates.APK_NAME.match(name)
    workflow = open(os.path.join(ROOT, ".github", "workflows", "android.yml"), encoding="utf-8").read()
    assert 'cp bin/*.apk "../apk/Orbida-$version-android-${{ matrix.arch }}.apk"' in workflow
    assert "workflow_call:" in workflow and "value: ${{ jobs.apk.outputs.signed }}" in workflow


def test_update_install_pieces_are_in_the_build():
    spec = open(os.path.join(ROOT, "android", "buildozer.spec"), encoding="utf-8").read()
    assert "REQUEST_INSTALL_PACKAGES" in re.search(r"^android.permissions = (.+)$", spec, re.M).group(1)
    assert re.search(r"^android.release_artifact = apk$", spec, re.M)
    java = os.path.join(ROOT, "android", "java", "io", "github", "dordeorz", "universaldownloader",
                        "UpdateInstaller.java")
    source = open(java, encoding="utf-8").read()
    assert "public static void install(final Activity activity, final String apkPath)" in source
    assert "public static String status()" in source
    main = open(os.path.join(ROOT, "android", "app", "main.py"), encoding="utf-8").read()
    assert 'autoclass("io.github.dordeorz.universaldownloader.UpdateInstaller")' in main
    assert "import self_update" in main  # not "updates": the Windows app has a root updates.py


def test_update_notes_become_plain_text():
    import self_update as updates
    notes = "## What's new\r\n- **Faster** lists\n* `code` and [a link](https://x)\n\n\n\nEnd"
    assert updates.short_notes(notes) == "What's new\n•  Faster lists\n•  code and a link\n\nEnd"
    long = "\n".join(f"line {i}" for i in range(500))
    cut = updates.short_notes(long, limit=100)
    assert len(cut) <= 102 and cut.endswith("\n…")


@pytest.fixture
def served(tmp_path):
    """A local web server for ``tmp_path/www``; yields (folder, base URL)."""
    import functools
    import http.server
    www = tmp_path / "www"
    www.mkdir()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(www))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield www, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _served_update(www, base, data, **changes):
    import hashlib
    import self_update as updates
    (www / "o.apk").write_bytes(data)
    fields = dict(version="1.1.0", tag="orbida-v1.1.0", notes="", page="", url=f"{base}/o.apk",
                  size=len(data), sha256=hashlib.sha256(data).hexdigest(),
                  name="Orbida-1.1.0-android-arm64-v8a.apk")
    fields.update(changes)
    return updates.Update(**fields)


def test_update_downloads_and_checks_the_file(served, tmp_path):
    import self_update as updates
    www, base = served
    data = os.urandom(600 * 1024)
    seen = []
    path = updates.download(_served_update(www, base, data), str(tmp_path / "dl"),
                            progress=lambda done, total: seen.append((done, total)))
    assert open(path, "rb").read() == data and path.endswith("Orbida-1.1.0-android-arm64-v8a.apk")
    assert seen[-1] == (len(data), len(data))
    assert os.listdir(tmp_path / "dl") == ["Orbida-1.1.0-android-arm64-v8a.apk"]  # no .part left


def test_update_download_rejects_a_changed_file(served, tmp_path):
    import self_update as updates
    www, base = served
    with pytest.raises(updates.UpdateError, match="SHA-256"):
        updates.download(_served_update(www, base, b"x" * 1000, sha256="0" * 64), str(tmp_path / "dl"))
    with pytest.raises(updates.UpdateError, match="stopped early"):
        updates.download(_served_update(www, base, b"x" * 1000, size=2000, sha256=""), str(tmp_path / "dl"))
    with pytest.raises(updates.UpdateError):
        updates.download(_served_update(www, base, b"x", url=f"{base}/missing.apk"), str(tmp_path / "dl"))
    assert os.listdir(tmp_path / "dl") == []


def test_update_download_can_be_cancelled(served, tmp_path):
    import self_update as updates
    www, base = served
    with pytest.raises(updates.Cancelled):
        updates.download(_served_update(www, base, b"x" * 1000), str(tmp_path / "dl"), cancelled=lambda: True)
    assert os.listdir(tmp_path / "dl") == []


def test_update_check_reads_the_releases_list(served):
    import json
    import self_update as updates
    www, base = served
    (www / "releases.json").write_text(json.dumps([_release("orbida-v2.0.0"), _release("orbida-v1.5.0")]))
    assert updates.check("1.0.0", url=f"{base}/releases.json").version == "2.0.0"
    assert updates.check("2.0.0", url=f"{base}/releases.json") is None
    with pytest.raises(updates.UpdateError):
        updates.check("1.0.0", url=f"{base}/missing.json")


def test_old_update_files_are_removed(tmp_path):
    import self_update as updates
    for name in ("Orbida-1.0.0.apk", "Orbida-1.1.0.apk.part", "keep.txt"):
        (tmp_path / name).write_text("x")
    updates.remove_old(str(tmp_path), keep=str(tmp_path / "Orbida-1.0.0.apk"))
    assert sorted(os.listdir(tmp_path)) == ["Orbida-1.0.0.apk", "keep.txt"]
    updates.remove_old(str(tmp_path / "missing"))  # no folder yet: nothing to do


def test_navigation_has_download_as_the_round_middle_tab():
    kv = open(os.path.join(ROOT, "android", "app", "layout.py"), encoding="utf-8").read()
    bar = kv[kv.index("id: nav"):kv.index("<NavTab>")]
    assert re.findall(r'name: "(\w+)"', bar) == ["history", "home", "settings"]
    assert bar.index("main: True") > bar.index('name: "home"')
    main = open(os.path.join(ROOT, "android", "app", "main.py"), encoding="utf-8").read()
    assert 'order = ["history", "home", "settings"]' in main  # slides go the way the tabs are laid out


def test_recent_counts_files_still_there_from_the_last_week(tmp_path):
    import history
    log = history.History(str(tmp_path / "history.json"))
    now = 1_760_000_000
    for name, size, age_days in (("new.mp4", 3_000_000, 1), ("old.mp4", 5_000_000, 9), ("gone.mp3", 0, 2),
                                 ("song.mp3", 2_000_000, 6.5)):
        path = tmp_path / name
        if name != "gone.mp3":
            path.write_bytes(b"x" * size)
        log.add(name, str(path), now=now - age_days * 86400)
    assert log.recent(7, now=now) == (2, 5_000_000)
    assert history.format_size(0) == "0 MB"
    assert history.format_size(5_000_000) == "5 MB"
    assert history.format_size(1_400_000_000) == "1.4 GB"


def test_pure_black_is_off_by_default_and_saved(tmp_path):
    path = str(tmp_path / "settings.json")
    assert app_settings.load(path).pure_black is False
    app_settings.save(path, app_settings.AppSettings(pure_black=True))
    assert app_settings.load(path).pure_black is True


# --- background downloads -----------------------------------------------------------


def test_build_hook_adds_the_download_service_once():
    sys.path.insert(0, os.path.join(ROOT, "android"))
    try:
        import p4a_hook
    finally:
        sys.path.pop(0)
    manifest = '<manifest>\n  <application>\n    <activity />\n  </application>\n</manifest>\n'
    once = p4a_hook.add_service(manifest)
    assert once.count("DownloadService") == 1
    assert 'android:foregroundServiceType="dataSync"' in once
    assert once.index("DownloadService") < once.index("</application>")
    assert p4a_hook.add_service(once) == once
    spec = open(os.path.join(ROOT, "android", "buildozer.spec"), encoding="utf-8").read()
    assert "p4a.hook = p4a_hook.py" in spec
    for permission in ("FOREGROUND_SERVICE", "FOREGROUND_SERVICE_DATA_SYNC", "POST_NOTIFICATIONS"):
        assert re.search(rf"^android\.permissions = .*\b{permission}\b", spec, re.M)
    java = open(os.path.join(ROOT, "android", "java", "io", "github", "dordeorz", "universaldownloader",
                             "DownloadService.java"), encoding="utf-8").read()
    for method in ("start(Context context, String channel, String newTitle, String newText, int newPercent)",
                   "update(Context context, String newTitle, String newText, int newPercent,\n"
                   "                              boolean newPaused)",
                   "stop(Context context)", "done(Context context, String newTitle, String newText)",
                   "clearDone(Context context)",
                   "setLabels(String pause, String resume, String cancel, String open)"):
        assert f"public static void {method}" in java
    assert "public static String takeAction()" in java
    # The buttons reach the service, which keeps the action for Python (B4-1).
    for action in ("PAUSE", "RESUME", "CANCEL"):
        assert f"ACTION_{action}.equals(pressed)" in java
    assert java.count("builder.addAction(") == 3


class FakeService:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *args: self.calls.append((name, args[1:]))


def test_download_notice_throttles_progress(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(android_env, "_activity", lambda: "activity")
    notice = android_env.DownloadNotice(clock=lambda: now[0])
    notice._service = service = FakeService()
    assert not notice.update("t", "x", 5)  # not running yet
    notice.start("Downloads", "Starting", labels=("Pause", "Resume", "Cancel", "Open"))
    notice.start("Downloads", "Again")  # already running
    assert [c[0] for c in service.calls] == ["clearDone", "setLabels", "start"]
    assert service.calls[1] == ("setLabels", ("Resume", "Cancel", "Open"))  # args[1:]: the first is "Pause"
    assert not notice.update("t", "10%", 10)  # too soon
    assert notice.update("t", "10%", 10, force=True)
    now[0] += 2
    assert not notice.update("t", "10%", 10)  # nothing changed
    assert notice.update("t", "60%", 60.7)
    assert service.calls[-1] == ("update", ("t", "60%", 60, False))
    assert notice.update("t", "60%", 60, paused=True)  # Pause turns into Resume at once
    assert service.calls[-1] == ("update", ("t", "60%", 60, True))
    notice.stop("Done", "1 completed")
    assert [c[0] for c in service.calls[-2:]] == ["stop", "done"]
    assert not notice.running
    notice.stop("Done")  # not running: nothing happens
    assert service.calls[-1][0] == "done" and len(service.calls) == 8


def test_notification_buttons_reach_the_app(monkeypatch):
    monkeypatch.setattr(android_env, "_activity", lambda: "activity")
    notice = android_env.DownloadNotice()
    assert notice.take_action() == ""  # no service yet

    class Service:
        pressed = "pause"

        def takeAction(self):
            action, self.pressed = self.pressed, ""
            return action
    notice._service = Service()
    assert notice.take_action() == "pause" and notice.take_action() == ""


_QUEUE_PROBE = """
import json, os, sys
sys.path[:0] = [{app!r}, {root!r}]
from kivy.config import Config
Config.set("graphics", "width", "412")
Config.set("graphics", "height", "892")
import md_patches
md_patches.disable_hover()
import main
from kivy.clock import Clock
from kivy.core.window import Window
from lite import LiteRow
from playlist import AnalysisResult, QueueItem
from results import ItemResult, ItemStatus, JobSummary

app = main.UniversalDownloaderApp()
result = {{}}

class Notice:
    running = False
    def __init__(self):
        self.calls = []
    def start(self, channel, title, text="", percent=-1, labels=None):
        self.running = True
        self.calls.append(["start", channel])
        self.labels = labels
    def update(self, title, text="", percent=-1, force=False, paused=False):
        self.calls.append(["update", percent])
    def take_action(self):
        return ""
    def stop(self, title=None, text=""):
        self.running = False
        self.calls.append(["stop", title])

def probe(*_):
    notice = app._notice = Notice()
    # A song opened inside a YouTube Mix: only the song is analyzed, the Mix is offered.
    seen = []
    class Session:
        def analyze(self, text, keep_mix=False):
            seen.append([text, keep_mix])
            return True
    real_session, app.session = app.session, Session()
    mix = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ"
    app.ids.url.text = mix
    app.analyze()
    song = QueueItem(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", title="Song")
    app._on_analysis_done(AnalysisResult(title="Song", items=[song], is_playlist=False), "")
    result["mix_shown"] = app.ids.btn_mix.parent is not None
    result["mix_text"] = app.ids.media_sub.text == app.tr("mix.offer")
    app.download_mix()
    result["mix_seen"] = seen
    result["mix_hidden"] = app.ids.btn_mix.parent is None
    app.job = None
    app._on_analysis_done(AnalysisResult(title="Mix", items=[song, song], is_playlist=True), "")
    result["mix_after_list"] = app.ids.btn_mix.parent is None
    app.session = real_session
    # A playlist with one video downloaded before.
    app.history.add("Old", os.path.join(os.getcwd(), "old.mp4"), url="https://www.youtube.com/watch?v=aaaaaaaaaaa")
    items = [QueueItem(url=f"https://www.youtube.com/watch?v={{c * 11}}", title=f"Video {{c}}") for c in "abc"]
    app.ids.url.text = "https://www.youtube.com/playlist?list=PL1"
    app._on_analysis_done(AnalysisResult(title="List", items=items, is_playlist=True), "")
    result["chosen"] = [i.title for i in app.chosen]
    result["pick_shown"] = app.ids.btn_pick.parent is not None
    app.choose_videos()
    dialog = [w for w in Window.children if type(w).__name__ == "MDDialog"][0]
    rows = [w for w in dialog.walk() if isinstance(w, LiteRow)]
    result["rows"] = [r.headline for r in rows]
    rows[0].dispatch("on_release")  # tick the old one too
    rows[1].dispatch("on_release")  # untick Video b
    done = [w for w in dialog.walk() if type(w).__name__ == "MDButton"][-1]
    done.dispatch("on_release")
    result["chosen_after"] = [i.title for i in app.chosen]
    # A download is running: the field queues links and the service runs.
    app.job = "download"
    app.set_busy(True)
    result["started"] = list(notice.calls)
    app._on_item_started(1, 2, "Video a")
    app._on_progress(0.5, "50%", "")
    app.ids.url.text = "https://example.com/next"
    app.analyze()
    result["queue"] = list(app.link_queue)
    result["url_free"] = not app.ids.url.disabled
    analyzed = []
    app.analyze = lambda: (analyzed.append(app.ids.url.text), setattr(app, "job", "analyze"))
    app._paused = True
    summary = JobSummary()
    summary.add(ItemResult(url="u", title="Video a", status=ItemStatus.COMPLETED, path="p"))
    app._on_job_done(summary)
    result["kept_after_first"] = notice.running
    Clock.schedule_once(after_queue, 0.3)

def after_queue(*_):
    notice = app._notice
    result["analyzed"] = app.ids.url.text
    result["expected_done"] = app.tr("summary.complete")
    result["running_while_next_analyzes"] = notice.running
    app._on_analysis_failed("no luck")
    Clock.schedule_once(finish, 0.3)

def finish(*_):
    notice = app._notice
    result["running_at_end"] = notice.running
    result["calls"] = notice.calls
    print("UIPROBE " + json.dumps(result), flush=True)
    app.stop()

orig = app.on_start
def on_start():
    orig()
    Clock.schedule_once(probe, 2)
app.on_start = on_start
app.run()
"""


@pytest.mark.skipif(sys.platform == "win32" or not os.environ.get("DISPLAY"), reason="needs a Linux display")
def test_playlist_picker_queue_and_background_service(tmp_path):
    import importlib.util
    import json
    import subprocess
    if importlib.util.find_spec("kivymd") is None:
        pytest.skip("KivyMD (the Android UI toolkit) is not installed")
    script = tmp_path / "probe.py"
    script.write_text(_QUEUE_PROBE.format(app=os.path.join(ROOT, "android", "app"), root=ROOT))
    (tmp_path / "config").mkdir()
    (tmp_path / "old.mp4").write_bytes(b"x")
    env = dict(os.environ, KIVY_HOME=str(tmp_path / "kivy"), XDG_CONFIG_HOME=str(tmp_path / "config"),
               HOME=str(tmp_path), KIVY_NO_ARGS="1")
    try:
        out = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=120, env=env,
                             cwd=tmp_path)
    except subprocess.TimeoutExpired as e:
        output = f"{(e.stdout or b'')[-4000:]!r} {(e.stderr or b'')[-6000:]!r}"
        raise AssertionError(f"the probe did not finish: {output}") from e
    line = next((x for x in out.stdout.splitlines() if x.startswith("UIPROBE ")), None)
    assert line, out.stdout[-3000:] + out.stderr[-3000:]
    r = json.loads(line[len("UIPROBE "):])
    mix = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ"
    assert r["mix_shown"] and r["mix_text"] and r["mix_hidden"] and r["mix_after_list"]
    assert r["mix_seen"] == [[mix, False], [mix, True]]
    assert r["chosen"] == ["Video b", "Video c"]  # Video a was downloaded before
    assert r["pick_shown"]
    assert r["rows"][0].startswith("Video a") and len(r["rows"]) == 3
    assert r["chosen_after"] == ["Video a", "Video c"]
    assert r["started"] == [["start", texts.t("notify.channel")]]
    assert r["queue"] == ["https://example.com/next"] and r["url_free"]
    assert r["kept_after_first"] and r["running_while_next_analyzes"]
    assert not r["running_at_end"]
    # One service for the whole queue, and a "finished" notice since the app is in the background.
    assert [c[0] for c in r["calls"]].count("start") == 1
    assert r["analyzed"] == "https://example.com/next"
    assert r["calls"][-1] == ["stop", r["expected_done"]]
    assert ["update", 50] in r["calls"]


_BACK_PROBE = """
import json, os, sys
sys.path[:0] = [{app!r}, {root!r}]
from kivy.config import Config
Config.set("graphics", "width", "412")
Config.set("graphics", "height", "892")
import md_patches
md_patches.disable_hover()
import filenames
import main
from kivy.clock import Clock
from kivy.core.window import Window
from kivymd.uix.dialog import MDDialog
from kivymd.uix.textfield import MDTextFieldHintText
from playlist import AnalysisResult, QueueItem

app = main.UniversalDownloaderApp()
result = {{}}

def is_open():
    return [w for w in Window.children if isinstance(w, MDDialog) and w._is_open]

def probe(*_):
    # Back: closes a dialog first, then returns to Download, then leaves.
    app.go_to("settings")
    app._dialog("Title", "Body")
    result["dialog_closed"] = app._on_key(Window, 27) and not is_open()
    result["still_settings"] = app.ids.screens.current == "settings"
    result["to_home"] = app._on_key(Window, 27) and app.ids.screens.current == "home"
    result["leaves_from_home"] = app._on_key(Window, 27)
    # A link shared while a download runs waits in the queue.
    app.job = "download"
    app.set_busy(True)
    app.ids.url.text = "https://example.com/typed"
    app.tools_ready = True
    app._on_shared_text("look https://example.com/shared")
    result["queue"] = list(app.link_queue)
    result["field_kept"] = app.ids.url.text
    app.link_queue = []
    app.job = None
    app.set_busy(False)
    # Low free space is told before a download starts.
    started = []
    class Session:
        paused = False
        def download(self, *args, **kwargs):
            started.append(True)
            return True
        def cancel(self):
            pass
    real_session, app.session = app.session, Session()
    app.analysis = AnalysisResult(title="Clip", items=[QueueItem(url="https://e.com/c", title="Clip")])
    app.chosen = list(app.analysis.items)
    app.download_dir = os.getcwd()
    filenames.low_space_mb = lambda folder: 300
    app._log_lines.clear()
    app.download()
    result["low_space_logged"] = app.tr("folder.low_space", mb=300) in app._log_lines
    result["download_started"] = bool(started)
    # Wi-Fi only: on mobile data a download asks first.
    app.job = None
    app.set_busy(False)
    started.clear()
    app.settings.wifi_only = True
    main.android_env.is_metered = lambda: True
    app.download()
    result["wifi_asked"] = not started and bool(is_open())
    for dialog in is_open():
        dialog.dismiss()
    app.download(mobile_data_ok=True)
    result["wifi_anyway"] = bool(started) and app._mobile_data_ok
    app.settings.wifi_only = False
    app.session = real_session
    app.job = None
    app.set_busy(False)
    # An analysis is cancelled with the Download button (it reads Cancel meanwhile).
    class Reading:
        dropped = False
        def analyze(self, text, keep_mix=False):
            return True
        def cancel_analysis(self):
            self.dropped = True
    real_session, app.session = app.session, Reading()
    app.ids.url.text = "https://www.youtube.com/playlist?list=PLlong"
    app.analyze()
    result["cancel_offered"] = (app.ids.download_text.text == app.tr("action.cancel")
                                and not app.ids.btn_download.disabled)
    app.download()
    result["analysis_cancelled"] = app.session.dropped and app.job is None
    result["cancel_shown"] = app.ids.media_title.text == app.tr("log.analysis_cancelled")
    app._on_analysis_done(AnalysisResult(title="Late", items=[QueueItem(url="https://e.com/l", title="Late")]), "")
    result["late_dropped"] = app.analysis is None
    app.session = real_session
    # The trim fields' hints in Vietnamese keep both words.
    app._change_language("vi")
    Clock.schedule_once(hints, 0.5)

def hints(*_):
    result["hints"] = [sorted({{w.text for w in app.ids[name].walk(restrict=True)
                                if isinstance(w, MDTextFieldHintText)}})
                       for name in ("trim_start", "trim_end")]
    print("UIPROBE " + json.dumps(result), flush=True)
    app.stop()

orig = app.on_start
def on_start():
    orig()
    Clock.schedule_once(probe, 2)
app.on_start = on_start
app.run()
"""


@pytest.mark.skipif(sys.platform == "win32" or not os.environ.get("DISPLAY"), reason="needs a Linux display")
def test_back_key_shared_link_low_space_and_trim_hints(tmp_path):
    import importlib.util
    import json
    import subprocess
    if importlib.util.find_spec("kivymd") is None:
        pytest.skip("KivyMD (the Android UI toolkit) is not installed")
    script = tmp_path / "probe.py"
    script.write_text(_BACK_PROBE.format(app=os.path.join(ROOT, "android", "app"), root=ROOT), encoding="utf-8")
    (tmp_path / "config").mkdir()
    env = dict(os.environ, KIVY_HOME=str(tmp_path / "kivy"), XDG_CONFIG_HOME=str(tmp_path / "config"),
               HOME=str(tmp_path), KIVY_NO_ARGS="1")
    out = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=120, env=env,
                         cwd=tmp_path)
    line = next((x for x in out.stdout.splitlines() if x.startswith("UIPROBE ")), None)
    assert line, out.stdout[-3000:] + out.stderr[-3000:]
    r = json.loads(line[len("UIPROBE "):])
    assert r["dialog_closed"] and r["still_settings"] and r["to_home"]
    assert r["leaves_from_home"] is False  # Android's default: the app closes
    assert r["queue"] == ["https://example.com/shared"]
    assert r["field_kept"] == "https://example.com/typed"
    assert r["low_space_logged"] and r["download_started"]
    assert r["wifi_asked"] and r["wifi_anyway"]
    assert r["hints"] == [["Bắt đầu"], ["Kết thúc"]]
    assert r["cancel_offered"] and r["analysis_cancelled"] and r["cancel_shown"] and r["late_dropped"]
