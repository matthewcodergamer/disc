"""Snag: paste a link, get the video. One small server, one page."""
import asyncio
import hmac
import html
import ipaddress
import itertools
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import uvicorn
import yt_dlp
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

HERE = Path(__file__).parent
WORK = Path(tempfile.gettempdir()) / "snag"
MAX_BYTES = int(os.environ.get("SNAG_MAX_MB", "1500")) * 1024 * 1024
KEEP_SECONDS = 30 * 60
MAX_WAITING = 8
CONVERT = os.environ.get("SNAG_CONVERT") == "1"
ALLOW_PRIVATE = os.environ.get("SNAG_ALLOW_PRIVATE") == "1"
# Set only on the Mac copy: the website it serves, and the key that lets a phone in.
SITE = os.environ.get("SNAG_SITE", "").rstrip("/")
KEY = os.environ.get("SNAG_KEY", "")

shutil.rmtree(WORK, ignore_errors=True)
WORK.mkdir(parents=True)


class Stop(Exception):
    """Ends a job with a message meant for the person reading the page."""


# ---------------------------------------------------------------- safety
# The server opens whatever address it is given, so it must never be usable
# to reach machines on its own network.

_resolve = socket.getaddrinfo


def _public_only(host, *args, **kwargs):
    found = _resolve(host, *args, **kwargs)
    if not ALLOW_PRIVATE:
        for item in found:
            if not ipaddress.ip_address(item[4][0].split("%")[0]).is_global:
                raise socket.gaierror(f"{host} is not a public address")
    return found


socket.getaddrinfo = _public_only


def clean_url(text):
    """Accept a bare link or a whole share message with a link inside it."""
    text = (text or "").strip()
    found = re.search(r"https?://[^\s<>\"']+", text, re.I)
    if found:
        url = found.group(0).rstrip(".,;)]}")
    elif re.fullmatch(r"[\w-]+(\.[\w-]+)+(/\S*)?", text):
        url = "https://" + text
    else:
        raise Stop("That isn't a link. Copy the video's link, then paste it here.")
    host = urlparse(url).hostname
    try:
        _public_only(host, None)
    except (OSError, UnicodeError):
        raise Stop("That address doesn't exist. Check the link and paste it again.")
    return url


# ------------------------------------------------------------------ jobs


class Job:
    def __init__(self, url):
        self.id = uuid.uuid4().hex
        self.url = url
        self.state = "looking"
        self.title = ""
        self.percent = 0
        self.got = 0
        self.size = 0
        self.parts = 1
        self.choices = []
        self.entries = []
        self.error = ""
        self.reason = ""
        self.refused = False
        self.note = ""
        self.path = None
        self.filename = ""
        self.cancelled = False
        self.jar = None
        self.touched = time.time()
        self.dir = WORK / self.id
        self.dir.mkdir()

    def view(self):
        return {
            "id": self.id,
            "state": self.state,
            "title": self.title,
            "percent": round(self.percent, 1),
            "got": self.got,
            "size": self.size,
            "choices": self.choices,
            "error": self.error,
            "reason": self.reason,
            "refused": self.refused,
            "note": self.note,
            "filename": self.filename,
        }

    def fail(self, message):
        self.state = "error"
        self.error = message
        shutil.rmtree(self.dir, ignore_errors=True)


JOBS = {}
POOL = ThreadPoolExecutor(max_workers=int(os.environ.get("SNAG_WORKERS", "2")))


def sweep():
    while True:
        time.sleep(60)
        for job in list(JOBS.values()):
            if time.time() - job.touched > KEEP_SECONDS:
                job.cancelled = True
                shutil.rmtree(job.dir, ignore_errors=True)
                JOBS.pop(job.id, None)


# ----------------------------------------------------- finding the video


class Quiet:
    def debug(self, _): pass
    def info(self, _): pass
    def warning(self, _): pass
    def error(self, _): pass


