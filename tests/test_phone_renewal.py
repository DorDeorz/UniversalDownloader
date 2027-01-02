"""Renewing Orbida on the iPhone from the PC: when, what is remembered, the window and Windows' task."""

import os
import subprocess
import sys
import types
import xml.etree.ElementTree as ET
from dataclasses import replace

import pytest

import i18n
import phone_renewal as pr
import ui
import ui_helpers
from ui_helpers import pump

needs_display = pytest.mark.skipif(sys.platform != "win32" and not os.environ.get("DISPLAY"), reason="needs a display")
NOW = 1_800_000_000.0
DONE = {"event": "done", "udid": "U", "name": "Ada's iPhone", "address": "192.168.1.23", "bundle": "b",
        "expires": int(NOW + 7 * pr.DAY)}
KNOWN = pr.State(email="a@example.com", udid="U", name="Ada's iPhone", address="192.168.1.23",
                 expires=NOW + 2 * pr.DAY)


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(pr, "state_path", lambda: str(tmp_path / "data" / "phone-renewal.json"))
    monkeypatch.setattr(pr.phone_server, "lan_addresses", lambda: ["192.168.1.5"])


def error(code):
    return {"event": "error", "code": code, "detail": "why"}


def test_due_with_days_to_spare_and_not_twice():
    assert not pr.due(pr.State(), NOW)
    assert pr.due(KNOWN, NOW)
    assert not pr.due(pr.after(KNOWN, DONE, NOW), NOW + 2.5 * pr.DAY)
    assert pr.due(pr.after(KNOWN, DONE, NOW), NOW + 3.5 * pr.DAY)


def test_a_phone_that_is_away_is_looked_for_every_hour():
    away = pr.after(KNOWN, error("no_phone"), NOW)
    assert away.failures == 0 and pr.due(away, NOW + 3600)


def test_apple_is_not_asked_every_hour_after_a_failure():
    once = pr.after(KNOWN, error("apple"), NOW)
    assert not pr.due(once, NOW + 3600) and pr.due(once, NOW + pr.FIRST_WAIT)
    often = replace(once, failures=40)
    assert not pr.due(often, NOW + pr.MAX_WAIT - 1) and pr.due(often, NOW + pr.MAX_WAIT)
    assert pr.due(once, NOW - pr.DAY)  # the clock was set back


@pytest.mark.parametrize("code", sorted(pr.NEEDS_USER))
def test_it_stops_when_only_the_user_can_help(code):
    stuck = pr.after(KNOWN, error(code), NOW)
    assert not pr.due(stuck, NOW + 30 * pr.DAY)
    assert pr.worth_a_notice(stuck, NOW)
    assert pr.after(stuck, error("no_phone"), NOW).error == code
    assert pr.after(stuck, DONE, NOW).error == ""


def test_the_background_run_renews_and_remembers():
    pr.save(KNOWN)
    asked, told = [], []
    pr.background(NOW, lambda request: asked.append(request) or DONE, lambda *texts: told.append(texts))
    assert asked == [{"do": "renew", "email": "a@example.com", "password": "", "udid": "U",
                      "address": "192.168.1.23", "networks": ["192.168.1.5"], "interactive": False}]
    assert pr.load().expires == DONE["expires"] and told == []
    pr.background(NOW + 3600, lambda request: pytest.fail("not due"), None)


def test_the_user_is_told_once_when_it_is_about_to_stop():
    i18n.set_language("en")
    pr.save(replace(KNOWN, expires=NOW + pr.DAY))
    told = []
    for hour in range(3):
        pr.background(NOW + hour * 3600, lambda request: error("no_phone"), lambda *texts: told.append(texts))
    assert len(told) == 1 and "No iPhone found" in told[0][1]


def test_a_damaged_file_is_ignored():
    pr.save(KNOWN)
    with open(pr.state_path(), "w", encoding="utf-8") as f:
        f.write('{"expires": "soon"}')
    assert pr.load() == pr.State()


