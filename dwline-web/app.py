#!/usr/bin/env python3
"""DWLINE WEB - Local media manager for Termux."""
import json, mimetypes, os, queue, re, shutil, signal, subprocess, threading, time, uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

HOME = Path.home()
ROOT = HOME / "dwline-web"
CONFIG = HOME / ".config" / "dwline-web"
DEST = HOME / "storage" / "shared" / "Download" / "DWLINE"
ARCH = HOME / ".config" / "yt-dlp"
HISTORY = HOME / ".config" / "dwline" / "history.log"
STATE = CONFIG / "jobs.json"
PORT = int(os.environ.get("DWLINE_PORT", "8766"))

def _trigger_mediascan(target=None):
    """Ask Android to index a specific new file, or scan DEST recursively."""
    scanner = shutil.which("termux-media-scan")
    if not scanner:
        return False

    path = Path(target) if target is not None else DEST
    if not path.exists():
        return False

    args = [scanner]
    if path.is_dir():
        args.append("-r")
    args.append(str(path))

    try:
        result = subprocess.run(args, capture_output=True, timeout=30)
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


import sys
FRAGMENTS = max(1, min(16, int(os.environ.get("DWLINE_FRAGMENTS", "8"))))
MAX_JOBS = 100

for d in (CONFIG, DEST, ARCH, HISTORY.parent):
    d.mkdir(parents=True, exist_ok=True)

_lock = threading.RLock()
_jobs = {}
_queue = queue.Queue()
_procs = {}
_cancel = {}

def _atomic_json(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)

def _save():
    with _lock:
        ordered = sorted(_jobs.values(), key=lambda j: j.get("created_at", ""))[-MAX_JOBS:]
        try: _atomic_json(STATE, ordered)
        except Exception: pass

def _load():
    if not STATE.is_file(): return
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
        if not isinstance(data, list): return
        for item in data[-MAX_JOBS:]:
            if not isinstance(item, dict) or not item.get("id"): continue
            if item.get("status") in ("queued", "running"):
                item["status"] = "interrupted"
                item["message"] = "Server restarted. Submit again to resume."
            _jobs[str(item["id"])] = item
    except Exception: return

_load()

def safe_url(v):
    url = str(v or "").strip()
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("Enter a valid http(s) URL.")
    return url

def pct(s):
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*%", s)
    return max(0.0, min(100.0, float(m.group(1)))) if m else None

def record_history(kind, path, status, url):
    try:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with HISTORY.open("a", encoding="utf-8") as f:
            f.write(f"{ts}|{kind}|{path.name}|{status}|{url}\n")
    except Exception: pass

def update_job(jid, **kw):
    with _lock:
        if jid in _jobs: _jobs[jid].update(kw)

def get_files():
    out = []
    try:
        for p in DEST.rglob("*"):
            try:
                if p.is_file(): out.append(p)
            except OSError: continue
    except OSError: return []
    out.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
    return out[:500]

FORMATS = {
    "best": "bv*+ba/b",
    "1080": "bv*[height<=1080]+ba/b[height<=1080]",
    "720": "bv*[height<=720]+ba/b[height<=720]",
    "480": "bv*[height<=480]+ba/b[height<=480]",
    "360": "bv*[height<=360]+ba/b[height<=360]",
}

def build_cmd(job, pathfile):
    kind, url, quality = job["kind"], job["url"], job["quality"]
    if kind == "image":
        return ["gallery-dl", "--directory", str(DEST), url]
    base = [
        "yt-dlp", "--newline", "--no-colors", "--no-warnings",
        "--socket-timeout", "25", "--retries", "5", "--fragment-retries", "10",
        "--concurrent-fragments", str(FRAGMENTS),
        "--progress-template",
        "download:DWLINE|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s",
        "--print-to-file", "after_move:filepath", str(pathfile),
        "--trim-filenames", "180",
        "--no-mtime",
        "--no-part",
    ]
    out = str(DEST / "%(title)s [%(id)s].%(ext)s")
    if kind == "video":
        return base + ["--no-playlist", "-f", FORMATS.get(quality, FORMATS["best"]),
                      "--merge-output-format", "mp4", "--no-overwrites",
                      "--download-archive", str(ARCH / "video-archive.txt"), "-o", out, url]
    if kind == "audio":
        return base + ["--no-playlist", "-x", "--audio-format", "mp3", "--audio-quality", "0",
                      "--download-archive", str(ARCH / "audio-archive.txt"), "-o", out, url]
    if kind == "playlist":
        pl_out = str(DEST / "%(playlist_title)s" / "%(title)s [%(id)s].%(ext)s")
        return base + ["--yes-playlist", "-f", FORMATS.get(quality, FORMATS["best"]),
                      "--merge-output-format", "mp4", "--ignore-errors",
                      "--download-archive", str(ARCH / "playlist-archive.txt"),
                      "-o", pl_out, url]
    raise ValueError("Unknown mode.")

