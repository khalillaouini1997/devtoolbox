#!/usr/bin/env python3
"""Exhaustive smoke test: runs EVERY tool with its bundled sample input
(and sensible options) and reports pass/error/crash per tool.

Run:  python3 test_all_tools.py
Exit code 0 only if no crashes and no unexpected errors.
"""
import base64
import json
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from devtoolbox.engine import ToolError
from devtoolbox.tools import TOOLS, tool_by_id, CATEGORIES
from devtoolbox import tools as T

# options needed for tools whose defaults require a value
OVERRIDES = {
    "encryption": {"password": "test123"},
    "json-diff": {"other_json": '{"a": 2}'},
    "eta-calculator": {"remaining": "100", "rate": "10"},
    "percentage-calculator": {"x": "10", "y": "200"},
}

results = []  # (tool_id, status, detail)


def record(tid, status, detail=""):
    results.append((tid, status, detail))


def run_text_tool(tool):
    sample = tool.sample or ""
    if tool.id == "base64-file-encode":
        sample = base64.b64encode(b"hello-bytes").decode()
    opts = tool.defaults()
    opts.update(OVERRIDES.get(tool.id, {}))
    try:
        out = tool.func(sample, opts)
    except ToolError as e:
        record(tool.id, "ERROR", str(e)[:120])
        return
    except Exception as e:  # crash = bug
        record(tool.id, "CRASH", f"{type(e).__name__}: {e}")
        return
    if not isinstance(out, str):
        record(tool.id, "CRASH", f"returned {type(out).__name__}, expected str")
        return
    if tool.id == "base64-file-decode":
        record(tool.id, "PASS", "note output (bytes handled by GUI save)")
    elif out.strip():
        record(tool.id, "PASS", f"{len(out)} chars")
    else:
        record(tool.id, "ERROR", "empty output")


for tool in TOOLS:
    if tool.kind == "text":
        run_text_tool(tool)
    elif tool.kind == "viewer":
        fmt = tool.id.split("-")[0]
        try:
            from devtoolbox import engine
            data = engine.parse_format(fmt, tool.sample or "")
            record(tool.id, "PASS", f"parsed -> {type(data).__name__}")
        except Exception as e:
            record(tool.id, "CRASH", str(e)[:120])
    elif tool.kind == "diff":
        out = T.diff_texts("a\nb\nc", "a\nB\nc\nd")
        record(tool.id, "PASS" if "-b" in out and "+B" in out else "ERROR", "unified diff")
    elif tool.kind == "regex":
        out = T.regex_test(r"(\w+)@(\w+)", "", "john@example.com and a@b.org")
        record(tool.id, "PASS" if out.startswith("2 match") else "ERROR", out.splitlines()[0] if out else "")
    elif tool.kind == "clock":
        from zoneinfo import ZoneInfo
        from datetime import datetime
        failed = []
        for z in T.ZONE_NAMES:
            try:
                datetime.now(ZoneInfo(z))
            except Exception as e:
                failed.append(f"{z}: {e}")
        if failed:
            record(tool.id, "ERROR", "; ".join(failed)[:160])
        else:
            record(tool.id, "PASS", f"{len(T.ZONE_NAMES)} zones")
    elif tool.kind == "qrgen":
        with tempfile.TemporaryDirectory() as td:
            png = str(Path(td) / "q.png")
            payload_ok = all(T.qr_payload(k, "https://example.com" if k == "url" else "content") for k in
                             ("text", "url", "email", "phone", "sms", "wifi", "geo"))
            T.qr_save_png("hello-qr", png)
            ok = payload_ok and Path(png).stat().st_size > 0
            record(tool.id, "PASS" if ok else "ERROR", "payload types + PNG written")
    elif tool.kind == "qrread":
        with tempfile.TemporaryDirectory() as td:
            png = str(Path(td) / "q.png")
            T.qr_save_png("hello-qr", png)
            out = T.qr_read_file(png)
            record(tool.id, "PASS" if "hello-qr" in out else "ERROR", "decoded generated QR")
    elif tool.kind == "rest":
        record(tool.id, "SKIP", "covered by local-server check below")
    elif tool.kind in ("preview_html", "preview_md"):
        html = tool.sample if tool.kind == "preview_html" else T.md_to_html(tool.sample or "")
        record(tool.id, "PASS" if "<" in html else "ERROR", "html produced")
    elif tool.kind == "pdfcheck":
        try:
            out = T.pdf_signature_report(b"%PDF-1.4\n%%EOF")
            record(tool.id, "PASS" if "No signatures" in out else "ERROR", "unsigned PDF report")
        except Exception as e:
            record(tool.id, "CRASH", str(e)[:120])
    elif tool.kind in ("deviceinfo", "keycode", "camera", "emoji", "wysiwyg", "stopwatch"):
        record(tool.id, "SKIP", "GUI panel (browser/Tk widgets; smoke-tested separately)")
    else:
        record(tool.id, "ERROR", f"unknown kind {tool.kind}")


# encryption round trip (all algorithms)
enc_tool = tool_by_id("encryption")
for algo in ("aes", "chacha20", "rc4", "des3"):
    try:
        blob = enc_tool.func("secret text", {"action": "encrypt", "algorithm": algo, "password": "pw"})
        back = enc_tool.func(blob, {"action": "decrypt", "algorithm": algo, "password": "pw"})
        record(f"encryption[{algo}]", "PASS" if back.strip() == "secret text" else "ERROR", "round trip")
    except Exception as e:
        record(f"encryption[{algo}]", "CRASH", str(e)[:120])


# REST client against a local throwaway server (no internet needed)
class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        received = self.rfile.read(length) if length else b""
        body = json.dumps({"echo": received.decode("utf-8", "replace")}).encode()
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
port = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
try:
    status, _reason, _h, body = T.rest_send("GET", f"http://127.0.0.1:{port}/ping", {}, "")
    record("rest-client[GET]", "PASS" if status == 200 and "ok" in body else "ERROR", f"{status} {body[:40]}")
    status, _r, _h, body = T.rest_send("POST", f"http://127.0.0.1:{port}/echo", {"Content-Type": "text/plain"}, "hello-rest")
    record("rest-client[POST]", "PASS" if status == 201 and "hello-rest" in body else "ERROR", f"{status} {body[:40]}")
finally:
    server.shutdown()


# summary
by_status = {}
for _tid, status, _d in results:
    by_status[status] = by_status.get(status, 0) + 1
for tid, status, detail in results:
    if status != "PASS":
        print(f"{status:6} {tid:32} {detail}")
print()
print(f"total={len(results)} " + " ".join(f"{k}={v}" for k, v in sorted(by_status.items())))
print(f"tools in registry: {len(TOOLS)} (text={sum(1 for t in TOOLS if t.kind == 'text')})")
bad = [r for r in results if r[1] in ("CRASH", "ERROR")]
sys.exit(1 if bad else 0)
