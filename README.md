# DevToolbox

[![CI](https://github.com/khalillaouini1997/devtoolbox/actions/workflows/ci.yml/badge.svg)](https://github.com/khalillaouini1997/devtoolbox/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

An offline desktop developer toolbox written from scratch in Python —
**181 tools** for converting, formatting, validating, encoding and
inspecting data (JSON, XML, YAML, CSV, TSV, TOML, TOON), plus code
generators, cryptography helpers, a regex tester, diff viewers, QR
tools, a REST client, network/MAC/IBAN/phone utilities, HTML/Markdown
previewers, and more. The same engine powers the desktop GUI
(Windows & Ubuntu), a CLI (159 text tools), and an MCP server for AI
assistants. Everything runs locally — no accounts, no telemetry.

This is an original clean-room implementation. It does not contain code,
assets or branding copied from any existing product.

![DevToolbox web GUI](docs/gui_preview.png)

## Features

- **Converters** — full pairwise matrix among JSON, XML, YAML, CSV, TSV,
  TOML, TOON (42) + CSV/TSV→HTML tables, XML→XSD, JSON→JSON Schema,
  base converter, list converter, Markdown→HTML, Roman numerals,
  text↔binary / NATO alphabet / `\uXXXX` escapes.
- **Code converters** — JSON→model classes in Java, C#, TypeScript,
  Python, Dart, Kotlin, Swift, Go; cURL→HTTP-client code in 11 languages.
- **Formatters & minifiers** — JSON, XML, YAML, TOML, TOON, SQL
  (full-parser via sqlglot), HTML, CSS, JavaScript.
- **Validators** — syntax + JSON Schema and XSD validation with
  source locations (external `http(s)/file` `$ref`s blocked).
- **Viewers** — tree/table browsers for structured data; text &
  structured JSON diff.
- **Encoders/decoders** — URL, Base64 (text + file, streamed), HTML
  entities, hex/ASCII, JWT (decode + HMAC verify), backslash escapes,
  number formats, slugify, SafeLinks decoder, email normalizer.
- **Cryptography** — multi-algorithm hashing (MD5/SHA-1/2/3/RIPEMD-160/
  HMAC, plus bcrypt), text/file encryption (AES-GCM, ChaCha20, RC4,
  3DES; PBKDF2 600k), password/secret-key generator, BIP39, OTP/TOTP,
  RSA key-pairs, password-strength analyser, PDF signature checker.
- **Utilities** — UUID/ULID/KSUID/Snowflake + validation, timestamps &
  date converter, date/age calculators, cron parser + crontab
  generator, chmod/umask, color conversion + contrast, unit converter,
  text-case, lorem ipsum, token counter (tiktoken), regex tester
  (PCRE-like), ETA/math/percentage calculators, benchmark builder.
- **Network & data** — IPv4 converter/range/subnet, IPv6 ULA, MAC
  generator + IEEE OUI lookup, IBAN validator/parser, phone parser &
  formatter, UA parser, MIME lookup, HTTP status codes.
- **Panels** — QR generator/reader, REST client, world clock,
  chronometer, device info, keycode info, camera recorder, emoji
  picker, HTML WYSIWYG editor, ASCII-art drawer, C/git/regex memos.

## Quick start

Requires Python 3.11+.

```sh
git clone https://github.com/khalillaouini1997/devtoolbox.git
cd devtoolbox
python3 -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Desktop GUI (Windows & Ubuntu)

The main GUI is a web frontend (HTML/CSS/JS + Monaco editor) rendered in
a native window by **pywebview** — WebView2 on Windows, WebKitGTK on
Ubuntu. The Tkinter GUI remains as a dependency-light fallback.

```sh
./run_web.sh            # web GUI (or: python3 -m devtoolbox.webapp)
./run.sh                # Tkinter fallback (or: python3 -m devtoolbox.app)
```

Ubuntu prerequisites for the web GUI (present on most desktop installs):
`sudo apt install gir1.2-webkit2-4.1 gir1.2-gtk-3.0 python3-gi libwebkit2gtk-4.1-0`.
Windows: install Python 3.11+; pywebview needs the Microsoft WebView2
runtime (preinstalled on Windows 11; use the Evergreen redistributable
on Windows 10). A `devtoolbox.desktop` launcher is included for GNOME
(`cp devtoolbox.desktop ~/.local/share/applications/`; adjust its
`Exec=` path to your clone).

### CLI

Same engine, 159 text tools. Input from a text argument, `--input FILE`,
or stdin; output to `--output FILE` or stdout. Validators exit 1 on
invalid input; binary file tools stream (`--input` required).

```sh
python3 -m devtoolbox.cli list
python3 -m devtoolbox.cli json-to-yaml '{"a":1}'
cat data.json | python3 -m devtoolbox.cli json-to-csv
python3 -m devtoolbox.cli hash --algorithms all "hello"
python3 -m devtoolbox.cli convert yaml toml -i in.yaml -o out.toml
python3 -m devtoolbox.cli base64-file-encode -i photo.png -o photo.b64
python3 -m devtoolbox.cli otp-generator --mode hotp --secret GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ --counter 0
python3 -m devtoolbox.cli activate <license-key>   # only if the build enables licensing
```

### MCP server

```sh
python3 -m devtoolbox.cli mcp
```

```json
{"mcpServers": {"devtoolbox": {"command": "python3", "args": ["-m", "devtoolbox.cli", "mcp"], "cwd": "/path/to/devtoolbox"}}}
```

## Packaging (per-OS bundles)

PyInstaller does not cross-compile — build on each target OS:

```sh
# Ubuntu
./scripts/build_linux.sh     # -> dist/DevToolbox/
# Windows (PowerShell)
.\scripts\build_windows.ps1  # -> dist\DevToolbox\DevToolbox.exe
```

## Layout

- `devtoolbox/engine.py` — pure text-transform engine (parsers,
  serializers, formatters, validators, encoders, hashing, IDs).
- `devtoolbox/generators.py` — JSON→code (8 languages), cURL→code
  (11 languages), JSON→Schema, XML→XSD.
- `devtoolbox/tools.py` — the tool registry (181 tools) driving GUI,
  CLI and MCP from one definition.
- `devtoolbox/licensing.py` — optional Ed25519 licensing (see below).
- `devtoolbox/cli.py` — argparse CLI + MCP stdio server.
- `devtoolbox/webapp.py` + `devtoolbox/webui/` — cross-platform
  pywebview GUI with a Monaco-based frontend (bridge API).
- `devtoolbox/app.py` — Tkinter fallback GUI.
- `devtoolbox/data/oui.json` — IEEE OUI vendor dataset (public registry).
- `scripts/license_keygen.py` / `license_sign.py` — issue license keys.
- `research/` — it-tools.tech crawl inventory, logic spec, comparison.
- `vendor/` — local wheels built from the pinned `requirements.txt`
  (git-ignored; re-create with `pip install --target vendor -r requirements.txt`).
- `.github/workflows/ci.yml` — CI on Ubuntu **and Windows**.

## Testing

```sh
python3 run_tests.py        # 178 checks: known-answer + regression tests
python3 test_all_tools.py   # every tool with its sample (exit ≠ 0 on failure)
python3 test_hardening.py   # empty/garbage sweeps, randomized round-trips, idempotence
```

CI runs all three suites on `ubuntu-latest` and `windows-latest`.

## Security notes

- Runs locally; tools process data on your machine. XML parsing is
  XXE-safe (no network, no entity/DTD resolution), YAML uses the safe
  loader, external schema `$ref`s are blocked, REST responses are
  capped at 10 MB.
- The benchmark builder executes the Python snippet *you* type, locally
  — only run code you wrote.
- License private keys (if you enable licensing) must never be
  committed; `license_keygen.py` keeps them outside the repo (0600).
- Generated CSVs are not sanitized against spreadsheet formula
  injection (`=`, `+`, `-`, `@` cells) — be careful with untrusted data.
- Dependencies are pinned in `requirements.txt`; audit regularly with
  `pip-audit -r requirements.txt`.

## Licensing (optional, disabled by default)

Every tool is available by default. Publishers can enable gating: run
`scripts/license_keygen.py` once (private key stays outside the repo),
ship a `devtoolbox/license_config.json` containing the public key, and
issue keys with `scripts/license_sign.py`. Users activate via the web
GUI's License dialog or `devtoolbox activate <key>`; CLI stops with
exit 77 and MCP returns an error for locked tools. Free set: timestamp,
date calculator, cron parser, chmod calculator, UUID tools, JSON→XML.
The Tkinter fallback is not gated (the web GUI is the shipped shell).

## Known limits

- SQL formatting uses sqlglot (full parser) up to 256 KB; larger inputs
  use the fast built-in keyword formatter.
- TOON covers objects, uniform tables, scalar/nested/empty lists and
  quoted keys/fields; tab/pipe delimiter variants are not supported.
- Token counting is exact via vendored `tiktoken`; its encoding files
  download on first use per encoding (offline first run falls back to a
  ~4 chars/token estimate).
- JSON Schema: fast path (first error) on large instances, all errors
  via the reference validator on small ones (≤200 KB).
- Regex tester uses the PCRE-like `regex` module when available
  (Python `re` fallback). It has no execution timeout — avoid
  catastrophic patterns on huge texts.
- Camera/emoji-picker/WYSIWYG/device-info/keycode panels are web-GUI
  features; the Tkinter fallback shows notes for those.
- One tab per tool in Tkinter; duplicated tabs in the web GUI.

## License

MIT — see [LICENSE](LICENSE). Third-party dependencies keep their own
licenses (see `requirements.txt`); the IEEE OUI dataset in
`devtoolbox/data/oui.json` comes from the public IEEE registry.
