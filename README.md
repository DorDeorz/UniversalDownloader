<p align="center"><img src="app.png" width="112" alt="Orbida icon"></p>

# Orbida

Orbida downloads video and audio from YouTube, TikTok, Instagram, X and the
other sites [yt-dlp](https://github.com/yt-dlp/yt-dlp) supports. There are
two apps:

- **Windows**, built with Python and CustomTkinter.
- **Android**, built with Kivy and KivyMD.

Both run the same download code and use FFmpeg to merge, convert and trim.
Orbida was called **Universal Video Downloader** up to version 1.0.2.

[Türkçe](README.tr.md)

![Main window](docs/images/main-window.png)

## Download

Each version is one
[GitHub release](https://github.com/DorDeorz/UniversalDownloader/releases/latest)
that holds both apps.

| | File | Needs |
|---|---|---|
| Windows | `Orbida-Setup-<version>.exe` | Windows 10 or 11, 64-bit |
| Android | `Orbida-<version>.apk` | Android 7 or newer, 64-bit ARM phone |

`SHA256SUMS.txt` in the same release lists the checksums of both files.

**Windows.** Run the setup. It installs for your user only, with no
administrator prompt, and adds a Start menu entry. Everything the app needs
is included: FFmpeg, ffprobe, and Deno (which yt-dlp uses for YouTube). The
installer is not code-signed, so SmartScreen may say "Windows protected your
PC". Click **More info**, then **Run anyway**. If Universal Video Downloader
1.0.x is installed, the setup upgrades it in place and keeps your settings.

**Android.** Open the APK on the phone. Android asks you to allow "Install
unknown apps" for your browser or file manager. Allow it, go back and tap
**Install**. The app is not on Google Play, so Play Protect may scan it or
warn about an unknown developer: choose **More details**, then **Install
anyway**. If you had an Android preview (0.x), uninstall it once first:
1.0 has a new app id and its own signing key.

### Updates

Both apps check for a new version when they open and install it for you.
You do not need to uninstall first.

- **Windows.** An **Update to x.y.z** button appears in the top bar. It
  downloads the new setup, checks it against `SHA256SUMS.txt`, installs it
  and restarts Orbida.
- **Android.** Android asks you to confirm the update. It only installs an
  update signed with the same key as the installed app.

On Windows, see [docs/updates.md](docs/updates.md) for the details.

## Features

### Both apps

- **Paste or share a link, then Analyze.** A video shows its length. A
  playlist shows how many entries can be downloaded. Private, deleted,
  members-only and live entries are listed with the reason they are
  skipped.
- **Choose what to save.** Video with audio, or audio only. A quality cap
  (4K down to 360p) or an audio bitrate. MP4 or MKV for video. MP3, M4A,
  FLAC or WAV for audio.
- **Trim.** Download only part of a video, for example 0:10 to 1:30. The
  times are checked before the download starts.
- **Faster downloads.** Streamed videos (Instagram, X, live) download several
  parts at once. You can set how many under **Parallel connections**.
- **TikTok** works: yt-dlp sends browser-like requests (curl_cffi).
- **Spotify** tracks, albums and playlists: Spotify's own audio is
  copy-protected, so each song is looked up on YouTube and saved as audio.
  Of the first three results, the one closest in length to the song wins.
  The file is named "Artist - Song" and tagged with Spotify's title,
  artist, album and album cover. SoundCloud and Bandcamp download directly.
- **Subtitles** in the languages you choose, as srt, ass or vtt files next
  to the video or embedded into it.
- **Skip sponsors.** With SponsorBlock on, the parts the SponsorBlock
  community marked (you choose which: sponsor, "subscribe", intro, outro...)
  are cut out of YouTube videos, also inside a trimmed part.
- **YouTube Mix links.** A song opened inside a Mix downloads alone; a
  **Download the Mix** button offers the whole list.
- **A notification** tells you when downloads finish while you work in
  another window.
- **Several links at once.** Paste a list of links and press Analyze: each
  one downloads in turn.
- **Queue.** Links added while a download runs wait in a queue and start
  one after another.
- **Pause and resume** a running download; an analysis can be cancelled.
- **yt-dlp stays up to date.** Each update check also fetches the newest
  yt-dlp (checksum verified), used from the next start, so a site that
  changed works again without a new Orbida.
- **Playlists remember** what you downloaded before: those entries start
  unticked and marked, and **Only new** picks the rest.
- **Every item gets a result.** Each one ends as completed, failed, skipped
  or cancelled, and says why when it did not complete. Cancelling leaves no
  partial files behind.
- **Files never overwrite each other.** A second "Title.mp4" becomes
  "Title (2).mp4".
- **History** of finished downloads, with search, Open, Download again and
  Remove (with Undo; the file is never deleted).
- **After a download:** Open the file, retry the failed items, download
  again. Waiting links can be reordered or taken out of the queue.
- **Update channel:** stable or beta, and a version can be skipped.
- **Settings.** Theme and accent colour, language, parallel connections,
  a speed limit, a proxy (HTTP or SOCKS), pasting a copied link when the
  app opens, and keeping the device awake while downloading. Your choices
  are remembered.
- **Built-in updates** from GitHub releases.
- **Safe.** HTTPS certificates are always verified. Errors are shown in
  plain words, never hidden.

### Windows

- **Use it from an iPhone.** Click **iPhone**, scan the code, and the phone
  opens a page that downloads through this PC ([docs/phone.md](docs/phone.md)).
- **Browser extension** for Chrome, Edge, Brave, Opera and Firefox (see below).
- **Posts that need an account** (NSFW Reddit posts, most of Instagram,
  age-restricted YouTube videos). Turn on **Use my browser's sign-in**
  (Settings › Downloads, or answer Yes when Orbida asks) and Orbida sends
  Reddit, Instagram, YouTube, Facebook, X and TikTok their own cookies from
  your Firefox or Zen (also LibreWolf, Floorp, Waterfox). Off by default;
  no other site gets them, and Orbida never sees a password.
- **A failed download continues** from its partial files on the next try
  (only the same video, formats and file type; partial files older than 7
  days are deleted), and every finished file is checked with ffprobe.
- **Live streams** can be downloaded from their start.
- **Tray:** with Settings › Downloads › Keep running in the tray when
  closed, closing the window keeps Orbida (and its downloads) running in the
  notification area.
- **Clipboard watch:** with Settings › Copied links › Watch, every link
  you copy while Orbida runs is offered with a Download button.
- Video Only mode, and the WebM and Opus formats.
- Playlists open a selection dialog. The chosen entries go into their own
  folder with numbered names. Failed items can be retried with one click.
- 25 interface languages, switched without a restart. Three text sizes.
  Dark, light, black (AMOLED) or system theme, and eight accent colours.
- The window fits the screen and stays above the taskbar at every text
  size. Settings open inside the window and never need scrolling.
- The History page has Open, Show in folder and Remove.
- Keyboard shortcuts: Enter analyzes, Ctrl+Enter downloads, Esc cancels,
  Ctrl+O picks the folder, Ctrl+, opens Settings.
- The computer does not go to sleep while a download runs.
- Only one copy of the app runs at a time. Closing during a download asks
  first and then stops cleanly.
- Downloads go to `Downloads\Orbida` by default.

![Settings](docs/images/settings.png)
![History](docs/images/history.png)

#### Browser extension

The installer adds a small extension to the app and registers the
`orbida:` address with Windows. Once the extension is added to the browser,
its toolbar button (or Alt+Shift+D) sends the page you are on to Orbida, and
right-clicking a link offers **Download link with Orbida**. Orbida opens if
it is closed; a running Orbida takes the link and analyzes it. The browser
asks once whether it may open Orbida.

The extension is not in the Chrome Web Store, so it is added by hand:

1. In Orbida, open Settings › **Browser extension** and click **Open
   folder**.
2. In Chrome, Edge, Brave or Opera, open `chrome://extensions` (Edge:
   `edge://extensions`) and turn on **Developer mode**.
3. Click **Load unpacked** and choose the folder that opened.

**Firefox** (140 or newer) and browsers built on it, such as Zen, LibreWolf,
Floorp and Waterfox: in the same window click **Add to Firefox**, then **Add**
in the browser. Orbida opens it in your default browser when that is one of
them, otherwise in the first one it finds. This copy is signed by Mozilla, so Firefox keeps it after
it closes. It is not listed on addons.mozilla.org; the release also has it as
`Orbida-Firefox-<version>.xpi`, which can be dragged into a Firefox window.

The extension needs no access to the pages you visit: it only reads the
address of the tab when you click it.

![Browser extension](docs/images/extension.png)

### Android

- Material You design with Download, History and Settings tabs. On Android
  12 and newer, the colours follow your wallpaper.
- **Share** a link to Orbida from any app. Settings can make it analyze
  shared links right away.
- **YouTube without an account.** When YouTube asks you to "confirm you're
  not a bot", Orbida tries again through the phone's own browser engine.
  Signing in stays available but is optional.
- **NSFW Reddit posts and Instagram** need a signed-in account: Settings ›
  Reddit or Instagram (optional; Orbida also offers it when a post is
  refused). The sign-in stays on the phone.
- **Wi-Fi only** (Settings › Behaviour): asks before downloading on mobile
  data and pauses a running download until Wi-Fi is back.
- Files are saved to `Download/Orbida` and show up in gallery and music
  apps. History has search, Open, Share, Download again and Remove (with
  Undo).
- The notification has Pause/Resume and Cancel buttons, and Open when the
  download is finished.
- Pick which playlist entries to download.
- Downloads keep going in the background, with progress in a
  notification.
- The screen stays on while a download runs.
- 25 languages.

Details: [android/README.md](android/README.md).

## What we built, step by step

The project started as a working Windows prototype: about 400 lines in four
files. Each step below was tested before it was released.

1. **Review.** [ISSUES.md](ISSUES.md) lists 90 problems found in the
   prototype:
   - Trimming crashed. Video Only kept the audio. Audio Only offered video
     containers such as mp4.
   - HTTPS checks were off, and errors were silenced. Every job ended with
     "Finished!", even when nothing was downloaded.
   - Worker threads changed the window directly, which could freeze or
     crash it.
   - Files with the same name overwrote each other.
   - A fresh copy of the code started without FFmpeg.
   - There were no tests, and the build could not be reproduced.
2. **Core fixes** ([#5](https://github.com/DorDeorz/UniversalDownloader/pull/5)).
   The original structure stayed: `ui.py` for the window and `logic.py` for
   yt-dlp.
   - Each mode now produces what it says.
   - Trimming works, including in the packaged app.
   - One job runs at a time, and worker threads talk to the window through
     an event queue.
   - HTTPS verification is on. Network requests have timeouts and a limited
     number of retries.
   - File names are unique and fit Windows' path limit.
   - FFmpeg is detected, and a missing FFmpeg gets a clear error.
   - Dependencies are pinned, the build is reproducible, and more than 340
     tests run in CI on Windows and Linux.
3. **Redesign, languages and installer** (v1.0.0). A new window with
   in-app settings, 25 languages, and a Windows installer that GitHub
   Actions builds and tests.
4. **TikTok** (v1.0.1). curl_cffi is now bundled, so yt-dlp can make
   browser-like requests.
5. **Windows fix** (v1.0.2). The mode buttons no longer shrink at startup.
6. **Android app.** It shares the download code with the Windows app.
   FFmpeg and QuickJS are built for Android and bundled. Every change is
   tested on an Android emulator in CI.
7. **Android 0.2.** This round brought:
   - a Material You design;
   - settings;
   - TikTok, trimming and the Share menu;
   - history;
   - faster downloads.
8. **Android stability.** The app closed at the first tap on phones with
   Qualcomm Adreno graphics, such as many Xiaomi and Samsung phones. The
   touch effect that crashed their graphics driver is now off. Error
   reports can be copied from inside the app.
9. **YouTube on phones.** When YouTube asks to "confirm you're not a bot",
   Orbida tries again through the phone's browser engine. No account is
   needed.
10. **Speed and the name Orbida.** Lists and dialogs got lighter. The app got
    its new name and its orbit icon.
11. **Orbida 1.0.** Both apps now have the same name, icon and settings. On
    Windows, this release added:
    - the History page;
    - accent colours;
    - parallel connections;
    - auto-paste;
    - keeping the PC awake during downloads.

    Both apps update themselves. Android builds are signed with the
    project's own key, and one release holds both apps.

Still open: code signing for Windows (needs a certificate), proxy settings,
and remembering a playlist selection.

## Run from source (Windows)

Python 3.11 or newer.

```
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements-dev.txt
git lfs pull            # the real bin\ffmpeg.exe and bin\ffprobe.exe
python main.py
```

Run the checks with `python -m ruff check .` and `python -m pytest`. See
[DEVELOPMENT.md](DEVELOPMENT.md).

## Build and release

- `python build_app.py --onedir` builds the app folder.
  `installer\Orbida.iss` (Inno Setup 6) turns it into the setup EXE. See
  [docs/building.md](docs/building.md).
- The Android APK is built with buildozer. See
  [android/README.md](android/README.md).
- The **Release** workflow builds both apps and tests them. It installs the
  Windows app on a runner and updates it in place. It tests the Android app
  on an emulator. Then it publishes both files in one release, tagged
  `orbida-v<version>`.

## License notes

The apps bundle third-party software under its own licenses, including
FFmpeg. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
