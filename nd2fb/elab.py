"""eLabFTW: creates and updates the experiment of a lab book entry (REST API v2).

* Settings: the address of the eLabFTW instance and a personal API key (eLabFTW: user panel ›
  API keys, "read/write"). The key is stored encrypted for the Windows user (DPAPI).
* Sending: the first time, an experiment is created; afterwards the same experiment is
  updated. Only the DOMA part of the main text (between two grey marks) is replaced –
  anything written above or below it in eLabFTW stays.
* Pictures (plates, graphs) are uploaded as attachments and shown in the text; result files
  (QC report, Excel, CSV …) are attached. Unchanged files are not uploaded again.

Only the standard library is used (urllib), so nothing extra has to be installed."""

import base64
import hashlib
import json
import mimetypes
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

BEGIN = "▼ DOMA lab book entry"
END = "▲ End of the DOMA part"
IMG_TOKEN = "doma-img:"          # placeholder src until the picture is uploaded
MAX_FILE = 100e6                  # bigger files are not attached


class ElabError(Exception):
    pass


# ---------------------------------------------------------------- key storage (Windows DPAPI)
def _dpapi(data, protect):
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    src = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    dst = BLOB()
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    # (data in, description, entropy, reserved, prompt, CRYPTPROTECT_UI_FORBIDDEN, data out)
    ok = fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(dst))
    if not ok:
        raise OSError("DPAPI failed")
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(dst.pbData)


def encrypt_key(key):
    if not key:
        return ""
    if sys.platform == "win32":
        try:
            return "dpapi:" + base64.b64encode(_dpapi(key.encode(), True)).decode()
        except Exception:
            pass
    return "b64:" + base64.b64encode(key.encode()).decode()


def decrypt_key(stored):
    stored = stored or ""
    try:
        if stored.startswith("dpapi:"):
            return _dpapi(base64.b64decode(stored[6:]), False).decode()
        if stored.startswith("b64:"):
            return base64.b64decode(stored[4:]).decode()
    except Exception:
        return ""
    return ""


def load_settings():
    from PySide6 import QtCore
    st = QtCore.QSettings()
    return {"url": st.value("elab/url", "") or "",
            "key": decrypt_key(st.value("elab/key", "") or ""),
            "verify": str(st.value("elab/verify", "true")).lower() in ("true", "1"),
            "attach": str(st.value("elab/attach", "true")).lower() in ("true", "1")}


def save_settings(url, key, verify=True, attach=True):
    from PySide6 import QtCore
    st = QtCore.QSettings()
    st.setValue("elab/url", url.strip())
    st.setValue("elab/key", encrypt_key(key.strip()))
    st.setValue("elab/verify", "true" if verify else "false")
    st.setValue("elab/attach", "true" if attach else "false")


def has_settings():
    """Address and key are set (without decrypting the key)."""
    from PySide6 import QtCore
    st = QtCore.QSettings()
    return bool(st.value("elab/url", "") and st.value("elab/key", ""))


def configured(s=None):
    s = s or load_settings()
    return bool(s.get("url") and s.get("key"))


# ---------------------------------------------------------------- client
def site_url(url):
    """https://elab.uni.de/ (also accepts …/api/v2 or a copied experiment link)."""
    url = (url or "").strip()
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    p = urllib.parse.urlsplit(url)
    path = p.path
    for cut in ("/api/v2", "/experiments.php", "/database.php", "/login.php", "/index.php"):
        if cut in path:
            path = path[:path.index(cut)]
    path = path.rstrip("/") + "/"
    return urllib.parse.urlunsplit((p.scheme, p.netloc, path, "", ""))


