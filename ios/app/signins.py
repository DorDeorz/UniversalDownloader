"""Sign-ins to sites that show some posts only to accounts (optional).

The app opens the site's own sign-in page; afterwards it hands over that
site's cookies, which yt-dlp reads from a cookie file. Every site has its
own JSON file in the app's private folder; no password is ever seen.
"""

import json
import os
import time

import browser_cookies
import logic

_YEAR = 365 * 24 * 60 * 60
_folder = ""
_options: dict = {}


def setup(folder, options):
    """Use the sign-ins in ``folder``; ``options`` are yt-dlp's other platform options."""
    global _folder, _options
    _folder, _options = folder, options
    os.makedirs(folder, exist_ok=True)
    _apply()


def _path(site):
    return os.path.join(_folder, f"{site}.json")


def _load(site):
    try:
        with open(_path(site), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def signed_in():
    return [site for site in browser_cookies.SITES if _load(site)]


def _belongs(cookie, domains):
    host = cookie["domain"].lstrip(".").lower()
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def save(site, cookies):
    """Keep the site's cookies when they hold a signed-in session; says whether they do."""
    domains, session = browser_cookies.SITES[site]
    own = [c for c in cookies if _belongs(c, domains) and not any(ch in c["name"] + c["value"] for ch in "\t\r\n")]
    if not any(c["name"] in session and c["value"] for c in own):
        return False
    with open(_path(site), "w", encoding="utf-8") as f:
        json.dump(own, f)
    _apply()
    return True


def forget(site):
    if site in browser_cookies.SITES:
        try:
            os.remove(_path(site))
        except OSError:
            pass
        _apply()


def netscape(cookies, now=None):
    """The text of a Netscape cookie file."""
    lines = ["# Netscape HTTP Cookie File", ""]
    for c in cookies:
        expires = int(c.get("expires") or 0) or int((time.time() if now is None else now) + _YEAR)
        lines.append("\t".join((c["domain"], "TRUE" if c["domain"].startswith(".") else "FALSE", c.get("path") or "/",
                                "TRUE" if c.get("secure") else "FALSE", str(expires), c["name"], c["value"])))
    return "\n".join(lines) + "\n"


def _apply():
    sites = signed_in()
    options = dict(_options)
    if sites:
        # Written anew each time: yt-dlp adds other sites' cookies to the file it is given.
        options["cookiefile"] = os.path.join(_folder, "cookies.txt")
        with open(options["cookiefile"], "w", encoding="utf-8") as f:
            f.write(netscape([c for site in sites for c in _load(site)]))
    logic.set_platform_options(options)
    logic.set_reddit_sign_in(browser_cookies.AppSignIn(sites) if sites else None)
