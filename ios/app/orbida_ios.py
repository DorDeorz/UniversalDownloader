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
NO_TRIM = "trim_playlist"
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


def setup(documents, caches, private, language, allow_local=False):
    """Load yt-dlp and start the download queue; returns the versions for the About text."""
    global downloads, _documents
    import certifi
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    import i18n
    import logic
    import media_tools
    import phone_server
    import signins
    from yt_dlp.version import __version__ as ytdlp_version

    i18n.set_language(language if language in i18n.LANGUAGES else i18n.FALLBACK)
    signins.setup(private, {
        "js_runtimes": {"quickjs": {"path": "qjs"}},
        "cachedir": os.path.join(caches, "yt-dlp"),
    })
    # The iPhone's own encoder (x264 is GPL); build_ffmpeg.sh makes it choose its bitrate.
    phone_server.h264_encoder = lambda video: ["h264_videotoolbox"]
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

        def _add_entries(self, job, items):
            if job.extra.get("trim_start") or job.extra.get("trim_end"):
                raise ValueError(NO_TRIM)
            super()._add_entries(job, items)

        def _fail(self, job, error):
            # The app has its own words (and a button) for these two.
            site = logic.sign_in_offer(error)
            job.reason = "trim_playlist" if error == NO_TRIM else "sign_in" if site else ""
            job.site = site or ""
            super()._fail(job, error)

        def _run(self, job):
            super()._run(job)
            self._delete(job)

        def list(self, visitor):
            with self._lock:
                return [{**job.as_dict(), "path": job.path or "", "kind": job.kind,
                         "reason": getattr(job, "reason", ""), "site": getattr(job, "site", "")}
                        for job in reversed(self.jobs.values())]

    if downloads is not None:
        downloads.close()
    downloads = Downloads(manager, os.path.join(caches, "downloads"), allow_local=allow_local)
    return {"ytdlp": ytdlp_version, "ffmpeg": version, "impersonation": logic.impersonation_available(),
            "sites": signins.signed_in()}


def _extra(request):
    """The chosen options as logic.download_video takes them; raises logic.TrimError."""
    import i18n
    import logic
    extra = {}
    if request.get("trim"):
        start, end = request.get("trim_start", ""), request.get("trim_end", "")
        if logic.parse_trim_range(start, end) is None:
            raise logic.TrimError(i18n.tr("trim.empty"))
        extra.update(trim_start=start, trim_end=end)
    if request.get("subtitles") and request.get("kind") != "audio":
        # Inside the video: Photos and most players take no separate subtitle files.
        extra.update(subtitles=True, subtitle_embed=True,
                     subtitle_langs=logic.subtitle_languages(i18n.current(), request.get("subtitle_langs", "")))
    if request.get("sponsorblock"):
        extra.update(sponsorblock=True, sponsorblock_categories=request.get("sponsorblock_categories"))
    return extra


def _add(request):
    import logic
    import urls
    from i18n import tr, tr_message
    try:
        jobs = downloads.add(VISITOR, request["text"], request.get("kind"), request.get("choice"), _extra(request))
    except logic.TrimError as e:
        return {"error": tr_message(str(e))}
    except urls.UrlError as e:
        return {"error": tr(e.key, **e.values)}
    return {"ids": [job.id for job in jobs]}


def _retry(request):
    """The same download once more, for instance after signing in."""
    job = downloads.jobs.get(request["id"])
    if job is None:
        return {}
    downloads.remove(VISITOR, job.id)
    return {"ids": [new.id for new in downloads.add(VISITOR, job.url, job.kind, job.choice, job.extra)]}


def _sign_in(request):
    import signins
    return {"ok": signins.save(request["site"], request["cookies"]), "sites": signins.signed_in()}


def _sign_out(request):
    import signins
    signins.forget(request["site"])
    return {"sites": signins.signed_in()}


def _setup(request):
    return setup(request["documents"], request["caches"], request["private"], request.get("language", "en"),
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
    "retry": _retry,
    "sign_in": _sign_in,
    "sign_out": _sign_out,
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
