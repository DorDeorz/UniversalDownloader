"""Remember the user's choices between runs (ISSUES.md #20, #43).

Stored as JSON in the per-user data folder. Unknown or invalid values fall
back to defaults, and a damaged file never stops the app from starting.
"""

import json
import logging
import os
import re
from dataclasses import MISSING, asdict, dataclass, fields, replace

import formats
import i18n
import urls

_log = logging.getLogger(__name__)

THEMES = ("System", "Dark", "Light", "Black")  # Black: the dark theme on black (AMOLED)
# Accent colour names, as on Android; ui.ACCENTS holds their colours.
ACCENTS = ("Indigo", "Blue", "Teal", "Green", "Purple", "Pink", "Red", "Orange")
# Parallel fragment downloads for segmented (HLS/DASH) streams.
FRAGMENTS_MIN, FRAGMENTS_MAX = 1, 16
# Download speed limits in MB/s (0: no limit).
SPEED_LIMITS = (0, 1, 2, 5, 10, 20)
# What the app does with links copied to the clipboard.
CLIPBOARD_CHOICES = ("off", "start", "watch")
# Text size choice -> CustomTkinter widget scaling.
TEXT_SIZES = {"Normal": 1.0, "Large": 1.15, "Larger": 1.3}
# Subtitle file types (FFmpeg converts to each) and update channels.
SUBTITLE_FORMATS = ("srt", "ass", "vtt")
UPDATE_CHANNELS = ("stable", "beta")


