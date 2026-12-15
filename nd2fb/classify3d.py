"""3D view of the Classify mode: every Z-stack is shown as a volume, rendered on the graphics
card, one after the other with the same settings (contrast, colours, rendering, viewing angle).

Speed:
* the raw 16-bit data go to the graphics card once per image (up to 4 channels in one RGBA
  texture); contrast, colours, rendering mode and the viewing angle are only parameters of
  the shader, so changing them never re-uploads or recomputes anything on the CPU
* ray casting on the GPU (maximum intensity, translucent volume or shaded surface) with early
  ray termination and jittered sampling; while the view moves it renders at a lower
  resolution that adapts to the speed of the graphics card, at rest in full quality
* the next images are read in background threads (two files at the same time), reduced to the
  chosen size and packed for the GPU there; they are uploaded to the graphics card while you
  look at the current image, so the next one appears at once
* memory limits for the computer (RAM) and the graphics card (VRAM) are respected
"""

import math
import threading
import time
import traceback
from collections import OrderedDict

import numpy as np
from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt, Signal

from .core import COLOR_CYCLE
from .sysutil import enough_memory

RENDER_MODES = [("mip", "Maximum intensity (MIP)"), ("volume", "Volume (translucent)"),
                ("surface", "Surface (shaded)")]
RENDER_TIPS = {
    "mip": "Brightest point along every ray – like the 2D projection, but from any angle. "
           "Fastest and the best overview.",
    "volume": "Translucent volume: dense signal hides what lies behind it – shows which "
              "structure is in front. 'Density' sets how opaque it is.",
    "surface": "Shaded surface where the signal reaches the 'Surface level' (a fraction of "
               "each channel's display range) – shows shape and dents."}
QUALITY_3D = [(256, "Fast (256 px)"), (512, "Standard (512 px)"), (768, "Fine (768 px)"),
              (1024, "High (1024 px)"), (0, "Full resolution")]
DEFAULTS = {"mode": "mip", "quality": 512, "density": 1.0, "iso": 0.35, "zstretch": 1.0,
            "rock": False, "box": True, "R": None, "zoom": 1.0, "pan": [0.0, 0.0],
            "keep_view": True}
HIDDEN_LO = 2.0                     # normalised range of a channel that is not rendered


def _rot_x(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]], np.float64)


def _rot_y(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]], np.float64)


def _orthonormal(R):
    u, _, vt = np.linalg.svd(np.asarray(R, np.float64).reshape(3, 3))
    return u @ vt


def _comps(n):
    """Texture components for n channels: 1, 2 or 4."""
    return 1 if n == 1 else (2 if n == 2 else 4)


def channel_groups(C):
    """Channels per texture: [(first channel, number of channels, components), ...]."""
    out, c0 = [], 0
    while c0 < min(C, 8):
        n = min(4, min(C, 8) - c0)
        out.append((c0, n, _comps(n)))
        c0 += n
    return out


def reduce_planes(pl, f):
    """(C, H, W) -> (C, H // f, W // f) block mean; integers stay integers (uint16)."""
    C, H, W = pl.shape
    if f <= 1:
        return pl
    h, w = H // f, W // f
    a = pl[:, :h * f, :w * f]
    if a.dtype.kind in "ui" and a.dtype.itemsize <= 2:
        x = a.reshape(C, h, f, w * f).sum(axis=2, dtype=np.uint32)
        x = x.reshape(C, h, w, f).sum(axis=3, dtype=np.uint32)
        x //= np.uint32(f * f)
        return x.astype(np.uint16)
    return a.astype(np.float32).reshape(C, h, f, w, f).mean(axis=(2, 4))


