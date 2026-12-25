"""Spotify Ring Search - a small Spotify search popup for the Logi Options+ Actions Ring.

Keys:
  Type          -> live search
  Up / Down     -> move through results (or hover with the mouse)
  Enter / click -> play the selected track on this PC
  Shift+Enter   -> add to queue
  Esc           -> close (clicking outside the window closes it too)

Uses only the Python standard library. Album art is decoded with Windows' own
GDI+ through ctypes. Settings and the login token live in ~/.spotify-ring-search/.
"""

import base64
import concurrent.futures
import ctypes
import hashlib
import http.server
import json
import os
import secrets
import struct
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zlib

REDIRECT_URI = "http://127.0.0.1:8888/callback"
SCOPES = "user-modify-playback-state user-read-playback-state"
API = "https://api.spotify.com/v1"
CONF_DIR = os.path.join(os.path.expanduser("~"), ".spotify-ring-search")
CONF_FILE = os.path.join(CONF_DIR, "config.json")
TOKEN_FILE = os.path.join(CONF_DIR, "token.json")
IS_WIN = sys.platform == "win32"

# Palette
BG = "#181818"
FIELD = "#2a2a2a"
ROW_SEL = "#2a2a2a"
CHIP = "#2f2f2f"
FG = "#ffffff"
FG_DIM = "#a7a7a7"
FG_FAINT = "#6f6f6f"
GREEN = "#1ed760"
RED = "#f3727f"
BORDER = 0x00333333  # COLORREF (0x00BBGGRR)

# Segoe Fluent Icons glyphs
ICON_SEARCH = ""
ICON_PLAY = ""


