"""orbida-renew (phone_renewer/) against a pretend iPhone; Apple's side is a file.

Needs the program built with its test feature, and openssl:
    cd phone_renewer && cargo build --features fake-apple
    ORBIDA_RENEW_TEST_BIN=phone_renewer/target/debug/orbida-renew pytest tests/test_phone_renewer.py
"""

import json
import os
import subprocess

import pytest

from fake_iphone import BUNDLE, UDID, FakeIPhone, profile

BINARY = os.environ.get("ORBIDA_RENEW_TEST_BIN")
pytestmark = pytest.mark.skipif(not BINARY, reason="orbida-renew is not built")

OLD = profile("old", "2027-01-08T10:00:00", "2027-01-01T10:00:00", [b"iloader"])
NEW = profile("new", "2027-01-12T10:00:00", "2027-01-05T10:00:00", [b"iloader"])
RENEW = {"do": "renew", "email": "Someone@example.com", "password": "x"}


@pytest.fixture
def run(tmp_path):
    phones = []

    def start(request, apple=NEW, **phone):
        phones.append(FakeIPhone(tmp_path, **phone))
        (tmp_path / "apple").write_bytes(apple)
        env = dict(os.environ, USBMUXD_SOCKET_ADDRESS=phones[-1].address,
                   ORBIDA_RENEW_FAKE_PROFILE=str(tmp_path / "apple"))
        done = subprocess.run([BINARY], input=json.dumps(request) + "\n", env=env, capture_output=True, text=True,
                              timeout=60)
        return phones[-1], [json.loads(line) for line in done.stdout.splitlines()]

    yield start
    for phone in phones:
        phone.close()


def test_renews_the_app_that_is_on_the_phone(run):
    phone, said = run(RENEW, profiles=[OLD])
    assert [m.get("step") for m in said[:-1]] == ["phone", "apple", "sending"]
    assert said[-1] == {"event": "done", "udid": UDID, "name": "Test iPhone", "address": None, "bundle": BUNDLE,
                        "expires": 1799748000, "no_wifi": None}
    assert phone.profiles == [OLD, NEW]
    assert phone.values == {("com.apple.mobile.wireless_lockdown", "EnableWifiConnections"): True}
    assert phone.files == {"/Library/renewed-until.txt": b"1799748000"}


def test_over_wifi_and_when_the_phone_drops_off(run):
    phone, said = run(dict(RENEW, udid=UDID), profiles=[OLD], wifi=True, drops=2)
    assert (said[-1]["event"], said[-1]["address"]) == ("done", "192.168.1.23")
    assert phone.profiles == [OLD, NEW] and phone.values == {}


@pytest.mark.parametrize("where", [{"networks": ["127.0.0.1"]}, {"address": "127.0.0.77"}])
def test_finds_the_phone_when_apples_service_does_not(run, where):
    phone, said = run(dict(RENEW, udid=UDID, **where), profiles=[OLD], at="127.0.0.77")
    assert (said[-1]["event"], said[-1].get("address")) == ("done", "127.0.0.77"), said
    assert phone.profiles == [OLD, NEW]


@pytest.mark.parametrize("phone, apple, code", [
    ({"attached": False}, NEW, "no_phone"),
    ({"locked": True}, NEW, "locked"),
    ({"apps": []}, NEW, "no_app"),
    ({"profiles": [OLD]}, profile("new", "2027-01-12T10:00:00", "2027-01-05T10:00:00", [b"other"]), "certificate"),
])
def test_says_why_not(run, phone, apple, code):
    device, said = run(RENEW, apple=apple, **phone)
    assert (said[-1]["event"], said[-1]["code"]) == ("error", code), said
    assert NEW not in device.profiles


def test_another_phone_is_left_alone(run):
    assert run(dict(RENEW, udid="other"), profiles=[OLD])[1][-1]["code"] == "no_phone"


@pytest.mark.skipif(not os.environ.get("ORBIDA_RENEW_TEST_APPLE"), reason="signs in to Apple (release build only)")
def test_apple_turns_down_an_account_that_cannot_exist(run, monkeypatch):
    _phone, said = run(dict(RENEW, email="nobody@example.invalid"), profiles=[OLD])
    print(said[-1])
    assert said[-1]["code"] == "bad_login", said[-1]


def test_without_apples_service():
    env = dict(os.environ, USBMUXD_SOCKET_ADDRESS="127.0.0.1:1")
    done = subprocess.run([BINARY], input='{"do": "find"}\n', env=env, capture_output=True, text=True, timeout=30)
    assert json.loads(done.stdout)["code"] == "no_service"
