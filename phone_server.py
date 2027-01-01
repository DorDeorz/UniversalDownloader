"""Use Orbida from a phone: a small web page this PC serves on the home network.

Apple allows no app like Orbida on iPhones, so the phone opens a page in its
browser instead. The link is pasted there, this PC downloads the video (with
the same code as the desktop window) and the phone saves the finished file.

Two parts, neither of which knows Tk:

- :class:`PhoneDownloads` keeps the list of downloads and works through it on
  one thread. Files go to a folder of their own and are deleted after a day.
- :class:`PhoneServer` answers the browser. Every address starts with a
  secret (``http://192.168.1.5:8765/<token>/``): without it the answer is
  "404", and only devices on a private network (or Tailscale's) are answered.
  Nothing is reachable from the internet unless the user forwards the port.
"""

import html
import ipaddress
import json
import logging
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

import events
import formats
import i18n
import playlist
import urls
from i18n import tr
from results import ItemStatus
from utils import resource_path

_log = logging.getLogger(__name__)

DEFAULT_PORT = 8765
PORT_ATTEMPTS = 10
KEEP_SECONDS = 24 * 3600   # a finished file waits this long for the phone
MAX_ENTRIES = 50           # entries taken from one playlist
MAX_WAITING = 200          # downloads waiting at once, over all phones
MAX_BODY = 16 * 1024
CHUNK = 256 * 1024

VIDEO, AUDIO = "video", "audio"
VIDEO_QUALITIES = ("Best", "1080p", "720p", "480p")
AUDIO_FORMATS = ("m4a", "mp3")

WAITING, READING, DOWNLOADING, PREPARING, READY, FAILED = (
    "waiting", "reading", "downloading", "preparing", "ready", "failed")

_TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


def new_token():
    return secrets.token_urlsafe(16)


def is_home_address(text):
    """True for an address on a private network, Tailscale's range or this PC."""
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_private or address.is_loopback or (address.version == 4 and address in _TAILSCALE)


def is_local_link(url):
    """True for a link to a device on the home network: a phone must not reach those through this PC."""
    host = (urlsplit(url).hostname or "").lower()
    return host == "localhost" or host.endswith((".local", ".localhost")) or is_home_address(host)


def lan_addresses():
    """This PC's IPv4 addresses a phone could use, the likeliest first."""
    found = []
    try:
        # The address of the network card the internet goes through; connecting
        # a UDP socket sends nothing.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        found += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    usable = []
    for address in found:
        ip = ipaddress.ip_address(address)
        if is_home_address(address) and not ip.is_loopback and not ip.is_link_local and address not in usable:
            usable.append(address)
    return usable


@dataclass
class Job:
    visitor: str
    url: str
    kind: str = VIDEO
    choice: str = "Best"     # a quality for videos, a format for audio
    title: str = ""
    status: str = WAITING
    fraction: float = 0.0
    error: str = ""
    path: str | None = None
    size: int = 0
    finished: float | None = None
    item: dict | None = None  # a playlist's entry, already analysed
    id: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    cancel: threading.Event = field(default_factory=threading.Event)

    def as_dict(self):
        return {"id": self.id, "title": self.title or self.url, "status": self.status,
                "percent": round(self.fraction * 100), "error": self.error, "size": self.size}