def volume_bytes(info, target, max_dim=2048):
    f = reduction(info.w, info.h, target, max_dim)
    C = min(info.n_ch, 8)
    comps = sum(k for _, _, k in channel_groups(C))
    return info.n_z * (info.h // f) * (info.w // f) * comps * 2


def reduction(w, h, target, max_dim=2048):
    """Integer factor so that the larger side is <= target (0: full) and <= max_dim."""
    lim = min(target if target else 10 ** 9, max_dim)
    f = 1
    while max(w, h) / f > lim:
        f += 1
    return f


# --------------------------------------------------------------------------
# Background loading
# --------------------------------------------------------------------------
class VolumeLoader(QtCore.QObject):
    """Reads Z-stacks in background threads (up to `workers` files at the same time) and
    packs them for the graphics card. The wanted image comes first, then the prefetch list."""
    done = Signal(object)
    progress = Signal(object, int, int)

    def __init__(self, pool, workers=2):
        super().__init__()
        self.pool = pool
        self.workers = workers
        self._lock = threading.Lock()
        self._cache = OrderedDict()     # key -> result with the packed arrays
        self._meta = OrderedDict()      # key -> result without arrays (on the GPU already)
        self._want = None
        self._prefetch = []
        self._running = set()
        self._n_threads = 0
        self._gen = 0
        self.target = 512
        self.max_dim = 2048
        self.budget = 1.6e9

    def configure(self, target, max_dim=None):
        with self._lock:
            max_dim = int(max_dim or self.max_dim)
            if (target, max_dim) == (self.target, self.max_dim):
                return False
            self.target, self.max_dim = target, max_dim
            self._gen += 1
            self._cache.clear()
            self._meta.clear()
            return True

    def request(self, key, prefetch=()):
        with self._lock:
            self._want = key
            self._prefetch = [k for k in prefetch if k != key]
            res = self._cache.get(key)
            if res is not None:
                self._cache.move_to_end(key)
        if res is not None:
            self.done.emit(res)
        self._kick()

    def meta(self, key):
        with self._lock:
            return self._meta.get(key) or self._cache.get(key)

    def cached(self, key):
        with self._lock:
            return self._cache.get(key)

    def release(self, key):
        """The arrays of key are on the graphics card: drop them from RAM, keep the rest."""
        with self._lock:
            res = self._cache.pop(key, None)
            if res is not None:
                m = dict(res)
                m["groups"] = None
                self._meta[key] = m
                while len(self._meta) > 64:
                    self._meta.popitem(last=False)
        return res is not None

    def forget(self, key):
        with self._lock:
            self._cache.pop(key, None)
            self._meta.pop(key, None)

    def clear(self, keep_wanted=True):
        with self._lock:
            for k in list(self._cache):
                if not (keep_wanted and k == self._want):
                    self._cache.pop(k)

    def busy_keys(self):
        with self._lock:
            return set(self._running)

    def _kick(self):
        with self._lock:
            n_start = self.workers - self._n_threads
            self._n_threads += max(0, n_start)
        for _ in range(max(0, n_start)):
            threading.Thread(target=self._run, daemon=True, name="classify-3d-load").start()

    def _cache_bytes(self):
        return sum(int(r.get("bytes", 0)) for r in self._cache.values())

    def _next_job(self):
        with self._lock:
            want = self._want
            if want is not None and want not in self._cache and want not in self._running:
                self._running.add(want)
                return want, self._gen
            for k in self._prefetch:
                if k in self._cache or k in self._running:
                    continue
                # prefetch only with room to spare (RAM and the cache budget)
                if self._cache_bytes() > self.budget * 0.75 or \
                        not enough_memory(4e8, reserve=1.5e9):
                    break
                self._running.add(k)
                return k, self._gen
            self._n_threads -= 1
            return None

    def _run(self):
        while True:
            job = self._next_job()
            if job is None:
                return
            key, gen = job
            try:
                res = self._load(key, gen)
            except Exception as e:
                traceback.print_exc()
                res = {"key": key, "error": str(e)}
            with self._lock:
                self._running.discard(key)
                if res is None or gen != self._gen:
                    continue                    # cancelled / settings changed meanwhile
                if "error" not in res:
                    self._cache[key] = res
                    self._evict()
            self.done.emit(res)

    def _evict(self):
        """Keeps the wanted image, the prefetch list and the most recent others in budget."""
        keep = {self._want, *self._prefetch}
        while len(self._cache) > 1 and self._cache_bytes() > self.budget:
            victim = next((k for k in self._cache if k not in keep), None)
            if victim is None:
                victim = next(k for k in self._cache if k != self._want)
            self._cache.pop(victim)
        others = [k for k in self._cache if k not in keep]
        for k in others[:-2]:               # at most two images besides the wanted ones
            self._cache.pop(k)

    def _load(self, key, gen):
        path, p, t = key
        r = self.pool.get(path)
        info = r.series(p)
        t = int(np.clip(t, 0, max(1, int(info.n_t or 1)) - 1))
        f = reduction(info.w, info.h, self.target, self.max_dim)
        C = min(info.n_ch, 8)
        Z = max(1, info.n_z)
        h, w = info.h // f, info.w // f
        groups = channel_groups(C)
        need = Z * h * w * sum(k for _, _, k in groups) * 2
        if not enough_memory(need * 1.3, reserve=0.8e9):
            raise MemoryError(f"not enough free memory for this stack in 3D ({need / 1e9:.1f} GB "
                              "needed) – choose a lower 3D quality")
        arrs = [np.zeros((Z, h, w, k), np.uint16) for _, _, k in groups]
        integer = np.dtype(info.dtype).kind in "ui" and np.dtype(info.dtype).itemsize <= 2
        tmp = None if integer else np.zeros((Z, C, h, w), np.float32)
        mip = None
        last = 0.0
        for z in range(Z):
            with self._lock:
                if gen != self._gen or (key != self._want and key not in self._prefetch):
                    return None                 # not needed any more
            pl = np.asarray(r.get_plane(p, z, t))[:C]
            red = reduce_planes(pl, f)
            if red.dtype != np.uint16 and integer:
                red = red.astype(np.uint16)
            mip = red.astype(np.float32) if mip is None else np.maximum(mip, red, out=mip)
            if integer:
                for a, (c0, n, _) in zip(arrs, groups):
                    a[z, :, :, :n] = np.moveaxis(red[c0:c0 + n], 0, -1)
            else:
                tmp[z] = red
            now = time.monotonic()
            if key == self._want and (now - last > 0.08 or z == Z - 1):
                last = now
                self.progress.emit(key, z + 1, Z)
        if integer:
            top = int(max(int(a.max()) for a in arrs)) if arrs else 1
            shift = max(0, 16 - max(1, top).bit_length())   # use all 16 bits of the texture
            for a in arrs:
                np.left_shift(a, shift, out=a)
            scale = float(2 ** shift)
        else:
            top = float(np.nanmax(tmp)) if tmp.size else 1.0
            scale = 65535.0 / top if top > 0 else 1.0
            for a, (c0, n, _) in zip(arrs, groups):
                a[..., :n] = np.clip(np.moveaxis(tmp[:, c0:c0 + n], 1, -1) * scale, 0, 65535)
            del tmp
        vx = info.px_um * f
        vy = (info.vy if info.vy else info.px_um) * f
        return {"key": key, "groups": arrs, "comps": [k for _, _, k in groups],
                "dims": (w, h, Z), "C": C, "scale": scale, "mip": mip,
                "names": list(info.names), "n_z": info.n_z, "n_t": max(1, int(info.n_t or 1)),
                "t": t, "shape": (info.h, info.w), "factor": f, "info": info,
                "vox": (float(vx), float(vy), float(info.z_um)), "bytes": int(need)}


# --------------------------------------------------------------------------
# GPU ray casting
# --------------------------------------------------------------------------
VERT = """
#version 120
void main() { gl_Position = gl_Vertex; }
"""

FRAG = """
#version 120
uniform sampler3D tex0;
uniform sampler3D tex1;
uniform int two;
uniform vec4 lo0;
uniform vec4 inv0;
uniform vec4 lo1;
uniform vec4 inv1;
uniform mat4 col0;
uniform mat4 col1;
uniform mat3 rot;
uniform vec2 halfwh;
uniform vec2 pan;
uniform vec2 vpsize;
uniform vec3 ext;
uniform vec3 dims;
uniform vec3 cmin;
uniform vec3 cmax;
uniform int mode;
uniform float density;
uniform float iso;
uniform float quality;
uniform int invert;
uniform vec3 bg;

vec4 n0(vec3 t) { return clamp((texture3D(tex0, t) - lo0) * inv0, 0.0, 1.0); }
vec4 n1(vec3 t) {
    if (two == 1) return clamp((texture3D(tex1, t) - lo1) * inv1, 0.0, 1.0);
    return vec4(0.0);
}
float vmax(vec4 a) { return max(max(a.x, a.y), max(a.z, a.w)); }
float strength(vec3 t) { return max(vmax(n0(t)), vmax(n1(t))); }
float total(vec3 t) { vec4 a = n0(t); vec4 b = n1(t); return dot(a, vec4(1.0)) + dot(b, vec4(1.0)); }
vec3 mixcol(vec4 a, vec4 b) { return (col0 * a).rgb + (col1 * b).rgb; }
float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }

vec3 screen(vec4 a, vec4 b) {
    vec3 k = vec3(1.0);
    for (int i = 0; i < 4; i++) {
        k *= vec3(1.0) - a[i] * col0[i].rgb;
        k *= vec3(1.0) - b[i] * col1[i].rgb;
    }
    return vec3(1.0) - k;
}
vec3 multiply(vec4 a, vec4 b) {
    vec3 k = vec3(1.0);
    for (int i = 0; i < 4; i++) {
        k *= vec3(1.0) - a[i] * (vec3(1.0) - col0[i].rgb);
        k *= vec3(1.0) - b[i] * (vec3(1.0) - col1[i].rgb);
    }
    return k;
}

void main() {
    vec2 ndc = (gl_FragCoord.xy / vpsize) * 2.0 - 1.0;
    vec3 o = rot * vec3(ndc * halfwh - pan, 4.0);
    vec3 d = rot * vec3(0.0, 0.0, -1.0);
    vec3 M = vec3(1.0 / ext.x, -1.0 / ext.y, 1.0 / ext.z);
    vec3 ot = o * M + 0.5;
    vec3 dt = d * M;
    vec3 dts = dt + vec3(1e-7) * (vec3(1.0) - abs(sign(dt)));
    vec3 t0 = (cmin - ot) / dts;
    vec3 t1 = (cmax - ot) / dts;
    vec3 tmn = min(t0, t1);
    vec3 tmx = max(t0, t1);
    float tn = max(max(tmn.x, tmn.y), max(tmn.z, 0.0));
    float tf = min(min(tmx.x, tmx.y), tmx.z);
    if (tf <= tn) { gl_FragColor = vec4(bg, 1.0); return; }
    vec3 a = ot + dt * tn;
    vec3 b = ot + dt * tf;
    float lenvox = length((b - a) * dims);
    int n = int(clamp(ceil(lenvox * quality), 2.0, 4000.0));
    vec3 stepv = (b - a) / float(n);
    float stepw = (tf - tn) / float(n);              // world length of one step (|d| = 1)
    vec3 p = a + stepv * hash(gl_FragCoord.xy);
    vec3 rgb = bg;
    if (mode == 0) {
        vec4 m0 = vec4(0.0);
        vec4 m1 = vec4(0.0);
        for (int i = 0; i < 4000; i++) {
            if (i >= n) break;
            m0 = max(m0, texture3D(tex0, p));
            if (two == 1) m1 = max(m1, texture3D(tex1, p));
            p += stepv;
        }
        vec4 a0 = clamp((m0 - lo0) * inv0, 0.0, 1.0);
        vec4 a1 = (two == 1) ? clamp((m1 - lo1) * inv1, 0.0, 1.0) : vec4(0.0);
        rgb = (invert == 1) ? multiply(a0, a1) : screen(a0, a1);
    } else if (mode == 1) {
        vec4 acc = vec4(0.0);
        for (int i = 0; i < 4000; i++) {
            if (i >= n) break;
            vec4 a0 = n0(p);
            vec4 a1 = n1(p);
            float s = max(vmax(a0), vmax(a1));
            if (s > 0.004) {
                float al = 1.0 - exp(-density * s * stepw);
                vec3 c = clamp(mixcol(a0, a1) / s, 0.0, 1.0);
                acc.rgb += (1.0 - acc.a) * al * c;
                acc.a += (1.0 - acc.a) * al;
                if (acc.a > 0.985) break;
            }
            p += stepv;
        }
        rgb = acc.rgb + (1.0 - acc.a) * bg;
    } else {
        bool hit = false;
        for (int i = 0; i < 4000; i++) {
            if (i >= n) break;
            if (strength(p) >= iso) { hit = true; break; }
            p += stepv;
        }
        if (hit) {
            vec3 lo = p - stepv;
            vec3 hi = p;
            for (int k = 0; k < 5; k++) {
                vec3 mid = 0.5 * (lo + hi);
                if (strength(mid) >= iso) hi = mid; else lo = mid;
            }
            p = hi;
            vec3 e = 1.0 / dims;
            vec3 g = vec3(total(p + vec3(e.x, 0.0, 0.0)) - total(p - vec3(e.x, 0.0, 0.0)),
                          total(p + vec3(0.0, e.y, 0.0)) - total(p - vec3(0.0, e.y, 0.0)),
                          total(p + vec3(0.0, 0.0, e.z)) - total(p - vec3(0.0, 0.0, e.z)));
            vec3 gw = g * M / e;
            vec3 N = length(gw) > 1e-6 ? -normalize(gw) : -d;
            vec3 L = normalize(-d + rot * vec3(-0.35, 0.45, 0.0));
            float diff = abs(dot(N, L));
            float spec = pow(max(dot(reflect(-L, N), -d), 0.0), 24.0) * 0.35;
            vec4 a0 = n0(p);
            vec4 a1 = n1(p);
            float s = max(max(vmax(a0), vmax(a1)), 1e-4);
            vec3 base = clamp(mixcol(a0, a1) / s, 0.0, 1.0);
            rgb = base * (0.22 + 0.78 * diff) + vec3(spec);
        }
    }
    gl_FragColor = vec4(clamp(rgb, 0.0, 1.0), 1.0);
}
"""


def make_volume_view():
    """VolumeView as a QOpenGLWidget (imported late: the module works without OpenGL)."""
    from PySide6.QtOpenGLWidgets import QOpenGLWidget
    from OpenGL import GL

    class _View(QOpenGLWidget):
        cameraChanged = Signal()
        failed = Signal(str)
        texturesChanged = Signal()

        def __init__(self, parent=None):
            super().__init__(parent)
            self.setFocusPolicy(Qt.StrongFocus)
            self.setMinimumSize(120, 120)
            self.setMouseTracking(False)
            self.prog = None
            self.error = ""
            self.gl_info = ""
            self.max_3d = 2048
            self.vram = None                # bytes (if the driver tells)
            self.budget = 6e8
            self.tex = OrderedDict()        # key -> {"ids", "comps", "dims", "bytes"}
            self.cur = None                 # key shown
            self.R = np.eye(3)
            self.zoom = 1.0
            self.pan = np.zeros(2)
            self.params = None              # set by the controller (see set_params)
            self._drag = None
            self._interactive = False
            self._iscale = 0.6              # render scale while moving (adapts)
            self._idle = QtCore.QTimer(self, singleShot=True, interval=160)
            self._idle.timeout.connect(self._end_interaction)
            self._rock_t0 = None
            self._rock = QtCore.QTimer(self, interval=33)
            self._rock.timeout.connect(self.update)
            self._fbo = None
            self._blit_ok = True
            self.last_ms = 0.0

        # ---- OpenGL setup
        def initializeGL(self):
            self.prog = None
            self.tex.clear()
            try:
                ctx = self.context()
                ctx.aboutToBeDestroyed.connect(self._context_gone)
            except Exception:
                pass
            try:
                ren = GL.glGetString(GL.GL_RENDERER)
                ver = GL.glGetString(GL.GL_VERSION)
                self.gl_info = "{} · OpenGL {}".format(
                    (ren or b"?").decode(errors="replace"),
                    (ver or b"?").decode(errors="replace").split(" ")[0])
                self.max_3d = int(GL.glGetIntegerv(GL.GL_MAX_3D_TEXTURE_SIZE)) or 2048
            except Exception:
                pass
            self.vram = self._query_vram()
            if self.vram:
                self.budget = float(np.clip(self.vram * 0.45, 2.5e8, 3e9))
            try:
                from OpenGL.GL import shaders
                vs = shaders.compileShader(VERT, GL.GL_VERTEX_SHADER)
                fs = shaders.compileShader(FRAG, GL.GL_FRAGMENT_SHADER)
                self.prog = shaders.compileProgram(vs, fs, validate=False)
                self._loc = {}
                self.error = ""
            except Exception as e:
                traceback.print_exc()
                self.prog = None
                self.error = ("The graphics card could not run the 3D shader (OpenGL 2.1 / "
                              f"GLSL 1.20 needed): {str(e).splitlines()[0][:300]}")
                self.failed.emit(self.error)
            self.texturesChanged.emit()

        def _query_vram(self):
            try:                                # NVIDIA: total memory in kB
                v = GL.glGetIntegerv(0x9048)
                v = int(np.ravel(v)[0])
                GL.glGetError()
                if v > 0:
                    return v * 1024.0
            except Exception:
                pass
            try:                                # AMD: free texture memory in kB
                v = GL.glGetIntegerv(0x87FC)
                v = int(np.ravel(v)[0])
                GL.glGetError()
                if v > 0:
                    return v * 1024.0
            except Exception:
                pass
            try:
                GL.glGetError()
            except Exception:
                pass
            return None

        def _context_gone(self):
            try:
                self.makeCurrent()
                for t in self.tex.values():
                    GL.glDeleteTextures([i for i in t["ids"]])
                self._fbo = None
                self.doneCurrent()
            except Exception:
                pass
            self.tex.clear()
            self.prog = None

        @property
        def ok(self):
            return self.prog is not None

        # ---- textures
        def has(self, key):
            return key in self.tex

        def tex_bytes(self):
            return sum(t["bytes"] for t in self.tex.values())

        def upload(self, res, keep=()):
            """Puts the packed arrays of res on the graphics card. Returns '' or an error."""
            key = res["key"]
            if key in self.tex:
                self.tex.move_to_end(key)
                return ""
            if res.get("groups") is None:
                return "data not in memory"
            if not self.isValid():
                return "OpenGL not ready"
            self.makeCurrent()
            try:
                if not self.ok:
                    return self.error or "OpenGL shader not available"
                self._evict(res["bytes"], keep=set(keep) | {self.cur})
                ids, comps = [], []
                for arr, k in zip(res["groups"], res["comps"]):
                    tid, kk = self._tex3d(arr, k)
                    if tid is None:
                        self._evict(10 ** 12, keep={self.cur})       # out of memory: room
                        tid, kk = self._tex3d(arr, k)
                    if tid is None:
                        if ids:
                            GL.glDeleteTextures(ids)
                        return ("the graphics card has not enough memory for this stack – "
                                "choose a lower 3D quality")
                    ids.append(tid)
                    comps.append(kk)
                self.tex[key] = {"ids": ids, "comps": comps, "dims": tuple(res["dims"]),
                                 "bytes": int(res["bytes"])}
                return ""
            finally:
                self.doneCurrent()
                self.texturesChanged.emit()

        def _tex3d(self, arr, k):
            w, h, z = arr.shape[2], arr.shape[1], arr.shape[0]
            fmts = {1: (GL.GL_R16, GL.GL_RED), 2: (GL.GL_RG16, GL.GL_RG),
                    4: (GL.GL_RGBA16, GL.GL_RGBA)}
            tid = GL.glGenTextures(1)
            GL.glBindTexture(GL.GL_TEXTURE_3D, tid)
            for pname, val in ((GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR),
                               (GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR),
                               (GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE),
                               (GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE),
                               (GL.GL_TEXTURE_WRAP_R, GL.GL_CLAMP_TO_EDGE)):
                GL.glTexParameteri(GL.GL_TEXTURE_3D, pname, val)
            GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
            while GL.glGetError() != GL.GL_NO_ERROR:
                pass
            for kk in (k, 4) if k != 4 else (4,):
                data = arr if kk == k else np.ascontiguousarray(
                    np.concatenate([arr, np.zeros(arr.shape[:3] + (4 - k,), np.uint16)], -1))
                internal, fmt = fmts[kk]
                try:
                    GL.glTexImage3D(GL.GL_TEXTURE_3D, 0, internal, w, h, z, 0, fmt,
                                    GL.GL_UNSIGNED_SHORT, np.ascontiguousarray(data))
                    err = GL.glGetError()
                except Exception:
                    err = -1
                if err == GL.GL_NO_ERROR:
                    GL.glBindTexture(GL.GL_TEXTURE_3D, 0)
                    return tid, kk
            GL.glBindTexture(GL.GL_TEXTURE_3D, 0)
            GL.glDeleteTextures([tid])
            return None, k

        def _evict(self, need, keep=()):
            while self.tex and self.tex_bytes() + need > self.budget:
                victim = next((k for k in self.tex if k not in keep), None)
                if victim is None:
                    break
                self.drop(victim, current=True)

        def drop(self, key, current=False):
            t = self.tex.pop(key, None)
            if t is None:
                return
            if not current:
                self.makeCurrent()
            try:
                GL.glDeleteTextures(list(t["ids"]))
            except Exception:
                pass
            if not current:
                self.doneCurrent()

        def drop_all(self):
            if not self.tex:
                return
            self.makeCurrent()
            for k in list(self.tex):
                self.drop(k, current=True)
            self.doneCurrent()
            self.texturesChanged.emit()

        # ---- state
        def show_key(self, key):
            self.cur = key
            if key in self.tex:
                self.tex.move_to_end(key)
            self.update()

        def clear(self):
            self.cur = None
            self.update()

        def set_params(self, params):
            self.params = params
            self.update()

        def set_rock(self, on):
            if on:
                self._rock_t0 = time.monotonic()
                self._rock.start()
            else:
                self._rock.stop()
                self._rock_t0 = None
                self.update()

        def camera(self):
            return {"R": [float(x) for x in self.R.ravel()], "zoom": float(self.zoom),
                    "pan": [float(x) for x in self.pan]}

        def set_camera(self, cam):
            R = (cam or {}).get("R")
            try:
                self.R = _orthonormal(np.asarray(R, np.float64).reshape(3, 3)) if R else np.eye(3)
            except Exception:
                self.R = np.eye(3)
            self.zoom = float(np.clip((cam or {}).get("zoom", 1.0) or 1.0, 0.05, 50))
            pan = (cam or {}).get("pan") or [0, 0]
            self.pan = np.asarray(pan[:2], np.float64) if len(pan) >= 2 else np.zeros(2)
            self.update()

        def reset_camera(self):
            self.set_camera({})
            self.cameraChanged.emit()

        def rotate(self, ax, ay):
            """Turns the volume about the screen axes (radians)."""
            self.R = _orthonormal(_rot_y(ax) @ _rot_x(ay) @ self.R)
            self._start_interaction()
            self.cameraChanged.emit()

        # ---- painting
        def _rot_now(self):
            if self._rock_t0 is None:
                return self.R
            a = math.radians(22.0) * math.sin((time.monotonic() - self._rock_t0) * 2 * math.pi
                                              / 2.6)
            return _rot_y(a) @ self.R

        def _half(self, W, H):
            hh = 0.78 / self.zoom
            return np.array([hh * W / max(H, 1), hh])

        def paintGL(self):
            p = self.params
            bg = (p or {}).get("bg", (0.0, 0.0, 0.0))
            GL.glClearColor(bg[0], bg[1], bg[2], 1.0)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
            if not self.ok or self.cur is None or self.cur not in self.tex or p is None:
                return
            dpr = self.devicePixelRatioF()
            W, H = max(1, int(round(self.width() * dpr))), max(1, int(round(self.height() * dpr)))
            moving = self._interactive or self._rock_t0 is not None
            scale = self._iscale if moving and W * H > 250000 else 1.0
            t0 = time.perf_counter()
            if scale < 0.999 and self._blit_ok:
                try:
                    self._paint_scaled(p, W, H, scale)
                except Exception:
                    traceback.print_exc()
                    self._blit_ok = False
                    GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self.defaultFramebufferObject())
                    self._paint_volume(p, W, H, 0.6 if moving else 1.0)
            else:
                self._paint_volume(p, W, H, 0.6 if moving and not self._blit_ok else 1.0)
            if p.get("box", True):
                self._paint_box(p, W, H)
            if moving:                          # adapt the resolution while moving
                GL.glFinish()
                ms = (time.perf_counter() - t0) * 1000
                self.last_ms = ms
                if ms > 40:
                    self._iscale = max(0.3, self._iscale * 0.85)
                elif ms < 18:
                    self._iscale = min(1.0, self._iscale * 1.1)

        def _paint_scaled(self, p, W, H, scale):
            from PySide6.QtOpenGL import QOpenGLFramebufferObject
            w, h = max(1, int(W * scale)), max(1, int(H * scale))
            if self._fbo is None or (self._fbo.width(), self._fbo.height()) != (w, h):
                self._fbo = QOpenGLFramebufferObject(w, h)
            self._fbo.bind()
            GL.glViewport(0, 0, w, h)
            bg = p.get("bg", (0, 0, 0))
            GL.glClearColor(bg[0], bg[1], bg[2], 1.0)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT)
            self._paint_volume(p, w, h, 1.0)
            GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, self._fbo.handle())
            GL.glBindFramebuffer(GL.GL_DRAW_FRAMEBUFFER, self.defaultFramebufferObject())
            GL.glBlitFramebuffer(0, 0, w, h, 0, 0, W, H, GL.GL_COLOR_BUFFER_BIT, GL.GL_LINEAR)
            GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self.defaultFramebufferObject())
            GL.glViewport(0, 0, W, H)

        def _u(self, name):
            loc = self._loc.get(name)
            if loc is None:
                loc = self._loc[name] = GL.glGetUniformLocation(self.prog, name)
            return loc

        def _paint_volume(self, p, W, H, quality_scale):
            t = self.tex[self.cur]
            GL.glDisable(GL.GL_DEPTH_TEST)
            GL.glDisable(GL.GL_BLEND)
            GL.glUseProgram(self.prog)
            for unit, name in ((0, "tex0"), (1, "tex1")):
                GL.glActiveTexture(GL.GL_TEXTURE0 + unit)
                ids = t["ids"]
                GL.glBindTexture(GL.GL_TEXTURE_3D, ids[min(unit, len(ids) - 1)])
                GL.glUniform1i(self._u(name), unit)
            GL.glActiveTexture(GL.GL_TEXTURE0)
            u = self._u
            GL.glUniform1i(u("two"), 1 if len(t["ids"]) > 1 else 0)
            for k in ("lo0", "inv0", "lo1", "inv1"):
                GL.glUniform4f(u(k), *[float(x) for x in p[k]])
            for k in ("col0", "col1"):
                GL.glUniformMatrix4fv(u(k), 1, GL.GL_FALSE,
                                      np.asarray(p[k], np.float32).ravel())   # columns
            rot = self._rot_now().T                 # eye -> world
            GL.glUniformMatrix3fv(u("rot"), 1, GL.GL_FALSE,
                                  np.asarray(rot, np.float32).T.ravel())  # column-major
            half = self._half(W, H)
            GL.glUniform2f(u("halfwh"), float(half[0]), float(half[1]))
            GL.glUniform2f(u("pan"), float(self.pan[0]), float(self.pan[1]))
            GL.glUniform2f(u("vpsize"), float(W), float(H))
            GL.glUniform3f(u("ext"), *[float(x) for x in p["ext"]])
            w, h, z = t["dims"]
            GL.glUniform3f(u("dims"), float(w), float(h), float(z))
            GL.glUniform3f(u("cmin"), *[float(x) for x in p["cmin"]])
            GL.glUniform3f(u("cmax"), *[float(x) for x in p["cmax"]])
            GL.glUniform1i(u("mode"), {"mip": 0, "volume": 1, "surface": 2}.get(p["mode"], 0))
            GL.glUniform1f(u("density"), float(p["density"]))
            GL.glUniform1f(u("iso"), float(p["iso"]))
            GL.glUniform1f(u("quality"), float(p.get("quality", 1.0)) * quality_scale)
            GL.glUniform1i(u("invert"), 1 if p.get("invert") else 0)
            GL.glUniform3f(u("bg"), *[float(x) for x in p["bg"]])
            GL.glBegin(GL.GL_QUADS)
            for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                GL.glVertex2f(x, y)
            GL.glEnd()
            GL.glUseProgram(0)
            GL.glBindTexture(GL.GL_TEXTURE_3D, 0)

        def _paint_box(self, p, W, H):
            """Outline of the stack (helps to see the orientation)."""
            try:
                GL.glUseProgram(0)
                GL.glMatrixMode(GL.GL_PROJECTION)
                GL.glLoadIdentity()
                half = self._half(W, H)
                GL.glOrtho(-half[0], half[0], -half[1], half[1], -10, 10)
                GL.glMatrixMode(GL.GL_MODELVIEW)
                m = np.eye(4)
                m[:3, :3] = self._rot_now()
                m[0, 3], m[1, 3] = self.pan
                GL.glLoadMatrixf(np.asarray(m, np.float32).T.ravel())
                GL.glEnable(GL.GL_BLEND)
                GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
                inv = bool(p.get("invert"))
                GL.glColor4f(*((0.25, 0.25, 0.3, 0.45) if inv else (0.75, 0.78, 0.85, 0.35)))
                GL.glLineWidth(1.0)
                e = np.asarray(p["ext"], np.float64) / 2
                zc = (np.asarray(p["cmin"][2]) - 0.5) * 2 * e[2], \
                    (np.asarray(p["cmax"][2]) - 0.5) * 2 * e[2]
                xs, ys = (-e[0], e[0]), (-e[1], e[1])
                GL.glBegin(GL.GL_LINES)
                for a in xs:
                    for b in ys:
                        GL.glVertex3f(a, b, zc[0])
                        GL.glVertex3f(a, b, zc[1])
                for a in xs:
                    for zz in zc:
                        GL.glVertex3f(a, ys[0], zz)
                        GL.glVertex3f(a, ys[1], zz)
                for b in ys:
                    for zz in zc:
                        GL.glVertex3f(xs[0], b, zz)
                        GL.glVertex3f(xs[1], b, zz)
                GL.glEnd()
                GL.glDisable(GL.GL_BLEND)
                GL.glMatrixMode(GL.GL_PROJECTION)
                GL.glLoadIdentity()
                GL.glMatrixMode(GL.GL_MODELVIEW)
                GL.glLoadIdentity()
            except Exception:
                pass

        # ---- mouse
        def _start_interaction(self):
            self._interactive = True
            self._idle.start()
            self.update()

        def _end_interaction(self):
            self._interactive = False
            self.update()

        def mousePressEvent(self, ev):
            self.setFocus()
            self._drag = (ev.position(), ev.button(), ev.modifiers())
            ev.accept()

        def mouseMoveEvent(self, ev):
            if self._drag is None:
                return
            pos0, btn, mods = self._drag
            d = ev.position() - pos0
            self._drag = (ev.position(), btn, mods)
            if btn == Qt.LeftButton and not (mods & Qt.ShiftModifier):
                self.rotate(math.radians(d.x() * 0.45), math.radians(d.y() * 0.45))
            else:
                half = self._half(self.width(), self.height())
                self.pan += np.array([d.x(), -d.y()]) * 2 * half[1] / max(self.height(), 1)
                self._start_interaction()
                self.cameraChanged.emit()

        def mouseReleaseEvent(self, ev):
            self._drag = None
            self._idle.start()

        def mouseDoubleClickEvent(self, ev):
            self.reset_camera()

        def wheelEvent(self, ev):
            steps = ev.angleDelta().y() / 120.0
            if not steps:
                return
            self.zoom = float(np.clip(self.zoom * (1.15 ** steps), 0.05, 50))
            self._start_interaction()
            self.cameraChanged.emit()
            ev.accept()

        def resizeGL(self, w, h):
            self._fbo = None

    return _View()