def options(job, headers=None):
    seen = {}

    def progress(d):
        if job.cancelled:
            raise Stop("Cancelled.")
        if d["status"] not in ("downloading", "finished"):
            return
        job.touched = time.time()
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        done = d.get("downloaded_bytes") or 0
        if max(total, done) > MAX_BYTES:
            raise Stop(f"That video is over {MAX_BYTES // 1024 // 1024} MB, which is too big for this server.")
        # Picture and sound often arrive as two files, so count both.
        expected = job.parts
        seen[d.get("filename")] = (done, total)
        fraction = d.get("fragment_index", 0) / d["fragment_count"] if d.get("fragment_count") else 0
        if total:
            fraction = min(done / total, 1)
        if d["status"] == "finished":
            fraction = 1
        finished = len(seen) - 1
        job.state = "downloading"
        job.percent = max(job.percent, min(100 * (finished + fraction) / max(expected, finished + 1), 100))
        job.got = sum(x[0] for x in seen.values())
        job.size = sum(x[1] for x in seen.values()) if len(seen) == expected else 0

    def finishing(d):
        if d["status"] == "started":
            job.state = "finishing"

    def check(info, *, incomplete=False):
        if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
            raise Stop("That's a live stream. Paste the link again once it has ended.")
        return None

    opts = {
        "outtmpl": {"default": str(job.dir / "video.%(ext)s")},
        # H.264 picture with AAC sound is what the iPhone's Photos app accepts.
        "format": "bv*+ba/b",
        "format_sort": ["vcodec:h264", "lang", "quality", "res:1080", "fps", "hdr:12", "acodec:aac"],
        "merge_output_format": "mp4",
        "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
        "noplaylist": True,
        "playlist_items": "1",
        "match_filter": check,
        "progress_hooks": [progress],
        "postprocessor_hooks": [finishing],
        "logger": Quiet(),
        "quiet": True,
        "noprogress": True,
        "socket_timeout": 20,
        "retries": 3,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        "cachedir": str(WORK / "cache"),
    }
    if headers:
        opts["http_headers"] = headers
    return opts


def session(job, opts):
    """Every step of one download shares its cookies, as a browser tab would.
    Many sites hand out a cookie with the page and refuse the file without it."""
    ydl = yt_dlp.YoutubeDL(opts)
    if job.jar is None:
        job.jar = ydl.cookiejar
    else:
        ydl.cookiejar = job.jar
    return ydl


VIDEO_FILE = r"\.(?:m3u8|mpd|mp4|m4v|mov|webm)(?:\?[^\s\"'<>\\)]*)?"
ABSOLUTE = re.compile(r"(?:https?:)?//[^\s\"'<>\\()]+?" + VIDEO_FILE, re.I)
QUOTED = re.compile(r"[\"'(=]\s*([^\"'()\s<>=]+?" + VIDEO_FILE + r")", re.I)
FRAME = re.compile(r"<(?:iframe|embed|object)\b[^>]*?\b(?:data-)?(?:lazy-)?(?:src|data)\s*=\s*[\"']([^\"']+)", re.I)
UNLIKELY = re.compile(r"preview|thumb|sprite|teaser|/ads?/|advert|preroll", re.I)


def fetch(job, url, referer):
    headers = {"Referer": referer} if referer else {}
    with session(job, {"logger": Quiet(), "quiet": True, "socket_timeout": 15}) as ydl:
        with ydl.urlopen(yt_dlp.networking.Request(url, headers=headers)) as page:
            return page.url, page.read(4_000_000).decode("utf-8", "replace")


def scan(job, url, titles, referer=None, depth=0, visited=None):
    """Read a page and the frames inside it, yielding (video link, page it sits on)."""
    visited = visited if visited is not None else set()
    if url in visited or len(visited) > 12:
        return
    visited.add(url)
    try:
        url, text = fetch(job, url, referer)
    except Exception:
        return
    # Players often hide the link inside JSON or percent-encoding.
    text = html.unescape(text)
    if depth == 0 and (name := re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)):
        titles.append(name.group(1).strip())
    text = text.replace("\\/", "/")
    text = re.sub(r"\\u00(2[fF]|26|3[dDfF]|3[aA])", lambda m: chr(int(m.group(1), 16)), text)
    if re.search(r"https?%3A%2F%2F", text, re.I):
        text += "\n" + unquote(text)

    links = [m.group(0) for m in ABSOLUTE.finditer(text)] + [m.group(1) for m in QUOTED.finditer(text)]
    links = list(dict.fromkeys(urljoin(url, link) for link in links))
    # Streams come first because they carry every quality; likely ads go last.
    links.sort(key=lambda x: (bool(UNLIKELY.search(x)), not re.search(r"\.(m3u8|mpd)", x, re.I)))
    for link in links[:8]:
        yield link, url
    if depth < 3:
        for m in itertools.islice(FRAME.finditer(text), 10):
            frame = urljoin(url, m.group(1).strip())
            if frame.startswith("http"):
                yield frame, url
                yield from scan(job, frame, titles, url, depth + 1, visited)