class PhoneDownloads:
    """The downloads phones asked for, one at a time.

    ``options()`` returns the speed options of the settings. ``on_start(title)``
    and ``on_busy(bool)`` are called on the worker thread.
    """

    def __init__(self, manager, folder, options=dict, on_start=None, on_busy=None, allow_local=False):
        self.manager = manager
        self.folder = folder
        self.options = options
        self.on_start = on_start or (lambda title: None)
        self.on_busy = on_busy or (lambda busy: None)
        self.allow_local = allow_local  # tests download from 127.0.0.1
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._queue: queue.Queue = queue.Queue()
        self._closed = threading.Event()
        shutil.rmtree(folder, ignore_errors=True)  # files of an earlier run
        self._thread = threading.Thread(target=self._work, name="orbida-phone", daemon=True)
        self._thread.start()

    # --- called by the web server's threads -------------------------------

    def add(self, visitor, text, kind, choice):
        """Queue the links in ``text``; raises urls.UrlError with the reason when there is none."""
        # Share sheets often send "Title https://..."; one bare link may lack its https://.
        links = urls.split_links(text) or [urls.normalize_url(text)]
        kind = AUDIO if kind == AUDIO else VIDEO
        choices = AUDIO_FORMATS if kind == AUDIO else VIDEO_QUALITIES
        choice = choice if choice in choices else choices[0]
        if not self.allow_local and any(is_local_link(link) for link in links):
            raise urls.UrlError("phone.local_link", "Links to devices on the home network are not allowed")
        jobs = [Job(visitor, link, kind, choice) for link in links[:MAX_ENTRIES]]
        with self._lock:
            if sum(job.status == WAITING for job in self.jobs.values()) + len(jobs) > MAX_WAITING:
                raise urls.UrlError("phone.full", "Too many downloads are waiting; try again later")
            self.jobs.update((job.id, job) for job in jobs)
        for job in jobs:
            self._queue.put(job)
        return jobs

    def list(self, visitor):
        """The downloads of one phone, newest first."""
        with self._lock:
            return [job.as_dict() for job in reversed(self.jobs.values()) if job.visitor == visitor]

    def remove(self, visitor, job_id):
        """Stop a download and delete its file."""
        with self._lock:
            job = self.jobs.get(job_id)
            if job is None or job.visitor != visitor:
                return False
            del self.jobs[job_id]
        job.cancel.set()
        if job.finished is not None:
            self._delete(job)
        return True

    def file(self, job_id):
        """The finished job with this id, or None."""
        with self._lock:
            job = self.jobs.get(job_id)
        return job if job is not None and job.status == READY and job.path and os.path.isfile(job.path) else None

    def close(self, timeout=5):
        """Stop the running download and delete every file."""
        self._closed.set()
        with self._lock:
            for job in self.jobs.values():
                job.cancel.set()
            self.jobs.clear()
        self._queue.put(None)
        if threading.current_thread() is not self._thread:
            self._thread.join(timeout)
        shutil.rmtree(self.folder, ignore_errors=True)

    # --- the worker thread -------------------------------------------------

    def _work(self):
        while not self._closed.is_set():
            try:
                job = self._queue.get(timeout=60)
            except queue.Empty:
                self.delete_old()
                continue
            if job is None or self._closed.is_set():
                return
            if job.cancel.is_set():
                continue
            self.on_busy(True)
            try:
                self._run(job)
            except Exception as e:  # one download never stops the others
                _log.exception("Phone download failed")
                self._fail(job, str(e) or type(e).__name__)
            finally:
                if job.finished is None:
                    job.finished = time.time()
                if job.cancel.is_set() or job.status == FAILED:
                    self._delete(job)
                self.delete_old()
                if self._queue.empty():
                    self.on_busy(False)

    def _run(self, job):
        info = None
        if job.item is None:
            job.status = READING
            info = self.manager.fetch_info(job.url, cancel_event=job.cancel)
            if job.cancel.is_set():
                return
            if not info or "error" in info:
                self._fail(job, (info or {}).get("error") or "Content is private or unavailable")
                return
            analysis = playlist.analyze(info, job.url)
            if not analysis.items:
                reason = analysis.skipped[0].skip_reason if analysis.skipped else None
                self._fail(job, reason or tr("link.nothing"))
                return
            items = analysis.items
            if analysis.is_playlist:
                self._add_entries(job, items[1:MAX_ENTRIES])
                if len(items) > MAX_ENTRIES:
                    _log.warning("Phone: only the first %d of %d entries were added", MAX_ENTRIES, len(items))
            job.item = items[0].as_dict()
            if not info.get("formats"):
                info = None  # a playlist or a search: nothing to reuse
        item = job.item
        job.title = item["title"]
        job.status = DOWNLOADING
        self.on_start(job.title)
        result = self._download(job, item, info)
        if info is not None and result.status is ItemStatus.FAILED and not job.cancel.is_set():
            # The links read a moment ago may not work twice; ask the site again (as the window does).
            result = self._download(job, item, None)
        if job.cancel.is_set():
            return
        if result.status is not ItemStatus.COMPLETED:
            self._fail(job, result.error or "")
            return
        job.title = result.title or job.title
        if job.kind == VIDEO:
            job.status = PREPARING
            make_playable(result.path, self.manager.ensure_tools(), job.cancel)
        if job.cancel.is_set():
            return
        job.path, job.size = result.path, os.path.getsize(result.path)
        job.fraction, job.finished = 1.0, time.time()
        job.status = READY  # last: the page offers the file from here on

    def _add_entries(self, job, items):
        """A playlist's other entries become downloads of their own, after this one."""
        entries = [Job(job.visitor, item.url, job.kind, job.choice, title=item.title, item=item.as_dict())
                   for item in items]
        with self._lock:
            # The list shows the newest first, so the playlist's order is kept by adding it backwards.
            for entry in reversed(entries):
                self.jobs[entry.id] = entry
            if job.id in self.jobs:
                self.jobs[job.id] = self.jobs.pop(job.id)
        for entry in entries:
            self._queue.put(entry)

    def _download(self, job, item, info):
        audio = job.kind == AUDIO
        options = {
            **self.options(),
            "save_path": self._folder(job),
            "mode": formats.AUDIO_ONLY if audio else formats.VIDEO_AUDIO,
            "format": job.choice if audio else "mp4",
            "quality": "Best" if audio else job.choice,
            "iphone": not audio,
            "meta": item.get("meta"),
        }

        def progress(d):
            if events.stage_from_hook(d) is not None:
                job.status = PREPARING
                return
            done = events.progress_from_hook(d)
            if done is not None:
                job.status, job.fraction = DOWNLOADING, done[0]
        extra = {"info": info} if info is not None else {}
        return self.manager.download_video(item["url"], options, progress, title=item["title"],
                                           cancel_event=job.cancel, **extra)

    def _fail(self, job, error):
        job.error = i18n.tr_message(error)
        job.finished = time.time()
        job.status = FAILED

    def _folder(self, job):
        return os.path.join(self.folder, job.id)

    def _delete(self, job):
        # On Windows a file the phone is still reading cannot be deleted;
        # the folder is emptied at the next start anyway.
        shutil.rmtree(self._folder(job), ignore_errors=True)

    def delete_old(self, now=None):
        """Forget downloads that finished more than a day ago, with their files."""
        limit = (now or time.time()) - KEEP_SECONDS
        with self._lock:
            old = [job for job in self.jobs.values() if job.finished is not None and job.finished < limit]
            for job in old:
                del self.jobs[job.id]
        for job in old:
            self._delete(job)