def kill_proc(p):
    if p.poll() is not None: return
    try: os.killpg(p.pid, signal.SIGTERM)
    except Exception:
        try: p.terminate()
        except Exception: pass
    try: p.wait(timeout=4)
    except subprocess.TimeoutExpired:
        try: os.killpg(p.pid, signal.SIGKILL)
        except Exception:
            try: p.kill()
            except Exception: pass


VIDEO_EXTS = {".mp4", ".m4v", ".mkv", ".webm", ".mov", ".avi"}

def _video_valid(path):
    path = Path(path)
    ffprobe = shutil.which("ffprobe")
    if not ffprobe or not path.is_file() or path.suffix.lower() not in VIDEO_EXTS:
        return False
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=20
        )
        return result.returncode == 0 and "video" in result.stdout.lower()
    except (OSError, subprocess.SubprocessError):
        return False

def _video_files():
    if not DEST.exists():
        return set()
    return {str(p) for p in DEST.rglob("*")
            if p.is_file() and p.suffix.lower() in VIDEO_EXTS}

def _is_instagram(url):
    host = (urlsplit(url).hostname or "").lower()
    return host == "instagram.com" or host.endswith(".instagram.com")

def _run_gallery_fallback(jid, job, ev):
    cmd = ["gallery-dl", "--directory", str(DEST),
           "--no-mtime", "--no-part", job["url"]]
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", bufsize=1,
        start_new_session=True
    )
    with _lock:
        _procs[jid] = proc
    last_line = ""
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.strip()
            if not line:
                continue
            last_line = line[-180:]
            if ev.is_set():
                kill_proc(proc)
                break
            update_job(jid, message="gallery-dl: " + last_line)
        code = proc.wait()
    finally:
        with _lock:
            _procs.pop(jid, None)
    return code, last_line