# --------------------------------------------------------------------------
# File helpers
# --------------------------------------------------------------------------
def load_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_json(path, data):
    os.makedirs(CONF_DIR, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# Spotify client (PKCE login, no client secret needed)
# --------------------------------------------------------------------------
class SpotifyError(Exception):
    pass


class Spotify:
    def __init__(self, client_id, device_name=None):
        self.client_id = client_id
        # The Spotify desktop app uses the computer name as its device name.
        # If yours differs, set "device_name" in config.json.
        self.device_name = device_name or os.environ.get("COMPUTERNAME", "")
        self.token = load_json(TOKEN_FILE)
        self.lock = threading.Lock()

    # ---- login ----
    def logged_in(self):
        return bool(self.token.get("refresh_token"))

    def login(self):
        """Opens Spotify's consent page in the browser and catches the code on a local server."""
        verifier = secrets.token_urlsafe(64)[:100]
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        state = secrets.token_urlsafe(16)
        result = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path != "/callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                if qs.get("state", [""])[0] != state:
                    result["error"] = "state mismatch"
                elif "error" in qs:
                    result["error"] = qs["error"][0]
                else:
                    result["code"] = qs.get("code", [""])[0]
                msg = (
                    "Spotify is connected. You can close this tab."
                    if "code" in result
                    else "Sign-in failed: " + result.get("error", "?")
                )
                body = (
                    "<html><body style='background:#121212;color:#fff;font-family:Segoe UI,sans-serif;"
                    "display:flex;align-items:center;justify-content:center;height:100vh;margin:0'>"
                    f"<h2 style='font-weight:600'>{msg}</h2></body></html>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        try:
            server = http.server.HTTPServer(("127.0.0.1", 8888), Handler)
        except OSError:
            raise SpotifyError("Port 8888 is busy, couldn't start the sign-in server")
        server.timeout = 1

        url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode(
            {
                "client_id": self.client_id,
                "response_type": "code",
                "redirect_uri": REDIRECT_URI,
                "scope": SCOPES,
                "state": state,
                "code_challenge_method": "S256",
                "code_challenge": challenge,
            }
        )
        webbrowser.open(url)

        deadline = time.time() + 180
        try:
            while not result and time.time() < deadline:
                server.handle_request()
        finally:
            server.server_close()

        if "code" not in result:
            raise SpotifyError("Sign-in not completed: " + result.get("error", "timed out"))

        self._token_request(
            {
                "grant_type": "authorization_code",
                "code": result["code"],
                "redirect_uri": REDIRECT_URI,
                "client_id": self.client_id,
                "code_verifier": verifier,
            }
        )

    def _token_request(self, form):
        req = urllib.request.Request(
            "https://accounts.spotify.com/api/token",
            data=urllib.parse.urlencode(form).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "ignore")
            if form.get("grant_type") == "refresh_token":
                # Refresh token no longer valid: a new sign-in is needed
                self.token = {}
                save_json(TOKEN_FILE, {})
            raise SpotifyError(f"Token error ({e.code}): {detail[:120]}")
        tok = {
            "access_token": data["access_token"],
            "refresh_token": data.get("refresh_token") or self.token.get("refresh_token"),
            "expires_at": time.time() + int(data.get("expires_in", 3600)) - 60,
        }
        self.token = tok
        save_json(TOKEN_FILE, tok)

    def _access_token(self):
        with self.lock:
            if not self.token.get("access_token") or time.time() >= self.token.get("expires_at", 0):
                if not self.token.get("refresh_token"):
                    raise SpotifyError("Sign-in required")
                self._token_request(
                    {
                        "grant_type": "refresh_token",
                        "refresh_token": self.token["refresh_token"],
                        "client_id": self.client_id,
                    }
                )
            return self.token["access_token"]

    # ---- API ----
    def call(self, method, path, params=None, body=None, _retry=True):
        url = API + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": "Bearer " + self._access_token()}
        if data is not None:
            headers["Content-Type"] = "application/json"
        elif method in ("PUT", "POST"):
            data = b""
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                raw = r.read()
                try:
                    return r.status, (json.loads(raw) if raw.strip() else None)
                except ValueError:
                    # Player commands (e.g. add to queue) can succeed with a non-JSON body
                    return r.status, None
        except urllib.error.HTTPError as e:
            raw = e.read()
            if e.code == 401 and _retry:
                self.token["expires_at"] = 0
                return self.call(method, path, params, body, _retry=False)
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = {"error": {"message": raw.decode("utf-8", "ignore")}}
            return e.code, payload

    def search(self, q):
        status, data = self.call("GET", "/search", {"q": q, "type": "track", "limit": 7})
        if status != 200:
            raise SpotifyError(_err_text(status, data))
        return (data or {}).get("tracks", {}).get("items", [])

    def _local_device(self, wait_seconds=0):
        """Finds this computer's Spotify device (name = computer name).
        If it isn't listed, launches Spotify and waits. Returns (device_id, is_active)."""
        name = (self.device_name or "").strip().lower()
        launched = False
        end = time.time() + wait_seconds
        while True:
            status, data = self.call("GET", "/me/player/devices")
            devices = (data or {}).get("devices", []) if status == 200 else []
            for d in devices:
                if d.get("name", "").strip().lower() == name and not d.get("is_restricted"):
                    return d["id"], bool(d.get("is_active"))
            if not launched:
                launched = True
                try:
                    os.startfile("spotify:")
                except OSError:
                    pass
            if time.time() >= end:
                return None, False
            time.sleep(1)

    def _require_local(self):
        dev, active = self._local_device(wait_seconds=15)
        if not dev:
            raise SpotifyError(
                f"This PC isn't showing up in Spotify ('{self.device_name}'). "
                "Open the Spotify desktop app and try again."
            )
        return dev, active

    def _transfer_here(self, dev):
        # Move playback from another device (e.g. a MacBook) to this PC
        self.call("PUT", "/me/player", body={"device_ids": [dev], "play": False})
        time.sleep(0.6)

    def play(self, uri, context_uri=None):
        """Always plays the track on this computer.

        With context_uri (the track's album), playback starts at this track inside the
        album, so the rest of the album follows and Spotify's Autoplay takes over when
        the album ends. A bare track list usually just stops after the song.
        Falls back to playing the track alone if the album context is refused."""
        dev, active = self._require_local()
        bodies = []
        if context_uri:
            bodies.append({"context_uri": context_uri, "offset": {"uri": uri}})
        bodies.append({"uris": [uri]})
        status, data = None, None
        for body in bodies:
            for attempt in range(3):
                status, data = self.call(
                    "PUT", "/me/player/play", params={"device_id": dev}, body=body
                )
                if status in (200, 202, 204):
                    return
                if status in (404, 502, 503) and attempt < 2:
                    # Device asleep / not ready: transfer playback here and retry
                    self._transfer_here(dev)
                    continue
                break
        raise SpotifyError(_err_text(status, data))

    def queue(self, uri):
        """Adds to this computer's queue; moves playback here first if it's elsewhere."""
        dev, active = self._require_local()
        if not active:
            self._transfer_here(dev)
        status, data = self.call("POST", "/me/player/queue", params={"uri": uri, "device_id": dev})
        if status in (200, 202, 204):
            return
        raise SpotifyError(_err_text(status, data))


def _err_text(status, data):
    msg = ""
    if isinstance(data, dict):
        err = data.get("error")
        msg = err.get("message", "") if isinstance(err, dict) else str(err or "")
    if status == 403:
        return "Spotify refused the request (Premium / permission issue): " + msg
    return f"Spotify error {status}: {msg}"


def fmt_ms(ms):
    s = int(ms or 0) // 1000
    return f"{s // 60}:{s % 60:02d}"


# --------------------------------------------------------------------------
# Graphics: anti-aliased rounded shapes and album art as PNG (no Pillow)
# --------------------------------------------------------------------------
def hex_rgb(c):
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def encode_png(w, h, rgba):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    stride = w * 4
    raw = b"".join(b"\x00" + rgba[y * stride:(y + 1) * stride] for y in range(h))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 3))
        + chunk(b"IEND", b"")
    )