# --- files an iPhone can play ------------------------------------------------------

def _no_window():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def playable_arguments(streams):
    """FFmpeg's codec options that make a video playable on an iPhone; None when it already is.

    ``streams`` is ffprobe's list. iPhones play (and Photos takes) H.264 and
    HEVC video with AAC sound; HEVC must be tagged "hvc1".
    """
    videos = [s for s in streams if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")]
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    if not videos:
        return None
    video = videos[0]
    codec = video.get("codec_name")
    args = []
    if codec == "h264" and video.get("pix_fmt") in ("yuv420p", "yuvj420p"):
        args += ["-c:v", "copy"]
    elif codec == "hevc":
        args += ["-c:v", "copy", "-tag:v", "hvc1"]
    else:
        args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                 "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2"]
    args += ["-c:a", "copy"] if not audios or audios[0].get("codec_name") == "aac" else ["-c:a", "aac", "-b:a", "192k"]
    ready = args == ["-c:v", "copy", "-c:a", "copy"] or (
        codec == "hevc" and video.get("codec_tag_string") == "hvc1" and args[-1] == "copy")
    return None if ready else args


def make_playable(path, tools, cancel):
    """Convert ``path`` in place when an iPhone could not play it; the file stays as it is when that fails."""
    temp = path + ".iphone.mp4"
    try:
        probe = subprocess.run(
            [tools.ffprobe, "-v", "error", "-show_streams", "-of", "json", path],
            capture_output=True, timeout=60, creationflags=_no_window(), check=True)
        args = playable_arguments(json.loads(probe.stdout).get("streams") or [])
        if args is None:
            return False
        _log.info("Converting for iPhone: %s", " ".join(args))
        command = [tools.ffmpeg, "-y", "-nostdin", "-loglevel", "error", "-i", path, "-map", "0:v:0", "-map", "0:a:0?",
                   *args, "-movflags", "+faststart", temp]
        with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=_no_window()) as process:
            while process.poll() is None:
                if cancel.wait(0.2):
                    process.kill()
        if cancel.is_set():
            return False
        if process.returncode != 0 or not os.path.getsize(temp):
            raise OSError(f"FFmpeg exit code {process.returncode}")
        os.replace(temp, path)
        return True
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        _log.warning("Could not convert %s for iPhone: %s", path, e)
        return False
    finally:
        try:
            os.remove(temp)
        except OSError:
            pass


