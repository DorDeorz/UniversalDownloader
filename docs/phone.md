# Using Orbida from an iPhone

Apple allows no app like Orbida on iPhones. Instead, Orbida on the PC serves
a small web page (`phone_server.py`): the phone opens it in its browser, the PC
downloads the video, and the phone saves the finished file.

## Setting it up

1. In Orbida, click **iPhone** in the top bar and turn on **Let phones connect**.
2. If Windows asks about network access, allow **private networks**.
3. Scan the code with the iPhone's camera; it opens in the phone's default browser. Share › Add to Home
   Screen (or a bookmark) keeps the page at hand: turn off **Open as
   Web App** there.

The PC must stay on with Orbida open (Settings › Keep running in the tray
when closed helps). The phone must be on the same network. Away from home,
[Tailscale](https://tailscale.com/) on both devices works: choose the PC's
100.x address under the code.

As a web app on the Home Screen the page cannot save properly: iOS shows the
file full screen with no way back. The page says so there. To fix it, delete
the icon and add it again from the browser with **Open as Web App** off.

Safari saves files to Files › Downloads, Chrome to the Chrome folder in Files. Share › Save Video moves a video to
Photos.

### From the share sheet

A shortcut made once in Apple's Shortcuts app sends a shared link to the page:

1. New shortcut, turn on **Show in Share Sheet** (URLs and text).
2. Add **URL Encode** with the Shortcut Input.
3. Add **Open URLs** with `<the page's address>?link=` followed by the encoded text.

## What it does

- Video is H.264 (or HEVC) with AAC in an MP4, which Photos accepts. The codec
  counts more than the resolution, and anything else is converted.
- Up to 50 entries of a playlist are added, one download each. Downloads for
  phones run one at a time, beside the window's own.
- Each phone sees only its own downloads. Files are kept in
  `%LOCALAPPDATA%\Orbida\phone` and deleted after 24 hours, when removed on
  the phone, and when Orbida closes.

## Safety

- Off until turned on. The address holds a random secret; without it the
  server answers 404. **New link** replaces the secret, so old links stop working.
- Only private addresses (and Tailscale's 100.64.0.0/10) are answered.
- The connection is plain HTTP on the home network, so use it on networks you trust.
- Whoever has the link downloads through this PC, including with the browser
  sign-ins Orbida was allowed to use. Links typed with an address on the home
  network are refused.
