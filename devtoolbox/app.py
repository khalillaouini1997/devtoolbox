"""DevToolbox desktop GUI (Tkinter, clean-room).

VS Code-like shell: sidebar with categories/search/favorites, tabbed
tools, command palette, dual-pane text tools with options generated
from the registry, plus specialized panels (diff, regex, QR, REST,
world clock, previews).
"""
import base64
import json
import os
import platform
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import __version__
from .engine import ToolError
from . import tools as tools_mod
from .tools import TOOLS, CATEGORIES, Tool, tool_by_id

STATE_DIR = Path.home() / ".local" / "share" / "devtoolbox"
STATE_FILE = STATE_DIR / "state.json"
REST_FILE = STATE_DIR / "rest_requests.json"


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


class State:
    def __init__(self):
        self.data = _load_json(STATE_FILE, {})
        self.favorites = list(self.data.get("favorites", []))
        self.recents = list(self.data.get("recents", []))
        self.geometry = self.data.get("geometry", "")

    def save(self, geometry=""):
        if geometry:
            self.data["geometry"] = geometry
        self.data["favorites"] = self.favorites
        self.data["recents"] = self.recents
        _save_json(STATE_FILE, self.data)


def _editor_font(root):
    fams = set(tkfont.families(root))
    for fam in ("JetBrains Mono", "DejaVu Sans Mono", "Courier New", "Courier"):
        if fam in fams:
            return (fam, 10)
    return ("TkFixedFont", 10)