# --- the web server ------------------------------------------------------------------

class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows "reuse" would let two programs share the port.
    allow_reuse_address = sys.platform != "win32"

    def handle_error(self, request, client_address):
        _log.debug("Phone connection ended early", exc_info=True)


class PhoneServer:
    """Serves the page; raises OSError when no port is free."""

    def __init__(self, downloads, token, port=DEFAULT_PORT, host="0.0.0.0"):
        self.downloads = downloads
        self.token = token
        handler = type("Handler", (_Handler,), {"app": self})
        for attempt in range(PORT_ATTEMPTS):
            try:
                self._http = _HTTPServer((host, port + attempt if port else 0), handler)
                break
            except OSError:
                if attempt == PORT_ATTEMPTS - 1:
                    raise
        self.port = self._http.server_address[1]
        self._thread = threading.Thread(target=self._http.serve_forever, name="orbida-phone-web", daemon=True)
        self._thread.start()

    def address(self, host):
        return f"http://{host}:{self.port}/{self.token}/"

    def close(self):
        self._http.shutdown()
        self._http.server_close()
        self.downloads.close()


_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


def parse_range(header, size):
    """(first, last) byte of a Range header; None to send everything, False when it lies outside the file."""
    match = _RANGE.match((header or "").strip())
    if not match or not any(match.groups()):
        return None
    first, last = match.groups()
    if not first:  # the last N bytes
        start, end = max(0, size - int(last)), size - 1
    else:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
    return (start, end) if start <= end else False


class _Handler(BaseHTTPRequestHandler):
    app: PhoneServer  # set by PhoneServer
    protocol_version = "HTTP/1.1"
    server_version = "Orbida"
    sys_version = ""
    timeout = 60

    def log_message(self, format, *args):
        pass  # the addresses hold the secret, so they stay out of the log

    def _path(self):
        """The address after the secret, or None (answered with 404) without the right one."""
        if not is_home_address(self.client_address[0]):
            return None
        first, slash, rest = urlsplit(self.path).path.lstrip("/").partition("/")
        if not slash or not secrets.compare_digest(first.encode(), self.app.token.encode()):
            return None
        return rest

    def _send(self, status, body=b"", kind="application/json", headers=()):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, value, status=200):
        self._send(status, json.dumps(value).encode("utf-8"))

    def _not_found(self):
        self.close_connection = True
        self._send(404, b"Not found", "text/plain")

    def do_GET(self):
        path = self._path()
        if path == "":
            self._send_page(page())
        elif path is not None and path.startswith("save/"):
            job = self.app.downloads.file(path[len("save/"):])
            self._send_page(save_page(job)) if job is not None else self._not_found()
        elif path == "icon.png":
            with open(resource_path("app.png"), "rb") as f:
                self._send(200, f.read(), "image/png")
        elif path == "api/jobs":
            visitor = parse_qs(urlsplit(self.path).query).get("v", [""])[0]
            self._json(self.app.downloads.list(visitor))
        elif path is not None and path.startswith("file/"):
            self._send_file(path[len("file/"):])
        else:
            self._not_found()

    do_HEAD = do_GET

    def _send_page(self, text):
        policy = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; " \
                 "img-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'"
        self._send(200, text.encode("utf-8"), "text/html; charset=utf-8", [("Content-Security-Policy", policy)])

    def do_POST(self):
        path = self._path()
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if path not in ("api/add", "api/remove") or not 0 < length <= MAX_BODY:
            self._not_found()
            return
        try:
            data = json.loads(self.rfile.read(length))
            values = {name: str(data.get(name) or "") for name in ("visitor", "text", "kind", "choice", "id")}
        except (ValueError, AttributeError):
            self._json({"error": "Bad request"}, 400)
            return
        if not values["visitor"]:
            self._json({"error": "Bad request"}, 400)
        elif path == "api/remove":
            self._json({"ok": self.app.downloads.remove(values["visitor"], values["id"])})
        else:
            try:
                self.app.downloads.add(values["visitor"], values["text"], values["kind"], values["choice"])
                self._json({"ok": True})
            except urls.UrlError as e:
                self._json({"error": tr(e.key, **e.values)}, 400)

    def _send_file(self, job_id):
        job = self.app.downloads.file(job_id)
        if job is None:
            self._not_found()
            return
        try:
            f = open(job.path, "rb")
        except OSError:
            self._not_found()
            return
        with f:
            size = os.fstat(f.fileno()).st_size
            part = parse_range(self.headers.get("Range"), size)
            if part is False:
                self._send(416, headers=[("Content-Range", f"bytes */{size}")])
                return
            start, end = part or (0, size - 1)
            name = os.path.basename(job.path)
            ext = os.path.splitext(name)[1].lower()
            self.send_response(206 if part else 200)
            self.send_header("Content-Type", {".mp4": "video/mp4", ".m4a": "audio/mp4", ".mp3": "audio/mpeg"}.get(
                ext, "application/octet-stream"))
            # "attachment" makes Safari save the file instead of playing it.
            self.send_header("Content-Disposition",
                             f"attachment; filename=\"orbida{ext}\"; filename*=UTF-8''{quote(name, safe='')}")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if part:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if self.command == "HEAD":
                return
            f.seek(start)
            left = end - start + 1
            while left > 0:
                data = f.read(min(CHUNK, left))
                if not data:
                    self.close_connection = True
                    return
                self.wfile.write(data)
                left -= len(data)


