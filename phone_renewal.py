"""Keep Orbida on the iPhone alive: renew its 7 days from this PC (docs/phone-renewal.md).

The work with Apple and the phone is done by orbida-renew (phone_renewer/),
a small program that is started for each renewal and talks in JSON lines.
This module starts it, remembers the outcome, and decides when the next
renewal is due. Windows' Task Scheduler runs ``Orbida.exe --renew-phone``
every hour (:func:`background`), so it also works while Orbida is closed.
The password never reaches this module's files: orbida-renew keeps it in
the system's password store.
"""

import json
import logging
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime
from xml.sax.saxutils import escape

import app_setup
import phone_server
import updates
from i18n import tr
from utils import resource_path

_log = logging.getLogger(__name__)

ARGUMENT = "--renew-phone"
TASK_NAME = "Orbida iPhone"  # the uninstaller removes it by this name (installer/Orbida.iss)
DAY = 24 * 3600
RENEW_BELOW = 4 * DAY   # renewed when less than this is left, so three days of misses are fine
WARN_BELOW = 1.5 * DAY
NOTICE_GAP = 12 * 3600
# Only the user can solve these, and trying on could lock the Apple account.
NEEDS_USER = frozenset({"bad_login", "needs_code", "other_account", "store"})
# The phone is not there right now; Apple was not asked, so the next hourly run may look again.
NOT_THERE = frozenset({"no_phone", "locked", "no_service", "phone"})
FIRST_WAIT, MAX_WAIT = 2 * 3600, 12 * 3600
_NO_WINDOW = 0x08000000


@dataclass(frozen=True)
class State:
    email: str = ""
    udid: str = ""
    name: str = ""        # the phone's name
    address: str = ""     # where it was last seen on the Wi-Fi
    expires: float = 0.0  # when Orbida on the phone stops opening
    failures: int = 0     # failed renewals in a row that reached Apple
    tried: float = 0.0    # when the last of them was
    error: str = ""       # its code; empty after a success
    noticed: float = 0.0  # when the user was last told


def state_path():
    return os.path.join(app_setup.data_dir(), "phone-renewal.json")


def load(path=None):
    try:
        with open(path or state_path(), encoding="utf-8") as f:
            raw = json.load(f)
        kinds = {f.name: type(getattr(State(), f.name)) for f in fields(State)}
        return State(**{k: kinds[k](v) for k, v in raw.items() if k in kinds})
    except FileNotFoundError:
        return State()
    except (OSError, ValueError, TypeError, AttributeError) as e:
        _log.warning("Ignoring the saved iPhone renewal: %s", e)
        return State()


def save(state, path=None):
    path = path or state_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(asdict(state), f, indent=2)
    os.replace(path + ".tmp", path)


def due(state, now):
    """Whether a background run should renew now."""
    if not state.email or state.error in NEEDS_USER or state.expires - now > RENEW_BELOW:
        return False
    if state.failures and now >= state.tried:
        return now - state.tried >= min(FIRST_WAIT * 2 ** (state.failures - 1), MAX_WAIT)
    return True


def after(state, answer, now):
    """The state after orbida-renew's last ``answer``."""
    if answer["event"] == "done":
        return replace(state, udid=answer["udid"], name=answer["name"], address=answer["address"] or state.address,
                       expires=float(answer["expires"]), failures=0, tried=now, error="", noticed=0.0)
    if answer["code"] in NOT_THERE:
        # An earlier problem that only the user can solve is still there.
        return state if state.error in NEEDS_USER else replace(state, error=answer["code"])
    return replace(state, error=answer["code"], failures=state.failures + 1, tried=now)


def worth_a_notice(state, now):
    """Whether to tell the user: it will stop opening soon, or only they can help."""
    if not state.email or now - state.noticed < NOTICE_GAP:
        return False
    return state.error in NEEDS_USER or state.expires - now < WARN_BELOW


def error_text(code, detail=""):
    key = f"renew.error_{code}"
    text = tr(key)
    return tr("renew.failed", error=detail or code) if text == key else text


def date_text(timestamp):
    return datetime.fromtimestamp(timestamp).strftime("%d.%m.%Y %H:%M")


# --- orbida-renew ---------------------------------------------------------------


def program():
    """orbida-renew, or None in a copy of Orbida built without it."""
    path = resource_path(os.path.join("bin", "orbida-renew" + (".exe" if sys.platform == "win32" else "")))
    return path if os.path.isfile(path) else None


def talk(request, on_message=None, answers=None, popen=subprocess.Popen):
    """Run orbida-renew with ``request``; returns its last message ("done" or "error").

    ``on_message(message)`` gets the others; when one asks something
    (Apple's code, a certificate), the reply is taken from the queue ``answers``.
    """
    lost = {"event": "error", "code": "internal", "detail": "orbida-renew ended without an answer"}
    path = program()
    if path is None:
        return dict(lost, detail="orbida-renew is missing")
    flags = {"creationflags": _NO_WINDOW} if sys.platform == "win32" else {}
    try:
        with popen([path], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                   text=True, encoding="utf-8", **flags) as process:
            def send(message):
                process.stdin.write(json.dumps(message) + "\n")
                process.stdin.flush()

            send(request)
            last = lost
            for line in process.stdout:
                last = json.loads(line)
                if last["event"] in ("done", "error"):
                    break
                if on_message is not None:
                    on_message(last)
                if last["event"] in ("code", "certificate"):
                    send(answers.get() if answers is not None else {"cancel": True})
                last = lost
    except (OSError, ValueError, KeyError) as e:
        return dict(lost, detail=str(e))
    if last["event"] == "error":
        detail = str(last.get("detail", ""))
        if request.get("email"):
            detail = detail.replace(request["email"], "<account>")
        last = dict(last, detail=detail)
        _log.warning("iPhone renewal: %s: %s", last.get("code"), detail)
    elif last.get("no_wifi"):
        _log.warning("The iPhone did not allow renewing over Wi-Fi: %s", last["no_wifi"])
    return last