# --------------------------------------------------------------------------
# Controller part (owned by the ClassifyController)
# --------------------------------------------------------------------------
class Classify3D(QtCore.QObject):
    """The 3D view of the Classify mode. The ClassifyController calls it at a few points
    (show_current, redraw, step_z, toggle_mip, copy, snapshot, persistence)."""

    def __init__(self, ctl):
        super().__init__(ctl)
        self.ctl = ctl
        self.on = False
        self.s = dict(DEFAULTS)
        self.view = None                    # the OpenGL view (created when first switched on)
        self.loader = VolumeLoader(ctl.win.pool, workers=2)
        self.loader.done.connect(self._on_loaded)
        self.loader.progress.connect(self._on_progress)
        self._pending_upload = []
        self._upload_timer = QtCore.QTimer(self, singleShot=True, interval=40)
        self._upload_timer.timeout.connect(self._upload_next)
        self._save_timer = QtCore.QTimer(self, singleShot=True, interval=600)
        self._save_timer.timeout.connect(lambda: self.ctl.win._save())
        self._progress = None
        self._t_load = {}
        self._gl_error = ""

    # ---- persistence
    def to_dict(self):
        d = dict(self.s)
        d["on"] = bool(self.on)
        if self.view is not None:
            d.update(self.view.camera())
        return d

    def from_dict(self, d):
        d = dict(d or {})
        s = dict(DEFAULTS)
        for k in DEFAULTS:
            if k in d:
                s[k] = d[k]
        if s["mode"] not in dict(RENDER_MODES):
            s["mode"] = "mip"
        if s["quality"] not in dict(QUALITY_3D):
            s["quality"] = 512
        self.s = s
        if self.view is not None:
            self.view.set_camera(s)
            self.view.set_rock(bool(s["rock"]) and self.on)
        self.sync_widgets()
        want = bool(d.get("on", False))
        if want != self.on:
            self.set_on(want, quiet=True)

    # ---- settings panel
    def build_settings(self, rv, head):
        self.ck_on = QtWidgets.QCheckBox("3D view of every stack (D)")
        self.ck_on.setToolTip(
            "Every image as a 3D volume, rendered on the graphics card. Rotate with the "
            "left mouse button, move with the right one (or Shift + left), zoom with the "
            "wheel, double-click resets. The settings (contrast, colours, rendering, angle) "
            "stay for every following image; the next images are loaded in advance.")
        self.ck_on.toggled.connect(lambda v: self.set_on(v))
        b_reset = QtWidgets.QToolButton()
        b_reset.setText("Reset view")
        b_reset.setFocusPolicy(Qt.NoFocus)
        b_reset.setToolTip("Top view (like the 2D projection), whole stack (double-click "
                           "in the view does the same)")
        b_reset.clicked.connect(self.reset_view)
        head("3D view", b_reset)
        rv.addWidget(self.ck_on)
        self.box = QtWidgets.QWidget()
        g = QtWidgets.QGridLayout(self.box)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(3)
        g.addWidget(QtWidgets.QLabel("Rendering"), 0, 0)
        self.cb_mode = QtWidgets.QComboBox()
        for code, text in RENDER_MODES:
            self.cb_mode.addItem(text, code)
            self.cb_mode.setItemData(self.cb_mode.count() - 1, RENDER_TIPS[code], Qt.ToolTipRole)
        self.cb_mode.setToolTip("How the volume is drawn (M switches in the 3D view)")
        self.cb_mode.currentIndexChanged.connect(
            lambda i: self.set("mode", self.cb_mode.itemData(i)))
        g.addWidget(self.cb_mode, 0, 1, 1, 2)
        g.addWidget(QtWidgets.QLabel("Quality"), 1, 0)
        self.cb_q = QtWidgets.QComboBox()
        for code, text in QUALITY_3D:
            self.cb_q.addItem(text, code)
        self.cb_q.setToolTip(
            "Size of the volume on the graphics card (longer side in pixels). Higher = finer "
            "detail, but more memory and loading time. 512 is enough for most stacks; small "
            "objects in large fields may need more. Full resolution is capped by the graphics "
            "card's limit.")
        self.cb_q.currentIndexChanged.connect(lambda i: self.set_quality(self.cb_q.itemData(i)))
        g.addWidget(self.cb_q, 1, 1, 1, 2)

        def slider(row, text, lo, hi, tip, key, fmt):
            lab = QtWidgets.QLabel(text)
            sl = QtWidgets.QSlider(Qt.Horizontal)
            sl.setRange(0, 1000)
            sl.setFocusPolicy(Qt.NoFocus)
            sl.setToolTip(tip)
            val = QtWidgets.QLabel()
            val.setMinimumWidth(38)
            g.addWidget(lab, row, 0)
            g.addWidget(sl, row, 1)
            g.addWidget(val, row, 2)
            sl.valueChanged.connect(lambda v: self._on_slider(key, v))
            return {"slider": sl, "val": val, "lo": lo, "hi": hi, "fmt": fmt, "label": lab}

        self.sliders = {
            "density": slider(2, "Density", 0.05, 20.0, "Volume rendering: how opaque the "
                              "signal is (log scale)", "density", "{:.2g}"),
            "iso": slider(3, "Surface level", 0.02, 0.98, "Surface rendering: the surface lies "
                          "where a channel reaches this fraction of its display range "
                          "(Min → Max above)", "iso", "{:.0%}"),
            "zstretch": slider(4, "Z stretch", 0.25, 8.0, "Stretches the stack in Z (the "
                               "voxel size from the file is used; >1 helps with thin stacks, "
                               "<1 against the elongation of confocal images)", "zstretch",
                               "{:.2g}×")}
        self.ck_rock = QtWidgets.QCheckBox("Rock gently (see depth by motion)")
        self.ck_rock.setToolTip("The volume turns slowly back and forth – makes it much "
                                "easier to see what lies in front of what.")
        self.ck_rock.toggled.connect(lambda v: self.set("rock", bool(v)))
        g.addWidget(self.ck_rock, 5, 0, 1, 3)
        self.ck_box = QtWidgets.QCheckBox("Outline of the stack")
        self.ck_box.toggled.connect(lambda v: self.set("box", bool(v)))
        g.addWidget(self.ck_box, 6, 0, 1, 3)
        self.ck_keep = QtWidgets.QCheckBox("Keep the viewing angle for the next image")
        self.ck_keep.setToolTip("On: every image is shown from the angle you set. Off: every "
                                "image starts from the top view.")
        self.ck_keep.toggled.connect(lambda v: self.set("keep_view", bool(v)))
        g.addWidget(self.ck_keep, 7, 0, 1, 3)
        self.lbl_gpu = QtWidgets.QLabel()
        self.lbl_gpu.setObjectName("hint")
        self.lbl_gpu.setWordWrap(True)
        self.lbl_gpu.setTextInteractionFlags(Qt.TextSelectableByMouse)
        g.addWidget(self.lbl_gpu, 8, 0, 1, 3)
        g.setColumnStretch(1, 1)
        rv.addWidget(self.box)
        self.sync_widgets()

    def _slider_pos(self, key, v):
        d = self.sliders[key]
        lo, hi = d["lo"], d["hi"]
        if key in ("density", "zstretch"):
            return int(round(1000 * (math.log(v) - math.log(lo)) / (math.log(hi) - math.log(lo))))
        return int(round(1000 * (v - lo) / (hi - lo)))

    def _slider_val(self, key, pos):
        d = self.sliders[key]
        lo, hi = d["lo"], d["hi"]
        x = pos / 1000.0
        if key in ("density", "zstretch"):
            return float(math.exp(math.log(lo) + x * (math.log(hi) - math.log(lo))))
        return float(lo + x * (hi - lo))

    def _on_slider(self, key, pos):
        v = self._slider_val(key, pos)
        self.sliders[key]["val"].setText(self.sliders[key]["fmt"].format(v))
        self.set(key, v)

    def sync_widgets(self):
        if not hasattr(self, "ck_on"):
            return
        ws = [self.ck_on, self.cb_mode, self.cb_q, self.ck_rock, self.ck_box, self.ck_keep] + \
            [d["slider"] for d in self.sliders.values()]
        for w in ws:
            w.blockSignals(True)
        try:
            self.ck_on.setChecked(self.on)
            self.cb_mode.setCurrentIndex(max(0, self.cb_mode.findData(self.s["mode"])))
            self.cb_q.setCurrentIndex(max(0, self.cb_q.findData(self.s["quality"])))
            self.ck_rock.setChecked(bool(self.s["rock"]))
            self.ck_box.setChecked(bool(self.s["box"]))
            self.ck_keep.setChecked(bool(self.s.get("keep_view", True)))
            for key, d in self.sliders.items():
                v = float(self.s[key])
                d["slider"].setValue(self._slider_pos(key, v))
                d["val"].setText(d["fmt"].format(v))
        finally:
            for w in ws:
                w.blockSignals(False)
        mode = self.s["mode"]
        for key, d in self.sliders.items():
            en = key == "zstretch" or (key == "density" and mode == "volume") or \
                (key == "iso" and mode == "surface")
            for w in (d["slider"], d["val"], d["label"]):
                w.setEnabled(en)
        self.box.setEnabled(True)
        self._update_gpu_label()
        act = getattr(self.ctl.win, "A", {}).get("cls_3d")
        if act is not None and act.isChecked() != self.on:
            act.blockSignals(True)
            act.setChecked(self.on)
            act.blockSignals(False)

    def _update_gpu_label(self):
        if not hasattr(self, "lbl_gpu"):
            return
        v = self.view
        if self._gl_error:
            self.lbl_gpu.setText(f"<span style='color:#ff7b7b'>{self._gl_error}</span>")
            return
        if v is None or not v.gl_info:
            self.lbl_gpu.setText("Graphics card: shown when the 3D view is on.")
            return
        mem = f" · {v.vram / 1e9:.1f} GB" if v.vram and 2.5e8 < v.vram < 1e11 else ""
        n_gpu = len(v.tex)
        ready = ""
        if self.on and self.ctl.order:
            ahead = self._ahead_keys(3)
            r = sum(1 for k in ahead if v.has(k))
            ready = f"<br>Next images ready on the graphics card: {r}/{len(ahead)}" if ahead \
                else ""
        self.lbl_gpu.setText(f"Graphics card: {v.gl_info}{mem}<br>Volumes on the card: {n_gpu} "
                             f"({v.tex_bytes() / 1e6:.0f} MB){ready}")

    def set(self, key, value):
        self.s[key] = value
        if key == "mode":
            self.sync_widgets()
        if key == "rock" and self.view is not None:
            self.view.set_rock(bool(value) and self.on)
        self.redraw()
        self._save_timer.start()

    def set_quality(self, q):
        self.s["quality"] = int(q)
        self.sync_widgets()
        if self.view is not None:
            self.view.drop_all()
        self._pending_upload = []
        self.loader.configure(int(q), self._max_dim())
        self._save_timer.start()
        if self.on and self.ctl.order:
            self.ctl.data = None
            self.show_current()

    def _max_dim(self):
        return int(getattr(self.view, "max_3d", 2048) or 2048) if self.view is not None else 2048

    # ---- on / off
    def _ensure_view(self):
        if self.view is not None:
            return True
        try:
            self.view = make_volume_view()
        except Exception as e:
            traceback.print_exc()
            self._gl_error = f"3D not available: {e}"
            self._update_gpu_label()
            return False
        self.view.failed.connect(self._on_gl_failed)
        self.view.cameraChanged.connect(self._camera_changed)
        self.view.texturesChanged.connect(self._update_gpu_label)
        self.view.set_camera(self.s)
        self.ctl.view.set_3d_widget(self.view)
        return True

    def _on_gl_failed(self, msg):
        self._gl_error = msg
        self._update_gpu_label()
        self.ctl.win.status(msg, "err", 0)
        if self.on:
            QtCore.QTimer.singleShot(0, lambda: self.set_on(False))

    def set_on(self, on, quiet=False):
        on = bool(on)
        if on and not self._ensure_view():
            self.ctl.win.status(self._gl_error, "err", 0)
            on = False
        if on == self.on:
            self.sync_widgets()
            return
        self.on = on
        ctl = self.ctl
        ctl.view.show_3d(on)
        if self.view is not None:
            self.view.set_rock(on and bool(self.s["rock"]))
        if on:
            self._gl_error = ""
            self.loader.configure(int(self.s["quality"]), self._max_dim())
        else:
            self.loader.request(None, ())
            self.loader.clear(keep_wanted=False)
            self._pending_upload = []
            if self.view is not None:
                self.view.drop_all()            # free the graphics card memory for 2D
        self.sync_widgets()
        if hasattr(ctl.win, "cls_hint"):
            ctl.win.cls_hint()
        if not quiet:
            ctl.win._save()
            ctl.win.status("3D view: left mouse = rotate, right = move, wheel = zoom, "
                           "double-click = reset, M = rendering" if on else "2D view", "info",
                           6000)
        if ctl.win.mode == "classify" and ctl.order:
            ctl.data = None
            ctl.show_current()

    def toggle(self):
        self.set_on(not self.on)

    # ---- images
    def _key(self, path, p):
        return (str(path), int(p), int(self.ctl.t or 0))

    def _ahead_keys(self, n):
        ctl = self.ctl
        out, i = [], ctl.pos
        for _ in range(n):
            j = ctl._next_unlabeled(i + 1, wrap=False) if i + 1 < len(ctl.order) else None
            if j is None:
                break
            path, p = ctl.order[j].rsplit("|", 1)
            out.append(self._key(path, int(p)))
            i = j
        return out

    def show_current(self):
        ctl = self.ctl
        k = ctl.current_key()
        if k is None:
            return
        path, p = k.rsplit("|", 1)
        key = self._key(path, int(p))
        ahead = self._ahead_keys(2)
        prefetch = list(ahead)
        if ctl.pos > 0:                         # one back (Back / undo are common)
            pk, pp = ctl.order[ctl.pos - 1].rsplit("|", 1)
            prev = self._key(pk, int(pp))
            if prev not in prefetch:
                prefetch.append(prev)
        v = self.view
        if v is not None and not self.s.get("keep_view", True):
            v.set_camera({})
        meta = self.loader.meta(key)
        self._t_load[key] = time.monotonic()
        if v is not None and v.has(key) and meta is not None:
            self._show_loaded(meta)             # on the graphics card already: instant
            self.loader.request(key, [k2 for k2 in prefetch if not v.has(k2)])
        else:
            if v is not None:
                v.clear()
            self._progress = None
            self.loader.request(key, [k2 for k2 in prefetch if v is None or not v.has(k2)])
        self._update_gpu_label()

    def _on_progress(self, key, a, b):
        ctl = self.ctl
        k = ctl.current_key()
        if not self.on or k is None or tuple(key[:2]) != self._split(k):
            return
        self._progress = (a, b)
        ctl._update_head(loading=True)

    @staticmethod
    def _split(k):
        path, p = k.rsplit("|", 1)
        return (path, int(p))

    def loading_text(self):
        if self._progress:
            a, b = self._progress
            return f"loading 3D … plane {a}/{b}"
        return "loading 3D …"

    def _on_loaded(self, res):
        if not self.on:
            return
        ctl = self.ctl
        k = ctl.current_key()
        key = tuple(res.get("key", ()))
        cur = self._key(*self._split(k)) if k is not None else None
        if "error" in res:
            if key == cur:
                ctl._show_message(f"Could not show this image in 3D: {res['error']}")
            else:
                self.loader.forget(key)
            return
        if key == cur:
            self._show_loaded(res)
        else:
            self._pending_upload.append(key)    # next images: to the graphics card meanwhile
            self._upload_timer.start()

    def _show_loaded(self, res):
        ctl = self.ctl
        v = self.view
        key = tuple(res["key"])
        if v is None:
            return
        if not v.has(key):
            err = v.upload(res, keep=self._ahead_keys(2))
            if err:
                if res.get("groups") is None:   # was released: read it again
                    self.loader.forget(key)
                    self.loader.request(key, self._ahead_keys(2))
                    return
                ctl._show_message(f"3D view: {err}")
                return
            self.loader.release(key)
        self._progress = None
        data = {"key": key, "mip": res["mip"], "mip_full": None, "planes": None,
                "factor": res["factor"], "shape": res["shape"], "n_z": res["n_z"],
                "names": res["names"], "n_t": res["n_t"], "t": res["t"], "info": res["info"],
                "vol3d": res}
        ctl.view.msg.setVisible(False)
        ctl.data = data
        ctl.t = int(res.get("t", 0))
        if ctl.z is None:
            ctl.z = res["n_z"] // 2
        ctl.z = min(ctl.z, res["n_z"] - 1)
        if len(ctl.chans) != res["mip"].shape[0] and res["C"] == len(res["names"]):
            ctl.init_channels(res["names"])
        ctl.image_colors(res.get("info"))
        if ctl.auto_contrast or len(ctl.rng) < len(ctl.chans):
            ctl._apply_auto()
        v.show_key(key)
        ctl._sync_t()
        self.redraw()
        self._pending_upload = [k2 for k2 in self._ahead_keys(3) if not v.has(k2)]
        self._upload_timer.start()
        t0 = self._t_load.pop(key, None)
        if t0 is not None:
            self.last_switch_ms = (time.monotonic() - t0) * 1000

    def _upload_next(self):
        """Uploads one prefetched volume to the graphics card (one per timer tick, so the
        program stays responsive)."""
        v = self.view
        if not self.on or v is None or not v.isVisible():
            return
        while self._pending_upload:
            key = self._pending_upload.pop(0)
            if v.has(key):
                continue
            res = self.loader.cached(key)
            if res is None or res.get("groups") is None:
                continue
            cur = self.ctl.current_key()
            keep = [self._key(*self._split(cur))] if cur else []
            err = v.upload(res, keep=keep + self._ahead_keys(2))
            if not err:
                self.loader.release(key)
            break
        if self._pending_upload:
            self._upload_timer.start()
        self._update_gpu_label()

    # ---- parameters for the shader
    def params(self):
        ctl = self.ctl
        d = ctl.data
        res = (d or {}).get("vol3d")
        if res is None or not ctl._consistent():
            return None
        C = res["C"]
        scale = float(res["scale"])
        inv_mode = ctl.view_mode in ("gray_inv", "color_inv")
        lo = np.full(8, HIDDEN_LO)
        inv = np.zeros(8)
        cols = np.zeros((8, 4))
        for c in range(min(C, 8)):
            ch = ctl.chans[c] if c < len(ctl.chans) else {}
            if not ch.get("show") or ch.get("plane"):
                continue                        # brightfield / hidden: not in the volume
            r = ctl.rng.get(c)
            if not r:
                continue
            a, b = float(r[0]) * scale / 65535.0, float(r[1]) * scale / 65535.0
            lo[c] = a
            inv[c] = 1.0 / max(b - a, 1e-7)
            col = np.asarray(COLOR_CYCLE[int(ch.get("color", 0)) % len(COLOR_CYCLE)][1],
                             np.float64)
            if inv_mode and self.s["mode"] != "surface" and col.min() >= 0.99:
                col = np.zeros(3)               # gray on white: black ink
            cols[c, :3] = col
        # map the channels onto the textures (4 per texture; fewer components: unused)
        groups = channel_groups(C)
        lo0, inv0 = np.full(4, HIDDEN_LO), np.zeros(4)
        lo1, inv1 = np.full(4, HIDDEN_LO), np.zeros(4)
        col0, col1 = np.zeros((4, 4)), np.zeros((4, 4))
        for gi, (c0, n, _) in enumerate(groups):
            L, I, Cm = (lo0, inv0, col0) if gi == 0 else (lo1, inv1, col1)
            L[:n], I[:n] = lo[c0:c0 + n], inv[c0:c0 + n]
            Cm[:n] = cols[c0:c0 + n]
        w, h, z = res["dims"]
        vx, vy, vz = res["vox"]
        ext = np.array([w * vx, h * vy, max(z, 1) * vz * float(self.s["zstretch"])], np.float64)
        ext /= max(ext.max(), 1e-9)
        ext = np.maximum(ext, 1e-3)
        z0, z1 = ctl._cur_zrange()
        n_z = max(1, res["n_z"])
        cmin = (0.0, 0.0, z0 / n_z)
        cmax = (1.0, 1.0, (z1 + 1) / n_z)
        bg = (1.0, 1.0, 1.0) if inv_mode and self.s["mode"] != "surface" else (0.0, 0.0, 0.0)
        return {"lo0": lo0, "inv0": inv0, "lo1": lo1, "inv1": inv1,
                "col0": col0, "col1": col1,            # rows = channels -> column-major ok
                "ext": ext, "cmin": cmin, "cmax": cmax, "mode": self.s["mode"],
                "density": float(self.s["density"]) * 12.0, "iso": float(self.s["iso"]),
                "quality": 1.0 if self.s["mode"] != "surface" else 1.5,
                "invert": inv_mode and self.s["mode"] == "mip", "bg": bg,
                "box": bool(self.s["box"])}

    def redraw(self):
        if not self.on or self.view is None:
            return
        p = self.params()
        if p is not None:
            self.view.set_params(p)
        self.ctl._update_head()

    # ---- keys and actions
    def tilt(self, d):
        """Up / Down in the 3D view: tilt by 15 degrees."""
        if self.view is not None:
            self.view.rotate(0.0, math.radians(15.0 * d))

    def cycle_mode(self):
        codes = [c for c, _ in RENDER_MODES]
        self.cb_mode.setCurrentIndex((codes.index(self.s["mode"]) + 1) % len(codes))
        self.ctl.win.status(f"3D rendering: {dict(RENDER_MODES)[self.s['mode']]}", "info", 3000)

    def reset_view(self):
        if self.view is not None:
            self.view.reset_camera()

    def _camera_changed(self):
        self.s.update(self.view.camera())
        self._save_timer.start()

    def copy(self):
        if self.view is None or self.ctl.data is None:
            self.ctl.win.status("Open an image first", "warn")
            return
        img = self.view.grabFramebuffer()
        QtWidgets.QApplication.clipboard().setImage(img)
        try:
            self.ctl.win._copied("3D view", img, False)
        except Exception:
            self.ctl.win.status("3D view copied to the clipboard", "ok", 3000)

    def snapshot(self):
        cam = self.view.camera() if self.view is not None else {}
        return {"mode": self.s["mode"], "quality": self.s["quality"],
                "zstretch": float(self.s["zstretch"]), **cam}

    def free_memory(self):
        self.loader.clear(keep_wanted=True)
        self._pending_upload = []