def worker():
    while True:
        jid = _queue.get()
        try:
            with _lock:
                job = _jobs.get(jid)
                if not job or job.get("status") == "cancelled":
                    continue
                job["status"] = "running"
                job["message"] = "Starting..."
                _save()
                ev = _cancel.setdefault(jid, threading.Event())

            kind = job["kind"]
            pf = CONFIG / f"{jid}.paths"
            pf.unlink(missing_ok=True)
            before = {str(p) for p in DEST.rglob("*") if p.is_file()} if kind == "image" else set()
            cmd = build_cmd(job, pf)

            try:
                proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace", bufsize=1,
                    start_new_session=True
                )
                with _lock:
                    _procs[jid] = proc
                assert proc.stdout is not None
                last_save = time.monotonic()
                for raw in proc.stdout:
                    line = raw.replace("\r", "").strip()
                    if not line:
                        continue
                    if ev.is_set():
                        kill_proc(proc)
                        break
                    if line.startswith("DWLINE|"):
                        bits = line.split("|", 3)
                        upd = {"message": "Downloading..."}
                        if len(bits) > 1:
                            value = pct(bits[1])
                            if value is not None:
                                upd["progress"] = value
                        if len(bits) > 2 and bits[2]:
                            upd["speed"] = bits[2]
                        if len(bits) > 3 and bits[3]:
                            upd["eta"] = bits[3]
                        with _lock:
                            if jid in _jobs:
                                _jobs[jid].update(upd)
                                if time.monotonic() - last_save >= 2:
                                    _save()
                                    last_save = time.monotonic()
                    else:
                        update_job(jid, message=line[-180:])
                code = proc.wait()
            finally:
                with _lock:
                    _procs.pop(jid, None)

            if ev.is_set():
                update_job(jid, status="cancelled", message="Cancelled.")
                continue

            if kind == "image":
                files = [Path(x) for x in
                         ({str(p) for p in DEST.rglob("*") if p.is_file()} - before)]
            else:
                try:
                    files = [Path(x.strip()) for x in pf.read_text().splitlines() if x.strip()]
                except OSError:
                    files = []

            files = [f for f in files if f.is_file()]

            if kind == "video":
                files = [f for f in files if _video_valid(f)]

                if code != 0 and not files and _is_instagram(job["url"]):
                    update_job(jid, message="yt-dlp failed. Trying gallery-dl...")
                    before_fallback = _video_files()
                    fallback_code, fallback_last = _run_gallery_fallback(jid, job, ev)

                    if ev.is_set():
                        update_job(jid, status="cancelled", message="Cancelled.")
                        continue

                    new_videos = _video_files() - before_fallback
                    fallback_files = [Path(x) for x in new_videos if _video_valid(x)]

                    if fallback_files:
                        files = fallback_files
                        code = 0
                    else:
                        detail = fallback_last or "No valid video was produced."
                        update_job(
                            jid, status="error",
                            message=f"yt-dlp failed; gallery-dl failed (exit {fallback_code}): {detail}",
                            files=[], count=0
                        )
                        pf.unlink(missing_ok=True)
                        continue

                elif code != 0 and files:
                    code = 0

            for f in files:
                record_history(kind, f, "SUCCESS", job["url"])

            if code == 0:
                for f in files:
                    _trigger_mediascan(f)

            with _lock:
                cur = _jobs.get(jid, {})
                if code == 0:
                    cur.update(
                        status="complete", progress=100,
                        message=("Done: " + str(len(files)) + " file(s).")
                                 if files else "Already downloaded or skipped.",
                        files=[str(f) for f in files], count=len(files)
                    )
                else:
                    cur.update(
                        status="error",
                        message=f"Failed: {str(cur.get('message', ''))[-170:]}",
                        files=[str(f) for f in files], count=len(files)
                    )
                _save()

            pf.unlink(missing_ok=True)

        except Exception as e:
            update_job(jid, status="error", message=f"Error: {str(e)[:180]}")
        finally:
            with _lock:
                _cancel.pop(jid, None)
            _queue.task_done()

threading.Thread(target=worker, daemon=True).start()