def look_up(job, url, headers=None):
    """Return (videos, options used). Nothing is downloaded yet."""
    source = url
    with session(job, options(job, headers)) as ydl:
        info = ydl.extract_info(url, download=False, process=False)
        for _ in range(5):
            if not info or info.get("_type") != "url":
                break
            info = ydl.extract_info(info["url"], download=False, process=False, ie_key=info.get("ie_key"))
        if not info:
            raise yt_dlp.utils.DownloadError("Unsupported URL")
        if info.get("_type") in ("playlist", "multi_video"):
            videos = [e for e in itertools.islice(info["entries"], 30) if e]
        else:
            videos = [info]
        if not videos:
            raise yt_dlp.utils.DownloadError("Unsupported URL")
        name = info.get("title") or ""
        extra = {
            "webpage_url": info.get("webpage_url") or url,
            "extractor": info.get("extractor") or "generic",
            "extractor_key": info.get("extractor_key") or "Generic",
        }
        return [
            {"info": v, "extra": extra, "headers": headers, "page_title": name, "source": source, "index": i}
            for i, v in enumerate(videos)
        ]


NOT_FOUND = re.compile(r"unsupported url|no video|no media|unable to extract|http error 404", re.I)


def watch(job, url, titles, seconds=25):
    """Play the page in a real browser and yield the video files its player asks for."""
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        return
    found, checked = {}, {}

    def allow(route):
        host = urlparse(route.request.url).hostname
        if host and host not in checked:
            try:
                _public_only(host, None)
                checked[host] = True
            except (OSError, UnicodeError):
                checked[host] = False
        route.continue_() if checked.get(host, True) else route.abort()

    def note(response):
        kind = response.headers.get("content-type", "").lower()
        link, path = response.url, response.url.split("?")[0]
        video = re.search(VIDEO_FILE, path, re.I) or kind.startswith("video/") or "mpegurl" in kind or "dash+xml" in kind
        piece = re.search(r"\.(ts|m4s)$", path, re.I) or "mp2t" in kind or "iso.segment" in kind
        if link.startswith("http") and video and not piece:
            sent = response.request.headers
            found.setdefault(link, {k.title(): sent[k] for k in ("referer", "user-agent") if sent.get(k)})

    with sync_playwright() as p:
        browser = p.chromium.launch(chromium_sandbox=os.geteuid() != 0, args=["--mute-audio", "--autoplay-policy=no-user-gesture-required"])
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page.route("**/*", allow)
            page.on("response", note)
            page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            titles.append(page.title())
            until = time.time() + seconds
            pressed = False
            while time.time() < until and not found and not job.cancelled:
                page.wait_for_timeout(1500)
                for frame in page.frames:
                    try:
                        frame.evaluate("document.querySelectorAll('video').forEach(v => { v.muted = true; v.play().catch(() => {}) })")
                        button = frame.locator("[aria-label*='play' i], [title*='play' i], [class*='play-button' i], [class*='playbutton' i], video").first
                        if not pressed and button.count():
                            button.click(timeout=1500, force=True)
                            pressed = True
                    except Error:
                        continue
            if found:
                page.wait_for_timeout(2000)
        finally:
            browser.close()
    links = sorted(found, key=lambda x: (bool(UNLIKELY.search(x)), not re.search(r"\.(m3u8|mpd)", x, re.I)))
    for link in links[:6]:
        yield link, found[link]


def candidates(job, titles):
    for link, page in scan(job, job.url, titles):
        yield link, {"Referer": page}
    try:
        yield from watch(job, job.url, titles)
    except Exception as e:
        print(f"[snag] browser: {str(e)[:200]}", flush=True)


