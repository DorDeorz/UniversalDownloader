"""Put the iPhone app's Python code together for Xcode.

Copies the shared modules, the translations and ios/app into
ios/.build/app (ignored by git), which project.yml puts into the app.

    python ios/stage.py
"""

import os
import shutil
import sys

IOS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(IOS)
DEST = os.path.join(IOS, ".build", "app")

# Modules from the repository root the app imports (directly or through each
# other). Nothing Tk-, Windows- or Android-specific.
SHARED_MODULES = (
    "browser_cookies.py",
    "download_archive.py",
    "events.py",
    "filenames.py",
    "formats.py",
    "i18n.py",
    "instagram_stories.py",
    "logic.py",
    "media_tools.py",
    "phone_server.py",
    "playlist.py",
    "results.py",
    "resume.py",
    "spotify.py",
    "urls.py",
    "utils.py",
    "version.py",
)


def stage(dest=DEST):
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest)
    for name in SHARED_MODULES:
        shutil.copy2(os.path.join(ROOT, name), dest)
    for name in os.listdir(os.path.join(IOS, "app")):
        if name.endswith(".py"):
            shutil.copy2(os.path.join(IOS, "app", name), dest)
    shutil.copytree(os.path.join(ROOT, "locales"), os.path.join(dest, "locales"))
    return dest


if __name__ == "__main__":
    print(f"Staged the iPhone app's Python code in {stage(sys.argv[1] if len(sys.argv) > 1 else DEST)}")
