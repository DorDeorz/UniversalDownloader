"""Programs on iOS, where an app cannot start other processes.

yt-dlp and Orbida's own code run FFmpeg, ffprobe and a JavaScript runtime
with :mod:`subprocess`. iOS allows no child processes, so :func:`install`
replaces ``subprocess.Popen`` with :class:`Popen`, which runs the same
command line inside the app:

- ``ffmpeg`` and ``ffprobe`` are libraries built from FFmpeg's own programs
  (ios/native/build_ffmpeg.sh), called by OrbidaCore.c;
- ``qjs``, the QuickJS runtime yt-dlp knows, is answered by the system's
  JavaScriptCore.

Everything else raises FileNotFoundError, as a missing program does.
"""

import errno
import io
import os
import subprocess
import threading

PIPE, STDOUT, DEVNULL = subprocess.PIPE, subprocess.STDOUT, subprocess.DEVNULL
# yt-dlp reads the version from the help text; any recent one passes its check.
QJS_HELP = "QuickJS-ng version 0.17.0 (JavaScriptCore)\n"

# native.tool(name, [arguments], out_fd, err_fd) -> exit code
# native.stop(name): ask the running tool to finish
# native.js(source) -> (output, error or None)
_native = None
# FFmpeg keeps its state in global variables, so one runs at a time.
_turns = {"ffmpeg": threading.Lock(), "ffprobe": threading.Lock()}


def _write(fd, text):
    data = text.encode("utf-8")
    while data:
        data = data[os.write(fd, data):]


def _run_js(args, out, err):
    if "--script" not in args:
        _write(out, QJS_HELP)
        return 1  # what qjs --help returns
    with open(args[args.index("--script") + 1], encoding="utf-8") as f:
        output, error = _native.js(f.read())
    _write(out, output)
    if error:
        _write(err, error + "\n")
    return 1 if error else 0


class _Input(io.RawIOBase):
    """FFmpeg's standard input: yt-dlp sends "q" there to end a download early."""

    def __init__(self, process):
        self._process = process

    def writable(self):
        return True

    def write(self, data):
        if b"q" in (data.encode() if isinstance(data, str) else bytes(data)):
            self._process.terminate()
        return len(data)


class Popen:
    """The part of subprocess.Popen that yt-dlp and Orbida use."""

    def __init__(self, args, bufsize=-1, executable=None, stdin=None, stdout=None, stderr=None,
                 universal_newlines=None, text=None, encoding=None, errors=None, **_ignored):
        self.args = args
        argv = [args] if isinstance(args, (str, os.PathLike)) else list(args)
        argv = [os.fsdecode(a) for a in argv]
        self._name = os.path.basename(argv[0])
        if self._name not in ("ffmpeg", "ffprobe", "qjs"):
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), argv[0])
        self.pid = 0
        self.returncode = None
        self._result = None
        self._stopped = False
        self._running = False
        self._done = threading.Event()
        self._lock = threading.Lock()
        self._collected: dict = {}
        self._readers: list = []
        text = bool(text or universal_newlines or encoding or errors)
        self._text = (encoding or "utf-8", errors or "strict") if text else None
        self.stdin = _Input(self) if stdin == PIPE else None
        self.stdout, out = self._output(stdout)
        self.stderr, err = (None, os.dup(out)) if stderr == STDOUT else self._output(stderr)
        threading.Thread(target=self._work, args=(argv, out, err), name=self._name, daemon=True).start()

    def _output(self, target):
        """(our end to read or None, the end the program writes to)"""
        if target == PIPE:
            read, write = os.pipe()
            file = os.fdopen(read, "rb")
            if self._text:
                file = io.TextIOWrapper(file, encoding=self._text[0], errors=self._text[1])
            return file, write
        if target is None or target == DEVNULL:
            return None, os.open(os.devnull, os.O_WRONLY)
        return None, os.dup(target if isinstance(target, int) else target.fileno())

    def _work(self, argv, out, err):
        code = 1
        try:
            if self._name == "qjs":
                code = _run_js(argv, out, err)
            else:
                with _turns[self._name]:
                    with self._lock:
                        self._running = not self._stopped
                    if self._running:
                        code = _native.tool(self._name, argv, out, err)
                    with self._lock:
                        self._running = False
        except Exception as e:  # reported like a program that failed
            try:
                _write(err, f"{type(e).__name__}: {e}\n")
            except OSError:
                pass
        finally:
            os.close(out)
            os.close(err)
            self._result = -15 if self._stopped else code
            self._done.set()

    def poll(self):
        if self._done.is_set():
            self.returncode = self._result
        return self.returncode

    def wait(self, timeout=None):
        if not self._done.wait(timeout):
            raise subprocess.TimeoutExpired(self.args, timeout)
        return self.poll()

    def _collect(self, name, file):
        try:
            self._collected[name] = file.read()
        except ValueError:  # closed meanwhile
            pass

    def communicate(self, input=None, timeout=None):
        if input and self.stdin:
            self.stdin.write(input)
        if not self._readers:
            for name, file in (("out", self.stdout), ("err", self.stderr)):
                if file is not None:
                    reader = threading.Thread(target=self._collect, args=(name, file), daemon=True)
                    reader.start()
                    self._readers.append(reader)
        self.wait(timeout)
        for reader in self._readers:
            reader.join()
        empty = "" if self._text else b""
        return (self._collected.get("out", empty) if self.stdout else None,
                self._collected.get("err", empty) if self.stderr else None)

    def terminate(self):
        with self._lock:
            if self._done.is_set():
                return
            if self._stopped:
                return
            self._stopped = True
        threading.Thread(target=self._keep_stopping, daemon=True).start()

    def _keep_stopping(self):
        # Asked again until it ends: a program that is just starting resets its state.
        while not self._done.wait(0.1):
            with self._lock:
                if self._running:
                    _native.stop(self._name)

    kill = terminate

    def send_signal(self, _signal):
        self.terminate()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        # Without a reader a full pipe would hold the program up forever.
        for file in (self.stdout, self.stderr):
            if file is not None and not self._readers:
                file.close()
        self.wait()
        for file in (self.stdout, self.stderr):
            if file is not None:
                file.close()


def install(native):
    """Use ``native`` for every program from now on; call it before yt-dlp is imported."""
    global _native
    _native = native
    subprocess.Popen = Popen  # type: ignore[misc]
