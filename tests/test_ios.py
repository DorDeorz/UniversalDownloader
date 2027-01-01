"""The iPhone app's Python side (ios/app), with stand-ins for the native parts."""

import importlib.util
import json
import os
import re
import subprocess
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IOS = os.path.join(ROOT, "ios")


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(IOS, path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Native:
    """Stands in for OrbidaCore.c."""

    def __init__(self):
        self.calls = []
        self.stopped = threading.Event()

    def tool(self, name, argv, out, err):
        self.calls.append(argv)
        if "-loop" in argv:
            return 255 if self.stopped.wait(10) else 0
        os.write(out, b"x" * 300_000 if "-big" in argv else b"ffmpeg version 7.1\n")
        os.write(err, b"note\n")
        return 1 if "-fail" in argv else 0

    def stop(self, name):
        self.stopped.set()

    def js(self, source):
        return ("out\n", None) if source == "good" else ("", "SyntaxError: bad")


@pytest.fixture
def process(monkeypatch):
    module = load("app/ios_process.py", "ios_process_under_test")
    module.native = Native()
    monkeypatch.setattr(subprocess, "Popen", subprocess.Popen)  # put back after the test
    module.install(module.native)
    return module


def test_a_program_is_run_inside_the_app(process):
    result = subprocess.run(["/orbida/ffmpeg", "-version"], capture_output=True, text=True, timeout=10)
    assert (result.returncode, result.stdout, result.stderr) == (0, "ffmpeg version 7.1\n", "note\n")
    assert process.native.calls == [["/orbida/ffmpeg", "-version"]]
    assert subprocess.run(["ffprobe", "-fail"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 1


def test_more_output_than_a_pipe_holds(process):
    result = subprocess.run(["ffmpeg", "-big"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=10)
    assert len(result.stdout) == 300_000 + len("note\n")


def test_other_programs_are_missing(process):
    with pytest.raises(FileNotFoundError):
        subprocess.run(["deno", "--version"])


@pytest.mark.parametrize("how", ["kill", "q"])
def test_a_program_can_be_stopped(process, how):
    with subprocess.Popen(["ffmpeg", "-loop"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as running:
        time.sleep(0.05)
        assert running.poll() is None
        with pytest.raises(subprocess.TimeoutExpired):
            running.wait(0.05)
        running.kill() if how == "kill" else running.communicate(b"q")
        assert running.wait(10) != 0


def test_yt_dlp_finds_javascript(process, tmp_path):
    script = tmp_path / "a.js"
    script.write_text("good")
    run = lambda *args: subprocess.run(["qjs", *args], capture_output=True, text=True, timeout=10)  # noqa: E731
    assert run("--script", str(script)).stdout == "out\n"
    script.write_text("bad")
    assert run("--script", str(script)).returncode == 1
    version = re.match(r"QuickJS-ng version (\d+)\.(\d+)", run("--help").stdout)
    assert tuple(map(int, version.groups())) >= (0, 12)


def test_stage_copies_everything_the_app_imports(tmp_path):
    stage = load("stage.py", "ios_stage")
    folder = stage.stage(str(tmp_path / "app"))
    names = {name[:-3] for name in os.listdir(folder) if name.endswith(".py")}
    ours = {name[:-3] for name in os.listdir(ROOT) if name.endswith(".py")} | names
    for name in names:
        with open(os.path.join(folder, name + ".py"), encoding="utf-8") as f:
            used = set(re.findall(r"^\s*(?:import|from) (\w+)", f.read(), re.M)) & ours
        assert used <= names, f"{name} needs {used - names}"
    assert os.path.isfile(os.path.join(folder, "locales", "tr.json"))


def _strings(language):
    with open(os.path.join(IOS, "Orbida", f"{language}.lproj", "Localizable.strings"), encoding="utf-8") as f:
        return dict(json.loads("[" + line.rstrip(";\n").replace('" = "', '", "', 1) + "]") for line in f)


def test_texts_are_complete():
    english, turkish = _strings("en"), _strings("tr")
    assert english.keys() == turkish.keys()
    for key in english:
        assert english[key].count("%lld") == turkish[key].count("%lld") == key.count("%lld"), key
    source = ""
    for name in os.listdir(os.path.join(IOS, "Orbida")):
        if name.endswith(".swift"):
            with open(os.path.join(IOS, "Orbida", name), encoding="utf-8") as f:
                source += f.read()
    source = re.sub(r"\\\((?:days|job\.percent)\)", "%lld", source)
    source = source.replace(r"\(job.site)", "%@")
    for key in english:
        assert f'"{key}"' in source or key.startswith("sponsor."), key


def test_packages_follow_the_desktop_versions():
    def pins(path):
        with open(path, encoding="utf-8") as f:
            return dict(line.split("==") for line in f.read().splitlines() if "==" in line and line[0] != "#")
    ours, desktop = pins(os.path.join(IOS, "requirements.txt")), pins(os.path.join(ROOT, "requirements.txt"))
    # curl_cffi has no iOS build of the newest version yet.
    assert {k: v for k, v in ours.items() if desktop.get(k) != v}.keys() <= {"curl-cffi"}


@pytest.fixture
def signins(monkeypatch, tmp_path):
    import logic
    monkeypatch.setattr(logic, "_platform_options", {})
    monkeypatch.setattr(logic, "_reddit_sign_in", None)
    module = load("app/signins.py", "ios_signins")
    module.setup(str(tmp_path / "private"), {"cachedir": "x"})
    return module


def _cookie(name, domain, value="v"):
    return {"name": name, "value": value, "domain": domain, "path": "/", "secure": True, "expires": None}


def test_a_sign_in_reaches_yt_dlp_with_only_its_own_cookies(signins):
    import logic
    assert "cookiefile" not in logic.base_ydl_options()
    assert not signins.save("Instagram", [_cookie("csrftoken", ".instagram.com")])  # not signed in yet
    assert signins.save("Instagram", [_cookie("sessionid", ".instagram.com", "s3"), _cookie("x", ".evilinstagram.com"),
                                      _cookie("id", ".example.com")])
    options = logic.base_ydl_options()
    with open(options["cookiefile"], encoding="utf-8") as f:
        text = f.read()
    assert "s3" in text and "evil" not in text and "example" not in text
    assert options["cachedir"] == "x" and signins.signed_in() == ["Instagram"]
    import yt_dlp
    with yt_dlp.YoutubeDL({"cookiefile": options["cookiefile"], "quiet": True}) as ydl:
        assert ydl.cookiejar.get_cookies_for_url("https://www.instagram.com/")[0].value == "s3"
    signins.forget("Instagram")
    assert "cookiefile" not in logic.base_ydl_options() and signins.signed_in() == []


@pytest.fixture
def app(monkeypatch, tmp_path, signins):
    import i18n
    import media_tools
    monkeypatch.syspath_prepend(os.path.join(IOS, "app"))
    monkeypatch.setitem(__import__("sys").modules, "signins", signins)
    monkeypatch.setattr(media_tools, "tool_version", lambda path: "7")
    import phone_server
    monkeypatch.setattr(phone_server, "h264_encoder", phone_server.h264_encoder)
    monkeypatch.setattr(phone_server.PhoneDownloads, "_work", lambda self: None)  # nothing is downloaded
    language = i18n.current()
    module = load("app/orbida_ios.py", "orbida_ios_under_test")
    module.setup(str(tmp_path / "d"), str(tmp_path / "c"), str(tmp_path / "private"), "tr")
    yield module
    module.downloads.close()
    i18n.set_language(language)


def _ask(app, **request):
    return json.loads(app.api(json.dumps(request)))


def test_options_reach_the_download(app):
    answer = _ask(app, do="add", text="https://example.com/v", kind="video", choice="720p", trim=True,
                  trim_start="0:10", trim_end="", subtitles=True, subtitle_langs="de", sponsorblock=True,
                  sponsorblock_categories="intro")
    extra = app.downloads.jobs[answer["ids"][0]].extra
    assert extra == {"trim_start": "0:10", "trim_end": "", "subtitles": True, "subtitle_embed": True,
                     "subtitle_langs": ["de"], "sponsorblock": True, "sponsorblock_categories": "intro"}
    again = _ask(app, do="retry", id=answer["ids"][0])
    assert [job.extra for job in app.downloads.jobs.values()] == [extra] and again["ids"] != answer["ids"]
    assert "başlangıç" in _ask(app, do="add", text="https://example.com/v", trim=True)["error"]
    assert "'x'" in _ask(app, do="add", text="https://example.com/v", trim=True, trim_start="x")["error"]


def test_a_failed_download_says_what_would_help(app):
    import logic
    _ask(app, do="add", text="https://example.com/v")
    job = next(iter(app.downloads.jobs.values()))
    app.downloads._fail(job, logic.explain_site_error("[instagram] x: login required --cookies"))
    shown = _ask(app, do="jobs")["jobs"][0]
    assert (shown["reason"], shown["site"]) == ("sign_in", "Instagram")
    app.downloads._fail(job, app.NO_TRIM)
    assert _ask(app, do="jobs")["jobs"][0]["reason"] == "trim_playlist"