@pytest.fixture
def helper(tmp_path, monkeypatch):
    """Python code in place of orbida-renew; gives a ``popen`` for talk()."""
    monkeypatch.setattr(pr, "program", lambda: "orbida-renew")

    def make(code):
        path = tmp_path / "helper.py"
        path.write_text("import json, sys\nread = lambda: json.loads(sys.stdin.readline())\n"
                        "def say(**m): print(json.dumps(m), flush=True)\n" + code, encoding="utf-8")
        return lambda args, **kw: subprocess.Popen([sys.executable, str(path)], **kw)
    return make


def test_talking_to_the_helper(helper):
    import queue
    popen = helper("r = read()\nsay(event='step', step='apple')\nsay(event='code', sms=False, numbers=[])\n"
                   "say(event='done', got=[r['password'], read()['code']])\n")
    seen, answers = [], queue.Queue()
    answers.put({"code": "123456"})
    last = pr.talk({"do": "renew", "password": "ş3cret "}, seen.append, answers, popen)
    assert last["got"] == ["ş3cret ", "123456"]
    assert [m["event"] for m in seen] == ["step", "code"]


@pytest.mark.parametrize("code", ["", "print('not json')", "say(event='step', step='phone')\nsys.exit(3)"])
def test_a_helper_that_breaks_is_an_error(helper, code):
    last = pr.talk({"do": "find"}, lambda m: None, popen=helper(code))
    assert (last["event"], last["code"]) == ("error", "internal")


def test_the_account_stays_out_of_the_log(helper, caplog):
    popen = helper("say(event='error', code='apple', detail='no session for a@example.com')")
    pr.talk({"do": "renew", "email": "a@example.com"}, popen=popen)
    assert "no session" in caplog.text and "a@example.com" not in caplog.text


def test_the_windows_task(monkeypatch):
    calls = []

    def run(command, **kwargs):
        if "/XML" in command:
            with open(command[command.index("/XML") + 1], encoding="utf-16") as f:
                calls.append(f.read())
        calls.append(command[1])
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    assert pr.schedule(True, run, r"C:\Users\A & B\Orbida.exe") is None
    task = ET.fromstring(calls[0].split("?>", 1)[1])
    text = {e.tag.split("}")[1]: e.text for e in task.iter()}
    assert (text["Command"], text["Arguments"]) == (r"C:\Users\A & B\Orbida.exe", "--renew-phone")
    assert text["Interval"] == "PT1H"
    assert pr.schedule(False, run) is None and calls[1:] == ["/Create", "/Query", "/Delete"]
    failing = lambda *a, **k: types.SimpleNamespace(returncode=1, stdout="", stderr="Access is denied.\n")  # noqa: E731
    assert pr.schedule(True, failing) == "Access is denied."
    assert pr.schedule(False, failing) is None  # there was none


@pytest.mark.skipif(not os.environ.get("ORBIDA_TEST_TASK"), reason="changes this PC's scheduled tasks (CI only)")
def test_windows_accepts_the_task():
    assert pr.schedule(True) is None
    assert pr.scheduled()
    assert pr.schedule(False) is None
    assert not pr.scheduled()


def test_the_uninstaller_removes_the_task():
    with open(os.path.join(os.path.dirname(pr.__file__), "installer", "Orbida.iss"), encoding="utf-8") as f:
        assert f'/Delete /F /TN ""{pr.TASK_NAME}""' in f.read()


# --- the window -------------------------------------------------------------------


@pytest.fixture
def app(monkeypatch):
    i18n.set_language("en")
    app = ui_helpers.make_app(monkeypatch)
    yield app
    app.destroy()