class Client:
    def __init__(self, url, key, verify=True, timeout=60):
        self.site = site_url(url)
        self.api = self.site + "api/v2/"
        self.key = key.strip()
        self.timeout = timeout
        self.ctx = ssl.create_default_context()
        if not verify:
            self.ctx.check_hostname = False
            self.ctx.verify_mode = ssl.CERT_NONE

    def experiment_url(self, eid):
        return f"{self.site}experiments.php?mode=view&id={eid}"

    def _request(self, method, path, body=None, ctype=None):
        url = path if path.startswith("http") else self.api + path.lstrip("/")
        headers = {"Authorization": self.key, "Accept": "application/json",
                   "User-Agent": "DOMA"}
        data = None
        if body is not None:
            if ctype is None:
                data = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            else:
                data = body
                headers["Content-Type"] = ctype
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self.ctx) as r:
                raw = r.read()
                loc = r.headers.get("Location", "")
                return r.status, loc, raw
        except urllib.error.HTTPError as e:
            raw = e.read()
            msg = ""
            try:
                j = json.loads(raw.decode("utf-8", "replace"))
                msg = j.get("description") or j.get("message") or ""
            except Exception:
                msg = raw.decode("utf-8", "replace")[:300]
            if e.code == 401:
                msg = "The API key was not accepted (401). " + msg
            raise ElabError(f"eLabFTW: {e.code} {e.reason}. {msg}".strip()) from None
        except urllib.error.URLError as e:
            reason = e.reason
            if isinstance(reason, ssl.SSLCertVerificationError):
                raise ElabError("The certificate of the eLabFTW server could not be verified. "
                                "If your institute uses its own certificates, switch off "
                                "'Check the certificate' in the eLabFTW settings.") from None
            raise ElabError(f"eLabFTW cannot be reached ({reason}). Check the address and "
                            "the network / VPN.") from None
        except (TimeoutError, OSError) as e:
            raise ElabError(f"eLabFTW did not answer ({e}).") from None

    def get(self, path):
        _s, _l, raw = self._request("GET", path)
        return json.loads(raw.decode("utf-8")) if raw else None

    def post(self, path, body):
        _s, loc, raw = self._request("POST", path, body)
        return loc, raw

    def patch(self, path, body):
        _s, _l, raw = self._request("PATCH", path, body)
        return json.loads(raw.decode("utf-8")) if raw else None

    def delete(self, path):
        self._request("DELETE", path)

    @staticmethod
    def _id_from(loc):
        m = re.search(r"/(\d+)/?$", loc or "")
        if not m:
            raise ElabError(f"eLabFTW did not return the new id ({loc!r}).")
        return int(m.group(1))

    # -------------------------------------------------------------- API
    def me(self):
        return self.get("users/me")

    def info(self):
        return self.get("info")

    def create_experiment(self, title):
        loc, _ = self.post("experiments", {"title": title, "content_type": 1})
        return self._id_from(loc)

    def experiment(self, eid):
        return self.get(f"experiments/{int(eid)}")

    def update_experiment(self, eid, **fields):
        return self.patch(f"experiments/{int(eid)}", fields)

    def upload(self, eid, name, data, comment=""):
        """Attachment → its upload record (id, long_name, storage …)."""
        bnd = "----DOMA" + uuid.uuid4().hex
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        safe = name.replace('"', "_")
        parts = [f"--{bnd}\r\nContent-Disposition: form-data; name=\"file\"; "
                 f"filename=\"{safe}\"\r\nContent-Type: {ctype}\r\n\r\n".encode("utf-8"), data,
                 b"\r\n"]
        if comment:
            parts += [f"--{bnd}\r\nContent-Disposition: form-data; name=\"comment\"\r\n\r\n"
                      f"{comment}\r\n".encode("utf-8")]
        parts.append(f"--{bnd}--\r\n".encode())
        _s, loc, _raw = self._request("POST", f"experiments/{int(eid)}/uploads", b"".join(parts),
                                      f"multipart/form-data; boundary={bnd}")
        sub = self._id_from(loc)
        return self.get(f"experiments/{int(eid)}/uploads/{sub}")

    def delete_upload(self, eid, sub):
        self.delete(f"experiments/{int(eid)}/uploads/{int(sub)}")

    @staticmethod
    def upload_src(up):
        return f"app/download.php?f={up['long_name']}&storage={up.get('storage', 1)}"


# ---------------------------------------------------------------- body
def doma_block(html_body, when=None):
    when = when or datetime.now().strftime("%Y-%m-%d %H:%M")
    return (f'<p style="color: #8a8f98;"><em>{BEGIN} · sent {when} · DOMA replaces this part '
            f'when the entry is sent again – write your own text above or below it.</em></p>\n'
            f'{html_body}\n<p style="color: #8a8f98;"><em>{END}</em></p>')