class TextToolTab(ttk.Frame):
    def __init__(self, parent, app, tool):
        super().__init__(parent)
        self.app = app
        self.tool = tool
        self.font = app.editor_font
        self._vars = {}
        self._ready = False
        self._after_id = None
        self._file_bytes = None

        head = ttk.Frame(self)
        head.pack(fill="x", padx=8, pady=(8, 2))
        ttk.Label(head, text=tool.title, font=("TkDefaultFont", 13, "bold")).pack(side="left")
        ttk.Label(head, text=f"  ·  {tool.category}").pack(side="left")
        self.fav_btn = ttk.Button(head, text="★ Favorite" if tool.id in app.state.favorites else "☆ Favorite",
                                  command=self._toggle_favorite, width=14)
        self.fav_btn.pack(side="right")
        if tool.description:
            ttk.Label(self, text=tool.description, foreground="#666666").pack(anchor="w", padx=8)

        if tool.options:
            opt_frame = ttk.LabelFrame(self, text="Options")
            opt_frame.pack(fill="x", padx=8, pady=4)
            for idx, o in enumerate(tool.options):
                cell = ttk.Frame(opt_frame)
                cell.grid(row=idx // 4, column=idx % 4, padx=4, pady=2, sticky="w")
                ttk.Label(cell, text=o["label"]).pack(anchor="w")
                var = tk.StringVar(value=str(o.get("default", "")))
                self._vars[o["name"]] = (o, var)
                if o["type"] == "bool":
                    bvar = tk.BooleanVar(value=bool(o.get("default", False)))
                    self._vars[o["name"]] = (o, bvar)
                    ttk.Checkbutton(cell, variable=bvar).pack(anchor="w")
                elif o["type"] == "choice":
                    cb = ttk.Combobox(cell, textvariable=var, values=o.get("choices", []),
                                      state="readonly", width=18)
                    cb.pack(anchor="w")
                elif o["type"] == "multi":
                    t = tk.Text(cell, height=4, width=38, font=self.font)
                    t.insert("1.0", str(o.get("default", "")))
                    t.pack(anchor="w")
                    self._vars[o["name"]] = (o, t)
                else:
                    ttk.Entry(cell, textvariable=var, width=22).pack(anchor="w")

        pane = ttk.PanedWindow(self, orient="vertical")
        pane.pack(fill="both", expand=True, padx=8, pady=4)

        # Synchronized scrolling between the two panes (vertical + horizontal).
        def sync_y(*args):
            self.input.yview(*args)
            self.output.yview(*args)

        def sync_x(*args):
            self.input.xview(*args)
            self.output.xview(*args)

        def make_pane(label, undo=False):
            frame = ttk.Frame(pane)
            ttk.Label(frame, text=label).pack(anchor="w")
            holder = ttk.Frame(frame)
            holder.pack(fill="both", expand=True)
            txt = tk.Text(holder, font=self.font, wrap="none", undo=undo)
            txt.pack(side="left", fill="both", expand=True)
            vsb = ttk.Scrollbar(holder, orient="vertical", command=sync_y)
            vsb.pack(side="right", fill="y")
            hsb = ttk.Scrollbar(frame, orient="horizontal", command=sync_x)
            hsb.pack(fill="x")
            txt.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
            pane.add(frame, weight=1)
            return txt

        self.input = make_pane("Input", undo=True)
        self.input.insert("1.0", tool.sample or "")
        self.output = make_pane("Output")

        def _wheel_factory(widget):
            def _wheel(event):
                if getattr(event, "delta", 0):
                    steps = int(-event.delta / 120) or (-1 if event.delta > 0 else 1)
                    widget.yview_scroll(steps, "units")
                elif getattr(event, "num", 0) == 4:
                    widget.yview_scroll(-3, "units")
                elif getattr(event, "num", 0) == 5:
                    widget.yview_scroll(3, "units")
                return "break"
            return _wheel

        for _txt in (self.input, self.output):
            _h = _wheel_factory(_txt)
            _txt.bind("<MouseWheel>", _h)
            _txt.bind("<Button-4>", _h)
            _txt.bind("<Button-5>", _h)

        btns = ttk.Frame(self)
        btns.pack(fill="x", padx=8, pady=2)
        ttk.Button(btns, text="Run", command=self.run).pack(side="left", padx=2)
        ttk.Button(btns, text="Clear input", command=lambda: self.input.delete("1.0", "end")).pack(side="left", padx=2)
        ttk.Button(btns, text="Load sample", command=lambda: self._set_input(self.tool.sample or "")).pack(side="left", padx=2)
        ttk.Button(btns, text="Open input file…", command=self._open_file).pack(side="left", padx=2)
        ttk.Button(btns, text="Save output…", command=self._save_output).pack(side="left", padx=2)
        ttk.Button(btns, text="Copy output", command=self._copy_output).pack(side="left", padx=2)

        self.status = ttk.Label(self, text="")
        self.status.pack(anchor="w", padx=8, pady=(0, 6))

        self.input.bind("<<Modified>>", self._on_modified)
        for o, var in self._vars.values():
            if isinstance(var, (tk.StringVar, tk.BooleanVar)):
                var.trace_add("write", lambda *a: self._schedule())
        self._ready = True
        if tool.auto:
            self.run()

    # -- helpers ------------------------------------------------------
    def _toggle_favorite(self):
        self.app.toggle_favorite(self.tool)
        self.fav_btn.configure(text="★ Favorite" if self.tool.id in self.app.state.favorites else "☆ Favorite")

    def _set_input(self, text):
        self.input.delete("1.0", "end")
        self.input.insert("1.0", text)
        self.input.edit_modified(False)

    def _on_modified(self, _event=None):
        if self.input.edit_modified():
            self.input.edit_modified(False)
            self._schedule()

    def _schedule(self):
        if not self._ready or not self.tool.auto:
            return
        if self._after_id:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
        self._after_id = self.after(350, self.run)

    def get_opts(self):
        opts = {}
        for name, (o, var) in self._vars.items():
            if isinstance(var, tk.Text):
                opts[name] = var.get("1.0", "end-1c")
            elif isinstance(var, tk.BooleanVar):
                opts[name] = bool(var.get())
            elif o["type"] == "int":
                try:
                    opts[name] = int(str(var.get()).strip())
                except ValueError:
                    opts[name] = o.get("default", 0)
            else:
                opts[name] = var.get()
        return opts

    def run(self):
        if self.tool.func is None:
            return
        text = self.input.get("1.0", "end-1c")
        try:
            if self.tool.file_mode == "decode_file":
                try:
                    self._file_bytes = base64.b64decode("".join(text.split()))
                except Exception as e:
                    raise ToolError(f"Invalid Base64 input: {e}")
                self._set_output(f"(binary file: {len(self._file_bytes)} bytes — use Save output…).\n")
            else:
                out = self.tool.func(text, self.get_opts())
                if self.tool.file_mode == "encode_file":
                    self._file_bytes = base64.b64decode(out) if out.strip() else b""
                self._set_output(out)
            self.status.configure(text="OK", foreground="#1a7f1a")
        except ToolError as e:
            self.status.configure(text=f"Error: {e}", foreground="#c02727")
        except Exception as e:
            self.status.configure(text=f"Error: {e}", foreground="#c02727")

    def _set_output(self, text):
        self.output.delete("1.0", "end")
        self.output.insert("1.0", text)

    def _open_file(self):
        path = filedialog.askopenfilename(filetypes=[("All files", "*.*")])
        if not path:
            return
        try:
            if self.tool.file_mode == "encode_file":
                out = filedialog.asksaveasfilename(title="Save Base64 output", defaultextension=".txt")
                if not out:
                    return
                size = tools_mod.engine.base64_encode_file(path, out)
                self._set_output(f"Encoded {size} bytes:\n{path}\n→ {out}\n")
                self.status.configure(text="OK", foreground="#1a7f1a")
            elif self.tool.file_mode == "decode_file":
                out = filedialog.asksaveasfilename(title="Save decoded file", defaultextension=".bin")
                if not out:
                    return
                try:
                    size = tools_mod.engine.base64_decode_file(path, out)
                except Exception as e:
                    raise OSError(str(e))
                self._set_output(f"Decoded {size} bytes:\n{path}\n→ {out}\n")
                self.status.configure(text="OK", foreground="#1a7f1a")
            else:
                self._set_input(Path(path).read_text(encoding="utf-8", errors="replace"))
        except OSError as e:
            messagebox.showerror("Open failed", str(e))

    def _save_output(self):
        path = filedialog.asksaveasfilename(defaultextension=".txt",
                                             filetypes=[("All files", "*.*")])
        if not path:
            return
        try:
            if self.tool.file_mode == "decode_file" and self._file_bytes is not None:
                Path(path).write_bytes(self._file_bytes)
            else:
                Path(path).write_text(self.output.get("1.0", "end-1c"), encoding="utf-8")
        except OSError as e:
            messagebox.showerror("Save failed", str(e))

    def _copy_output(self):
        self.clipboard_clear()
        self.clipboard_append(self.output.get("1.0", "end-1c"))
        self.status.configure(text="Output copied to clipboard", foreground="#1a7f1a")


class ViewerTab(ttk.Frame):
    def __init__(self, parent, app, tool):
        super().__init__(parent)
        self.tool = tool
        self.font = app.editor_font
        self._values = {}
        ttk.Label(self, text=f"{tool.title} — browse the parsed data as a tree.",
                  font=("TkDefaultFont", 12, "bold")).pack(anchor="w", padx=8, pady=6)
        self.input = tk.Text(self, height=10, font=self.font, wrap="none", undo=True)
        self.input.pack(fill="x", padx=8, pady=2)
        self.input.insert("1.0", tool.sample or "")
        self.tree = ttk.Treeview(self, columns=("key", "value"), show="tree headings")
        self.tree.heading("#0", text="Name")
        self.tree.heading("key", text="Key")
        self.tree.heading("value", text="Value")
        self.tree.column("key", width=140)
        self.tree.column("value", width=420)
        self.tree.pack(fill="both", expand=True, padx=8, pady=2)
        self.detail = tk.Text(self, height=6, font=self.font, wrap="word")
        self.detail.pack(fill="x", padx=8, pady=4)
        self.status = ttk.Label(self, text="")
        self.status.pack(anchor="w", padx=8, pady=(0, 6))
        self.input.bind("<<Modified>>", self._changed)
        self.tree.bind("<<TreeviewSelect>>", self._selected)
        self._after_id = None
        self._rebuild()

    def _changed(self, _e=None):
        if self.input.edit_modified():
            self.input.edit_modified(False)
            if self._after_id:
                self.after_cancel(self._after_id)
            self._after_id = self.after(350, self._rebuild)

    def _rebuild(self):
        self.tree.delete(*self.tree.get_children())
        self._values = {}
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._values.clear()
        text = self.input.get("1.0", "end-1c")
        try:
            fmt = self.tool.id.split("-")[0]
            data = tools_mod.engine.parse_format(fmt, text)
        except ToolError as e:
            self.status.configure(text=f"Error: {e}", foreground="#c02727")
            return
        self.status.configure(text="OK", foreground="#1a7f1a")
        self._insert("", "", data, depth=0)

    def _insert(self, parent, key, value, depth):
        label = str(key) if key != "" else "(root)"
        count = [0]

        def build(p, k, v, d):
            count[0] += 1
            if count[0] > 3000 or d > 12:
                return
            if isinstance(v, dict):
                vals = f"{{…}}" if v else "{}"
                iid = self.tree.insert(p, "end", text=label if p == "" and k == "" else str(k),
                                       values=(k, f"object ({len(v)} keys)"))
                self._values[iid] = v
                for ck, cv in v.items():
                    build(iid, ck, cv, d + 1)
            elif isinstance(v, list):
                iid = self.tree.insert(p, "end", text=str(k), values=(k, f"array ({len(v)} items)"))
                self._values[iid] = v
                for idx, cv in enumerate(v):
                    build(iid, f"[{idx}]", cv, d + 1)
            else:
                iid = self.tree.insert(p, "end", text=str(k), values=(k, repr(v)[:120]))
                self._values[iid] = v
        build(parent, key, value, depth)

    def _selected(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            return
        value = self._values.get(sel[0])
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", json.dumps(value, indent=2, ensure_ascii=False, default=str))


class DiffTab(ttk.Frame):
    def __init__(self, parent, app, tool):
        super().__init__(parent)
        self.font = app.editor_font
        self._after_id = None
        ttk.Label(self, text="Diff Viewer — paste both texts; the unified diff updates as you type.",
                  font=("TkDefaultFont", 12, "bold")).pack(anchor="w", padx=8, pady=6)
        top = ttk.PanedWindow(self, orient="horizontal")
        top.pack(fill="both", expand=True, padx=8, pady=2)
        fa, fb = ttk.Frame(top), ttk.Frame(top)
        ttk.Label(fa, text="Original").pack(anchor="w")
        ttk.Label(fb, text="Modified").pack(anchor="w")
        self.a = tk.Text(fa, font=self.font, wrap="none", undo=True)
        self.b = tk.Text(fb, font=self.font, wrap="none", undo=True)
        self.a.pack(fill="both", expand=True)
        self.b.pack(fill="both", expand=True)
        self.a.insert("1.0", "line one\nline two\nline three")
        self.b.insert("1.0", "line one\nline TWO changed\nline three\nline four")
        top.add(fa, weight=1)
        top.add(fb, weight=1)
        self.out = tk.Text(self, height=14, font=self.font, wrap="none")
        self.out.pack(fill="both", expand=True, padx=8, pady=4)
        for t in (self.a, self.b):
            t.bind("<<Modified>>", self._changed)
        self._run()

    def _changed(self, _e=None):
        for t in (self.a, self.b):
            if t.edit_modified():
                t.edit_modified(False)
        if self._after_id:
            self.after_cancel(self._after_id)
        self._after_id = self.after(300, self._run)

    def _run(self):
        out = tools_mod.diff_texts(self.a.get("1.0", "end-1c"), self.b.get("1.0", "end-1c"))
        self.out.delete("1.0", "end")
        self.out.insert("1.0", out)


class RegexTab(ttk.Frame):
    def __init__(self, parent, app, tool):
        super().__init__(parent)
        self.font = app.editor_font
        ttk.Label(self, text="Regex Tester (PCRE-like flavor)", font=("TkDefaultFont", 12, "bold")).pack(anchor="w", padx=8, pady=6)
        row = ttk.Frame(self)
        row.pack(fill="x", padx=8)
        ttk.Label(row, text="Pattern:").pack(side="left")
        self.pattern = ttk.Entry(row, font=self.font)
        self.pattern.pack(side="left", fill="x", expand=True, padx=4)
        self.pattern.insert(0, r"(\w+)@(\w+)\.(\w+)")
        self.flag_vars = {}
        for f, label in (("i", "Ignore case"), ("m", "Multiline"), ("s", "DotAll"), ("x", "Verbose")):
            v = tk.BooleanVar(value=False)
            self.flag_vars[f] = v
            ttk.Checkbutton(row, text=label, variable=v, command=self._run).pack(side="left", padx=2)
        row2 = ttk.Frame(self)
        row2.pack(fill="x", padx=8, pady=2)
        ttk.Label(row2, text="Replacement (optional):").pack(side="left")
        self.repl = ttk.Entry(row2, font=self.font)
        self.repl.pack(side="left", fill="x", expand=True, padx=4)
        ttk.Label(self, text="Test text:").pack(anchor="w", padx=8)
        self.subject = tk.Text(self, height=8, font=self.font, wrap="word", undo=True)
        self.subject.pack(fill="x", padx=8, pady=2)
        self.subject.insert("1.0", "Contact john@example.com or support@site.org for help.")
        ttk.Label(self, text="Matches:").pack(anchor="w", padx=8)
        self.out = tk.Text(self, font=self.font, wrap="word")
        self.out.pack(fill="both", expand=True, padx=8, pady=4)
        self.pattern.bind("<KeyRelease>", lambda e: self._schedule())
        self.repl.bind("<KeyRelease>", lambda e: self._schedule())
        self.subject.bind("<<Modified>>", self._changed)
        self._after_id = None
        self._run()

    def _changed(self, _e=None):
        if self.subject.edit_modified():
            self.subject.edit_modified(False)
            self._schedule()

    def _schedule(self):
        if self._after_id:
            self.after_cancel(self._after_id)
        self._after_id = self.after(300, self._run)

    def _run(self):
        flags = "".join(f for f, v in self.flag_vars.items() if v.get())
        try:
            out = tools_mod.regex_test(self.pattern.get(), flags,
                                       self.subject.get("1.0", "end-1c"), self.repl.get())
        except ToolError as e:
            out = f"Error: {e}\n"
        self.out.delete("1.0", "end")
        self.out.insert("1.0", out)


class ClockTab(ttk.Frame):
    def __init__(self, parent, app, tool):
        super().__init__(parent)
        ttk.Label(self, text="World Clock", font=("TkDefaultFont", 12, "bold")).pack(anchor="w", padx=8, pady=6)
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8)
        self.zones = list(tools_mod.ZONE_NAMES[:6])
        self.combo = ttk.Combobox(bar, values=tools_mod.ZONE_NAMES, state="readonly", width=26)
        self.combo.pack(side="left", padx=2)
        ttk.Button(bar, text="Add zone", command=self._add).pack(side="left", padx=2)
        ttk.Button(bar, text="Remove selected", command=self._remove).pack(side="left", padx=2)
        self.rows = ttk.Frame(self)
        self.rows.pack(fill="both", expand=True, padx=8, pady=6)
        self._vars = {}
        self._rebuild()
        self._tick()

    def _rebuild(self):
        for child in self.rows.winfo_children():
            child.destroy()
        self._vars = {}
        self.listbox = tk.Listbox(self.rows, height=len(self.zones) or 1, font=("TkDefaultFont", 11))
        for z in self.zones:
            var = tk.StringVar()
            self._vars[z] = var
            self.listbox.insert("end", z)
        self.listbox.pack(fill="x")
        self.labels_row = ttk.Frame(self.rows)
        self.labels_row.pack(fill="x", pady=4)
        self.label_vars = {}
        for z in self.zones:
            self.label_vars[z] = tk.StringVar()
            line = ttk.Frame(self.labels_row)
            line.pack(fill="x")
            ttk.Label(line, text=z, width=24).pack(side="left")
            ttk.Label(line, textvariable=self.label_vars[z], font=("TkDefaultFont", 12, "bold")).pack(side="left")

    def _add(self):
        z = self.combo.get()
        if z and z not in self.zones:
            self.zones.append(z)
            self._rebuild()

    def _remove(self):
        sel = self.listbox.curselection()
        if sel:
            self.zones.pop(sel[0])
            self._rebuild()

    def _tick(self):
        if not self.winfo_exists():
            return
        try:
            from zoneinfo import ZoneInfo
            from datetime import datetime, timezone
            for z, var in self.label_vars.items():
                try:
                    now = datetime.now(ZoneInfo(z))
                    var.set(now.strftime("%Y-%m-%d %H:%M:%S %Z"))
                except Exception:
                    var.set("—")
        except tk.TclError:
            return
        self.after(1000, self._tick)


class QrGenTab(ttk.Frame):
    def __init__(self, parent, app, tool):
        super().__init__(parent)
        ttk.Label(self, text="QR Code Generator", font=("TkDefaultFont", 12, "bold")).pack(anchor="w", padx=8, pady=6)
        form = ttk.Frame(self)
        form.pack(fill="x", padx=8)
        ttk.Label(form, text="Content type:").grid(row=0, column=0, sticky="w")
        self.kind_var = tk.StringVar(value="text")
        ttk.Combobox(form, textvariable=self.kind_var, state="readonly", width=14,
                     values=["text", "url", "email", "phone", "sms", "wifi", "geo"]).grid(row=0, column=1, sticky="w", padx=4)
        ttk.Label(form, text="Dark (#):").grid(row=0, column=2, sticky="w", padx=(10, 0))
        self.dark_var = tk.StringVar(value="#000000")
        ttk.Entry(form, textvariable=self.dark_var, width=10).grid(row=0, column=3, padx=4)
        ttk.Label(form, text="Light (#):").grid(row=0, column=4, sticky="w", padx=(10, 0))
        self.light_var = tk.StringVar(value="#FFFFFF")
        ttk.Entry(form, textvariable=self.light_var, width=10).grid(row=0, column=5, padx=4)
        ttk.Label(self, text="Content (for Wi-Fi use SSID:password):").pack(anchor="w", padx=8, pady=(6, 0))
        self.content = tk.Text(self, height=4, font=app.editor_font, wrap="word")
        self.content.pack(fill="x", padx=8, pady=2)
        self.content.insert("1.0", "https://example.com")
        btns = ttk.Frame(self)
        btns.pack(fill="x", padx=8)
        ttk.Button(btns, text="Generate preview", command=self._generate).pack(side="left", padx=2)
        ttk.Button(btns, text="Save PNG…", command=self._save).pack(side="left", padx=2)
        self._photo = None
        self.preview = ttk.Label(self, text="(no preview yet)")
        self.preview.pack(padx=8, pady=8, anchor="w")
        self.status = ttk.Label(self, text="")
        self.status.pack(anchor="w", padx=8)
        self._payload = ""

    def _make_payload(self):
        return tools_mod.qr_payload(self.kind_var.get(), self.content.get("1.0", "end-1c"))

    def _generate(self):
        import tempfile
        self._payload = self._make_payload()
        tmp = Path(tempfile.gettempdir()) / "devtoolbox_qr.png"
        try:
            tools_mod.qr_save_png(self._payload, str(tmp), dark=self.dark_var.get().strip() or "#000000",
                                  light=self.light_var.get().strip() or "#FFFFFF")
            self._photo = tk.PhotoImage(file=str(tmp))
            self.preview.configure(image=self._photo, text="")
            self.status.configure(text=f"Payload: {self._payload[:120]}", foreground="#1a7f1a")
        except ToolError as e:
            self.status.configure(text=f"Error: {e}", foreground="#c02727")

    def _save(self):
        path = filedialog.asksaveasfilename(defaultextension=".png", filetypes=[("PNG image", "*.png")])
        if not path:
            return
        try:
            tools_mod.qr_save_png(self._make_payload(), str(path), dark=self.dark_var.get().strip() or "#000000",
                                  light=self.light_var.get().strip() or "#FFFFFF")
        except ToolError as e:
            messagebox.showerror("QR generation failed", str(e))


class QrReadTab(ttk.Frame):
    def __init__(self, parent, app, tool):
        super().__init__(parent)
        ttk.Label(self, text="QR Code Reader — decode from an image file.",
                  font=("TkDefaultFont", 12, "bold")).pack(anchor="w", padx=8, pady=6)
        row = ttk.Frame(self)
        row.pack(fill="x", padx=8)
        ttk.Button(row, text="Choose image…", command=self._choose).pack(side="left", padx=2)
        self.path_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.path_var).pack(side="left", fill="x", expand=True, padx=4)
        self.out = tk.Text(self, font=app.editor_font, wrap="word")
        self.out.pack(fill="both", expand=True, padx=8, pady=6)

    def _choose(self):
        path = filedialog.askopenfilename(filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.gif"), ("All files", "*.*")])
        if not path:
            return
        self.path_var.set(path)
        try:
            result = tools_mod.qr_read_file(path)
        except ToolError as e:
            result = f"Error: {e}\n"
        self.out.delete("1.0", "end")
        self.out.insert("1.0", result)


class RestTab(ttk.Frame):
    def __init__(self, parent, app, tool):
        super().__init__(parent)
        self.font = app.editor_font
        self.requests = _load_json(REST_FILE, {})
        self._result_queue = queue.Queue()
        ttk.Label(self, text="REST Client", font=("TkDefaultFont", 12, "bold")).pack(anchor="w", padx=8, pady=6)
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8)
        self.method_var = tk.StringVar(value="GET")
        ttk.Combobox(bar, textvariable=self.method_var, state="readonly", width=10,
                     values=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"]).pack(side="left", padx=2)
        self.url_var = tk.StringVar(value="https://example.com")
        ttk.Entry(bar, textvariable=self.url_var).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(bar, text="Send", command=self._send).pack(side="left", padx=2)

        body = ttk.PanedWindow(self, orient="horizontal")
        body.pack(fill="both", expand=True, padx=8, pady=4)
        left = ttk.Frame(body)
        ttk.Label(left, text="Headers (Name: value, one per line)").pack(anchor="w")
        self.headers = tk.Text(left, height=6, font=self.font, wrap="none")
        self.headers.pack(fill="x")
        self.headers.insert("1.0", "Content-Type: application/json")
        ttk.Label(left, text="Body").pack(anchor="w", pady=(6, 0))
        self.body_text = tk.Text(left, font=self.font, wrap="none")
        self.body_text.pack(fill="both", expand=True)
        body.add(left, weight=3)

        right = ttk.Frame(body)
        ttk.Label(right, text="Saved requests").pack(anchor="w")
        self.saved = tk.Listbox(right, height=8)
        self.saved.pack(fill="x")
        self._refresh_saved()
        self.saved.bind("<<ListboxSelect>>", self._load_selected)
        row = ttk.Frame(right)
        row.pack(fill="x", pady=4)
        self.name_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.name_var).pack(side="left", fill="x", expand=True, padx=2)
        ttk.Button(row, text="Save", command=self._save_request).pack(side="left", padx=2)
        ttk.Button(row, text="Delete", command=self._delete_request).pack(side="left", padx=2)
        body.add(right, weight=1)

        ttk.Label(self, text="Response").pack(anchor="w", padx=8)
        self.out = tk.Text(self, font=self.font, wrap="none")
        self.out.pack(fill="both", expand=True, padx=8, pady=4)
        self.status = ttk.Label(self, text="")
        self.status.pack(anchor="w", padx=8, pady=(0, 6))
        self.after(150, self._poll)

    def _refresh_saved(self):
        self.saved.delete(0, "end")
        for name in sorted(self.requests):
            self.saved.insert("end", name)

    def _send(self):
        headers = {}
        for ln in self.headers.get("1.0", "end-1c").splitlines():
            if ":" in ln:
                k, v = ln.split(":", 1)
                headers[k.strip()] = v.strip()
        method, url, body = self.method_var.get(), self.url_var.get().strip(), self.body_text.get("1.0", "end-1c")
        self.status.configure(text="Sending…")
        def worker():
            try:
                res = tools_mod.rest_send(method, url, headers, body)
                self._result_queue.put(("ok", res))
            except Exception as e:
                self._result_queue.put(("err", e))
        threading.Thread(target=worker, daemon=True).start()

    def _poll(self):
        try:
            kind, payload = self._result_queue.get_nowait()
        except queue.Empty:
            kind = None
        if kind == "ok":
            status, reason, headers, body = payload
            lines = [f"{status} {reason}", ""]
            lines += [f"{k}: {v}" for k, v in headers.items()]
            lines += ["", body]
            self.out.delete("1.0", "end")
            self.out.insert("1.0", "\n".join(lines))
            self.status.configure(text=f"{status} {reason}", foreground="#1a7f1a")
        elif kind == "err":
            self.status.configure(text=f"Error: {payload}", foreground="#c02727")
        self.after(150, self._poll)

    def _load_selected(self, _e=None):
        sel = self.saved.curselection()
        if not sel:
            return
        name = self.saved.get(sel[0])
        req = self.requests.get(name) or {}
        self.method_var.set(req.get("method", "GET"))
        self.url_var.set(req.get("url", ""))
        self.headers.delete("1.0", "end")
        self.headers.insert("1.0", req.get("headers", ""))
        self.body_text.delete("1.0", "end")
        self.body_text.insert("1.0", req.get("body", ""))
        self.name_var.set(name)

    def _save_request(self):
        name = self.name_var.get().strip()
        if not name:
            messagebox.showwarning("Save request", "Enter a name for this request first.")
            return
        self.requests[name] = {"method": self.method_var.get(), "url": self.url_var.get(),
                               "headers": self.headers.get("1.0", "end-1c"),
                               "body": self.body_text.get("1.0", "end-1c")}
        _save_json(REST_FILE, self.requests)
        self._refresh_saved()

    def _delete_request(self):
        sel = self.saved.curselection()
        if sel:
            name = self.saved.get(sel[0])
            self.requests.pop(name, None)
            _save_json(REST_FILE, self.requests)
            self._refresh_saved()