@needs_display
def test_signing_in_with_a_code(app, monkeypatch):
    requests, scheduled = [], []

    def talk(request, post, answers):
        requests.append(request)
        post({"event": "step", "step": "apple"})
        post({"event": "code", "sms": False, "error": None, "numbers": [{"id": 3, "number": "+90 ** 12"}]})
        requests.append(answers.get(timeout=10))
        post({"event": "code", "sms": True, "error": "wrong code", "numbers": []})
        requests.append(answers.get(timeout=10))
        return DONE

    real = pr.Session
    monkeypatch.setattr(pr, "Session", lambda post, state, password, app: real(post, state, password, app, ask=talk))
    monkeypatch.setattr(pr, "can_schedule", lambda: True)
    monkeypatch.setattr(pr, "scheduled", lambda: bool(scheduled))
    monkeypatch.setattr(pr, "schedule", lambda on: scheduled.append(on))
    app.open_phone_renewal()
    dialog = app.renewal_dialog
    dialog.go()
    assert dialog.session is None  # nothing was filled in
    dialog.ent_email.insert(0, " A@example.com")
    dialog.ent_password.insert(0, "secret ")
    dialog.go()
    pump(app, lambda: dialog.asking == "device")
    assert dialog.btn_sms.winfo_manager()
    dialog.send_sms()
    pump(app, lambda: dialog.asking == "sms")
    assert dialog.lbl_note.cget("text") == "wrong code"
    dialog.ent_code.insert(0, "123 456")
    dialog.go()
    pump(app, lambda: dialog.session is None)
    assert (requests[0]["email"], requests[0]["password"]) == ("a@example.com", "secret ")
    assert requests[1:] == [{"sms": 3}, {"code": "123456"}]
    assert scheduled == [True]
    assert pr.load().name == "Ada's iPhone" and not dialog.ent_password.get()
    assert "Ada's iPhone" in dialog.lbl_intro.cget("text")
    with open(pr.state_path(), encoding="utf-8") as f:
        assert "secret" not in f.read()


@needs_display
def test_a_wrong_new_account_is_not_kept(app, monkeypatch):
    real = pr.Session
    monkeypatch.setattr(pr, "Session", lambda post, state, password, app:
                        real(post, state, password, app, ask=lambda *a: error("bad_login")))
    dialog = ui.RenewalDialog(app)
    app.renewal_dialog = dialog
    dialog.ent_email.insert(0, "b@example.com")
    dialog.ent_password.insert(0, "x")
    dialog.go()
    pump(app, lambda: dialog.session is None)
    assert pr.load() == pr.State()
    assert dialog.ent_email.get() == "b@example.com"
    assert "did not accept" in dialog.lbl_note.cget("text")


@needs_display
def test_installing_when_the_release_has_no_app(app, monkeypatch, tmp_path):
    requests = []

    def talk(request, post, answers):
        requests.append(request)
        post({"event": "certificate", "owner": "iloader"})
        requests.append(answers.get(timeout=10))
        return DONE if requests[-1]["replace"] else error("declined")

    pr.save(KNOWN)
    real, asked = pr.Session, []
    monkeypatch.setattr(pr, "Session", lambda post, state, password, app: real(post, state, password, app, ask=talk))
    monkeypatch.setattr(pr.updates, "fetch_latest", lambda: None)
    monkeypatch.setattr(ui.filedialog, "askopenfilename", lambda **kw: "C:/Orbida.ipa")
    monkeypatch.setattr(ui.messagebox, "askyesno", lambda title, text, **kw: asked.append(text) or len(asked) > 1)
    app.open_phone_renewal()
    dialog = app.renewal_dialog
    for shown in ("Nothing was installed", "Installed."):
        dialog.install()
        pump(app, lambda shown=shown: shown in dialog.lbl_note.cget("text"))
        assert shown in dialog.lbl_note.cget("text")
        assert pr.load().error == ""  # a declined installation is no failed renewal
    assert "iloader" in asked[0] and len(asked) == 2
    assert (requests[0]["do"], requests[0]["ipa"]) == ("install", "C:/Orbida.ipa")
    assert pr.load().expires == DONE["expires"]


def test_the_app_comes_from_the_release(monkeypatch, tmp_path):
    release = pr.updates.Release("9.9.9", "orbida-v9.9.9", "", "", {pr.updates.IPHONE_APP: "u", "SHA256SUMS.txt": "s"})
    monkeypatch.setattr(pr.updates, "fetch_latest", lambda: release)
    monkeypatch.setattr(pr.updates, "download_asset", lambda r, name, folder: (r.version, name))
    assert pr.latest_app() == ("9.9.9", "Orbida-iPhone.ipa")

    def fail(*args):
        raise pr.updates.UpdateError("no network")
    monkeypatch.setattr(pr.updates, "download_asset", fail)
    assert pr.latest_app() is None
