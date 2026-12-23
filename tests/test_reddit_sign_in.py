"""Posts shown only to signed-in accounts: the opt-in that lends a few sites the browser's sign-in.

Reddit answers "Account authentication is required" for NSFW posts when
nobody is signed in, Instagram "login required", YouTube "Sign in to
confirm your age". The desktop app can copy those sites' cookies
(browser_cookies.SITES) from a Firefox-based browser (Firefox, Zen, ...)
and hand only those to yt-dlp; the Android app keeps its own sign-in (a
WebView).
"""

import os
import sqlite3
import sys

import pytest
import yt_dlp

import browser_cookies
import logic

REDDIT_ERROR = ("ERROR: [Reddit] 1xbqytb: Account authentication is required. Use --cookies-from-browser or "
                "--cookies for the authentication. See  https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-"
                "cookies-to-yt-dlp  for how to manually pass cookies")
INSTAGRAM_ERROR = ("ERROR: [Instagram] DQ1abc: Requested content is not available, rate-limit reached or login "
                   "required. Use --cookies, --cookies-from-browser, --username and --password, --netrc-cmd, or "
                   "--netrc (instagram) to provide account credentials")
AGE_ERROR = ("ERROR: [youtube] abcdefghijk: Sign in to confirm your age. This video may be inappropriate for some "
             "users. Use --cookies-from-browser or --cookies for the authentication.")

needs_display = pytest.mark.skipif(
    not (sys.platform.startswith("win") or sys.platform == "darwin" or os.environ.get("DISPLAY")),
    reason="needs a display for Tk",
)


def make_profile(root, name, cookies, keep_open=False):
    """A Firefox profile folder whose cookies.sqlite (WAL mode, like Firefox) holds ``cookies``.

    With ``keep_open`` the connection stays open, so the rows are only in
    the write-ahead log, as right after the user signs in.
    """
    folder = os.path.join(root, name)
    os.makedirs(folder)
    db = sqlite3.connect(os.path.join(folder, browser_cookies.DATABASE))
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA wal_autocheckpoint=0")
    db.execute("PRAGMA user_version=16")
    db.execute("CREATE TABLE moz_cookies (id INTEGER PRIMARY KEY, originAttributes TEXT NOT NULL DEFAULT '', "
               "name TEXT, value TEXT, host TEXT, path TEXT, expiry INTEGER, isSecure INTEGER)")
    db.commit()
    for host, name_, value in cookies:
        db.execute("INSERT INTO moz_cookies (name, value, host, path, expiry, isSecure) VALUES (?, ?, ?, '/', ?, 1)",
                   (name_, value, host, 4102444800000))
    db.commit()
    if keep_open:
        return folder, db
    db.close()
    return folder, None


SIGNED_IN = [(".reddit.com", "reddit_session", "abc"), ("www.reddit.com", "token_v2", "t"),
             (".youtube.com", "SAPISID", "secret"), ("accounts.google.com", "SID", "secret")]


@pytest.fixture(autouse=True)
def no_sign_in():
    yield
    logic.set_reddit_sign_in(None)


def test_only_the_sites_cookies_are_copied_even_from_the_write_ahead_log(tmp_path):
    profile, db = make_profile(str(tmp_path / "zen"), "abc.Default (release)", SIGNED_IN, keep_open=True)
    source = os.path.join(profile, browser_cookies.DATABASE)
    assert os.path.getsize(source + "-wal") > 0  # the rows are still in the log
    copy = str(tmp_path / "copy")
    try:
        assert browser_cookies.copy_reddit_cookies(source, copy)
    finally:
        db.close()
    assert sorted(os.listdir(copy)) == [browser_cookies.DATABASE]  # the log is folded in
    with sqlite3.connect(os.path.join(copy, browser_cookies.DATABASE)) as check:
        hosts = {row[0] for row in check.execute("SELECT host FROM moz_cookies")}
    assert hosts == {".reddit.com", "www.reddit.com", ".youtube.com"}  # not Google's own


