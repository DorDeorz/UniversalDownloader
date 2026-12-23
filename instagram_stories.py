"""Read Instagram stories from the story page itself.

yt-dlp's story extractor asks Instagram's ``feed/reels_media`` API, which has
stopped answering it: the request fails or comes back empty, and yt-dlp then
says "You need to log in to access this content" even to signed-in accounts
(https://github.com/yt-dlp/yt-dlp/issues/17755). The story page a signed-in
session gets still holds the same data, as JSON prepared for the page's own
scripts, so :func:`install` makes the extractor read that first. When the page
has no such data, yt-dlp's own way runs as before, so a repaired yt-dlp keeps
working.

A link to one story gives that story; a link to a user's stories or to a
highlight gives a list whose entries each have their own link.
"""

import json
import logging
import re
from urllib.parse import parse_qs, urlsplit

from yt_dlp.extractor.instagram import InstagramStoryIE
from yt_dlp.utils import ExtractorError, int_or_none

_log = logging.getLogger(__name__)

# Shown to the user as they are (translated by i18n.tr_message).
STORY_GONE = 'This story is no longer available, or your account cannot see it (stories disappear after 24 hours)'
STORY_PHOTO = 'This story is a photo; only video stories can be downloaded'
MESSAGES = (STORY_GONE, STORY_PHOTO)

# The stories in the page: '"xdt_api__v1__feed__reels_media":{"reels_media":[...]}', and for
# highlights '"xdt_api__v1__feed__reels_media__connection":{"edges":[{"node":...}]}'.
_DATA_RE = re.compile(r'"xdt_api__v1__feed__reels_media(?:__connection)?"\s*:\s*(?=\{)')


def page_reels(webpage):
    """The reels (a user's stories, or a highlight) in a story page; None when it holds no story data."""
    found = None
    for match in _DATA_RE.finditer(webpage or ''):
        try:
            data, _end = json.JSONDecoder().raw_decode(webpage, match.end())
        except ValueError:
            continue
        reels = data.get('reels_media')
        if not isinstance(reels, list) and isinstance(data.get('edges'), list):
            reels = [edge.get('node') for edge in data['edges'] if isinstance(edge, dict)]
        if isinstance(reels, list):
            found = (found or []) + [reel for reel in reels if isinstance(reel, dict)]
    return found


def media_id(item):
    """A story's number, as in its link."""
    return str(item.get('pk') or item.get('id') or '').split('_')[0]


def reel_items(reel):
    return [item for item in reel.get('items') or [] if isinstance(item, dict)]


def find_reel(reels, username, link_id):
    """The reel a link is about; the page may hold other accounts' stories too."""
    if username == 'highlights':
        return next((r for r in reels if str(r.get('id')) in (f'highlight:{link_id}', link_id)), None)
    if link_id:
        for reel in reels:
            if any(media_id(item) == link_id for item in reel_items(reel)):
                return reel
    return next((r for r in reels if str((r.get('user') or {}).get('username')).lower() == username.lower()), None)


def _story(ie, item, reel, username, url):
    """yt-dlp's info for one story, or None for a photo."""
    versions = [dict(v) for v in item.get('video_versions') or [] if isinstance(v, dict)]
    if versions and not versions[0].get('height'):
        # The page leaves the sizes out; the first version is the original.
        versions[0].update(width=int_or_none(item.get('original_width')),
                           height=int_or_none(item.get('original_height')))
    user = {**(reel.get('user') or {}), **(item.get('user') or {})}
    info = ie._extract_product({**item, 'pk': media_id(item), 'user': user, 'video_versions': versions})
    if not info.get('formats'):
        return None
    name = user.get('username') or username
    return {**info, 'title': f'Story by {name}', 'uploader': info.get('uploader') or name, 'webpage_url': url}


def _entry_url(username, link_id, item):
    if username == 'highlights':
        return f'https://www.instagram.com/stories/highlights/{link_id}/?story_media_id={media_id(item)}'
    return f'https://www.instagram.com/stories/{username}/{media_id(item)}/'


def extract(ie, url):
    """What the story page at ``url`` holds, or None to leave the link to yt-dlp's own way."""
    username, link_id = ie._match_valid_url(url).group('user', 'id')
    if username == 'highlights' and not link_id:
        return None
    webpage = ie._download_webpage(url, link_id or username, 'Downloading story page', fatal=False,
                                   impersonate=ie._can_impersonate and ie._is_web_app)
    reels = page_reels(webpage or '')
    if reels is None:
        return None
    if username == 'highlights':
        wanted = (parse_qs(urlsplit(url).query).get('story_media_id') or [''])[0].split('_')[0]
    else:
        wanted = link_id
    reel = find_reel(reels, username, link_id)
    if reel is None:
        if not reels and ie._is_logged_in:
            raise ExtractorError(STORY_GONE, expected=True)
        return None
    items = reel_items(reel)
    if wanted:
        item = next((i for i in items if media_id(i) == wanted), None)
        if item is None:
            raise ExtractorError(STORY_GONE, expected=True)
        info = _story(ie, item, reel, username, url)
        if info is None:
            raise ExtractorError(STORY_PHOTO, expected=True)
        return info

    entries = [e for e in (_story(ie, i, reel, username, _entry_url(username, link_id, i)) for i in items) if e]
    if not entries:
        raise ExtractorError(STORY_PHOTO if items else STORY_GONE, expected=True)
    title = reel.get('title') or f'Story by {username}'
    # Links, not whole videos: each entry's media addresses are read when it is downloaded.
    return ie.playlist_result([
        ie.url_result(entry['webpage_url'], InstagramStoryIE, entry['id'], f"{entry['title']} ({number})",
                      duration=entry.get('duration'))
        for number, entry in enumerate(entries, start=1)], link_id or username, title)


def install():
    """Make yt-dlp's story extractor try the story page first (once; later calls do nothing)."""
    own_way = InstagramStoryIE._real_extract
    if getattr(own_way, 'reads_story_page', False):
        return

    def _real_extract(self, url):
        try:
            info = extract(self, url)
        except ExtractorError as e:
            if e.orig_msg in MESSAGES:
                raise
            _log.warning("Reading the story page failed: %s", e)
            info = None
        except Exception:  # the page or yt-dlp's helpers changed: yt-dlp's own way may still work
            _log.warning("Reading the story page failed", exc_info=True)
            info = None
        return own_way(self, url) if info is None else info

    _real_extract.reads_story_page = True  # type: ignore[attr-defined]
    InstagramStoryIE._real_extract = _real_extract
