"""Orbida on the iPhone: what the SwiftUI app asks of Python.

The app calls :func:`api` with a JSON text and gets one back. Downloads are
the same code the phone page of the desktop app uses
(phone_server.PhoneDownloads); only where finished files go differs: into
the app's Documents folder, which the Files app shows.
"""

import json
import logging
import os
import shutil
import threading

import ios_process

_log = logging.getLogger("orbida.ios")
VISITOR = "iphone"
TOOLS_FOLDER = "/orbida"  # the programs are inside the app; only their names count

downloads = None
_documents = ""


def _unique(folder, name):
    """A path in ``folder`` that no file has yet: "clip.mp4", "clip (2).mp4", ..."""
    stem, ext = os.path.splitext(name)
    path, number = os.path.join(folder, name), 1
    while os.path.exists(path):
        number += 1
        path = os.path.join(folder, f"{stem} ({number}){ext}")
    return path


def h264_encoder(video):
    """The iPhone's own H.264 encoder (x264 is GPL and not in this FFmpeg).

    On iOS it takes a bitrate, not a quality: about 0.1 bit per pixel, 6 Mbit/s at 1080p30.
    """
    try:
        top, bottom = (int(part) for part in video["avg_frame_rate"].split("/"))
        rate = min(max(top / bottom, 24), 60)
    except (KeyError, ValueError, ZeroDivisionError):
        rate = 30
    pixels = (video.get("width") or 1920) * (video.get("height") or 1080)
    bitrate = min(max(int(pixels * rate * 0.1), 1_000_000), 40_000_000)
    return ["h264_videotoolbox", "-allow_sw", "1", "-b:v", str(bitrate)]


def setup(documents, caches, language, allow_local=False):
    """Load yt-dlp and start the download queue; returns the versions for the About text."""
    global downloads, _documents
    import certifi
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    import i18n
    import logic
    import media_tools
    import phone_server
    from yt_dlp.postprocessor.ffmpeg import FFmpegVideoConvertorPP
    from yt_dlp.version import __version__ as ytdlp_version

    i18n.set_language(language if language in i18n.LANGUAGES else i18n.FALLBACK)
    logic.set_platform_options({
        "js_runtimes": {"quickjs": {"path": "qjs"}},
        "cachedir": os.path.join(caches, "yt-dlp"),
    })
    phone_server.h264_encoder = h264_encoder
    FFmpegVideoConvertorPP._options = staticmethod(
        lambda target_ext: ["-c:v", *h264_encoder({}), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k"])
    version = media_tools.tool_version("ffmpeg")
    tools = media_tools.ToolStatus(
        True, directory=None, ffmpeg=os.path.join(TOOLS_FOLDER, "ffmpeg"),
        ffprobe=os.path.join(TOOLS_FOLDER, "ffprobe"), version=version, source="bundled")
    manager = logic.DownloadManager(tools=tools, bot_check_clients=logic.BOT_CHECK_CLIENTS)
    _documents = documents
    os.makedirs(documents, exist_ok=True)

    class Downloads(phone_server.PhoneDownloads):
        """Keeps finished files instead of deleting them after a day."""

        def _keep(self, path):
            target = _unique(_documents, os.path.basename(path))
            shutil.move(path, target)
            return target

        def _run(self, job):
            super()._run(job)
            self._delete(job)

        def list(self, visitor):
            with self._lock:
                return [{**job.as_dict(), "path": job.path or "", "kind": job.kind}
                        for job in reversed(self.jobs.values())]

    if downloads is not None:
        downloads.close()
    downloads = Downloads(manager, os.path.join(caches, "downloads"), allow_local=allow_local)
    return {"ytdlp": ytdlp_version, "ffmpeg": version, "impersonation": logic.impersonation_available()}


def _add(request):
    import urls
    from i18n import tr
    try:
        jobs = downloads.add(VISITOR, request["text"], request.get("kind"), request.get("choice"))
    except urls.UrlError as e:
        return {"error": tr(e.key, **e.values)}
    return {"ids": [job.id for job in jobs]}


def _setup(request):
    return setup(request["documents"], request["caches"], request.get("language", "en"),
                 bool(request.get("allow_local")))


def _selftest(request):
    import selftest
    threading.Thread(target=selftest.run, args=(request["server"], request["report"]), daemon=True).start()
    return {}


_COMMANDS = {
    "setup": _setup,
    "add": _add,
    "jobs": lambda request: {"jobs": downloads.list(VISITOR) if downloads else []},
    "remove": lambda request: {"ok": downloads.remove(VISITOR, request["id"])},
    "selftest": _selftest,
}


def api(text):
    """One request of the app; never raises, so a mistake cannot close the app."""
    try:
        request = json.loads(text)
        return json.dumps(_COMMANDS[request["do"]](request))
    except Exception as e:
        _log.exception("Request failed")
        return json.dumps({"error": f"{type(e).__name__}: {e}"})


def start(native):
    """Called once by OrbidaCore.c, before anything imports yt-dlp."""
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    ios_process.install(native)