class PreviewTab(ttk.Frame):
    def __init__(self, parent, app, tool):
        super().__init__(parent)
        self.tool = tool
        title = "HTML Preview" if tool.kind == "preview_html" else "Markdown Preview"
        ttk.Label(self, text=title, font=("TkDefaultFont", 12, "bold")).pack(anchor="w", padx=8, pady=6)
        self.input = tk.Text(self, font=app.editor_font, wrap="word", undo=True)
        self.input.pack(fill="both", expand=True, padx=8, pady=2)
        self.input.insert("1.0", tool.sample or "")
        btns = ttk.Frame(self)
        btns.pack(fill="x", padx=8, pady=4)
        ttk.Button(btns, text="Open preview in browser", command=self._open).pack(side="left", padx=2)
        ttk.Label(btns, text="(rendering uses your system browser)").pack(side="left")

    def _open(self):
        import tempfile, webbrowser
        text = self.input.get("1.0", "end-1c")
        html = text if self.tool.kind == "preview_html" else tools_mod.md_to_html(text)
        if "<html" not in html.lower():
            html = "<!DOCTYPE html><html><body>" + html + "</body></html>"
        fd, path = tempfile.mkstemp(suffix=".html", prefix="devtoolbox_preview_")
        with open(fd, "w", encoding="utf-8") as f:
            f.write(html)
        webbrowser.open("file://" + path)