def _corner_coverage(r):
    """Coverage (0..1) of an r x r top-left corner block, anti-aliased with 4x4 supersampling."""
    cov = []
    for y in range(r):
        row = []
        for x in range(r):
            hits = 0
            for sy in range(4):
                for sx in range(4):
                    px = x + (sx + 0.5) / 4
                    py = y + (sy + 0.5) / 4
                    dx, dy = r - px, r - py
                    if dx * dx + dy * dy <= r * r:
                        hits += 1
            row.append(hits / 16)
        cov.append(row)
    return cov


def round_alpha(rgba, w, h, r):
    """Applies rounded corners to an RGBA buffer's alpha channel (in place)."""
    if r <= 0:
        return rgba
    r = min(r, w // 2, h // 2)
    cov = _corner_coverage(r)
    for y in range(r):
        for x in range(r):
            c = cov[y][x]
            if c >= 1:
                continue
            for yy, xx in ((y, x), (y, w - 1 - x), (h - 1 - y, x), (h - 1 - y, w - 1 - x)):
                i = (yy * w + xx) * 4 + 3
                rgba[i] = int(rgba[i] * c)
    return rgba


def rounded_rect_png(w, h, r, color):
    rr, gg, bb = hex_rgb(color)
    buf = bytearray(bytes((rr, gg, bb, 255)) * (w * h))
    return encode_png(w, h, bytes(round_alpha(buf, w, h, r)))


class _GdiPlus:
    """Minimal GDI+ wrapper: decodes JPEG/PNG bytes and scales them to an RGBA buffer."""

    def __init__(self):
        g = ctypes.WinDLL("gdiplus")
        self.g = g
        vp = ctypes.c_void_p
        for name, args in {
            "GdiplusStartup": [vp, vp, vp],
            "GdipCreateBitmapFromStream": [vp, vp],
            "GdipCreateBitmapFromScan0": [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, vp, vp],
            "GdipGetImageGraphicsContext": [vp, vp],
            "GdipSetInterpolationMode": [vp, ctypes.c_int],
            "GdipSetPixelOffsetMode": [vp, ctypes.c_int],
            "GdipDrawImageRectI": [vp, vp, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int],
            "GdipBitmapLockBits": [vp, vp, ctypes.c_uint, ctypes.c_int, vp],
            "GdipBitmapUnlockBits": [vp, vp],
            "GdipDeleteGraphics": [vp],
            "GdipDisposeImage": [vp],
        }.items():
            fn = getattr(g, name)
            fn.argtypes = args
            fn.restype = ctypes.c_int

        class StartupInput(ctypes.Structure):
            _fields_ = [
                ("GdiplusVersion", ctypes.c_uint32),
                ("DebugEventCallback", ctypes.c_void_p),
                ("SuppressBackgroundThread", ctypes.c_int),
                ("SuppressExternalCodecs", ctypes.c_int),
            ]

        self.token = ctypes.c_size_t()
        inp = StartupInput(1, None, 0, 0)
        if g.GdiplusStartup(ctypes.byref(self.token), ctypes.byref(inp), None) != 0:
            raise OSError("GdiplusStartup failed")

        shl = ctypes.WinDLL("shlwapi")
        self.mkstream = shl.SHCreateMemStream
        self.mkstream.argtypes = [ctypes.c_char_p, ctypes.c_uint]
        self.mkstream.restype = ctypes.c_void_p
        self.lock = threading.Lock()

    def decode(self, data, size):
        """Returns size x size RGBA bytes."""
        g, vp = self.g, ctypes.c_void_p
        with self.lock:
            stream = self.mkstream(data, len(data))
            if not stream:
                raise OSError("SHCreateMemStream failed")
            src, dst, gfx = vp(), vp(), vp()
            try:
                if g.GdipCreateBitmapFromStream(stream, ctypes.byref(src)) != 0:
                    raise OSError("decode failed")
                PF_32ARGB = 0x26200A
                g.GdipCreateBitmapFromScan0(size, size, 0, PF_32ARGB, None, ctypes.byref(dst))
                g.GdipGetImageGraphicsContext(dst, ctypes.byref(gfx))
                g.GdipSetInterpolationMode(gfx, 7)  # HighQualityBicubic
                g.GdipSetPixelOffsetMode(gfx, 2)  # HighQuality
                g.GdipDrawImageRectI(gfx, src, 0, 0, size, size)
                g.GdipDeleteGraphics(gfx)
                gfx = vp()

                class BitmapData(ctypes.Structure):
                    _fields_ = [
                        ("Width", ctypes.c_uint),
                        ("Height", ctypes.c_uint),
                        ("Stride", ctypes.c_int),
                        ("PixelFormat", ctypes.c_int),
                        ("Scan0", ctypes.c_void_p),
                        ("Reserved", ctypes.c_size_t),
                    ]

                rect = (ctypes.c_int * 4)(0, 0, size, size)
                bd = BitmapData()
                g.GdipBitmapLockBits(dst, rect, 1, PF_32ARGB, ctypes.byref(bd))
                try:
                    rows = [
                        ctypes.string_at(bd.Scan0 + y * bd.Stride, size * 4) for y in range(size)
                    ]
                finally:
                    g.GdipBitmapUnlockBits(dst, ctypes.byref(bd))
                bgra = b"".join(rows)
            finally:
                if gfx:
                    g.GdipDeleteGraphics(gfx)
                if dst:
                    g.GdipDisposeImage(dst)
                if src:
                    g.GdipDisposeImage(src)
                # IStream::Release (vtable slot 2)
                vtbl = ctypes.cast(stream, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
                ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])(stream)
        rgba = bytearray(bgra)
        rgba[0::4] = bgra[2::4]
        rgba[2::4] = bgra[0::4]
        return rgba


