# Orbida for iPhone

A SwiftUI app with Python, yt-dlp, FFmpeg and Orbida's own download code inside
it. It works without a computer once installed. Needs iOS 16 or newer.

## Install

Apple does not allow apps like this in the App Store, so `Orbida.ipa` is
installed with [SideStore](https://sidestore.io) or [AltStore](https://altstore.io)
and your own Apple account:

1. Install SideStore or AltStore by following its own guide. The first
   installation needs a computer. SideStore's own VPN app, LocalDevVPN, left the
   App Store in December 2026: choose SideStore (Nightly) and WireGuard instead.
2. Download `Orbida.ipa` on the iPhone.
3. In SideStore or AltStore open **My Apps**, tap **+** and choose the file.

With a free Apple account an app stops opening after 7 days, and three such
apps fit on one iPhone. Renew it in SideStore or AltStore (**Refresh All**);
downloads and settings stay. Orbida shows the days left, can remind you, and
explains the automatic renewal with the Shortcuts app (with LocalDevVPN only).

## How it works

| Part | Where |
| --- | --- |
| Screens, renewal, Photos | `Orbida/*.swift` |
| Python, FFmpeg and JavaScript inside the app | `Orbida/OrbidaCore.c` |
| The download queue the screens talk to | `app/orbida_ios.py` |
| Programs without processes: iOS starts none | `app/ios_process.py` |
| FFmpeg as libraries (LGPL build) | `native/build_ffmpeg.sh` |

Trimming, subtitles (inside the video), skipping YouTube's sponsors and optional
sign-ins (Instagram, Reddit, X, TikTok, Facebook, YouTube) work as on the desktop.
A sign-in happens on the site's own page; its cookies stay in the app's private
folder on the iPhone.

yt-dlp runs YouTube's JavaScript with the iPhone's own JavaScriptCore.
Downloads go to **Files › On My iPhone › Orbida**. iOS pauses an app that is not
on the screen, so a long download needs Orbida open; the screen stays on.

## Build

Needs a Mac with Xcode, Python 3.13 and XcodeGen. From the repository's root:

```sh
ios/native/build_ffmpeg.sh ios/.build/ffmpeg iphonesimulator iphoneos
ios/fetch_deps.sh iphonesimulator iphoneos
python3 ios/stage.py
xcodegen --spec ios/project.yml
open ios/Orbida.xcodeproj
```

The **iPhone** workflow on GitHub does this, runs `ios/test_simulator.sh` and
keeps the unsigned `Orbida.ipa`.