class StopwatchTab(ttk.Frame):
    def __init__(self, parent, app, tool):
        super().__init__(parent)
        self._running = False
        self._start = 0.0
        self._elapsed = 0.0
        ttk.Label(self, text="Chronometer", font=("TkDefaultFont", 13, "bold")).pack(anchor="w", padx=8, pady=6)
        self.display = ttk.Label(self, text="00:00:00.000", font=("TkFixedFont", 30))
        self.display.pack(padx=8, pady=10, anchor="w")
        bar = ttk.Frame(self)
        bar.pack(anchor="w", padx=8)
        self.toggle_btn = ttk.Button(bar, text="Start", command=self._toggle)
        self.toggle_btn.pack(side="left", padx=2)
        ttk.Button(bar, text="Reset", command=self._reset).pack(side="left", padx=2)

    @staticmethod
    def _fmt(ms):
        t = int(ms)
        return f"{t // 3600000:02d}:{(t // 60000) % 60:02d}:{(t // 1000) % 60:02d}.{t % 1000:03d}"

    def _current(self):
        return self._elapsed + ((time.monotonic() - self._start) * 1000 if self._running else 0)

    def _tick(self):
        if not self.winfo_exists():
            return
        try:
            self.display.configure(text=self._fmt(self._current()))
            if self._running:
                self.after(31, self._tick)
        except tk.TclError:
            return

    def _toggle(self):
        if self._running:
            self._elapsed = self._current()
            self._running = False
            self.toggle_btn.configure(text="Start")
        else:
            self._start = time.monotonic()
            self._running = True
            self.toggle_btn.configure(text="Stop")
            self._tick()

    def _reset(self):
        self._running = False
        self._elapsed = 0.0
        self.toggle_btn.configure(text="Start")
        self.display.configure(text="00:00:00.000")