def find(job):
    # Vimeo's own pages ask for a login, but its public player usually doesn't.
    vimeo = re.match(r"https?://(?:www\.)?vimeo\.com/(?:channels/[\w-]+/|groups/[\w-]+/videos/)?(\d+)(?:/(\w+))?", job.url)
    if vimeo:
        try:
            player = f"https://player.vimeo.com/video/{vimeo[1]}" + (f"?h={vimeo[2]}" if vimeo[2] else "")
            return look_up(job, player, {"Referer": "https://vimeo.com/"})
        except yt_dlp.utils.DownloadError:
            pass
    try:
        return look_up(job, job.url)
    except yt_dlp.utils.DownloadError as e:
        if not NOT_FOUND.search(str(e)):
            raise
        first = e
    titles = []
    for link, headers in candidates(job, titles):
        if job.cancelled:
            raise Stop("Cancelled.")
        try:
            videos = look_up(job, link, headers)
        except Exception:
            continue
        # The page the person pasted has a better name than the bare file does.
        if len(videos) == 1 and titles and titles[0]:
            videos[0]["page_title"] = titles[0]
            videos[0]["named_by_page"] = True
        return videos
    raise first


# ----------------------------------------------------------- fetching it


def title_of(video, number=None):
    title = video["page_title"] if video.get("named_by_page") else video["info"].get("title") or video["page_title"]
    if not number:
        title = re.sub(r" \(1\)$", "", title or "")
    title = re.sub(r"\s+", " ", title or "").strip()
    return title or (f"Video {number}" if number else "Video")


def codecs(path):
    out = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path)], capture_output=True, text=True, errors="replace").stderr
    picture = re.search(r"Stream #.*?: Video: (\w+)[^\n]*", out)
    sound = re.search(r"Stream #.*?: Audio: (\w+)", out)
    return (picture.group(1) if picture else "", sound.group(1) if sound else "", picture.group(0) if picture else "")


def make_playable(job, path):
    """Leave the file alone unless the iPhone would refuse it."""
    picture, sound, line = codecs(path)
    if not picture:
        if not sound:
            raise Stop("That link gave back a file that isn't a video.")
        return path
    fine_sound = sound in ("", "aac", "mp3", "alac", "ac3", "eac3")
    copyable = picture == "h264" or picture == "hevc"
    if copyable and fine_sound and path.suffix in (".mp4", ".mov", ".m4v") and not (picture == "hevc" and "hev1" in line):
        return path
    if not copyable and not CONVERT:
        job.note = "Photos can't open this video's format. Save it to Files and play it with VLC."
        return path
    job.state = "finishing"
    out = job.dir / "ready.mp4"
    args = ["-c:v", "copy"] if copyable else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
    if picture == "hevc":
        args += ["-tag:v", "hvc1"]
    args += ["-c:a", "copy" if sound == "aac" else "aac", "-movflags", "+faststart"]
    done = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0?", *args, str(out)])
    return out if done.returncode == 0 and out.stat().st_size else path


def download(job, video):
    job.state = "downloading"
    job.title = title_of(video)
    try:
        save(job, video)
    except yt_dlp.utils.DownloadError as e:
        if "403" not in str(e):
            raise
        # The link may have gone stale, or only this version of the video is refused.
        # Start clean, and test each version before settling on one.
        for f in job.dir.iterdir():
            f.unlink()
        job.jar, job.percent = None, 0
        again = look_up(job, video["source"], video["headers"])
        save(job, again[min(video["index"], len(again) - 1)], careful=True)
    keep(job)


def save(job, video, careful=False):
    opts = options(job, video["headers"])
    if careful:
        opts["check_formats"] = "selected"
    with session(job, opts) as ydl:
        # Note how many files are coming before they start, so progress is honest.
        original = ydl.process_info

        def process_info(info):
            job.parts = len(info.get("requested_formats") or [info])
            if info.get("title") and job.title == "Video":
                job.title = re.sub(r"\s+", " ", info["title"]).strip()
            return original(info)
        ydl.process_info = process_info
        ydl.process_ie_result(video["info"], download=True, extra_info=video["extra"])


