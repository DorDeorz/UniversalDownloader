"""Checks run in the iPhone simulator by .github/workflows/ios.yml; never in normal use."""

import json
import os
import subprocess
import time
import traceback

import orbida_ios

YOUTUBE = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
PICTURE = "https://raw.githubusercontent.com/DorDeorz/UniversalDownloader/main/app.png"


def _tool(*args):
    out = subprocess.run(args, capture_output=True, text=True, timeout=120)
    return out.returncode, out.stdout, out.stderr


def _download(link, kind, choice, seconds=180, **options):
    answer = json.loads(orbida_ios.api(json.dumps(
        {"do": "add", "text": link, "kind": kind, "choice": choice, **options})))
    assert "ids" in answer, answer
    end = time.time() + seconds
    while time.time() < end:
        job = next(j for j in orbida_ios.downloads.list("") if j["id"] == answer["ids"][0])
        if job["status"] in ("ready", "failed"):
            break
        time.sleep(0.3)
    if job["status"] != "ready":
        raise AssertionError(f"{job['status']}: {job['error']}")
    code, out, err = _tool("ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", job["path"])
    assert code == 0, err
    probe = json.loads(out)
    return {"name": os.path.basename(job["path"]), "size": job["size"],
            "codecs": [s["codec_name"] for s in probe["streams"]], "seconds": float(probe["format"]["duration"])}


def _ffmpeg(_server):
    # More than once: the program's global state has to start afresh each time.
    lines = []
    for _ in range(3):
        code, out, err = _tool("ffmpeg", "-version")
        assert code == 0 and "ffmpeg version" in out, (code, out, err)
        lines.append(out.splitlines()[0])
        code, out, err = _tool("ffmpeg", "-i", "/missing.mp4", "-f", "null", "-")
        assert code != 0 and "No such file" in err, (code, out, err)
    return lines[0]


def _stop(_server):
    started = time.time()
    with subprocess.Popen(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360", "-f", "null",
                           "-"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
        time.sleep(1)
        assert process.poll() is None
        process.kill()
        process.wait(20)
    return round(time.time() - started, 1)


def _javascript(_server):
    path = os.path.join(os.environ.get("TMPDIR", "/tmp"), "check.js")
    with open(path, "w", encoding="utf-8") as f:
        f.write("console.log(JSON.stringify([1, 2].map(x => x * 2)), 'ş')")
    code, out, err = _tool("qjs", "--script", path)
    assert (code, out.strip(), err) == (0, "[2,4] ş", ""), (code, out, err)
    with open(path, "w", encoding="utf-8") as f:
        f.write("throw new Error('no')")
    code, out, err = _tool("qjs", "--script", path)
    assert code == 1 and "no" in err, (code, out, err)
    return "ok"


def _convert(server):
    """VP9 with Opus, which Photos refuses, becomes H.264 with AAC."""
    result = _download(f"{server}/clip.webm", "video", "Best")
    assert result["codecs"] == ["h264", "aac"], result
    return result


def _trim(server):
    result = _download(f"{server}/clip.mp4", "video", "Best", trim=True, trim_start="0:01", trim_end="0:03")
    assert result["codecs"] == ["h264", "aac"] and 1.7 < result["seconds"] < 2.4, result
    return result


def _https(_server):
    """Trimmed downloads are read from the web by FFmpeg itself."""
    code, out, err = _tool("ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", PICTURE)
    assert (code, out.strip()) == (0, "png"), (code, out, err)
    return "ok"


def _subtitles(_server):
    import logic
    folder = os.environ.get("TMPDIR", "/tmp")
    video, text = os.path.join(folder, "subs.mp4"), os.path.join(folder, "subs.tr.srt")
    code, _, err = _tool("ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=d=2", video)
    assert code == 0, err
    with open(text, "w", encoding="utf-8") as f:
        f.write("1\n00:00:00,000 --> 00:00:01,000\nMerhaba\n")
    assert logic.embed_subtitles(video, [text], "ffmpeg")
    _, out, _ = _tool("ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", video)
    assert out.split() == ["h264", "mov_text"], out
    return "ok"


CHECKS = (
    ("ffmpeg", _ffmpeg),
    ("stop", _stop),
    ("javascript", _javascript),
    ("video", lambda server: _download(f"{server}/clip.mp4", "video", "Best")),
    ("m4a", lambda server: _download(f"{server}/clip.mp4", "audio", "m4a")),
    ("mp3", lambda server: _download(f"{server}/clip.mp4", "audio", "mp3")),
    ("convert", _convert),
    ("trim", _trim),
    ("subtitles", _subtitles),
    ("https", _https),
    # Data centres often get YouTube's bot check, so the workflow only reports this one.
    ("youtube", lambda server: _download(YOUTUBE, "video", "480p")),
)


def run(server, report):
    results = {}
    for name, check in CHECKS:
        started = time.time()
        try:
            results[name] = {"ok": True, "result": check(server)}
        except Exception:
            results[name] = {"ok": False, "error": traceback.format_exc()[-3000:]}
        results[name]["seconds"] = round(time.time() - started, 1)
        print("SELFTEST", name, json.dumps(results[name]), flush=True)
        done = name == CHECKS[-1][0]
        with open(report + ".new", "w", encoding="utf-8") as f:
            json.dump({"done": done, "checks": results}, f, indent=1)
        os.replace(report + ".new", report)
