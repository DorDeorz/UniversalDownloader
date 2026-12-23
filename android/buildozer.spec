# buildozer settings for the Android preview. Build with
# .github/workflows/android.yml, or locally on Linux (see android/README.md).

[app]
# The name under the icon. The app id (io.github.dordeorz.orbida) must never
# change again: Android only updates an app with the same id and signing key.
title = Orbida
package.name = orbida
package.domain = io.github.dordeorz
# Filled by android/stage.py: android/app plus the shared modules.
source.dir = .build/src
source.include_exts = py,json
# The version comes from version.py (staged next to main.py), the one place
# every part of Orbida reads it from.
version.regex = __version__ = ['"](.*)['"]
version.filename = .build/src/version.py
# The app icon and start screen, drawn from android/icon/icon.svg (see
# android/icon/render.py). Android 8+ shows the adaptive layers in the
# launcher's shape; older versions show icon.png.
icon.filename = icon/icon.png
icon.adaptive_foreground.filename = icon/icon_fg.png
icon.adaptive_background.filename = icon/icon_bg.png
presplash.filename = icon/presplash.png
android.presplash_color = #221B4F
# Portrait and landscape; on wide screens the pages keep a readable width (main._fit_width).
orientation = portrait, landscape, portrait-reverse, landscape-reverse
fullscreen = 0

# Local recipes in android/recipes: udtools adds FFmpeg, ffprobe and
# QuickJS; kivymd, materialyoucolor, curl_cffi and charset_normalizer
# install pinned wheels without pulling in dependencies the app does not use
# (see android/recipes/wheel_recipe.py). cffi comes from python-for-android
# for curl_cffi, which lets yt-dlp impersonate a browser (TikTok). The rest
# are yt-dlp and the pure-Python parts of its extras, pinned like
# requirements.txt; brotli, websockets and pycryptodomex need native builds
# and yt-dlp works without them.
requirements = python3,kivy==2.3.1,pyjnius,android,udtools,charset_normalizer,materialyoucolor,kivymd,asyncgui==0.6.3,asynckivy==0.6.4,cffi,curl_cffi,yt-dlp==2026.12.12,yt-dlp-ejs==0.9.0,certifi==2026.11.20,mutagen==1.48.1

# Storage permission is only needed on Android 10 and older; newer versions
# let the app write its own files to Download/ without it.
# WAKE_LOCK keeps a download running while the screen is off.
# FOREGROUND_SERVICE(_DATA_SYNC) lets DownloadService keep it running while
# the app is in the background; POST_NOTIFICATIONS shows its progress
# (asked for on Android 13+ when the first download starts).
# REQUEST_INSTALL_PACKAGES lets the app hand a downloaded update to Android's
# installer (self_update.py, UpdateInstaller.java).
# REQUEST_IGNORE_BATTERY_OPTIMIZATIONS lets Settings ask Android to leave
# long downloads in the background alone (android_env.ask_ignore_battery_optimizations).
android.permissions = INTERNET, ACCESS_NETWORK_STATE, WAKE_LOCK, FOREGROUND_SERVICE, FOREGROUND_SERVICE_DATA_SYNC, POST_NOTIFICATIONS, REQUEST_INSTALL_PACKAGES, REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, (name=android.permission.WRITE_EXTERNAL_STORAGE;maxSdkVersion=29), (name=android.permission.READ_EXTERNAL_STORAGE;maxSdkVersion=29)
android.extra_manifest_application_arguments = manifest_application_arguments.xml
# Offer the app in Android's Share menu for links (text); a link shared
# while the app runs reaches the same activity (singleTask).
android.manifest.intent_filters = intent_filters.xml
android.manifest.launch_mode = singleTask

android.api = 35
android.minapi = 24
android.ndk = 28c
android.ndk_api = 24
android.archs = arm64-v8a
android.accept_sdk_license = True
android.allow_backup = False
android.enable_androidx = True
# Java sources: BrowserFetch (the hidden WebView behind browser_route.py),
# UpdateInstaller (installs an update over the app) and DownloadService
# (background downloads with a progress notification).
android.add_src = java
# `buildozer android release` makes an APK (signed with the key from the
# P4A_RELEASE_* variables, see .github/workflows/android.yml), not a bundle.
android.release_artifact = apk

p4a.local_recipes = recipes
p4a.bootstrap = sdl2
# Adds DownloadService to the manifest (p4a's template has no place for it).
p4a.hook = p4a_hook.py

[buildozer]
log_level = 2
warn_on_root = 0
