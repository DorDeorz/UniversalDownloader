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
    for key in english:
        assert f'"{key}"' in source, key


def test_packages_follow_the_desktop_versions():
    def pins(path):
        with open(path, encoding="utf-8") as f:
            return dict(line.split("==") for line in f.read().splitlines() if "==" in line and line[0] != "#")
    ours, desktop = pins(os.path.join(IOS, "requirements.txt")), pins(os.path.join(ROOT, "requirements.txt"))
    # curl_cffi has no iOS build of the newest version yet.
    assert {k: v for k, v in ours.items() if desktop.get(k) != v}.keys() <= {"curl-cffi"}


def test_the_iphone_encoder_gets_a_bitrate_for_the_size(monkeypatch):
    monkeypatch.syspath_prepend(os.path.join(IOS, "app"))
    encoder = load("app/orbida_ios.py", "orbida_ios_under_test").h264_encoder
    assert encoder({"width": 1920, "height": 1080, "avg_frame_rate": "30/1"})[-1] == "6220800"
    assert encoder({"width": 320, "height": 240, "avg_frame_rate": "0/0"})[-1] == "1000000"
    assert encoder({})[-2:] == ["-b:v", "6220800"]