def test_the_sites_signed_in_are_named(tmp_path):
    cookies = SIGNED_IN + [(".instagram.com", "sessionid", "s"), (".x.com", "guest_id", "g"),
                           (".evil-instagram.com", "sessionid", "s"), (".tiktok.com", "sessionid", "")]
    profile, _ = make_profile(str(tmp_path), "p", cookies)
    copy = str(tmp_path / "c")
    assert browser_cookies.copy_site_cookies(os.path.join(profile, "cookies.sqlite"), copy) == \
        ["Reddit", "Instagram", "YouTube"]
    with sqlite3.connect(os.path.join(copy, browser_cookies.DATABASE)) as check:
        hosts = {row[0] for row in check.execute("SELECT host FROM moz_cookies")}
    assert ".evil-instagram.com" not in hosts and ".x.com" in hosts


def test_a_profile_without_a_reddit_session_is_signed_out(tmp_path):
    profile, _ = make_profile(str(tmp_path), "p", [("www.reddit.com", "loid", "x"), (".youtube.com", "A", "b")])
    assert not browser_cookies.copy_reddit_cookies(os.path.join(profile, "cookies.sqlite"), str(tmp_path / "c"))


def test_the_most_recently_used_profile_wins(tmp_path):
    old, _ = make_profile(str(tmp_path / "Mozilla" / "Firefox" / "Profiles"), "old", SIGNED_IN)
    new, _ = make_profile(str(tmp_path / "zen" / "Profiles"), "new", SIGNED_IN)
    os.utime(os.path.join(old, "cookies.sqlite"), (1000, 1000))
    roots = [str(tmp_path / "Mozilla" / "Firefox" / "Profiles"), str(tmp_path / "zen" / "Profiles"),
             str(tmp_path / "missing")]
    assert browser_cookies.newest_database(roots) == os.path.join(new, "cookies.sqlite")
    assert browser_cookies.newest_database([str(tmp_path / "missing")]) is None


def test_browser_names_and_windows_folders(monkeypatch):
    assert browser_cookies.browser_name(r"C:\Users\a\AppData\Roaming\zen\Profiles\x\cookies.sqlite") == "Zen"
    assert browser_cookies.browser_name("/home/a/.librewolf/x/cookies.sqlite") == "LibreWolf"
    assert browser_cookies.browser_name(r"C:\Users\a\AppData\Roaming\Mozilla\Firefox\Profiles\x\c") == "Firefox"
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", os.path.abspath("Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", os.path.abspath("Local"))
    roots = browser_cookies.profile_roots()
    assert os.path.join(os.path.abspath("Roaming"), "zen", "Profiles") in roots
    assert os.path.join(os.path.abspath("Roaming"), "Mozilla", "Firefox", "Profiles") in roots


def test_yt_dlp_reads_only_the_sites_cookies_from_the_copy(tmp_path):
    root = str(tmp_path / "profiles")
    make_profile(root, "p", SIGNED_IN)
    sign_in = browser_cookies.RedditSignIn(str(tmp_path / "copy"), roots=[root])
    options = sign_in.ydl_options()
    assert sign_in.status == browser_cookies.SIGNED_IN
    assert options == {"cookiesfrombrowser": ("firefox", str(tmp_path / "copy"), None, None)}
    jar = yt_dlp.cookies.extract_cookies_from_browser(*options["cookiesfrombrowser"][:2])
    assert {(c.domain, c.name) for c in jar} == {(".reddit.com", "reddit_session"), ("www.reddit.com", "token_v2"),
                                                 (".youtube.com", "SAPISID")}
    assert sign_in.sites == ["Reddit", "YouTube"] and sign_in.signed_in("YouTube")
    assert not sign_in.signed_in("Instagram")


def test_the_copy_is_refreshed_after_a_while_and_removed_when_turned_off(tmp_path):
    root = str(tmp_path / "profiles")
    now = [0.0]
    sign_in = browser_cookies.RedditSignIn(str(tmp_path / "copy"), roots=[root], clock=lambda: now[0])
    assert sign_in.ydl_options() == {} and sign_in.status == browser_cookies.NO_BROWSER
    make_profile(root, "p", SIGNED_IN)
    now[0] = browser_cookies.REFRESH_SECONDS - 1
    assert sign_in.ydl_options() == {}  # not read again yet
    now[0] = browser_cookies.REFRESH_SECONDS
    assert sign_in.ydl_options() and sign_in.status == browser_cookies.SIGNED_IN
    sign_in.remove_copy()
    assert not os.path.exists(tmp_path / "copy")