# --- the page ------------------------------------------------------------------------

def page():
    """The page in the app's language."""
    texts = {
        "waiting": tr("phone.web_waiting"), "reading": tr("link.reading"), "downloading": tr("action.downloading"),
        "preparing": tr("phone.web_preparing"), "save": tr("phone.web_save"), "remove": tr("history.remove"),
        "lost": tr("phone.web_lost"), "best": tr("quality.best"),
    }
    choices = {VIDEO: VIDEO_QUALITIES, AUDIO: AUDIO_FORMATS}
    # "<" is escaped so no text can end the script.
    data = json.dumps({"texts": texts, "choices": choices}).replace("<", "\\u003c")
    values = {
        "LANG": i18n.current(), "DATA": data,
        "PLACEHOLDER": html.escape(tr("phone.web_placeholder"), quote=True),
        "VIDEO": html.escape(tr("phone.web_video")), "AUDIO": html.escape(tr("phone.web_audio")),
        "DOWNLOAD": html.escape(tr("action.download")), "TIP": html.escape(tr("phone.web_tip")),
    }
    return _fill(_PAGE, values)


def save_page(job):
    """What the Home Screen page opens to save a file: a sheet of Safari's.

    The file cannot be opened there directly, as the sheet would stay blank.
    This page starts the download and says how to get back.
    """
    return _fill(_SAVE_PAGE, {
        "LANG": i18n.current(), "FILE": html.escape("../file/" + quote(job.id), quote=True),
        "TITLE": html.escape(job.title), "SAVE": html.escape(tr("phone.web_save")),
        "CLOSE": html.escape(tr("phone.web_close")), "TIP": html.escape(tr("phone.web_tip")),
    })


def _fill(template, values):
    values = {"STYLE": _STYLE, **values}
    return re.sub(r"%([A-Z]+)%", lambda m: values.get(m.group(1), m.group(0)), template)


