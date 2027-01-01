# FFmpeg and ffprobe

Every download mode needs FFmpeg (merging, conversion, metadata, trimming),
so the app checks for it at startup, on a worker thread (`media_tools.find_tools`):

1. The bundled `bin/ffmpeg(.exe)` and `bin/ffprobe(.exe)`. `bin/*.exe` are
   **Git LFS** objects: a clone without `git lfs pull` holds 134-byte pointer
   text files. These are detected and reported as "a Git LFS pointer, not the
   program. Run 'git lfs pull'".
2. Otherwise `ffmpeg` and `ffprobe` on `PATH`.

Each candidate must answer `-version` within 15 s (no console window is
opened on Windows). The log shows what was found, e.g.
`FFmpeg 7.1 (bundled: C:\...\bin)`.

If nothing works, an error dialog explains why, the status shows
"FFmpeg missing" and the download button reads **FFMPEG MISSING**; analysis
still works. `DownloadManager` also refuses to start a download without
FFmpeg, with the same message.

The tools' folder is passed to yt-dlp as `ffmpeg_location` (a folder, so
ffprobe is found next to ffmpeg) and put first on this process's `PATH`:
yt-dlp's check for partial (trimmed) downloads only looks on `PATH`, so
without it trimming failed with "ffmpeg is not installed" in the packaged app.

## Trimmed downloads

FFmpeg reads a trimmed part from the site itself, sound and picture over
separate connections. If one is dropped, plain FFmpeg finishes the other
track and reports success, which left files whose sound stopped partway.
`logic.RECONNECT_ARGS` makes it reconnect, and `logic.TrimCheck` measures
both tracks of the downloaded part: a short one is downloaded again once,
and the item fails if it is short at a different place again. A track that
ends at the same place twice ends there in the source and is kept.