class DeviceInfoTab(ttk.Frame):
    def __init__(self, parent, app, tool):
        super().__init__(parent)
        ttk.Label(self, text="Device Information", font=("TkDefaultFont", 13, "bold")).pack(anchor="w", padx=8, pady=6)
        rows = [
            ("Screen size", f"{self.winfo_screenwidth()} × {self.winfo_screenheight()}"),
            ("Color depth", f"{self.winfo_depth()}-bit"),
            ("Window size", f"{self.winfo_width()} × {self.winfo_height()}"),
            ("Platform", platform.platform()),
            ("System", f"{platform.system()} {platform.release()}"),
            ("Machine", platform.machine()),
            ("Processor", platform.processor() or "-"),
            ("Python", sys.version.split()[0]),
            ("CPU cores", str(os.cpu_count() or "-")),
        ]
        out = tk.Text(self, font=app.editor_font, wrap="word")
        out.pack(fill="both", expand=True, padx=8, pady=6)
        out.insert("1.0", "\n".join(f"{k}: {v}" for k, v in rows) + "\n\n(Browser-specific fields are available in the web GUI.)\n")


class KeycodeTab(ttk.Frame):
    def __init__(self, parent, app, tool):
        super().__init__(parent)
        ttk.Label(self, text="Keycode Info — click the box, then press any key.",
                  font=("TkDefaultFont", 12, "bold")).pack(anchor="w", padx=8, pady=6)
        self.box = tk.Label(self, text="Press a key…", relief="solid", borderwidth=2)
        self.box.pack(fill="x", padx=8, pady=4)
        self.box.bind("<Button-1>", lambda e: self.box.focus_set())
        self.box.bind("<KeyPress>", self._on_key)
        self.out = tk.Text(self, font=app.editor_font, wrap="word")
        self.out.pack(fill="both", expand=True, padx=8, pady=6)

    def _on_key(self, event):
        mods = []
        if event.state & 0x1:
            mods.append("Shift")
        if event.state & 0x4:
            mods.append("Control")
        if event.state & 0x8:
            mods.append("Alt")
        if event.state & 0x40:
            mods.append("Meta")
        self.box.configure(text=event.keysym or "(key)")
        self.out.delete("1.0", "end")
        self.out.insert("1.0", f"Key: {event.keysym}\nKeycode: {event.keycode}\nChar: {event.char!r}\n"
                               f"Modifiers: {' + '.join(mods) or '-'}\n")


