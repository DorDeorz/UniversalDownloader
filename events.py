"""Thread-safe event queue between worker threads and the Tk main thread.

Tkinter widgets may only be touched from the thread that runs ``mainloop()``.
Worker threads therefore never call widget methods; they ``post()`` events to
an :class:`EventQueue`, and the UI drains it on the main thread with
``after()`` and dispatches each event to a registered handler.

This module has no Tk dependency so it can be unit tested headless.
"""

import queue
import re
from dataclasses import dataclass, field

# Event kinds posted by workers.
LOG = "log"                      # payload: message
PROGRESS = "progress"            # payload: fraction (0..1), text, detail (speed/ETA or "")
STAGE = "stage"                  # payload: text (what the current item is doing)
ITEM_STARTED = "item_started"    # payload: position, total, title
ANALYSIS_DONE = "analysis_done"  # payload: analysis (playlist.AnalysisResult), url
ANALYSIS_FAILED = "analysis_failed"  # payload: message
ANALYSIS_PROGRESS = "analysis_progress"  # payload: count, total (playlist entries read; total may be None)
ITEM_DONE = "item_done"          # payload: result (results.ItemResult)
TOOLS_CHECKED = "tools_checked"  # payload: status (media_tools.ToolStatus)
JOB_DONE = "job_done"            # payload: summary (results.JobSummary)
UPDATE_CHECKED = "update_checked"    # payload: release (updates.Release or None), error (str or None), manual
UPDATE_PROGRESS = "update_progress"  # payload: done, total (bytes of the installer)
UPDATE_READY = "update_ready"        # payload: path (verified installer)
UPDATE_FAILED = "update_failed"      # payload: error
CONNECTION_TESTED = "connection_tested"  # payload: seconds (or None), error (or None)
LINK_RECEIVED = "link_received"      # payload: url (from the browser extension)
TRAY_SHOW = "tray_show"              # no payload (the tray icon was clicked)
PHONE_BUSY = "phone_busy"            # payload: busy (a download for a phone runs)
PHONE_RENEWAL = "phone_renewal"      # payload: message (from orbida-renew, phone_renewal.py)
TRAY_QUIT = "tray_quit"              # no payload (Quit in the tray icon's menu)

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


@dataclass(frozen=True)
class UIEvent:
    kind: str
    payload: dict = field(default_factory=dict)


class EventQueue:
    """FIFO of :class:`UIEvent` objects, safe to post to from any thread."""

    def __init__(self):
        self._queue: queue.Queue = queue.Queue()
        self._handlers = {}

    def post(self, kind, **payload):
        self._queue.put(UIEvent(kind, payload))

    def register(self, kind, handler):
        self._handlers[kind] = handler

    def clear(self):
        """Drop all pending events without dispatching them."""
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return

    def pending(self):
        return self._queue.qsize()

    def dispatch_pending(self, max_events=200):
        """Dispatch up to ``max_events`` queued events; call on the main thread.

        Returns the number of events dispatched. A failing handler is reported
        through the ``LOG`` handler (when that is not the one failing) and does
        not stop later events from being processed. Events with no registered
        handler are dropped.
        """
        count = 0
        while count < max_events:
            try:
                event = self._queue.get_nowait()
            except queue.Empty:
                break
            count += 1
            handler = self._handlers.get(event.kind)
            if handler is None:
                continue
            try:
                handler(**event.payload)
            except Exception as e:
                log_handler = self._handlers.get(LOG)
                if log_handler is not None and event.kind != LOG:
                    try:
                        log_handler(message=f"Internal UI error ({event.kind}): {e}")
                    except Exception:
                        pass
        return count


def progress_from_hook(d):
    """Turn a yt-dlp progress-hook dict into ``(fraction, text)`` or ``None``.

    Prefers the byte counters, falling back to ``_percent_str`` with ANSI
    colour codes removed. Returns ``None`` when no progress can be derived.
    """
    if d.get("postprocessor"):
        return None  # a postprocessor hook, not download progress
    if d.get("status") == "finished":
        return 1.0, "100%"
    if d.get("status") != "downloading":
        return None

    downloaded = d.get("downloaded_bytes")
    total = d.get("total_bytes") or d.get("total_bytes_estimate")
    if isinstance(downloaded, (int, float)) and isinstance(total, (int, float)) and total > 0:
        fraction = downloaded / total
    else:
        text = _ANSI_RE.sub("", str(d.get("_percent_str") or "")).strip().rstrip("%").strip()
        try:
            fraction = float(text) / 100
        except ValueError:
            return None

    fraction = min(max(fraction, 0.0), 1.0)
    return fraction, f"{fraction * 100:.1f}%"


def _human_bytes(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n:.0f} B"
        n /= 1024
    return f"{n:.1f} GB"


def detail_from_hook(d, left="{time} left"):
    """Speed and time left from a yt-dlp progress dict, e.g. '3.1 MB/s, 0:12 left'.

    ``left`` is the text for the time left, with a ``{time}`` placeholder
    (the UI passes a translation).
    """
    if d.get("status") != "downloading":
        return ""
    parts = []
    speed = d.get("speed")
    if isinstance(speed, (int, float)) and speed > 0:
        parts.append(f"{_human_bytes(speed)}/s")
    eta = d.get("eta")
    if isinstance(eta, (int, float)) and eta >= 0:
        minutes, seconds = divmod(int(eta), 60)
        hours, minutes = divmod(minutes, 60)
        parts.append(left.format(time=f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"))
    return ", ".join(parts)


# yt-dlp postprocessor names -> what the user sees while it runs (ISSUES.md #50).
_STAGES = {
    "Merger": "Merging video and audio",
    "FFmpegMerger": "Merging video and audio",
    "ExtractAudio": "Converting audio",
    "FFmpegExtractAudio": "Converting audio",
    "VideoRemuxer": "Preparing the file",
    "FFmpegVideoRemuxer": "Preparing the file",
    "VideoConvertor": "Re-encoding video (this can take a while)",
    "FFmpegVideoConvertor": "Re-encoding video (this can take a while)",
    "EmbedThumbnail": "Adding cover image",
    "Metadata": "Writing metadata",
    "FFmpegMetadata": "Writing metadata",
    "StripAudio": "Removing audio",
    "MoveFiles": "Saving",
}


def stage_from_hook(d):
    """Stage text for a postprocessor hook dict that just started, else None."""
    if d.get("status") != "started" or not d.get("postprocessor"):
        return None
    name = str(d["postprocessor"])
    return _STAGES.get(name, _STAGES.get(name.removesuffix("PP"), "Processing"))