_STYLE = """
:root { --bg:#f2f2ee; --card:#e6e7e1; --field:#dcddd7; --text:#1b1c1a; --muted:#52554d; --accent:#5b5bd6;
  --danger:#b3261e; }
@media (prefers-color-scheme: dark) { :root { --bg:#1b1c1a; --card:#262825; --field:#33352f; --text:#e4e4de;
  --muted:#b4b7ad; --accent:#5f5ae6; --danger:#f2b8b5; } }
* { box-sizing:border-box; }
body { margin:0 auto; max-width:640px; background:var(--bg); color:var(--text);
  font:16px/1.4 -apple-system,system-ui,sans-serif; -webkit-text-size-adjust:100%;
  padding:max(20px,env(safe-area-inset-top)) max(16px,env(safe-area-inset-right)) 40px
    max(16px,env(safe-area-inset-left)); }
header { display:flex; align-items:center; gap:12px; margin-bottom:20px; }
header img { width:44px; height:44px; border-radius:10px; }
h1 { font-size:26px; margin:0; }
.card { background:var(--card); border-radius:20px; padding:16px; margin-bottom:12px; }
input, select, button, .save { font:inherit; color:inherit; border:0; border-radius:24px; min-height:48px;
  padding:0 18px; }
input, select { background:var(--field); width:100%; }
select { -webkit-appearance:none; appearance:none; text-align:center; text-align-last:center; }
button { cursor:pointer; background:var(--field); font-weight:600; }
.row { display:flex; gap:8px; margin:12px 0; }
.row > * { flex:1; min-width:0; }
.kinds { display:flex; background:var(--field); border-radius:24px; flex:2; }
.kinds button { flex:1; padding:0 8px; background:none; }
.kinds button[aria-pressed=true], .go, .save { background:var(--accent); color:#fff; }
.go { width:100%; font-size:17px; }
:focus-visible { outline:3px solid var(--accent); outline-offset:2px; }
button:disabled { opacity:.5; }
#note { color:var(--danger); margin:12px 0 0; }
#note:empty { display:none; }
.title { font-weight:600; overflow-wrap:anywhere; display:-webkit-box; -webkit-line-clamp:2;
  -webkit-box-orient:vertical; overflow:hidden; }
.state { color:var(--muted); font-size:14px; margin-top:4px; overflow-wrap:anywhere; }
.state.bad { color:var(--danger); }
.bar { height:6px; border-radius:3px; background:var(--field); margin-top:10px; overflow:hidden; }
.bar div { height:100%; background:var(--accent); }
.save { display:flex; align-items:center; justify-content:center; text-decoration:none; font-weight:600; flex:2; }
.job .row { margin-bottom:0; }
.tip { color:var(--muted); font-size:14px; margin:16px 4px; }
"""

_SAVE_PAGE = """<!DOCTYPE html>
<html lang="%LANG%">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<title>Orbida</title>
<style>%STYLE%</style>
</head>
<body>
<header><img src="../icon.png" alt=""><h1>Orbida</h1></header>
<main>
<section class="card job">
  <div class="title">%TITLE%</div>
  <div class="row"><a class="save" id="save" href="%FILE%">%SAVE%</a></div>
</section>
<p class="tip"><strong>%CLOSE%</strong></p>
<p class="tip">%TIP%</p>
</main>
<script>
"use strict";
// Once the page is on screen, so the sheet is never blank. The button tries again.
addEventListener("load", () => setTimeout(() => { location.href = document.getElementById("save").href; }, 400));
</script>
</body>
</html>
"""

