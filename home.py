"""Runs Snag on a Mac and keeps the website told where to reach it."""
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

APP = Path(__file__).resolve().parent
SITE = os.environ["SNAG_SITE"].rstrip("/")
KEY = (APP / "key").read_text().strip()
PORT = os.environ.get("PORT", "8700")
PATTERN = re.compile(os.environ.get("SNAG_HOME_URL", r"https://[a-z0-9-]+\.trycloudflare\.com"))
DAY = 24 * 60 * 60


def say(text):
    print(time.strftime("%d %b %H:%M"), text, flush=True)


def update():
    """Sites change often, so pick up the newest yt-dlp."""
    subprocess.run([str(APP / "bin/uv"), "pip", "install", "-q", "--python", sys.executable, "--upgrade", "yt-dlp[default,curl-cffi]"], timeout=600)


def start_app():
    env = dict(os.environ, SNAG_KEY=KEY, SNAG_SITE=SITE, SNAG_CONVERT="1", PORT=PORT)
    env.setdefault("SNAG_MAX_MB", "4000")
    return subprocess.Popen([sys.executable, str(APP / "app.py")], env=env)


class Tunnel:
    def __init__(self):
        self.url = ""
        self.process = subprocess.Popen(
            [str(APP / "bin/cloudflared"), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{PORT}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace")
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.process.stderr:
            found = PATTERN.search(line)
            if found and not self.url:
                self.url = found.group(0)
                say("Reachable at " + self.url)


def check_in(url):
    data = json.dumps({"key": KEY, "url": url}).encode()
    request = urllib.request.Request(SITE + "/api/home/beat", data, {"Content-Type": "application/json", "User-Agent": "Snag"})
    with urllib.request.urlopen(request, timeout=90) as answer:
        return json.load(answer)["reachable"]


def main():
    try:
        update()
    except Exception as e:
        say(f"Update skipped: {e}")
    updated, app, tunnel, misses, paired = time.time(), start_app(), Tunnel(), 0, False
    try:
        while True:
            if app.poll() is not None:
                say("Restarting the downloader")
                app = start_app()
            if tunnel.process.poll() is not None or misses >= 6:
                say("Opening a new connection")
                tunnel.process.terminate()
                time.sleep(5)
                tunnel, misses, paired = Tunnel(), 0, False
            if tunnel.url:
                try:
                    good = check_in(tunnel.url)
                    misses = 0 if good else misses + 1
                    if good and not paired:
                        say("The website can see this Mac")
                    paired = good
                except Exception as e:
                    say(f"Website didn't answer: {e}")
                    paired = False
            if time.time() - updated > DAY:
                updated = time.time()
                try:
                    update()
                    app.terminate()
                    app.wait(20)
                    app = start_app()
                except Exception as e:
                    say(f"Update skipped: {e}")
            time.sleep(60 if paired else 5)
    finally:
        app.terminate()
        tunnel.process.terminate()


if __name__ == "__main__":
    main()
