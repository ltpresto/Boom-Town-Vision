"""Check for and install official Windows releases."""

import hashlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import cv2
import numpy as np
import requests

import config
from app_version import VERSION
from ui_text import draw_text, fit_text


REPOSITORY = "ltpresto/Boom-Town-Vision"
RELEASE_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
ASSET_NAME = "BoomTownVision-Setup.exe"
MAX_UPDATE_SIZE = 500 * 1024 * 1024
DOWNLOAD_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}


def version_tuple(text):
    if not re.fullmatch(r"\d+\.\d+\.\d+", text):
        raise ValueError(f"Invalid release version: {text}")
    return tuple(int(part) for part in text.split("."))


def latest_update():
    response = requests.get(
        RELEASE_URL,
        headers={"User-Agent": config.SCRYFALL_USER_AGENT, "Accept": "application/vnd.github+json"},
        timeout=(10, 30),
    )
    response.raise_for_status()
    release = response.json()
    tag = release["tag_name"]
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise ValueError("The latest release has an invalid version tag.")
    if version_tuple(tag[1:]) <= version_tuple(VERSION):
        return None
    assets = [asset for asset in release["assets"] if asset.get("name") == ASSET_NAME]
    if len(assets) != 1:
        raise ValueError("The latest release does not have exactly one installer.")
    asset = assets[0]
    url = f"https://github.com/{REPOSITORY}/releases/download/{tag}/{ASSET_NAME}"
    digest = asset.get("digest")
    size = asset.get("size")
    if asset.get("browser_download_url") != url or asset.get("state") != "uploaded":
        raise ValueError("The release installer has an unexpected download URL or state.")
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("The release does not have a valid installer SHA-256 checksum.")
    if type(size) is not int or not 0 < size <= MAX_UPDATE_SIZE:
        raise ValueError("The release installer size is invalid.")
    return {"version": tag[1:], "url": url, "digest": digest[7:], "size": size}


def checked_download_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname not in DOWNLOAD_HOSTS or
            parsed.username is not None or parsed.password is not None or
            parsed.port not in (None, 443)):
        raise ValueError("The update download redirected to an untrusted location.")
    return url


def download_update(update, directory, progress=lambda done: None):
    """progress is called with the part that has arrived, 0 to 1."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix="BoomTownVision-update-", suffix=".exe",
                                         dir=directory, delete=False) as output:
            temporary = Path(output.name)
            url = update["url"]
            with requests.Session() as session:
                session.headers.update({"User-Agent": config.SCRYFALL_USER_AGENT})
                for _ in range(6):
                    checked_download_url(url)
                    with session.get(url, stream=True, allow_redirects=False,
                                     timeout=(10, 120)) as response:
                        if response.is_redirect:
                            location = response.headers.get("Location")
                            if not location:
                                raise ValueError("The update redirect has no destination.")
                            url = urljoin(url, location)
                            continue
                        response.raise_for_status()
                        digest = hashlib.sha256()
                        size = 0
                        for chunk in response.iter_content(chunk_size=1024 * 1024):
                            size += len(chunk)
                            if size > update["size"]:
                                raise ValueError("The downloaded update is larger than expected.")
                            digest.update(chunk)
                            output.write(chunk)
                            progress(size / update["size"])
                        if size != update["size"] or digest.hexdigest() != update["digest"]:
                            raise ValueError("The downloaded update failed its integrity check.")
                        break
                else:
                    raise ValueError("Too many update download redirects.")
        final = directory / "BoomTownVision-update.exe"
        temporary.replace(final)
        return final
    except (OSError, requests.RequestException, ValueError):
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise


def remove_used_installers(directory):
    """Delete installers this app downloaded for earlier updates (over 100 MB each)."""
    for path in Path(directory).glob("BoomTownVision-update*.exe"):
        try:
            path.unlink()
        except OSError:  # still closing after the update; next time
            pass


def launch_update(path):
    if os.name != "nt":
        raise RuntimeError("The updater only supports Windows.")
    with tempfile.TemporaryDirectory(prefix="BoomTownVision-update-") as directory:
        signal = Path(directory) / "approved"
        process = subprocess.Popen([
            str(path), "/SILENT", "/NORESTART", "/CLOSEAPPLICATIONS",
            f"/BOOMTOWNUPDATE={signal}",
        ])
        while True:
            if signal.is_file() and signal.read_bytes() == b"approved":
                return
            result = process.poll()
            if result is not None:
                if signal.is_file() and signal.read_bytes() == b"approved":
                    return
                raise OSError(
                    f"Update installer did not start or approval was declined (exit code {result})."
                )
            cv2.waitKey(100)


def update_screen(window, lines, wait=False, title="Software update"):
    canvas = np.full((300, 800, 3), (35, 29, 24), dtype=np.uint8)
    labels = [(title, (20, 15), 30, (255, 255, 255), 0)]
    labels.extend(
        (fit_text(line, 20, 760), (20, 70 + index * 36), 20, (225, 225, 225), 0)
        for index, line in enumerate(lines)
    )
    cv2.imshow(window, draw_text(canvas, labels))
    if not wait:
        cv2.waitKey(1)
        return None
    while True:
        key = cv2.waitKey(50) & 0xFF
        if key in (ord("y"), ord("Y"), ord("n"), ord("N"), ord("q"), ord("Q"), 27):
            return key
        if cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
            return 27


def check_for_updates(window):
    if not getattr(sys, "frozen", False):
        update_screen(window, ["Updates are available in the installed app only.",
                               "Press Esc to return."], wait=True)
        return False
    update_screen(window, ["Checking GitHub for updates..."])
    try:
        update = latest_update()
        if update is None:
            update_screen(window, [f"Version {VERSION} is up to date.", "Press Esc to return."],
                          wait=True)
            return False
        key = update_screen(
            window,
            [f"Version {update['version']} is available (installed: {VERSION}).",
             "Y: download and update | N/Esc: cancel",
             "The app will close and reopen after the update.",
             "Windows may ask for administrator approval.",
             "Your collection and captures will not be deleted."],
            wait=True,
        )
        if key not in (ord("y"), ord("Y")):
            return False
        update_screen(window, ["Downloading update; please wait..."])
        path = download_update(
            update, config.DATA_DIR / "updates",
            lambda done: update_screen(window, [f"Downloading update: {done:.0%}"]))
        try:
            update_screen(window, ["Starting the update; approve Windows' prompt if shown."])
            launch_update(path)
        except OSError:
            path.unlink(missing_ok=True)
            raise
        return True
    except (requests.RequestException, OSError, ValueError, KeyError, TypeError) as error:
        print(f"Update failed: {error}", file=sys.stderr, flush=True)
        update_screen(window, ["Update failed. See the terminal for details.",
                               fit_text(str(error), 20, 760), "Press Esc to return."], wait=True)
        return False
