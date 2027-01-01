**Orbida for Android**, version 1.2.6 (64-bit ARM phones, Android 7 or newer). Not on Google Play; Android's Play Protect may scan it when it is installed.

Coming from an Android preview (UniversalDownloader or Orbida 0.x)? Uninstall it once: 1.0 has a new app id and signing key. From 1.0 on, the app updates itself (Settings › About › Check for updates).

**New in 1.2.6**
- "Only part of it" keeps the sound: when the site drops the sound's connection, the app reconnects instead of saving a file whose sound stops partway. A part that is still incomplete is downloaded once more, then reported as failed.

**New in 1.2.5**
- Instagram stories download again (sign in under Settings › Instagram): one story, or an account's stories and highlights as a list. Photo stories cannot be downloaded.
- When a link cannot be read, the reason is shown once and in your language.
- yt-dlp 2026.12.12.

**New in 1.2.4**
- Notification buttons: Pause/Resume and Cancel while downloading, Open when finished.
- A single video shows its picture and about how big the file will be.
- After a download: Open, Share, Retry the failed ones, Download again.
- The Download button stays at the bottom; trimming sits under More options; errors stay in a card until closed; the activity log wraps, scrolls and has Copy and Clear.
- Waiting links can be moved up or taken out of the queue.
- Playlist picker: search, entries left out with the reason, 100 rows at a time; the choice is remembered per playlist.
- History: search, Show more, the phone's date format, Download again, Undo after Remove or Clear.
- Settings: search, subtitle languages and embedding, SponsorBlock parts, update channel (stable/beta) and Skip this version, battery optimisation, Licenses.
- Landscape and tablets; the sign-in page follows the dark theme; screen readers hear tab changes and results.

**New in 1.2.3**
- Pause and resume: the button on the progress card holds a download and lets it go on.
- Download on Wi-Fi only (Settings › Behaviour): asks before downloading on mobile data and pauses a running download until Wi-Fi is back.
- yt-dlp updates itself when the app checks for updates, so changed sites work again without a new Orbida.
- An analysis can be cancelled with the Download button (it reads Cancel meanwhile).
- Instagram sign-in (Settings › Instagram); age-restricted YouTube videos offer the YouTube sign-in.
- The app's texts are in all 25 languages.
- A link shared while a download runs waits in the queue; Back closes a dialog or returns to Download; low free space is pointed out.

**New in 1.2.2**
- NSFW Reddit posts: Reddit shows them only to signed-in accounts. Settings › Reddit › Sign in to Reddit (optional; the app also offers it when Reddit refuses a post). The sign-in stays on this phone.
- A song opened inside a YouTube Mix downloads alone; a "Download the Mix" button gets the whole Mix.
- SponsorBlock: Settings can cut sponsor segments out of YouTube videos (off by default).

**New in 1.2.1**
- No changes in the Android app (the Windows app gets a permanent Firefox add-on).

**New in 1.2.0**
- Spotify songs are saved as "Artist - Song" with Spotify's title, artist, album and album cover.
- Better Spotify matches: of the first three YouTube results, the one closest in length to the song is downloaded.
- Subtitles: Settings › Downloads › Subtitles saves a video's subtitles as .srt files next to it.
- Several links at once: paste a list of links and tap Analyze; each one downloads in turn.
- Settings › Connection: a speed limit and a proxy.

**New in 1.1.1**
- Spotify playlists longer than 100 songs now download in full.

**New in 1.1.0**
- New look, after FitWren: a large title on each page, a round Download button in the middle of the bottom bar, and a progress ring.
- Two tiles show the files and size downloaded in the last 7 days. Settings › Appearance has a new pure black (AMOLED) switch.
- Spotify tracks, albums and playlists: each song is found on YouTube and saved as audio.
- Playlists: choose which videos to download. Ones downloaded before start unticked and are marked.
- Queue: a link added while a download runs waits and starts by itself afterwards.
- Downloads keep going in the background, with their progress in a notification.

**New in 1.0.1**
- Fixed: Reddit videos failed with "The downloaded file is empty". They download normally now.

**New in 1.0.0**
- The first stable version, signed with the project's own key, so every later version installs over it.
- Updates inside the app: Orbida looks for a new version on GitHub when it opens, downloads it and hands it to Android to install.
- Each version is one GitHub release with both the Windows and the Android app.

**New in 0.2.7**
- The app is now called Orbida; the start screen shows the name under the icon. New downloads go to `Download/Orbida`; earlier ones stay where they are and remain in History.
- Smoother: Settings, History and the choice dialogs open several times faster, Settings and History are prepared in the background after start-up, and touches and scrolling no longer run hundreds of mouse-hover checks.

**New in 0.2.6**
- YouTube without an account: when YouTube asks to "confirm you're not a bot", the app tries again through the phone's own browser engine, the way a browser would open the video. No sign-in needed.
- If YouTube blocks even that, the app says so and suggests Wi-Fi or another network. Signing in (Settings › YouTube) stays available but optional.

**New in 0.2.5**
- YouTube: sign in to YouTube inside the app (Settings › YouTube, or the button shown with the "confirm you're not a bot" error). YouTube lets signed-in sessions through; the sign-in stays on the phone. A spare Google account is safest.
- Copy diagnostic log starts with the app's own log and skips the first-start lines.

**New in 0.2.4**
- YouTube: when YouTube asks to "confirm you're not a bot", the app retries with YouTube's TV and embedded players, which are often let through, and keeps using the one that worked.
- Faster: a video's download reuses what Analyze found instead of asking the site again, and YouTube's player code is cached between runs.
- Quality, format and settings choices open in a scrolling dialog that fits every screen.
- Smoother: fewer redraws while downloading, History and Settings rebuilt only after a change, quicker tab switches.
- New app icon and start screen.

**New in 0.2.3**
- Fixed: the app closed at the first tap on phones with Qualcomm Adreno graphics (many Xiaomi and Samsung phones). The touch ripple that crashed their graphics driver is off; buttons still light up when pressed.

**New in 0.2.2**
- After an unexpected close, the report also includes what Android logged about it.
- Settings › About › Copy diagnostic log copies the app's recent Android log.

**New in 0.2.1**
- When something goes wrong, the app stays open and shows the error instead of closing.
- If it still closes unexpectedly, the next start shows a report you can copy and send.

**New in 0.2.0**
- Material You design with Download, History and Settings tabs. On Android 12 and newer the colours follow your wallpaper.
- Settings: light, dark or system theme, accent colour, language, default mode, quality and formats, parallel connections, auto-paste, keep the screen on, history.
- About: version, what's new and the bundled components, in Settings.
- Faster downloads: streamed videos (Instagram, X, live) download several parts at once.
- TikTok support (browser impersonation with curl_cffi).
- Trim: download only part of a video.
- Share a link from another app straight to UniversalDownloader.
- Download history with Open, Share and Remove.
- More formats: MKV, FLAC, WAV and an audio bitrate choice.
- Smaller FFmpeg: its programs share one copy of the code.

**Updating:** uninstall the old preview first; every preview is signed with a different debug key, so Android will not install over it.

**Install:** download the `.apk` on the phone, open it, allow "Install unknown apps" for your browser or file manager when Android asks, then tap Install. Play Protect may warn about an unknown developer; choose "Install anyway".