_PAGE = """<!DOCTYPE html>
<html lang="%LANG%">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<title>Orbida</title>
<link rel="apple-touch-icon" href="icon.png">
<link rel="icon" href="icon.png">
<style>%STYLE%</style>
</head>
<body>
<header><img src="icon.png" alt=""><h1>Orbida</h1></header>
<main>
<section class="card">
  <input id="link" type="url" inputmode="url" autocomplete="off" autocapitalize="off" autocorrect="off"
    spellcheck="false" placeholder="%PLACEHOLDER%" aria-label="%PLACEHOLDER%">
  <div class="row">
    <div class="kinds">
      <button type="button" data-kind="video">%VIDEO%</button>
      <button type="button" data-kind="audio">%AUDIO%</button>
    </div>
    <select id="choice"></select>
  </div>
  <button type="button" class="go" id="go">%DOWNLOAD%</button>
  <p id="note" role="alert"></p>
</section>
<section id="jobs"></section>
<p class="tip">%TIP%</p>
</main>
<script>
"use strict";
const DATA = %DATA%, T = DATA.texts, $ = id => document.getElementById(id);
const store = {
  get(key) { try { return localStorage.getItem("orbida-" + key); } catch { return null; } },
  set(key, value) { try { localStorage.setItem("orbida-" + key, value); } catch {} },
};
// Each phone sees only its own downloads. (crypto.randomUUID needs https.)
let visitor = store.get("visitor");
if (!visitor) {
  visitor = Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join("");
  store.set("visitor", visitor);
}
let kind = store.get("kind") === "audio" ? "audio" : "video";
let timer = null, shown = "", lost = false;
// Opened from the Home Screen the page has no browser around it. A file opened
// in place would show iOS's preview with no way back, so a Safari sheet with a
// close button opens instead (save_page).
const homeScreen = navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;

function showKind() {
  for (const b of document.querySelectorAll("[data-kind]")) b.setAttribute("aria-pressed", b.dataset.kind === kind);
  $("choice").replaceChildren(...DATA.choices[kind].map(c => new Option(c === "Best" ? T.best : c, c)));
  const last = store.get("choice-" + kind);
  if (DATA.choices[kind].includes(last)) $("choice").value = last;
}
for (const b of document.querySelectorAll("[data-kind]")) b.addEventListener("click", () => {
  kind = b.dataset.kind; store.set("kind", kind); showKind();
});
$("choice").addEventListener("change", () => store.set("choice-" + kind, $("choice").value));

async function post(path, body) {
  const answer = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ visitor, ...body }) });
  return answer.json();
}
async function add() {
  $("go").disabled = true; $("note").textContent = "";
  try {
    const result = await post("api/add", { text: $("link").value, kind, choice: $("choice").value });
    if (result.error) $("note").textContent = result.error;
    else { $("link").value = ""; $("link").blur(); }
  } catch { $("note").textContent = T.lost; }
  $("go").disabled = false;
  refresh();
}
$("go").addEventListener("click", add);
$("link").addEventListener("keydown", e => { if (e.key === "Enter") add(); });

function el(tag, cls, text) {
  const e = document.createElement(tag); e.className = cls || ""; if (text !== undefined) e.textContent = text;
  return e;
}
function size(n) { return n >= 1e9 ? (n / 1e9).toFixed(1) + " GB" : n >= 1e6 ? (n / 1e6).toFixed(1) + " MB"
  : Math.max(1, Math.round(n / 1e3)) + " KB"; }
function card(job) {
  const box = el("div", "card job"), buttons = el("div", "row");
  box.append(el("div", "title", job.title));
  const state = job.status === "failed" ? job.error : job.status === "ready" ? size(job.size)
    : job.status === "downloading" ? T.downloading + " " + job.percent + "%" : T[job.status];
  box.append(el("div", job.status === "failed" ? "state bad" : "state", state));
  if (job.status === "downloading") {
    const bar = el("div", "bar"), fill = el("div"); fill.style.width = job.percent + "%";
    bar.append(fill); box.append(bar);
  }
  if (job.status === "ready") {
    const save = el("a", "save", T.save); save.href = "file/" + encodeURIComponent(job.id);
    if (homeScreen) {
      save.href = "save/" + encodeURIComponent(job.id); save.target = "_blank"; save.rel = "noopener";
    }
    buttons.append(save);
  }
  const remove = el("button", "", T.remove); remove.type = "button";
  remove.addEventListener("click", async () => {
    try { await post("api/remove", { id: job.id }); } catch {}
    refresh();
  });
  buttons.append(remove); box.append(buttons);
  return box;
}
async function refresh() {
  clearTimeout(timer);
  let wait = 5000;
  try {
    const jobs = await (await fetch("api/jobs?v=" + visitor)).json(), now = JSON.stringify(jobs);
    if (lost) { lost = false; $("note").textContent = ""; }
    if (now !== shown) { shown = now; $("jobs").replaceChildren(...jobs.map(card)); }
    if (jobs.some(j => j.status !== "ready" && j.status !== "failed")) wait = 1000;
  } catch { lost = true; $("note").textContent = T.lost; }
  clearTimeout(timer);
  timer = setTimeout(refresh, wait);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });

// An iPhone shortcut in the share sheet opens this page with ?link=...
const given = new URLSearchParams(location.search).get("link");
if (given) { $("link").value = given; history.replaceState(null, "", location.pathname); }
showKind();
refresh();
</script>
</body>
</html>
"""