class PdfCheckTab(ttk.Frame):
    def __init__(self, parent, app, tool):
        super().__init__(parent)
        ttk.Label(self, text="PDF Signature Checker", font=("TkDefaultFont", 13, "bold")).pack(anchor="w", padx=8, pady=6)
        ttk.Button(self, text="Choose PDF…", command=self._choose).pack(anchor="w", padx=8, pady=2)
        self.out = tk.Text(self, font=app.editor_font, wrap="word")
        self.out.pack(fill="both", expand=True, padx=8, pady=6)

    def _choose(self):
        path = filedialog.askopenfilename(filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")])
        if not path:
            return
        try:
            report = tools_mod.pdf_signature_report(Path(path).read_bytes())
        except Exception as e:
            report = f"Error: {e}\n"
        self.out.delete("1.0", "end")
        self.out.insert("1.0", report)


class PlaceholderTab(ttk.Frame):
    _MESSAGES = {
        "camera": "Camera recording uses browser camera APIs (getUserMedia/MediaRecorder) and is available in the web GUI (./run_web.sh).",
        "emoji": "The emoji picker is available in the web GUI (./run_web.sh).",
        "wysiwyg": "The rich-text HTML editor is available in the web GUI (./run_web.sh). This Tkinter fallback is text-only.",
    }

    def __init__(self, parent, app, tool):
        super().__init__(parent)
        ttk.Label(self, text=tool.title, font=("TkDefaultFont", 13, "bold")).pack(anchor="w", padx=8, pady=6)
        ttk.Label(self, text=self._MESSAGES.get(tool.kind, "Available in the web GUI."),
                  wraplength=640, justify="left").pack(anchor="w", padx=8, pady=4)


class App:
    def __init__(self, root):
        self.root = root
        self.state = State()
        self.editor_font = _editor_font(root)
        self.tabs = {}
        root.title("DevToolbox")
        root.minsize(900, 600)
        if self.state.geometry:
            try:
                root.geometry(self.state.geometry)
            except tk.TclError:
                root.geometry("1280x800")
        else:
            root.geometry("1280x800")
        try:
            ttk.Style(root).theme_use("clam")
        except tk.TclError:
            pass

        menu = tk.Menu(root)
        file_menu = tk.Menu(menu, tearoff=0)
        file_menu.add_command(label="Command palette…", command=self.open_palette)
        file_menu.add_separator()
        file_menu.add_command(label="Quit", command=root.quit)
        menu.add_cascade(label="File", menu=file_menu)
        view_menu = tk.Menu(menu, tearoff=0)
        view_menu.add_command(label="Command palette (Ctrl+K)", command=self.open_palette)
        view_menu.add_command(label="Close tab (Ctrl+W)", command=self.close_current_tab)
        menu.add_cascade(label="View", menu=view_menu)
        help_menu = tk.Menu(menu, tearoff=0)
        help_menu.add_command(label="Keyboard shortcuts", command=self.show_shortcuts)
        help_menu.add_command(label="About DevToolbox", command=self.show_about)
        menu.add_cascade(label="Help", menu=help_menu)
        root.config(menu=menu)

        paned = ttk.PanedWindow(root, orient="horizontal")
        paned.pack(fill="both", expand=True)

        side = ttk.Frame(paned, width=300)
        paned.add(side, weight=1)
        ttk.Label(side, text="Tools", font=("TkDefaultFont", 12, "bold")).pack(anchor="w", padx=6, pady=(6, 0))
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *a: self._rebuild_tree())
        search = ttk.Entry(side, textvariable=self.search_var)
        search.pack(fill="x", padx=6, pady=4)
        search.bind("<Control-k>", lambda e: self.open_palette())
        self._search_entry = search
        self.tree = ttk.Treeview(side, show="tree")
        self.tree.pack(fill="both", expand=True, padx=6, pady=2)
        self.tree.bind("<Double-1>", lambda e: self._open_selected())
        self.tree.bind("<Return>", lambda e: self._open_selected())
        self.tree.bind("<Button-3>", self._context_menu)
        fav_bar = ttk.Frame(side)
        fav_bar.pack(fill="x", padx=6, pady=4)
        ttk.Button(fav_bar, text="★ Favorites only", command=self._toggle_fav_filter).pack(side="left")
        ttk.Button(fav_bar, text="Keyboard shortcuts", command=self.show_shortcuts).pack(side="left", padx=4)

        self.notebook = ttk.Notebook(paned)
        paned.add(self.notebook, weight=4)
        self._fav_only = False
        self._rebuild_tree()

        root.bind("<Control-k>", lambda e: self.open_palette())
        root.bind("<Control-p>", lambda e: self.open_palette())
        root.bind("<Control-w>", lambda e: self.close_current_tab())
        root.protocol("WM_DELETE_WINDOW", self._on_close)

    # -- sidebar ------------------------------------------------------
    def _rebuild_tree(self):
        self.tree.delete(*self.tree.get_children())
        query = (self.search_var.get() or "").strip().lower()
        favs = set(self.state.favorites)
        if self._fav_only and not favs:
            root_id = self.tree.insert("", "end", text="★ Favorites (none yet)")
            return
        for cat in CATEGORIES:
            items = []
            for t in TOOLS:
                if t.category != cat:
                    continue
                if self._fav_only and t.id not in favs:
                    continue
                if query and query not in t.title.lower() and query not in t.id and query not in t.description.lower():
                    continue
                items.append(t)
            if not items:
                continue
            cat_id = self.tree.insert("", "end", text=f"{cat}  ({len(items)})", open=True)
            for t in items:
                star = "★ " if t.id in favs else ""
                self.tree.insert(cat_id, "end", iid=t.id, text=f"{star}{t.title}")

    def _toggle_fav_filter(self):
        self._fav_only = not self._fav_only
        self._rebuild_tree()

    def _selected_tool(self):
        sel = self.tree.selection()
        if sel:
            return tool_by_id(sel[0])
        return None

    def _open_selected(self):
        tool = self._selected_tool()
        if tool:
            self.open_tool(tool)

    def _context_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        self.tree.selection_set(iid)
        tool = tool_by_id(iid)
        if not tool:
            return
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="Open", command=lambda: self.open_tool(tool))
        fav_label = "Remove from favorites" if tool.id in self.state.favorites else "Add to favorites"
        menu.add_command(label=fav_label, command=lambda: self.toggle_favorite(tool))
        menu.post(event.x_root, event.y_root)

    def toggle_favorite(self, tool):
        if tool.id in self.state.favorites:
            self.state.favorites.remove(tool.id)
        else:
            self.state.favorites.append(tool.id)
        self.state.save()
        self._rebuild_tree()

    # -- tabs -----------------------------------------------------------
    def open_tool(self, tool):
        if tool.id in self.tabs:
            self.notebook.select(self.tabs[tool.id])
            return self.tabs[tool.id]
        builders = {"viewer": ViewerTab, "diff": DiffTab, "regex": RegexTab, "clock": ClockTab,
                    "qrgen": QrGenTab, "qrread": QrReadTab, "rest": RestTab,
                    "stopwatch": StopwatchTab, "deviceinfo": DeviceInfoTab,
                    "keycode": KeycodeTab, "pdfcheck": PdfCheckTab,
                    "camera": PlaceholderTab, "emoji": PlaceholderTab, "wysiwyg": PlaceholderTab}
        if tool.kind in builders:
            frame = builders[tool.kind](self.notebook, self, tool)
        elif tool.kind in ("preview_html", "preview_md"):
            frame = PreviewTab(self.notebook, self, tool)
        else:
            frame = TextToolTab(self.notebook, self, tool)
        star = "★ " if tool.id in self.state.favorites else ""
        self.notebook.add(frame, text=f"{star}{tool.title}")
        self.notebook.select(frame)
        self.tabs[tool.id] = frame
        self.state.recents = [tool.id] + [r for r in self.state.recents if r != tool.id]
        self.state.recents = self.state.recents[:15]
        self.state.save()
        return frame

    def close_current_tab(self):
        try:
            current = self.notebook.select()
        except tk.TclError:
            return
        if not current:
            return
        self.notebook.forget(current)
        for tid in [k for k, v in self.tabs.items() if str(v) == str(current)]:
            del self.tabs[tid]
        try:
            current.destroy()
        except tk.TclError:
            pass

    # -- dialogs ---------------------------------------------------------
    def open_palette(self):
        win = tk.Toplevel(self.root)
        win.title("Command palette")
        win.geometry("560x360")
        win.transient(self.root)
        entry = ttk.Entry(win, font=("TkDefaultFont", 12))
        entry.pack(fill="x", padx=8, pady=8)
        lst = tk.Listbox(win, font=("TkDefaultFont", 12))
        lst.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        win._items = []

        def refresh(*_a):
            q = entry.get().strip().lower()
            lst.delete(0, "end")
            win._items = []
            for t in TOOLS:
                if q and q not in t.title.lower() and q not in t.id:
                    continue
                star = "★ " if t.id in self.state.favorites else ""
                lst.insert("end", f"{star}{t.title}   [{t.category}]")
                win._items.append(t)
            if win._items:
                lst.selection_set(0)
        entry.trace_add("write", refresh)
        refresh()

        def choose(_e=None):
            sel = lst.curselection()
            if sel and win._items:
                self.open_tool(win._items[sel[0]])
            win.destroy()
        lst.bind("<Double-1>", choose)
        entry.bind("<Return>", choose)
        lst.bind("<Return>", choose)
        entry.bind("<Escape>", lambda e: win.destroy())
        win.bind("<Escape>", lambda e: win.destroy())
        entry.focus_set()

    def show_shortcuts(self):
        win = tk.Toplevel(self.root)
        win.title("Keyboard shortcuts")
        win.geometry("460x300")
        text = tk.Text(win, font=("TkDefaultFont", 11), wrap="word")
        text.pack(fill="both", expand=True, padx=8, pady=8)
        text.insert("1.0",
                    "Ctrl+K / Ctrl+P   Command palette (find any tool)\n"
                    "Ctrl+W            Close current tab\n"
                    "Enter             Open selected tool in the sidebar\n"
                    "Double-click      Open tool from the sidebar or palette\n"
                    "Right-click       Toggle a tool as favorite in the sidebar\n"
                    "Tab / Shift+Tab   Move between fields\n")
        text.configure(state="disabled")

    def show_about(self):
        messagebox.showinfo("About DevToolbox",
                            f"DevToolbox {__version__}\n\n"
                            "A clean-room, offline developer toolbox: 100+ converters,\n"
                            "formatters, validators, encoders, generators and utilities\n"
                            "for JSON, XML, YAML, CSV, TSV, TOML and TOON.\n\n"
                            "Everything runs locally on your machine.\n"
                            "Builds on open-source libraries (see vendor/).")

    def _on_close(self):
        try:
            geom = self.root.geometry()
        except tk.TclError:
            geom = ""
        self.state.save(geometry=geom)
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
