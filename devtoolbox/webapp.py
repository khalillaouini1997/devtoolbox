"""DevToolbox cross-platform desktop shell (pywebview).

Same Python engine as the Tkinter app; the UI is an HTML/CSS/JS frontend
(Monaco editor) rendered by the OS webview — WebView2 on Windows,
WebKitGTK on Ubuntu. All Python<->JS calls go through the Api class below.
"""
import base64
import json
import os
import sys
import tempfile
from pathlib import Path

import webview

from . import __version__
from .engine import ToolError, parse_format
from . import licensing
from . import tools as tools_mod
from .tools import TOOLS, tool_by_id

STATE_DIR = Path.home() / ".local" / "share" / "devtoolbox"
STATE_FILE = STATE_DIR / "state.json"
REST_FILE = STATE_DIR / "rest_requests.json"
WEBUI_DIR = Path(__file__).resolve().parent / "webui"


def _load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json(path, data):
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def _norm_dialog_result(result):
    if result is None:
        return None
    if isinstance(result, (tuple, list)):
        return result[0] if result else None
    return result


class Api:
    def __init__(self):
        self.window = None
        self._state = _load_json(STATE_FILE, {})
        self._sanitize_state()

    def _sanitize_state(self):
        # Repair state files written by the old set_state signature bug, where
        # a single JS object argument landed in `favorites` wholesale:
        # {"favorites": {"recents": [...], "theme": "..."}}.
        changed = False
        fav = self._state.get("favorites")
        if isinstance(fav, dict):
            if isinstance(fav.get("recents"), list) and not isinstance(self._state.get("recents"), list):
                self._state["recents"] = fav["recents"]
            if isinstance(fav.get("theme"), str) and "theme" not in self._state:
                self._state["theme"] = fav["theme"]
            self._state["favorites"] = []
            changed = True
        elif not isinstance(fav, list):
            self._state["favorites"] = []
            changed = True
        if changed:
            _save_json(STATE_FILE, self._state)

    # -- registry / state ---------------------------------------------
    def list_tools(self):
        enabled = bool(licensing.load_config().get("enabled"))
        return [{"id": t.id, "title": t.title, "category": t.category, "kind": t.kind,
                 "description": t.description, "options": t.options, "sample": t.sample,
                 "file_mode": t.file_mode, "auto": t.auto,
                 "free": t.id in licensing.FREE_TOOLS,
                 "pro": bool(enabled and t.id not in licensing.FREE_TOOLS)} for t in TOOLS]

    def license_status(self):
        return licensing.evaluate()

    def activate_license(self, token):
        cfg = licensing.load_config()
        if not cfg.get("enabled"):
            return {"ok": False, "error": "Licensing is not enabled in this build"}
        pub = cfg.get("public_key_pem") or ""
        if not pub:
            return {"ok": False, "error": "No public key configured in this build"}
        try:
            payload = licensing.verify_license(token or "", pub)
        except Exception as e:
            return {"ok": False, "error": str(e)}
        licensing.save_stored_token((token or "").strip())
        return {"ok": True, "payload": payload}

    def get_state(self):
        # NOTE: keep "theme" (a string) first — pywebview's GTK bridge can
        # mangle a dict whose first value is an empty list.
        return {"theme": self._state.get("theme", "dark"),
                "favorites": self._state.get("favorites", []),
                "recents": self._state.get("recents", [])}

    def set_state(self, state=None, **kwargs):
        # Accept both calling conventions: set_state({"theme": ...}) as one
        # positional dict (some bridges pass it that way instead of kwargs)
        # and set_state(theme=...) as keyword arguments.
        updates = {}
        if isinstance(state, dict):
            updates.update(state)
        updates.update(kwargs)
        for key in ("favorites", "recents", "theme"):
            if key in updates and updates[key] is not None:
                self._state[key] = updates[key]
        _save_json(STATE_FILE, self._state)
        return True

    # -- text tools -----------------------------------------------------
    def run_tool(self, tool_id, text, opts=None):
        tool = tool_by_id(tool_id)
        if tool is None or tool.kind != "text" or tool.func is None:
            return {"ok": False, "error": f"Unknown text tool: {tool_id}"}
        if not licensing.is_allowed(tool.id, licensing.evaluate()):
            return {"ok": False, "error": licensing.LICENSE_REQUIRED_MSG, "pro": True}
        merged = tool.defaults()
        merged.update(opts or {})
        try:
            return {"ok": True, "output": tool.func(text or "", merged)}
        except ToolError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def parse_data(self, tool_id, text):
        tool = tool_by_id(tool_id)
        if tool is None:
            return {"ok": False, "error": f"Unknown tool: {tool_id}"}
        if not licensing.is_allowed(tool.id, licensing.evaluate()):
            return {"ok": False, "error": licensing.LICENSE_REQUIRED_MSG, "pro": True}
        fmt = tool_id.split("-")[0]
        try:
            return {"ok": True, "data": parse_format(fmt, text or "")}
        except ToolError as e:
            return {"ok": False, "error": str(e)}

    def decode_to_base64(self, text):
        try:
            raw = base64.b64decode("".join((text or "").split()))
            return {"ok": True, "size": len(raw), "base64": base64.b64encode(raw).decode()}
        except Exception as e:
            return {"ok": False, "error": f"Invalid Base64: {e}"}

    def encode_file_dialog(self):
        """Stream a chosen binary file to a chosen Base64 output file (no big strings over the bridge)."""
        if self.window is None:
            return {"ok": False, "error": "No window"}
        src = _norm_dialog_result(self.window.create_file_dialog(
            getattr(webview, "OPEN_DIALOG", 0), allow_multiple=False,
            file_types=("All files (*.*)",)))
        if not src:
            return {"ok": False, "cancelled": True}
        dst = _norm_dialog_result(self.window.create_file_dialog(
            getattr(webview, "SAVE_DIALOG", 2), save_filename=Path(src).name + ".b64.txt"))
        if not dst:
            return {"ok": False, "cancelled": True}
        try:
            size = tools_mod.engine.base64_encode_file(src, dst)
            return {"ok": True, "path": src, "out_path": dst, "size": size}
        except OSError as e:
            return {"ok": False, "error": str(e)}

    def decode_file_dialog(self):
        """Stream a chosen Base64 file to a chosen binary output file."""
        if self.window is None:
            return {"ok": False, "error": "No window"}
        src = _norm_dialog_result(self.window.create_file_dialog(
            getattr(webview, "OPEN_DIALOG", 0), allow_multiple=False,
            file_types=("All files (*.*)",)))
        if not src:
            return {"ok": False, "cancelled": True}
        dst = _norm_dialog_result(self.window.create_file_dialog(
            getattr(webview, "SAVE_DIALOG", 2), save_filename="decoded.bin"))
        if not dst:
            return {"ok": False, "cancelled": True}
        try:
            size = tools_mod.engine.base64_decode_file(src, dst)
            return {"ok": True, "path": src, "out_path": dst, "size": size}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # -- specialized ------------------------------------------------------
    def regex_test(self, pattern, flags, subject, replacement):
        try:
            return {"ok": True, "output": tools_mod.regex_test(pattern or "", flags or "",
                                                               subject or "", replacement or "")}
        except ToolError as e:
            return {"ok": False, "error": str(e)}

    def diff_texts(self, a, b, context=3):
        return {"ok": True, "output": tools_mod.diff_texts(a or "", b or "", context)}

    def md_html(self, text):
        return {"ok": True, "output": tools_mod.md_to_html(text or "")}

    def qr_generate(self, kind, content, dark="#000000", light="#FFFFFF"):
        payload = tools_mod.qr_payload(kind or "text", content or "")
        fd, path = tempfile.mkstemp(suffix=".png", prefix="devtoolbox_qr_")
        os.close(fd)
        try:
            tools_mod.qr_save_png(payload, path, dark=dark or "#000000", light=light or "#FFFFFF")
            data = Path(path).read_bytes()
            return {"ok": True, "payload": payload, "png_base64": base64.b64encode(data).decode()}
        except ToolError as e:
            return {"ok": False, "error": str(e)}
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def qr_read(self, image_base64, filename=""):
        suffix = Path(filename).suffix.lower() if filename else ".png"
        if suffix not in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"):
            suffix = ".png"
        fd, path = tempfile.mkstemp(suffix=suffix, prefix="devtoolbox_qrread_")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(base64.b64decode(image_base64 or ""))
            return {"ok": True, "output": tools_mod.qr_read_file(path)}
        except ToolError as e:
            return {"ok": False, "error": str(e)}
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def pdf_check(self, pdf_base64):
        try:
            data = base64.b64decode(pdf_base64 or "")
        except Exception as e:
            return {"ok": False, "error": f"Invalid file data: {e}"}
        try:
            return {"ok": True, "output": tools_mod.pdf_signature_report(data)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def rest_send(self, method, url, headers_text, body):
        headers = {}
        for ln in (headers_text or "").splitlines():
            if ":" in ln:
                k, v = ln.split(":", 1)
                headers[k.strip()] = v.strip()
        try:
            status, reason, resp_headers, resp_body = tools_mod.rest_send(
                (method or "GET").upper(), (url or "").strip(), headers, body or "")
            return {"ok": True, "status": status, "reason": reason,
                    "headers": [[k, v] for k, v in resp_headers.items()], "body": resp_body}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def rest_list(self):
        return _load_json(REST_FILE, {})

    def rest_save(self, name, req):
        data = _load_json(REST_FILE, {})
        data[name] = req
        _save_json(REST_FILE, data)
        return True

    def rest_delete(self, name):
        data = _load_json(REST_FILE, {})
        data.pop(name, None)
        _save_json(REST_FILE, data)
        return True

    # -- file dialogs -----------------------------------------------------
    def open_file_dialog(self, binary=False):
        if self.window is None:
            return {"ok": False, "error": "No window"}
        result = _norm_dialog_result(self.window.create_file_dialog(
            getattr(webview, "OPEN_DIALOG", 0), allow_multiple=False,
            file_types=("All files (*.*)",)))
        if not result:
            return {"ok": False, "cancelled": True}
        path = result
        try:
            if binary:
                data = Path(path).read_bytes()
                return {"ok": True, "path": path, "size": len(data),
                        "base64": base64.b64encode(data).decode()}
            text = Path(path).read_text(encoding="utf-8", errors="replace")
            return {"ok": True, "path": path, "text": text}
        except OSError as e:
            return {"ok": False, "error": str(e)}

    def save_file_dialog(self, content="", suggested="output.txt", binary_base64=None):
        if self.window is None:
            return {"ok": False, "error": "No window"}
        result = _norm_dialog_result(self.window.create_file_dialog(
            getattr(webview, "SAVE_DIALOG", 2), save_filename=suggested))
        if not result:
            return {"ok": False, "cancelled": True}
        path = result
        try:
            if binary_base64 is not None:
                Path(path).write_bytes(base64.b64decode(binary_base64))
            else:
                Path(path).write_text(content or "", encoding="utf-8")
            return {"ok": True, "path": path}
        except OSError as e:
            return {"ok": False, "error": str(e)}


def main():
    api = Api()
    index = WEBUI_DIR / "index.html"
    window = webview.create_window(
        f"DevToolbox {__version__}", url=index.resolve().as_uri(), js_api=api,
        width=1440, height=900, min_size=(1000, 650), background_color="#1e1e1e")
    api.window = window
    smoke = os.environ.get("DEVTOOLBOX_SMOKE_SECONDS")
    if smoke:
        import threading
        def _stop():
            print("smoke: destroying window", flush=True)
            window.destroy()
        threading.Timer(float(smoke), _stop).start()
    webview.start(debug=bool(os.environ.get("DEVTOOLBOX_DEBUG")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