_gdip = None


def album_art_pngs(data, size, radius):
    """Returns (normal_png, dimmed_png) for a JPEG/PNG cover."""
    global _gdip
    if _gdip is None:
        _gdip = _GdiPlus()
    rgba = round_alpha(_gdip.decode(data, size), size, size, radius)
    dim = bytearray(rgba)
    table = bytes(int(i * 0.42) for i in range(256))
    for c in (0, 1, 2):
        dim[c::4] = bytes(rgba[c::4]).translate(table)
    return encode_png(size, size, bytes(rgba)), encode_png(size, size, bytes(dim))


# --------------------------------------------------------------------------
# Window helpers (Windows 11 look)
# --------------------------------------------------------------------------
def enable_dpi_awareness():
    if not IS_WIN:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def cursor_work_area():
    """Work area (l, t, r, b) of the monitor under the mouse cursor."""
    if not IS_WIN:
        return None
    try:
        u = ctypes.windll.user32

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_ulong),
                ("rcMonitor", ctypes.c_long * 4),
                ("rcWork", ctypes.c_long * 4),
                ("dwFlags", ctypes.c_ulong),
            ]

        pt = POINT()
        u.GetCursorPos(ctypes.byref(pt))
        u.MonitorFromPoint.restype = ctypes.c_void_p
        u.MonitorFromPoint.argtypes = [POINT, ctypes.c_ulong]
        mon = u.MonitorFromPoint(pt, 2)
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        u.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        u.GetMonitorInfoW(mon, ctypes.byref(mi))
        return tuple(mi.rcWork)
    except Exception:
        return None


def style_window(hwnd):
    """Rounded corners, shadow and a subtle border via DWM (Windows 11)."""
    try:
        dwm = ctypes.windll.dwmapi
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 33, ctypes.byref(pref), 4)
        col = ctypes.c_uint(BORDER)
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 34, ctypes.byref(col), 4)
    except Exception:
        pass


def pick_font(*names):
    fams = set(tkfont.families())
    for n in names:
        if n in fams:
            return n
    return "TkDefaultFont"


def ellipsize(font, text, width):
    if font.measure(text) <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(text[:mid] + "…") <= width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "…"