def request_for(state, password="", interactive=False, ipa=""):
    return {**({"do": "install", "ipa": ipa} if ipa else {"do": "renew"}),
            "email": state.email, "password": password, "udid": state.udid, "address": state.address,
            "networks": phone_server.lan_addresses(), "interactive": interactive}


def forget(state, ask=talk):
    """Delete the saved password and everything remembered about the phone."""
    if state.email:
        ask({"do": "forget", "email": state.email})
    save(State())


def latest_app():
    """The iPhone app of the newest release, downloaded and checked; None when that did not work."""
    folder = os.path.join(app_setup.data_dir(), "iphone-app")
    try:
        release = updates.fetch_latest()
        if release is None or release.asset_url(updates.IPHONE_APP) is None:
            return None
        return updates.download_asset(release, updates.IPHONE_APP, folder)
    except updates.UpdateError as e:
        _log.warning("The iPhone app could not be downloaded: %s", e)
        return None


class Session:
    """One renewal started from the window, on its own thread.

    ``post(message)`` gets every message, the last one included, from that thread.
    ``app()`` gives the iPhone app's file, to install it instead of renewing.
    """

    def __init__(self, post, state, password="", app=None, ask=talk):
        self.answers: queue.Queue = queue.Queue()
        self._post, self._state, self._password, self._app, self._ask = post, state, password, app, ask
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        ipa = ""
        if self._app is not None:
            self._post({"event": "step", "step": "downloading"})
            ipa = self._app()
            if not ipa:
                self._post({"event": "error", "code": "no_ipa"})
                return
        last = self._ask(request_for(self._state, self._password, True, ipa), self._post, self.answers)
        known = load()
        # A mistyped new account must not replace the one that works, and a
        # failed installation says nothing about the next renewal.
        if last["event"] == "done" or (not ipa and known.email in ("", self._state.email)):
            state = after(self._state, last, time.time())
            if last["event"] == "done" or known.email:
                try:
                    save(state)
                except OSError as e:
                    _log.warning("Could not save the iPhone renewal: %s", e)
        self._post(last)


def background(now=None, ask=talk, notify=app_setup.notify):
    """The hourly run: renew when it is due, and tell the user when they are needed."""
    now = time.time() if now is None else now
    state = load()
    if due(state, now):
        state = after(state, ask(request_for(state)), now)
        _log.info("iPhone renewal: %s", state.error or f"renewed until {date_text(state.expires)}")
    if worth_a_notice(state, now):
        body = error_text(state.error) if state.error else tr("renew.until", name=state.name,
                                                              date=date_text(state.expires))
        notify(tr("renew.notice"), body)
        state = replace(state, noticed=now)
    if state != load():
        save(state)


# --- Windows' Task Scheduler ------------------------------------------------------

# As the signed-in user, without a password or administrator rights. On battery
# too, and right after a missed hour (the PC slept).
_TASK = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>{description}</Description></RegistrationInfo>
  <Triggers><TimeTrigger>
    <Repetition><Interval>PT1H</Interval></Repetition>
    <StartBoundary>{start}</StartBoundary>
  </TimeTrigger></Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT15M</ExecutionTimeLimit>
  </Settings>
  <Actions><Exec><Command>{command}</Command><Arguments>{arguments}</Arguments></Exec></Actions>
</Task>
"""


def can_schedule():
    """Only the installed app has a program file that stays in its place."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False)) and program() is not None


def _schtasks(*arguments, run=subprocess.run):
    """Error text, or None when it worked."""
    try:
        done = run(["schtasks.exe", *arguments], capture_output=True, text=True, errors="replace", timeout=30,
                   stdin=subprocess.DEVNULL, **({"creationflags": _NO_WINDOW} if sys.platform == "win32" else {}))
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)
    return None if done.returncode == 0 else (done.stderr or done.stdout).strip() or str(done.returncode)


def scheduled(run=subprocess.run):
    return _schtasks("/Query", "/TN", TASK_NAME, run=run) is None


def schedule(on, run=subprocess.run, command=None):
    """Turn the hourly run on or off; returns an error text or None."""
    if not on:
        return _schtasks("/Delete", "/F", "/TN", TASK_NAME, run=run) if scheduled(run) else None
    text = _TASK.format(description="Renews Orbida on the iPhone", start=datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                        command=escape(command or sys.executable), arguments=ARGUMENT)
    handle, path = tempfile.mkstemp(suffix=".xml")
    try:
        with os.fdopen(handle, "w", encoding="utf-16") as f:
            f.write(text)
        return _schtasks("/Create", "/F", "/TN", TASK_NAME, "/XML", path, run=run)
    finally:
        os.unlink(path)