class S(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

class H(BaseHTTPRequestHandler):
    server_version = "DWLINE/2.0"
    def log_message(self, *a): pass
    def _send(self, body, status=200, ct="application/json; charset=utf-8"):
        try:
            self.send_response(status)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except Exception: pass
    def _json(self, d, s=200):
        self._send(json.dumps(d, ensure_ascii=False).encode(), s)
    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/health":
            return self._json({"ok": True, "app": "DWLINE WEB", "version": "2.0"})
        if path == "/api/jobs":
            with _lock:
                return self._json(sorted(_jobs.values(), key=lambda j: j.get("created_at",""))[-MAX_JOBS:][::-1])
        if path == "/api/files":
            out = []
            for f in get_files():
                try:
                    rel = f.relative_to(DEST).as_posix()
                    out.append({"name": f.name, "path": rel, "size": f.stat().st_size,
                                "url": "/api/file?path=" + quote(rel, safe="")})
                except OSError: continue
            return self._json(out)
        if path == "/api/history":
            rows = []
            if HISTORY.is_file():
                try:
                    for line in HISTORY.read_text(encoding="utf-8", errors="replace").splitlines()[-100:][::-1]:
                        fs = line.split("|", 4)
                        if len(fs) >= 4:
                            rows.append({"date": fs[0], "kind": fs[1], "name": fs[2], "status": fs[3]})
                except OSError: pass
            return self._json(rows)
        if path == "/api/file":
            q = parse_qs(urlsplit(self.path).query)
            rel = q.get("path", [""])[0]
            try:
                target = (DEST / unquote(rel)).resolve()
                if not target.is_relative_to(DEST.resolve()) or not target.is_file():
                    return self._json({"error": "Not found"}, 404)
                size = target.stat().st_size
                ct = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", ct)
                    self.send_header("Content-Length", str(size))
                    self.send_header("Content-Disposition", "inline; filename*=UTF-8''" + quote(target.name))
                    self.end_headers()
                    with target.open("rb") as fh:
                        shutil.copyfileobj(fh, self.wfile, 256*1024)
                except Exception: pass
                return
            except Exception:
                return self._json({"error": "Not found"}, 404)
        if path in ("/", "/index.html"):
            target = ROOT / "index.html"
            ct = "text/html; charset=utf-8"
        else:
            return self._json({"error": "Not found"}, 404)
        try: self._send(target.read_bytes(), 200, ct)
        except OSError: self._json({"error": "Missing file"}, 500)
    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n < 0 or n > 65536: return self._json({"error": "Too large"}, 413)
            raw = self.rfile.read(n) if n else b"{}"
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict): return self._json({"error": "Bad body"}, 400)
            path = urlsplit(self.path).path
            if path == "/api/analyze":
                url = safe_url(data.get("url"))
                cmd = ["yt-dlp", "--dump-single-json", "--skip-download", "--no-playlist",
                       "--no-warnings", "--socket-timeout", "20", "--retries", "2", url]
                r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=45)
                if r.returncode != 0:
                    return self._json({"error": (r.stderr or r.stdout or "Analyze failed")[-420:]}, 400)
                info = None
                for c in reversed(r.stdout.splitlines()):
                    try: info = json.loads(c); break
                    except json.JSONDecodeError: continue
                if not isinstance(info, dict): return self._json({"error": "Unreadable"}, 502)
                return self._json({k: info.get(k) for k in ("title","uploader","duration","thumbnail","webpage_url")})
            if path == "/api/download":
                url = safe_url(data.get("url"))
                kind = str(data.get("kind","video"))
                quality = str(data.get("quality","best"))
                if kind not in ("video","audio","playlist","image"):
                    return self._json({"error": "Bad mode"}, 400)
                if quality not in FORMATS: quality = "best"
                with _lock:
                    for old in _jobs.values():
                        if (old.get("url")==url and old.get("kind")==kind and old.get("quality")==quality
                            and old.get("status") in ("queued","running")):
                            return self._json({"error":"Already queued","job":old}, 409)
                    jid = uuid.uuid4().hex[:10]
                    job = {"id": jid, "url": url, "kind": kind, "quality": quality,
                           "status": "queued", "progress": 0, "speed": "—", "eta": "—",
                           "message": "In queue...", "files": [], "count": 0,
                           "created_at": datetime.now().isoformat(timespec="seconds")}
                    _jobs[jid] = job; _cancel[jid] = threading.Event(); _save(); _queue.put(jid)
                return self._json(job, 202)
            if path == "/api/cancel":
                jid = str(data.get("id",""))
                with _lock:
                    job = _jobs.get(jid)
                    if not job: return self._json({"error":"Not found"}, 404)
                    if job.get("status") not in ("queued","running"):
                        return self._json({"error":"Already finished"}, 409)
                    job["status"] = "cancelled"; job["message"] = "Cancelling..."
                    ev = _cancel.get(jid)
                    if ev: ev.set()
                    proc = _procs.get(jid); _save()
                if proc: kill_proc(proc)
                return self._json({"ok": True})

            if path == "/api/scan":
                ok = _trigger_mediascan()
                return self._json({"ok": True, "scanned": ok})

            return self._json({"error":"Not found"}, 404)
        except subprocess.TimeoutExpired: return self._json({"error":"Analysis timed out"}, 504)
        except (ValueError, json.JSONDecodeError) as e:
            return self._json({"error": str(e)[:300] or "Bad request"}, 400)
        except Exception as e:
            return self._json({"error": f"Server error: {str(e)[:220]}"}, 500)

if __name__ == "__main__":
    s = S(("127.0.0.1", PORT), H)
    print(f"DWLINE WEB at http://127.0.0.1:{PORT}", flush=True)
    try:
        s.serve_forever(poll_interval=0.5)
    except BrokenPipeError:
        pass
    except KeyboardInterrupt:
        pass
