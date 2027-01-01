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


def setup(documents, caches, language, allow_local=False):
    """Load yt-dlp and start the download queue; returns the versions for the About text."""
    global downloads, _documents
    import certifi
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    import i18n
    import logic
    import media_tools
    import phone_server
    from yt_dlp.version import __version__ as ytdlp_version

    i18n.set_language(language if language in i18n.LANGUAGES else i18n.FALLBACK)
    logic.set_platform_options({
        "js_runtimes": {"quickjs": {"path": "qjs"}},
        "cachedir": os.path.join(caches, "yt-dlp"),
    })
    # The iPhone's own H.264 encoder; x264 is not in this FFmpeg (GPL).
    phone_server.H264_ENCODER = ("h264_videotoolbox", "-q:v", "60")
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