@dataclass
class Settings:
    download_folder: str = ""
    mode: str = formats.VIDEO_AUDIO
    format: str = "mp4"
    quality: str = "Best"
    theme: str = "System"
    text_size: str = "Normal"
    open_folder_when_done: bool = False
    show_summary: bool = True
    language: str = i18n.AUTO  # a code from i18n.LANGUAGES, or follow the system
    accent: str = "Indigo"
    fragments: int = 4           # parallel connections for streamed videos
    auto_paste: bool = True      # take a link from the clipboard when the app opens
    watch_clipboard: bool = False  # offer every link copied while the app runs
    subtitles: bool = False      # save a video's subtitles as .srt files next to it
    sponsorblock: bool = False   # cut SponsorBlock segments (sponsors, intros) from YouTube videos
    speed_limit: int = 0         # MB/s, one of SPEED_LIMITS; 0 means no limit
    proxy: str = ""              # urls.proxy_url address; empty for a direct connection
    reddit_browser_sign_in: bool = False  # send Reddit the cookies of the user's Firefox/Zen sign-in
    keep_awake: bool = True      # keep the PC from sleeping while a download runs
    close_to_tray: bool = False  # closing the window keeps Orbida running in the tray (Windows)
    save_history: bool = True
    check_updates: bool = True   # look for a new version at start
    last_version: str = ""       # version that ran last; "what's new" shows after an update
    subtitle_langs: str = ""     # "en, tr"; empty: the app's language, then English
    subtitle_format: str = "srt"  # one of SUBTITLE_FORMATS
    subtitle_embed: bool = False  # put the subtitles into the video instead of next to it
    sponsorblock_categories: str = ",".join(formats.SPONSORBLOCK_CATEGORIES)  # cut when sponsorblock is on
    live_from_start: bool = False  # a live stream downloads from its start, not from now
    verbose_log: bool = False    # yt-dlp's detailed output in the log file (for bug reports)
    update_channel: str = "stable"  # one of UPDATE_CHANNELS; beta also offers pre-releases
    skipped_version: str = ""    # the update the user chose to skip
    window_geometry: str = ""    # "WxH+X+Y" of the main window when it last closed
    onboarded: bool = False      # the first-run tips were shown
    phone_access: bool = False   # serve the page phones download through (phone_server.py)
    phone_token: str = ""        # the secret in that page's address
    phone_port: int = 8765

    def normalized(self, default_folder):
        """A copy with every value valid for the current version."""
        mode = self.mode if self.mode in formats.MODES else formats.VIDEO_AUDIO
        fmt = self.format if self.format in formats.formats_for_mode(mode) else formats.formats_for_mode(mode)[0]
        quality = self.quality if self.quality in formats.qualities_for_mode(mode) else "Best"
        theme = self.theme if self.theme in THEMES else "System"
        folder = self.download_folder if isinstance(self.download_folder, str) and self.download_folder else \
            default_folder
        text_size = self.text_size if self.text_size in TEXT_SIZES else "Normal"
        language = self.language if self.language in i18n.LANGUAGES else i18n.AUTO
        accent = self.accent if self.accent in ACCENTS else "Indigo"
        fragments = min(max(self.fragments, FRAGMENTS_MIN), FRAGMENTS_MAX)
        speed_limit = self.speed_limit if self.speed_limit in SPEED_LIMITS else 0
        try:
            proxy = urls.proxy_url(self.proxy)
        except ValueError:
            proxy = ""
        subtitle_format = self.subtitle_format if self.subtitle_format in SUBTITLE_FORMATS else "srt"
        channel = self.update_channel if self.update_channel in UPDATE_CHANNELS else "stable"
        categories = ",".join(formats.sponsorblock_categories(self.sponsorblock_categories))
        token = self.phone_token if re.fullmatch(r"[\w-]{16,}", self.phone_token, re.ASCII) else ""
        port = self.phone_port if 1024 <= self.phone_port <= 65000 else 8765
        geometry = self.window_geometry if re.fullmatch(r"\d+x\d+[+-]-?\d+[+-]-?\d+", self.window_geometry) else ""
        return replace(self, download_folder=folder, mode=mode, format=fmt, quality=quality, theme=theme,
                       text_size=text_size, language=language, accent=accent, fragments=fragments,
                       speed_limit=speed_limit, proxy=proxy, subtitle_format=subtitle_format,
                       update_channel=channel, sponsorblock_categories=categories, window_geometry=geometry,
                       phone_token=token, phone_port=port)

    @property
    def clipboard(self):
        """The clipboard setting as one of CLIPBOARD_CHOICES."""
        return "watch" if self.watch_clipboard else "start" if self.auto_paste else "off"

    def with_clipboard(self, choice):
        """A copy with the clipboard setting ``choice`` (one of CLIPBOARD_CHOICES)."""
        return replace(self, auto_paste=choice != "off", watch_clipboard=choice == "watch")


def load(path, default_folder):
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("not a JSON object")
    except FileNotFoundError:
        raw = {}
    except (OSError, ValueError) as e:
        _log.warning("Ignoring unreadable settings %s: %s", path, e)
        raw = {}
    # Keep only known keys whose value has the default's type.
    types = {f.name: type(f.default) for f in fields(Settings) if f.default is not MISSING}
    values = {k: v for k, v in raw.items() if k in types and type(v) is types[k]}
    return Settings(**values).normalized(default_folder)


def save(path, settings):
    """Write atomically so a crash mid-write cannot corrupt the file."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(asdict(settings), f, indent=2)
        os.replace(tmp, path)
    except OSError as e:
        _log.warning("Could not save settings to %s: %s", path, e)


def download_speed_options(settings):
    """yt-dlp options that make downloads faster (the Android app uses the same).

    Segmented streams (HLS/DASH, used by Instagram, X, many live and news
    sites) download several fragments at once. Plain HTTP files are fetched
    in 10 MB ranges, which keeps servers that slow down long single
    requests from throttling the transfer. A speed limit (Settings) caps
    the whole transfer.
    """
    options = {
        "concurrent_fragment_downloads": settings.fragments,
        "http_chunk_size": 10 * 1024 * 1024,
    }
    if settings.speed_limit:
        options["ratelimit"] = settings.speed_limit * 1024 * 1024
    return options
