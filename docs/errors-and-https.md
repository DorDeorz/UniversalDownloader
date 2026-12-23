# HTTPS verification and error reporting

All `yt_dlp.YoutubeDL` instances are built from `logic.base_ydl_options()`.

- **HTTPS certificates are verified.** `nocheckcertificate` is never set, so a
  download from a server with an invalid or intercepted certificate fails with
  a `CERTIFICATE_VERIFY_FAILED` error instead of continuing silently.
- **Messages are not silenced.** Instead of `quiet`/`no_warnings`, yt-dlp output
  goes through `logic.YtDlpLogger`. Warnings and errors are forwarded to the
  optional `log_callback` (prefixed `Warning: ` for warnings) and to the
  `logic` Python logger; routine output goes to the logger at debug level.
- **No colour codes.** yt-dlp colours messages when stderr is a console (as
  on Windows), so the options set `color='no_color'`, and the logger and
  `describe_error` also strip any ANSI codes left in a message.
- **Single downloads raise on failure.** `download_video` does not use
  `ignoreerrors`, so any failure (network, extractor, format, postprocessor)
  reaches `error_callback` and `complete_callback` is not called. A missing
  info result is also treated as a failure.
- **Playlist analysis tolerates bad entries.** `fetch_info` keeps
  `ignoreerrors` so one unavailable entry does not abort the whole playlist,
  but the entry errors are still logged, and when the whole lookup fails the
  returned `{'error', 'error_type'}` carries yt-dlp's real reason.

## Instagram stories

yt-dlp's story extractor relies on an Instagram request that no longer
answers, and then says "You need to log in" even to signed-in accounts
([yt-dlp #17755](https://github.com/yt-dlp/yt-dlp/issues/17755)).
`instagram_stories.py` reads the stories from the story page's own data first
and leaves the link to yt-dlp when the page has none. A sign-in is still
needed. A link to one story downloads that story; a link to an account's
stories or a highlight lists its videos. Photo stories and expired stories
are reported as such.