def keep(job):
    files = [f for f in job.dir.iterdir() if f.is_file() and f.suffix not in (".part", ".ytdl", ".temp")]
    if not files:
        raise Stop("Nothing came back from that link. Open it in Safari to check that the video still plays.")
    path = make_playable(job, max(files, key=lambda f: f.stat().st_size))
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", job.title)
    name = re.sub(r"\s+", " ", name).strip(" .")[:90] or "Video"
    job.path = path
    job.filename = name + path.suffix
    job.size = path.stat().st_size
    job.percent = 100
    job.touched = time.time()
    job.state = "ready"


REFUSED = re.compile(r"not a bot|http error (401|403|429)|log ?in|sign ?in|cookies|registered users|authentication|blocked|captcha|rate.?limit", re.I)


def explain(error):
    low = str(error).lower()
    if "not a bot" in low:
        return "YouTube wants proof that you're a person right now. Try again later."
    if "drm" in low:
        return "That video is copy-protected, so it can't be downloaded."
    if any(w in low for w in ("private", "log in", "logged-in", "authentication", "login", "sign in", "members-only", "cookies", "registered users")):
        return "That video needs an account to watch, so Snag can't reach it."
    if "not available in your country" in low or "geo" in low:
        return "That video isn't available in the country this server is in."
    if "http error 403" in low or "http error 429" in low:
        return "That site is turning downloads away right now. Try again later."
    if "http error 404" in low or "unavailable" in low or "removed" in low or "not found" in low:
        return "That video is gone, or the link is wrong."
    if "unsupported url" in low or "no video" in low:
        return "No video found on that page. Open the video by itself, then copy that link."
    if "timed out" in low or "resolve" in low or "connection" in low:
        return "That site didn't answer. Try again in a minute."
    return "That video couldn't be downloaded. Try the share link from the video itself."


def guard(work):
    def run(job, *args):
        try:
            work(job, *args)
        except Exception as e:
            cause = e
            while cause and not isinstance(cause, Stop):
                cause = (getattr(cause, "exc_info", None) or [None, None])[1] or cause.__cause__ or cause.__context__
            if not isinstance(e, Stop) and not cause:
                print(f"[snag] {urlparse(job.url).hostname}: {str(e)[:300]}", flush=True)
            if not cause:
                job.reason = re.sub(r"\s+", " ", re.sub(r"\x1b\[[\d;]*m", "", str(e)))[:400]
                job.refused = not KEY and not re.search("drm|vimeo", job.reason, re.I) and bool(REFUSED.search(job.reason))
            if job.refused:
                job.fail("That site turned this cloud server away. Your Mac may still get it over your home internet.")
            else:
                job.fail(str(cause) if cause else explain(e))
    return run


@guard
def start(job):
    videos = find(job)
    if len(videos) == 1:
        return download(job, videos[0])
    job.entries = videos
    job.title = videos[0]["page_title"]
    job.choices = [
        {"title": title_of(v, i + 1) if v["info"].get("title") else f"Video {i + 1}", "seconds": v["info"].get("duration") or 0}
        for i, v in enumerate(videos)
    ]
    job.state = "choose"


@guard
def pick(job, index):
    download(job, job.entries[index])


# ------------------------------------------------------------------- web


async def body(request):
    try:
        data = await request.json()
    except ValueError:
        data = None
    return data if isinstance(data, dict) else {}


def say(message, status=400):
    return JSONResponse({"error": message}, status)


def let_in(request):
    return not KEY or hmac.compare_digest(request.headers.get("x-snag-key", "").encode(), KEY.encode())


# The website remembers where each paired Mac can be reached. A Mac checks in every
# minute, so this list rebuilds itself whenever the site restarts.
HOMES = {}
HOME_URL = re.compile(os.environ.get("SNAG_HOME_URL", r"https://[a-z0-9-]+\.trycloudflare\.com"))


def answers(url):
    try:
        with urllib.request.urlopen(url + "/healthz", timeout=8) as r:
            return r.read(2) == b"ok"
    except Exception:
        return False