def merge_body(old, block):
    """Replaces the DOMA part of an existing main text; keeps the rest."""
    old = old or ""
    i = old.find(BEGIN)
    j = old.find(END, i + 1) if i >= 0 else -1
    if i >= 0 and j >= 0:
        a = old.rfind("<p", 0, i)
        a = a if a >= 0 else i
        b = old.find("</p>", j)
        b = b + 4 if b >= 0 else j + len(END)
        return old[:a] + block + old[b:]
    if not old.strip():
        return block
    return block + "\n" + old          # marks were removed in eLabFTW: keep the old text below


class Collector:
    """Gives the HTML builder placeholder image sources and keeps the PNG data."""

    def __init__(self):
        self.images = {}            # token -> (name, png bytes)

    def __call__(self, png, name, width):
        h = hashlib.sha1(png).hexdigest()[:16]
        tok = IMG_TOKEN + h
        self.images[tok] = (name, png)
        alt = re.sub(r'[<>"&]', "", name)
        return f'<p><img src="{tok}" width="{width}" alt="{alt}"></p>'


def sync(client, state, title, body_html, images, files, date=None, log=print, attach=True):
    """Creates or updates the experiment. state = plan.elab (dict, updated and returned).

    images: {token: (name, png)}; files: [paths] to attach.
    Returns the new state {"id", "url", "site", "synced", "images", "files"}."""
    state = dict(state or {})
    site = client.site
    if state.get("site") and state.get("site") != site:
        state = {}                   # another eLabFTW instance: a new experiment there
    eid = state.get("id")
    old_body = ""
    if eid:
        try:
            exp = client.experiment(eid)
            old_body = exp.get("body") or ""
        except ElabError as e:
            if "404" in str(e) or "403" in str(e):
                log(f"Experiment {eid} is not available any more – creating a new one.")
                eid, state = None, {}
            else:
                raise
    if not eid:
        log("Creating the experiment …")
        eid = client.create_experiment(title)
        state = {"id": eid}
    imgs_done = dict(state.get("images") or {})        # sha -> {"sub", "src"}
    used = set()
    body = body_html
    for tok, (name, png) in images.items():
        sha = tok[len(IMG_TOKEN):]
        used.add(sha)
        if sha not in imgs_done:
            log(f"Uploading picture {name} …")
            fname = re.sub(r"[^\w.\- ]", "_", name)[:60] or "picture"
            up = client.upload(eid, f"{fname}.png", png, "Picture of the DOMA lab book entry")
            imgs_done[sha] = {"sub": up["id"], "src": client.upload_src(up)}
        body = body.replace(tok, imgs_done[sha]["src"])
    stale = [s for s in imgs_done if s not in used]
    files_done = dict(state.get("files") or {})          # key -> sub
    if attach:
        for f in files:
            p = Path(f)
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_size > MAX_FILE or not p.is_file():
                continue
            key = f"{p.name}|{st.st_size}|{int(st.st_mtime)}"
            if key in files_done:
                continue
            log(f"Attaching {p.name} …")
            up = client.upload(eid, p.name, p.read_bytes(), "Result file from DOMA")
            files_done[key] = up["id"]
    new_body = merge_body(old_body, doma_block(body))
    fields = {"title": title, "body": new_body}
    if date and re.match(r"^\d{4}-\d{2}-\d{2}$", str(date)):
        fields["date"] = str(date)
    log("Writing the main text …")
    try:
        client.update_experiment(eid, **fields)
    except ElabError:
        if "date" not in fields:
            raise
        fields.pop("date")
        client.update_experiment(eid, **fields)
    for s in stale:                    # pictures of an older version (no longer in the text)
        try:
            client.delete_upload(eid, imgs_done[s]["sub"])
        except ElabError:
            pass
        imgs_done.pop(s, None)
    state.update(id=eid, site=site, url=client.experiment_url(eid),
                 synced=datetime.now().isoformat(timespec="seconds"),
                 images=imgs_done, files=files_done)
    return state