def test_an_unreadable_database_is_reported_not_raised(tmp_path):
    folder = tmp_path / "profiles" / "p"
    folder.mkdir(parents=True)
    (folder / "cookies.sqlite").write_bytes(b"not a database")
    sign_in = browser_cookies.RedditSignIn(str(tmp_path / "copy"), roots=[str(tmp_path / "profiles")])
    assert sign_in.ydl_options() == {}
    assert sign_in.status == browser_cookies.FAILED


def test_every_yt_dlp_instance_gets_the_reddit_cookies_while_it_is_on(tmp_path):
    root = str(tmp_path / "profiles")
    make_profile(root, "p", SIGNED_IN)
    assert "cookiesfrombrowser" not in logic.base_ydl_options()
    logic.set_reddit_sign_in(browser_cookies.RedditSignIn(str(tmp_path / "copy"), roots=[root]))
    assert logic.base_ydl_options()["cookiesfrombrowser"][1] == str(tmp_path / "copy")


def test_the_sign_in_error_says_what_to_do_in_the_app(tmp_path):
    message = logic.describe_error(Exception(REDDIT_ERROR))
    assert logic.explain_site_error(message) == logic.REDDIT_SIGN_IN_OFF
    sign_in = browser_cookies.RedditSignIn(str(tmp_path / "copy"), roots=[str(tmp_path / "none")])
    sign_in.refresh()
    logic.set_reddit_sign_in(sign_in)
    assert logic.explain_site_error(message) == logic.REDDIT_SIGN_IN_MISSING
    logic.set_reddit_sign_in(browser_cookies.AppSignIn())
    assert logic.explain_site_error(message) == logic.SIGN_IN_REFUSED.format(site="Reddit")
    assert logic.explain_site_error("[YouTube] abc: Private video") == "[YouTube] abc: Private video"


def test_instagram_and_age_restricted_videos_say_what_to_do(tmp_path):
    instagram = logic.describe_error(Exception(INSTAGRAM_ERROR))
    age = logic.describe_error(Exception(AGE_ERROR))
    assert logic.explain_site_error(instagram) == logic.SIGN_IN_OFF.format(site="Instagram")
    assert logic.explain_site_error(age) == logic.SIGN_IN_OFF.format(site="YouTube")
    assert logic.sign_in_offer(logic.explain_site_error(age)) == "YouTube"
    assert logic.sign_in_offer(logic.REDDIT_SIGN_IN_OFF) == "Reddit"
    assert logic.sign_in_offer("Private video") is None
    bot = "ERROR: [youtube] abc: Sign in to confirm you're not a bot. Use --cookies-from-browser"
    assert logic.explain_site_error(bot) == bot  # Orbida's own bot check handling, not a sign-in

    root = str(tmp_path / "profiles")
    make_profile(root, "p", SIGNED_IN)  # Reddit and YouTube, not Instagram
    sign_in = browser_cookies.BrowserSignIn(str(tmp_path / "copy"), roots=[root])
    sign_in.refresh()
    logic.set_reddit_sign_in(sign_in)
    assert logic.explain_site_error(instagram) == logic.SIGN_IN_MISSING.format(site="Instagram")
    assert logic.explain_site_error(age) == logic.SIGN_IN_REFUSED.format(site="YouTube")


class RefusingYoutubeDL:
    def __init__(self, params):
        self.params = params

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=False):
        raise yt_dlp.utils.DownloadError(REDDIT_ERROR)


def test_analysis_of_an_nsfw_post_explains_the_sign_in(monkeypatch):
    monkeypatch.setattr(yt_dlp, "YoutubeDL", RefusingYoutubeDL)
    info = logic.DownloadManager().fetch_info("https://www.reddit.com/r/x/comments/1xbqytb/y/")
    assert info["error"] == logic.REDDIT_SIGN_IN_OFF