async def home_beat(request):
    data = await body(request)
    key, url = str(data.get("key", "")), str(data.get("url", ""))
    if not re.fullmatch(r"[\w-]{22,64}", key) or not HOME_URL.fullmatch(url):
        return say("That Mac couldn't be paired.")
    reachable = await asyncio.to_thread(answers, url)
    if reachable:
        if len(HOMES) > 200:
            HOMES.pop(min(HOMES, key=lambda k: HOMES[k][1]))
        HOMES[key] = (url, time.time())
    return JSONResponse({"reachable": reachable})


async def home_find(request):
    url, seen = HOMES.get(request.headers.get("x-snag-key", ""), ("", 0))
    return JSONResponse({"url": url if time.time() - seen < 200 else ""}, headers={"Cache-Control": "no-store"})


def with_address(request, path, kind):
    site = os.environ.get("RENDER_EXTERNAL_URL") or str(request.base_url).rstrip("/")
    return PlainTextResponse((HERE / path).read_text().replace("__SITE__", site), media_type=kind, headers={"Cache-Control": "no-cache"})


async def mac_script(request):
    return with_address(request, "mac.sh", "text/plain")


async def safari_script(request):
    return with_address(request, "static/snag.user.js", "text/javascript")


async def api_start(request):
    if not let_in(request):
        return say("This phone isn't paired with that Mac.", 403)
    data = await body(request)
    if sum(j.state in ("looking", "downloading", "finishing") for j in JOBS.values()) >= MAX_WAITING:
        return say("Too many downloads are running. Wait for one to finish.", 429)
    try:
        url = await asyncio.to_thread(clean_url, str(data.get("url", "")))
    except Stop as e:
        return say(str(e))
    job = Job(url)
    JOBS[job.id] = job
    POOL.submit(start, job)
    return JSONResponse(job.view())


async def api_job(request):
    job = JOBS.get(request.path_params["id"])
    if not job:
        return say("The server restarted and lost that download. Paste the link again.", 404)
    if request.method == "DELETE":
        job.cancelled = True
        return JSONResponse({"ok": True})
    job.touched = time.time()
    return JSONResponse(job.view())


async def api_pick(request):
    job = JOBS.get(request.path_params["id"])
    data = await body(request)
    index = data.get("index")
    if not job or job.state != "choose" or type(index) is not int or not 0 <= index < len(job.entries):
        return say("That choice is no longer available. Paste the link again.", 409)
    job.state = "downloading"
    POOL.submit(pick, job, index)
    return JSONResponse(job.view())


async def file(request):
    job = JOBS.get(request.path_params["id"])
    if not job or job.state != "ready" or not job.path.exists():
        return PlainTextResponse("This download has expired. Paste the link again.", 404)
    job.touched = time.time()
    kind = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}.get(job.path.suffix)
    return FileResponse(job.path, filename=job.filename, media_type=kind, headers={"Cache-Control": "private, no-store"})


async def home(_):
    return FileResponse(HERE / "static" / "index.html", headers={"Cache-Control": "no-cache", "X-Robots-Tag": "noindex"})


async def robots(_):
    return PlainTextResponse("User-agent: *\nDisallow: /\n")


app = Starlette(routes=[
    Route("/", home),
    Route("/healthz", lambda _: PlainTextResponse("ok")),
    Route("/robots.txt", robots),
    Route("/mac", mac_script),
    Route("/snag.user.js", safari_script),
    Route("/api/home", home_find),
    Route("/api/home/beat", home_beat, methods=["POST"]),
    Route("/api/start", api_start, methods=["POST"]),
    Route("/api/job/{id}", api_job, methods=["GET", "DELETE"]),
    Route("/api/job/{id}/pick", api_pick, methods=["POST"]),
    Route("/file/{id}", file),
    Mount("/static", StaticFiles(directory=HERE / "static")),
], middleware=[
    Middleware(CORSMiddleware, allow_origins=[SITE], allow_methods=["GET", "POST", "DELETE"], allow_headers=["content-type", "x-snag-key"], max_age=86400),
] if SITE else [])

if __name__ == "__main__":
    threading.Thread(target=sweep, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1" if KEY else "0.0.0.0", port=int(os.environ.get("PORT", "8700")), log_level="warning")
