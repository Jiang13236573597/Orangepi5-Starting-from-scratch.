#!/usr/bin/env python3
"""Orange Pi 5 (RK3588S) OTA web updater.

Serves a small web page + REST API on :10005 to upload a *signed* RAUC bundle
(.raucb) and trigger an A/B firmware upgrade. RAUC verifies the bundle signature
against /etc/rauc/keyring.pem, so only bundles signed with the project CA install.

Endpoints:
  GET  /            -> redirect to /update
  GET  /update      -> HTML upload page (shows current `rauc status`)
  POST /update      -> multipart 'bundle', runs `rauc install`, HTML result
  GET  /api/status  -> JSON: rauc status
  POST /api/update  -> multipart 'bundle', runs `rauc install`, JSON result
  GET  /health      -> {"status":"ok"}
"""
import os
import subprocess
import tempfile

from flask import Flask, request, redirect, jsonify

PORT = 10005
MAX_MB = 512  # upload cap (a bundle is ~200 MB)

# Store uploads on the big /data partition when available; fall back to temp.
UPLOAD_DIR = "/data/ota"
try:
    os.makedirs(UPLOAD_DIR, exist_ok=True)
except OSError:
    UPLOAD_DIR = tempfile.gettempdir()

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_MB * 1024 * 1024

PAGE = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Orange Pi 5 OTA</title>
<style>
 body{font-family:-apple-system,system-ui,sans-serif;max-width:680px;margin:32px auto;padding:0 16px;color:#222}
 h2{margin:0 0 4px} .muted{color:#888;font-size:13px}
 .box{border:1px solid #ddd;border-radius:10px;padding:16px;margin:14px 0}
 pre{background:#f6f6f6;padding:12px;border-radius:8px;overflow:auto;font-size:12px;max-height:320px}
 button{padding:9px 18px;font-size:15px;border:0;border-radius:8px;background:#0a7;color:#fff;cursor:pointer}
 input[type=file]{margin:8px 0}
</style></head><body>
<h2>Orange Pi 5 &middot; A/B 固件升级</h2>
<div class="muted">上传签名的 RAUC 升级包（<code>.raucb</code>），写入另一个槽，重启生效。</div>
<div class="box"><b>当前状态</b>__STATUS__</div>
<div class="box">
  <form method="post" action="/update" enctype="multipart/form-data">
    <input type="file" name="bundle" accept=".raucb" required><br>
    <button type="submit">上传并升级</button>
  </form>
</div>
__RESULT__
</body></html>"""


def _esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _render(result_html=""):
    return (PAGE.replace("__STATUS__", "<pre>%s</pre>" % _esc(rauc_status()))
                .replace("__RESULT__", result_html))


def _run(cmd, timeout):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return 127, "command not found: %s" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "timeout: %s" % " ".join(cmd)
    except Exception as e:  # noqa: BLE001
        return 1, "error: %s" % e


def rauc_status():
    _, out = _run(["rauc", "status"], 20)
    return out.strip() or "(rauc unavailable)"


def _install(fileobj):
    """Save the upload, run `rauc install`, return (ok, message)."""
    if fileobj is None or fileobj.filename == "":
        return False, "no file provided (form field 'bundle')"
    if not fileobj.filename.endswith(".raucb"):
        return False, "file must be a .raucb bundle"
    path = os.path.join(UPLOAD_DIR, "upload.raucb")
    try:
        fileobj.save(path)
        size = os.path.getsize(path)
        rc, out = _run(["rauc", "install", path], 1800)
        head = "received %s (%d bytes)\nrauc install exit=%d\n\n" % (
            fileobj.filename, size, rc)
        return rc == 0, head + out
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


@app.get("/")
def index():
    return redirect("/update")


@app.get("/update")
def update_form():
    return _render()


@app.post("/update")
def update_do():
    ok, msg = _install(request.files.get("bundle"))
    color = "#0a7" if ok else "#d33"
    label = "\u2714 升级成功，请重启：sudo reboot" if ok else "\u2717 升级失败"
    result = ('<div class="box"><b style="color:%s">%s</b><pre>%s</pre></div>'
              % (color, label, _esc(msg)))
    return _render(result), (200 if ok else 500)


@app.get("/api/status")
def api_status():
    return jsonify(status=rauc_status())


@app.post("/api/update")
def api_update():
    ok, msg = _install(request.files.get("bundle"))
    return jsonify(ok=ok, output=msg), (200 if ok else 500)


@app.get("/health")
def health():
    return jsonify(status="ok")


if __name__ == "__main__":
    try:
        from waitress import serve
        serve(app, host="0.0.0.0", port=PORT, threads=4)
    except ImportError:
        app.run(host="0.0.0.0", port=PORT)
