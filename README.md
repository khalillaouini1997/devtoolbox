# DevToolbox (clean-room)

An offline desktop developer toolbox written from scratch in Python —
126 tools for converting, formatting, validating, encoding and
inspecting data (JSON, XML, YAML, CSV, TSV, TOML, TOON), plus code
generators, cryptography helpers, a regex tester, diff viewer,
QR generator/reader, a REST client, HTML/Markdown previewers and a
world clock. The same engine powers the GUI, a CLI and an MCP server.

This is an original implementation built to a functional spec. It does
not contain code, assets or branding copied from any existing product.

## Run

### Desktop GUI — cross-platform (Windows & Ubuntu)

The main GUI is a web frontend (HTML/CSS/JS + Monaco editor) rendered in
a native window by **pywebview**: WebView2 on Windows, WebKitGTK on
Ubuntu. The same frontend and Python engine run on both OSes; the
Tkinter GUI (`./run.sh`) remains as a dependency-free fallback.

```sh
cd ~/devtoolbox
./run_web.sh            # or: python3 -m devtoolbox.webapp
```

Ubuntu prerequisites for the web GUI (already present on most desktop
installs): `sudo apt install gir1.2-webkit2-4.1 gir1.2-gtk-3.0 python3-gi libwebkit2gtk-4.1-0`
Windows: Python 3.11+; pywebview needs the Microsoft WebView2 runtime
(preinstalled on Windows 11; on Windows 10 install the Evergreen
redistributable). The Tkinter fallback needs nothing beyond Python.

Packaging (build on each OS — PyInstaller does not cross-compile):

```sh
pip install pyinstaller
# Windows (PowerShell):
pyinstaller --noconfirm --windowed --name DevToolbox --add-data "devtoolbox/webui;devtoolbox/webui" --add-data "vendor;vendor" --collect-all webview webapp_entry.py
# Ubuntu:
pyinstaller --noconfirm --windowed --name DevToolbox --add-data "devtoolbox/webui:devtoolbox/webui" --add-data "vendor:vendor" --collect-all webview webapp_entry.py
```

A `devtoolbox.desktop` launcher file is included (points at
`run_web.sh`) — copy it to `~/.local/share/applications/` to pin it in
your app grid. Screenshot of the web GUI: `docs/gui_preview.png`.

CLI (same tools; input from argument, `--input FILE`, or stdin):

```sh
python3 -m devtoolbox.cli list
python3 -m devtoolbox.cli json-to-yaml '{"a":1}'
cat data.json | python3 -m devtoolbox.cli json-to-csv
python3 -m devtoolbox.cli hash --algorithms all "hello"
python3 -m devtoolbox.cli convert yaml toml -i in.yaml -o out.toml
```

MCP server (stdio, for AI assistants):

```sh
python3 -m devtoolbox.cli mcp
# config: {"mcpServers": {"devtoolbox": {"command": "python3",
#            "args": ["-m", "devtoolbox.cli", "mcp"], "cwd": "/home/khalil/devtoolbox"}}}
```

## Layout

- `devtoolbox/engine.py` — pure text-transform engine (parsers,
  serializers, formatters, validators, encoders, hashing, IDs).
- `devtoolbox/generators.py` — JSON→code (8 languages), cURL→code
  (11 languages), JSON→Schema, XML→XSD.
- `devtoolbox/tools.py` — the tool registry (126 tools) driving GUI,
  CLI and MCP from one definition.
- `devtoolbox/cli.py` — argparse CLI + MCP stdio server.
- `devtoolbox/app.py` — Tkinter desktop GUI (fallback; sidebar, tabs,
  command palette, specialized panels).
- `devtoolbox/webapp.py` + `devtoolbox/webui/` — cross-platform pywebview
  GUI with a Monaco-based frontend (same engine, bridge API).
- `vendor/` — third-party Python wheels (PyYAML, jsonschema,
  fastjsonschema, xmlschema, lxml, cryptography, Pillow, segno,
  zxing-cpp, markdown, pywebview), installed locally from the pinned
  `requirements.txt`; nothing was installed system-wide. Re-vendor with
  `pip install --target vendor -r requirements.txt`. A test asserts
  `lxml` is present so XML paths can't silently fall back to slow
  pure-Python handling (the engine also warns once if lxml is missing).
- `.github/workflows/ci.yml` — CI on Ubuntu **and Windows** (tests +
  all-tools smoke + CLI smoke) using `requirements.txt`.
- `scripts/build_linux.sh` / `scripts/build_windows.ps1` — PyInstaller
  onedir builds per OS (with lxml/webview collection).
- `run_tests.py` — self-check: `python3 run_tests.py`

## Shortcuts / limits (deliberate v1 simplifications)

- No licensing of any kind — every tool is available.
- SQL formatter is a keyword/indentation formatter, not a full parser.
- TOON support covers the common shapes (objects, uniform tables,
  scalar lists, nested lists) rather than every edge of the spec.
- Token counting falls back to a ~4 chars/token estimate unless the
  optional `tiktoken` package is installed.
- JSON Schema validation uses fastjsonschema when available (much faster
  on large instances; reports the first error only). Schemas it cannot
  compile fall back to the reference `jsonschema` validator, which
  reports all errors.
- Regex tester uses Python `re` flavor (not PCRE).
- HTML/Markdown preview renders in your system browser.
- One tab per tool (no duplicated tabs).