def test_the_messages_are_translated():
    import i18n
    i18n.set_language("tr")
    try:
        for message in (logic.REDDIT_SIGN_IN_OFF, logic.REDDIT_SIGN_IN_MISSING):
            assert i18n.tr_message(message) != message
            assert "Reddit" in i18n.tr_message(message)
        for template in (logic.SIGN_IN_OFF, logic.SIGN_IN_MISSING, logic.SIGN_IN_REFUSED):
            message = template.format(site="Instagram")
            assert i18n.tr_message(message) != message and "Instagram" in i18n.tr_message(message)
        # The English templates are the catalog's, so the message is found again.
        assert logic.SIGN_IN_OFF == i18n.load_catalog("en")["signin.off"]
        assert logic.SIGN_IN_MISSING == i18n.load_catalog("en")["signin.missing"]
        assert logic.SIGN_IN_REFUSED == i18n.load_catalog("en")["signin.refused"]
    finally:
        i18n.set_language("en")


def test_the_setting_starts_off(tmp_path):
    import settings
    assert settings.load(str(tmp_path / "none.json"), str(tmp_path)).reddit_browser_sign_in is False


@pytest.fixture
def app(monkeypatch, tmp_path):
    pytest.importorskip("customtkinter")
    from ui_helpers import make_app
    root = tmp_path / "profiles"
    monkeypatch.setattr(browser_cookies, "profile_roots", lambda: [str(root)])
    window = make_app(monkeypatch)
    window.profiles = str(root)
    yield window
    window.destroy()


@needs_display
def test_the_settings_switch_turns_the_sign_in_on_and_off(app, monkeypatch):
    import ui
    from ui_helpers import pump
    make_profile(app.profiles, "abc.Default (release)", SIGNED_IN)
    shown = []
    monkeypatch.setattr(ui.messagebox, "showinfo", lambda title, text, **k: shown.append(text))
    app.open_settings()
    pump(app, timeout=0.3)
    view = app.settings_view
    assert view.sw_reddit.cget("text") == ui.tr("settings.reddit_sign_in") and not view.sw_reddit.get()
    view.sw_reddit.toggle()  # on: says whether the browser is signed in
    assert app.settings.reddit_browser_sign_in
    assert shown == [ui.tr("reddit.signed_in", browser="Firefox", sites="Reddit, YouTube")]
    assert "cookiesfrombrowser" in logic.base_ydl_options()
    view.sw_reddit.toggle()
    assert not app.settings.reddit_browser_sign_in
    assert "cookiesfrombrowser" not in logic.base_ydl_options()
    assert len(shown) == 1


@needs_display
def test_a_refused_post_offers_the_sign_in_and_tries_again(app, monkeypatch):
    import ui
    make_profile(app.profiles, "p", SIGNED_IN)
    asked, analysed = [], []
    monkeypatch.setattr(ui.messagebox, "askyesno", lambda *a, **k: asked.append(a) or True)
    monkeypatch.setattr(app, "start_analysis_thread", lambda: analysed.append(True))
    app._on_analysis_failed("FAILED: ...", sign_in=True)
    assert asked and analysed
    assert app.settings.reddit_browser_sign_in

    asked.clear()
    app._on_analysis_failed("FAILED: ...", sign_in=True)  # already on: nothing to offer
    assert not asked


@needs_display
def test_an_instagram_refusal_offers_the_sign_in_for_instagram(app, monkeypatch):
    import ui
    make_profile(app.profiles, "p", SIGNED_IN)  # not signed in to Instagram
    asked, shown, analysed = [], [], []
    monkeypatch.setattr(ui.messagebox, "askyesno", lambda title, body, **k: asked.append(title) or True)
    monkeypatch.setattr(ui.messagebox, "showinfo", lambda title, text, **k: shown.append(text))
    monkeypatch.setattr(app, "start_analysis_thread", lambda: analysed.append(True))
    app._on_analysis_failed("FAILED: ...", sign_in="Instagram")
    assert asked == [ui.tr("signin.ask_title", site="Instagram")]
    assert not analysed and shown == [ui.i18n.tr_message(logic.SIGN_IN_MISSING.format(site="Instagram"))]
