"""The iPhone button: its dialog and the page it turns on."""

import os
import sys
import urllib.request

import pytest

import phone_server
import ui
import ui_helpers
from ui_helpers import pump

pytestmark = pytest.mark.skipif(sys.platform != "win32" and not os.environ.get("DISPLAY"), reason="needs a display")


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(phone_server, "DEFAULT_PORT", 0)
    monkeypatch.setattr(phone_server, "lan_addresses", lambda: ["127.0.0.1", "100.64.0.9"])
    app = ui_helpers.make_app(monkeypatch)
    yield app
    app.destroy()


def _open(address):
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(address, timeout=5)


def test_turning_it_on_shows_a_code_that_works(app):
    assert app.phone_server is None  # off until the user turns it on
    dialog = ui.PhoneDialog(app)
    pump(app, timeout=0.3)
    assert not dialog.qr.winfo_ismapped()
    dialog.sw_on.toggle()
    pump(app, timeout=0.3)
    assert dialog.qr.winfo_ismapped() and dialog._qr_image.width() > 100
    assert dialog.ent_address.get() == dialog.address()
    with _open(dialog.address()) as page:
        assert b"Orbida" in page.read()
    dialog.cmb_address.set("100.64.0.9")
    assert "100.64.0.9" in dialog.address()

    old = app.phone_server.token
    dialog.new_link()
    assert app.phone_server.token not in ("", old)
    assert app.settings.phone_token == app.phone_server.token
    dialog.sw_on.toggle()
    assert app.phone_server is None and not app.settings.phone_access
    dialog.destroy()


def test_it_is_on_again_at_the_next_start(app, monkeypatch):
    app.set_phone_access(True)
    token, port = app.settings.phone_token, app.settings.phone_port
    app._remember_geometry()
    app.phone_server.close()
    app.phone_server = None
    app._apply_phone()
    assert (app.phone_server.token, app.phone_server.port) == (token, port)


def test_a_start_that_fails_is_reported(app, monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("port in use")
    monkeypatch.setattr(phone_server, "PhoneServer", refuse)
    assert app.set_phone_access(True) == "port in use"
    assert app.settings.phone_access is False


def test_the_pc_stays_awake_for_a_phone(app, monkeypatch):
    calls = []
    monkeypatch.setattr(ui.app_setup, "keep_awake", calls.append)
    app._on_phone_busy(True)
    app._on_phone_busy(False)
    assert calls == [True, False]