# --------------------------------------------------------------------------
# UI
# --------------------------------------------------------------------------
class App:
    W = 640  # logical px
    PAD = 12
    FIELD_H = 48
    ROW_H = 60
    ART = 44
    FOOT_H = 38

    def __init__(self):
        enable_dpi_awareness()
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("Spotify Search")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=BG)
        icon = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "icon.ico")
        if IS_WIN and os.path.exists(icon):
            try:
                self.root.iconbitmap(default=icon)
            except tk.TclError:
                pass
        self.s =max(1.0, self.root.winfo_fpixels("1i") / 96.0)

        text = pick_font("Segoe UI Variable Text", "Segoe UI")
        semi = pick_font("Segoe UI Variable Text Semibold", "Segoe UI Semibold", "Segoe UI")
        icons = pick_font("Segoe Fluent Icons", "Segoe MDL2 Assets")
        self.f_input = tkfont.Font(family=text, size=13)
        self.f_title = tkfont.Font(family=semi, size=11)
        self.f_sub = tkfont.Font(family=text, size=9)
        self.f_key = tkfont.Font(family=semi, size=8)
        self.f_hint = tkfont.Font(family=text, size=8)
        self.f_badge = tkfont.Font(family=semi, size=7)
        self.f_icon = tkfont.Font(family=icons, size=13)
        self.f_play = tkfont.Font(family=icons, size=14)
        self.has_icons = icons != "TkDefaultFont"

        self.conf = load_json(CONF_FILE)
        self.sp = (
            Spotify(self.conf["client_id"], self.conf.get("device_name"))
            if self.conf.get("client_id")
            else None
        )
        self.mode = "search"  # search | clientid | busy
        self.tracks = []
        self.sel = 0
        self.query_id = 0
        self.debounce = None
        self.closing = False
        self.loading = False
        self.spin_step = 0
        self.status_text = None
        self.status_color = FG_DIM
        self.art = {}  # url -> (normal PhotoImage, dimmed PhotoImage)
        self.art_pending = set()
        self.shapes = {}  # cache of rounded-shape PhotoImages
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)

        P = self.px
        self.w = P(self.W)

        # Search field
        self.top = tk.Canvas(self.root, width=self.w, height=P(self.FIELD_H + 2 * self.PAD),
                             bg=BG, highlightthickness=0, bd=0)
        self.top.pack(fill="x")
        fx, fy = P(self.PAD), P(self.PAD)
        fw, fh = self.w - 2 * fx, P(self.FIELD_H)
        self.top.create_image(fx, fy, anchor="nw", image=self.shape(fw, fh, fh // 2, FIELD))
        icon_x = fx + P(22)
        if self.has_icons:
            self.top.create_text(icon_x, fy + fh // 2, text=ICON_SEARCH, font=self.f_icon,
                                 fill=FG_DIM)
        self.var = tk.StringVar()
        self.entry = tk.Entry(self.top, textvariable=self.var, bg=FIELD, fg=FG,
                              insertbackground=FG, insertwidth=max(1, P(1.5)), relief="flat",
                              bd=0, highlightthickness=0, font=self.f_input,
                              selectbackground="#3d6b4f", selectforeground=FG)
        ex = icon_x + P(20)
        self.entry_w = fx + fw - P(64) - ex
        self.top.create_window(ex, fy + fh // 2, anchor="w", window=self.entry,
                               width=self.entry_w, height=P(30))
        self.placeholder = tk.Label(self.top, text="", bg=FIELD, fg=FG_FAINT,
                                    font=self.f_input, bd=0, padx=0)
        self.placeholder_win = self.top.create_window(ex + P(1), fy + fh // 2, anchor="w",
                                                      window=self.placeholder)
        self.placeholder.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.right_x = fx + fw - P(20)
        self.right_y = fy + fh // 2
        self.right_items = []

        # Results
        self.list = tk.Canvas(self.root, width=self.w, height=0, bg=BG, highlightthickness=0, bd=0)
        self.list.pack(fill="x")

        # Footer
        self.foot = tk.Canvas(self.root, width=self.w, height=P(self.FOOT_H), bg=BG,
                              highlightthickness=0, bd=0)
        self.foot.pack(fill="x")

        # Events
        self.var.trace_add("write", lambda *a: self.on_type())
        self.entry.bind("<Return>", lambda e: self.on_enter(queue=False))
        self.entry.bind("<Shift-Return>", lambda e: self.on_enter(queue=True))
        self.entry.bind("<Down>", lambda e: self.move(1))
        self.entry.bind("<Up>", lambda e: self.move(-1))
        self.entry.bind("<Control-BackSpace>", self.delete_word)
        self.root.bind("<Escape>", lambda e: self.close())
        self.list.bind("<Motion>", self.on_hover)
        self.list.bind("<Button-1>", self.on_click)
        self.root.bind("<FocusOut>", lambda e: self.root.after(150, self.check_focus))

        if not self.sp:
            self.mode = "clientid"
            self.set_placeholder("Paste your Spotify Client ID and press Enter")
            self.set_status(f"First-time setup  ·  Redirect URI:  {REDIRECT_URI}", FG)
        else:
            self.set_placeholder("Search songs or artists")
            if not self.sp.logged_in():
                self.root.after(100, self.start_login)

        self.render_list()
        self.render_footer()
        self.render_right()
        self.place_window()
        self.root.deiconify()
        self.root.attributes("-alpha", 0.0)
        self.root.update_idletasks()
        if IS_WIN:
            style_window(ctypes.windll.user32.GetParent(self.root.winfo_id()))
        self.fade(0)
        self.root.after(30, self.grab_focus)

    # ---- helpers ----
    def px(self, v):
        return int(round(v * self.s))

    def shape(self, w, h, r, color):
        key = (w, h, r, color)
        if key not in self.shapes:
            self.shapes[key] = tk.PhotoImage(data=base64.b64encode(rounded_rect_png(w, h, r, color)))
        return self.shapes[key]

    def fade(self, step):
        if self.closing:
            return
        a = min(1.0, (step + 1) / 6)
        self.root.attributes("-alpha", a)
        if a < 1.0:
            self.root.after(14, self.fade, step + 1)

    # ---- window ----
    def total_height(self):
        return int(self.top["height"]) + int(self.list["height"]) + int(self.foot["height"])

    def place_window(self):
        h = self.total_height()
        if not hasattr(self, "anchor_xy"):
            area = cursor_work_area()
            if area:
                l, t, r, b = area
            else:
                l, t = 0, 0
                r, b = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            self.anchor_xy = (l + (r - l - self.w) // 2, t + int((b - t) * 0.24))
        x, y = self.anchor_xy
        self.root.geometry(f"{self.w}x{h}+{x}+{y}")

    def grab_focus(self):
        self.root.lift()
        self.root.focus_force()
        self.entry.focus_force()
        if IS_WIN:
            try:
                hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
                ctypes.windll.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass

    def check_focus(self):
        if self.closing or self.mode == "busy":
            return
        if self.root.focus_get() is None:
            self.close()

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()

    def delete_word(self, e):
        i = self.entry.index("insert")
        t = self.var.get()[:i]
        j = len(t.rstrip())
        while j > 0 and not t[j - 1].isspace():
            j -= 1
        self.entry.delete(j, i)
        return "break"

    # ---- drawing ----
    def set_placeholder(self, text):
        self.placeholder.config(text=text)
        self.update_placeholder()

    def update_placeholder(self):
        state = "normal" if not self.var.get() else "hidden"
        self.top.itemconfigure(self.placeholder_win, state=state)

    def render_right(self):
        """Right side of the search field: loading dots or an Esc chip."""
        c, P = self.top, self.px
        for i in self.right_items:
            c.delete(i)
        self.right_items = []
        x, y = self.right_x, self.right_y
        if self.loading:
            for k in range(3):
                on = k == self.spin_step % 3
                self.right_items.append(
                    c.create_text(x - P(28) + k * P(12), y, text="●",
                                  font=self.f_hint, fill=GREEN if on else FG_FAINT))
        else:
            w = self.f_key.measure("Esc") + P(14)
            self.right_items.append(
                c.create_image(x, y, anchor="e", image=self.shape(w, P(22), P(6), "#3a3a3a")))
            self.right_items.append(
                c.create_text(x - w // 2, y, text="Esc", font=self.f_key, fill=FG_DIM))

    def spin(self):
        if not self.loading or self.closing:
            return
        self.spin_step += 1
        self.render_right()
        self.root.after(160, self.spin)

    def set_loading(self, on):
        if on == self.loading:
            return
        self.loading = on
        self.render_right()
        if on:
            self.root.after(160, self.spin)

    def render_list(self):
        c, P = self.list, self.px
        c.delete("all")
        n = len(self.tracks)
        row_h = P(self.ROW_H)
        pad = P(self.PAD)
        c.config(height=(n * row_h + P(4)) if n else 0)
        art = P(self.ART)
        for i, t in enumerate(self.tracks):
            y0 = i * row_h
            cy = y0 + row_h // 2
            selected = i == self.sel
            if selected:
                c.create_image(pad, y0, anchor="nw",
                               image=self.shape(self.w - 2 * pad, row_h, P(8), ROW_SEL))
            ax = pad + P(8)
            url = self.art_url(t)
            imgs = self.art.get(url)
            if imgs:
                c.create_image(ax, cy, anchor="w", image=imgs[1] if selected else imgs[0])
            else:
                c.create_image(ax, cy, anchor="w", image=self.shape(art, art, P(4), "#333333"))
            if selected and self.has_icons:
                c.create_text(ax + art // 2, cy, text=ICON_PLAY, font=self.f_play, fill=FG)

            tx = ax + art + P(14)
            dur = fmt_ms(t.get("duration_ms"))
            dur_w = self.f_sub.measure("00:00")
            right = self.w - pad - P(14)
            text_w = right - dur_w - P(16) - tx
            title = ellipsize(self.f_title, t.get("name", ""), text_w)
            c.create_text(tx, cy - P(10), text=title, anchor="w", font=self.f_title,
                          fill=GREEN if selected else FG)
            sub_x = tx
            if t.get("explicit"):
                bw = P(15)
                c.create_image(sub_x, cy + P(11), anchor="w",
                               image=self.shape(bw, P(15), P(3), "#9b9b9b"))
                c.create_text(sub_x + bw // 2, cy + P(11), text="E", font=self.f_badge, fill=BG)
                sub_x += bw + P(6)
            artists = ", ".join(a["name"] for a in t.get("artists", []))
            album = (t.get("album") or {}).get("name", "")
            sub = artists + ("  ·  " + album if album else "")
            c.create_text(sub_x, cy + P(11), text=ellipsize(self.f_sub, sub, text_w - (sub_x - tx)),
                          anchor="w", font=self.f_sub, fill=FG_DIM)
            c.create_text(right, cy, text=dur, anchor="e", font=self.f_sub, fill=FG_DIM)

    def render_footer(self):
        c, P = self.foot, self.px
        c.delete("all")
        pad = P(self.PAD)
        c.create_line(0, 0, self.w, 0, fill="#2a2a2a")
        y = P(self.FOOT_H) // 2
        if self.status_text:
            c.create_text(pad + P(6), y, text=ellipsize(self.f_hint, self.status_text,
                                                        self.w - 2 * pad - P(12)),
                          anchor="w", font=self.f_hint, fill=self.status_color)
            return
        x = pad + P(6)
        hints = [("↵", "Play"), ("⇧ ↵", "Add to queue"), ("↑↓", "Select")]
        for key, label in hints:
            kw = self.f_key.measure(key) + P(12)
            c.create_image(x, y, anchor="w", image=self.shape(kw, P(20), P(5), CHIP))
            c.create_text(x + kw // 2, y, text=key, font=self.f_key, fill=FG_DIM)
            x += kw + P(6)
            c.create_text(x, y, text=label, anchor="w", font=self.f_hint, fill=FG_FAINT)
            x += self.f_hint.measure(label) + P(16)
        if self.sp:
            c.create_text(self.w - pad - P(6), y, text="Plays on " + (self.sp.device_name or "this PC"),
                          anchor="e", font=self.f_hint, fill=FG_FAINT)

    def set_status(self, text, color=FG_DIM):
        self.status_text = text
        self.status_color = color
        self.render_footer()

    def clear_status(self):
        self.status_text = None
        self.render_footer()

    # ---- album art ----
    def art_url(self, t):
        imgs = (t.get("album") or {}).get("images") or []
        if not imgs:
            return None
        need = self.px(self.ART)
        ok = [i for i in imgs if (i.get("width") or 0) >= need]
        pick = min(ok, key=lambda i: i.get("width") or 0) if ok else max(
            imgs, key=lambda i: i.get("width") or 0)
        return pick.get("url")

    def load_art(self, tracks):
        size, radius = self.px(self.ART), self.px(4)
        for t in tracks:
            url = self.art_url(t)
            if not url or url in self.art or url in self.art_pending:
                continue
            self.art_pending.add(url)

            def work(url=url):
                try:
                    with urllib.request.urlopen(url, timeout=10) as r:
                        data = r.read()
                    pngs = album_art_pngs(data, size, radius)
                except Exception:
                    pngs = None
                if not self.closing:
                    self.root.after(0, self.art_done, url, pngs)

            try:
                self.pool.submit(work)
            except RuntimeError:
                return

    def art_done(self, url, pngs):
        if self.closing:
            return
        self.art_pending.discard(url)
        if not pngs:
            return
        self.art[url] = tuple(tk.PhotoImage(data=base64.b64encode(p)) for p in pngs)
        if any(self.art_url(t) == url for t in self.tracks):
            self.render_list()

    # ---- login ----
    def start_login(self):
        self.mode = "busy"
        self.set_loading(True)
        self.set_status("Approve the Spotify sign-in in your browser, then come back here…", FG)

        def work():
            try:
                self.sp.login()
                err = None
            except Exception as e:
                err = str(e)
            if not self.closing:
                self.root.after(0, self.login_done, err)

        threading.Thread(target=work, daemon=True).start()

    def login_done(self, err):
        if self.closing:
            return
        self.mode = "search"
        self.set_loading(False)
        self.set_placeholder("Search songs or artists")
        if err:
            self.set_status(err + "  (reopen the window to try again)", RED)
        else:
            self.set_status("Spotify connected. Start typing to search.", GREEN)
        self.grab_focus()

    # ---- search ----
    def on_type(self):
        self.update_placeholder()
        if self.mode != "search":
            return
        if self.debounce:
            self.root.after_cancel(self.debounce)
        self.debounce = self.root.after(220, self.do_search)

    def do_search(self):
        self.debounce = None
        q = self.var.get().strip()
        self.query_id += 1
        qid = self.query_id
        if not q:
            self.set_loading(False)
            self.show_results([])
            return
        if not self.sp.logged_in():
            self.start_login()
            return
        self.set_loading(True)

        def work():
            try:
                items, err = self.sp.search(q), None
            except Exception as e:
                items, err = [], str(e)
            if not self.closing:
                self.root.after(0, self.search_done, qid, items, err)

        threading.Thread(target=work, daemon=True).start()

    def search_done(self, qid, items, err):
        if self.closing or qid != self.query_id:
            return  # response to an older query
        self.set_loading(False)
        if err:
            self.set_status(err, RED)
            return
        if items or not self.var.get().strip():
            self.clear_status()
        else:
            self.set_status("No results", FG_DIM)
        self.show_results(items)
        self.load_art(items)

    def show_results(self, items):
        self.tracks = items
        self.sel = 0
        self.render_list()
        self.place_window()

    def move(self, d):
        if self.tracks:
            self.sel = max(0, min(len(self.tracks) - 1, self.sel + d))
            self.render_list()
        return "break"

    def row_at(self, y):
        i = int(y // self.px(self.ROW_H))
        return i if 0 <= i < len(self.tracks) else None

    def on_hover(self, e):
        i = self.row_at(e.y)
        if i is not None and i != self.sel:
            self.sel = i
            self.render_list()

    def on_click(self, e):
        i = self.row_at(e.y)
        if i is not None:
            self.sel = i
            self.entry.focus_set()
            self.on_enter(queue=bool(e.state & 0x1))

    # ---- enter ----
    def on_enter(self, queue):
        if self.mode == "clientid":
            cid = self.var.get().strip()
            if len(cid) < 20:
                self.set_status("That doesn't look like a Client ID. Paste it again.", RED)
                return "break"
            self.conf["client_id"] = cid
            save_json(CONF_FILE, self.conf)
            self.sp = Spotify(cid, self.conf.get("device_name"))
            self.var.set("")
            self.start_login()
            return "break"
        if self.mode != "search" or not self.tracks:
            return "break"
        track = self.tracks[self.sel]
        self.mode = "busy"
        self.set_loading(True)
        self.set_status(("Adding to queue: " if queue else "Playing: ") + track["name"], FG)

        def work():
            try:
                if queue:
                    self.sp.queue(track["uri"])
                else:
                    self.sp.play(track["uri"], (track.get("album") or {}).get("uri"))
                err = None
            except Exception as e:
                err = str(e)
            if not self.closing:
                self.root.after(0, self.action_done, err)

        threading.Thread(target=work, daemon=True).start()
        return "break"

    def action_done(self, err):
        if self.closing:
            return
        self.mode = "search"
        self.set_loading(False)
        if err:
            self.set_status(err, RED)
            self.grab_focus()
        else:
            self.close()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    App().run()
