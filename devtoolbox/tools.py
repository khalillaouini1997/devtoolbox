"""Tool registry for DevToolbox (clean-room).

One registry drives the GUI sidebar/tabs, the CLI subcommands and the
MCP server tool list. Text tools are pure text+options -> text functions.
"""
import ast
import base64
import difflib
import hashlib
import hmac as hmac_module
import io
import ipaddress
import json
import math
import os
import re
import secrets
import statistics
import string
import sys
import time as time_module
import unicodedata
import urllib.error
import urllib.request
import uuid as uuid_module
from datetime import date, datetime, time, timedelta, timezone
from calendar import monthrange

from . import engine
from .engine import ToolError
from . import generators

CATEGORIES = ["Converters", "Code Converters", "Formatters", "Minifiers",
              "Validators", "Viewers", "Encoders/Decoders", "Cryptography",
              "Utilities", "Network", "QR Code", "REST Client", "Previewers"]

FMT_TITLES = {"json": "JSON", "xml": "XML", "yaml": "YAML", "csv": "CSV",
              "tsv": "TSV", "toml": "TOML", "toon": "TOON"}

SAMPLES = {
    "json": '[\n  {"id": 1, "name": "Alice", "role": "Admin"},\n  {"id": 2, "name": "Bob", "role": "User"}\n]',
    "yaml": "- id: 1\n  name: Alice\n  role: Admin\n- id: 2\n  name: Bob\n  role: User",
    "xml": '<users>\n  <user id="1"><name>Alice</name><role>Admin</role></user>\n  <user id="2"><name>Bob</name><role>User</role></user>\n</users>',
    "csv": "id,name,role\n1,Alice,Admin\n2,Bob,User",
    "tsv": "id\tname\trole\n1\tAlice\tAdmin\n2\tBob\tUser",
    "toml": 'title = "Sample"\n\n[owner]\nname = "Alice"\nrole = "Admin"',
    "toon": "users[2]{id,name,role}:\n  1,Alice,Admin\n  2,Bob,User",
    "sql": "select id, name from users where role = 'Admin' order by name limit 10;",
    "curl": "curl -X POST https://api.example.com/users -H \"Content-Type: application/json\" -d '{\"name\": \"Alice\"}'",
    "html": "<h1>Welcome</h1>\n<p>This is a simple HTML sample.</p>",
    "md": "# Sample Markdown\n\nThis is a *sample* document.\n\n- Point A\n- Point B",
    "jwt": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIiwiaWF0IjoxNTE2MjM5MDIyfQ.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
}


class Tool:
    def __init__(self, id, title, category, kind="text", description="",
                 func=None, options=(), sample="", file_mode=None, auto=True):
        self.id = id
        self.title = title
        self.category = category
        self.kind = kind
        self.description = description
        self.func = func
        self.options = list(options)
        self.sample = sample
        self.file_mode = file_mode      # None | "encode_file" | "decode_file"
        self.auto = auto

    def defaults(self):
        return {o["name"]: o.get("default", "") for o in self.options}


def opt(name, label, type="text", default="", choices=None, help=""):
    o = {"name": name, "label": label, "type": type, "default": default, "help": help}
    if choices:
        o["choices"] = list(choices)
    return o


INDENT_OPT = opt("indent", "Indent", "choice", "2", ["2", "4", "tab"])
PRETTY_OPT = opt("pretty", "Pretty-print", "bool", True)

TOOLS = []


def _add(tool):
    TOOLS.append(tool)
    return tool


def tool_by_id(tid):
    for t in TOOLS:
        if t.id == tid:
            return t
    return None


# ---------------------------------------------------------------- helpers

def _conv_func(a, b):
    def run(text, o):
        return engine.convert(a, b, text, indent=o.get("indent", "2"),
                              pretty=o.get("pretty", True), lenient=o.get("lenient", False))
    return run


def csv_tsv_to_html(text, fmt="csv"):
    rows = engine.parse_format(fmt, text)
    if not rows:
        return "<table></table>\n"
    fields = list(rows[0].keys())
    parts = ["<table>", "  <thead>", "    <tr>" + "".join(
        f"<th>{engine.html_module.escape(str(f))}</th>" for f in fields) + "</tr>", "  </thead>", "  <tbody>"]
    for r in rows:
        parts.append("    <tr>" + "".join(
            f"<td>{engine.html_module.escape(engine.scalar_to_str(r.get(f, '')))}</td>" for f in fields) + "</tr>")
    parts += ["  </tbody>", "</table>"]
    return "\n".join(parts) + "\n"


def _parse_date(value, label="date"):
    v = (value or "").strip()
    if not v:
        raise ToolError(f"Enter a {label} (YYYY-MM-DD).")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00")).date()
    except ValueError:
        raise ToolError(f"Cannot parse {label}: {value!r} (try YYYY-MM-DD)")


def _add_months(d, months):
    total = (d.year * 12 + (d.month - 1)) + months
    year, month = divmod(total, 12)
    month += 1
    day = min(d.day, monthrange(year, month)[1])
    return date(year, month, day)


def _date_breakdown(start, end):
    if end < start:
        start, end = end, start
    years = end.year - start.year
    anchor = _add_months(start, years * 12)
    if anchor > end:
        years -= 1
        anchor = _add_months(start, years * 12)
    months = 0
    while months < 12:
        nxt = _add_months(anchor, months + 1)
        if nxt <= end:
            months += 1
        else:
            break
    anchor = _add_months(anchor, months)
    days = (end - anchor).days
    return years, months, days


# ---------------------------------------------------------------- converters (matrix)

for a in engine.FORMATS:
    for b in engine.FORMATS:
        if a == b:
            continue
        opts = [INDENT_OPT, PRETTY_OPT]
        if a == "json":
            opts.append(opt("lenient", "Lenient JSON (allow YAML-style)", "bool", False))
        _add(Tool(f"{a}-to-{b}", f"{FMT_TITLES[a]} to {FMT_TITLES[b]} Converter",
                  "Converters", description=f"Convert {FMT_TITLES[a]} to {FMT_TITLES[b]}.",
                  func=_conv_func(a, b), options=opts, sample=SAMPLES[a]))

for fmt in ("csv", "tsv"):
    _add(Tool(f"{fmt}-to-html", f"{FMT_TITLES[fmt]} to HTML Table Converter", "Converters",
              description=f"Convert {FMT_TITLES[fmt]} to an HTML table.",
              func=(lambda f: lambda t, o: csv_tsv_to_html(t, f))(fmt), sample=SAMPLES[fmt]))

_add(Tool("xml-to-xsd", "XML to XSD Converter", "Converters",
          description="Generate an XSD schema from a sample XML document.",
          func=lambda t, o: generators.xml_to_xsd(t), sample=SAMPLES["xml"]))

_add(Tool("json-to-schema", "JSON to Schema Generator", "Converters",
          description="Generate a JSON Schema (2020-12) from a sample JSON document.",
          func=lambda t, o: generators.json_to_schema(engine.parse_format("json", t)),
          sample=SAMPLES["json"]))


# ---------------------------------------------------------------- code converters

def _json_code_func(lang):
    def run(text, o):
        data = engine.parse_format("json", text, lenient=o.get("lenient", False))
        return generators.json_to_code(data, lang, root_name=o.get("root_name") or "Root")
    return run


_JSON_LANG_TITLES = {"java": "Java", "csharp": "C#", "typescript": "TypeScript",
                     "python": "Python", "dart": "Dart", "kotlin": "Kotlin",
                     "swift": "Swift", "go": "Go"}
for lang in generators.JSON_CODE_LANGS:
    _add(Tool(f"json-to-{lang}", f"JSON to {_JSON_LANG_TITLES[lang]} Classes", "Code Converters",
              description=f"Generate {_JSON_LANG_TITLES[lang]} classes from JSON.",
              func=_json_code_func(lang),
              options=[opt("root_name", "Root class name", "text", "Root"),
                       opt("lenient", "Lenient JSON", "bool", False)],
              sample=SAMPLES["json"]))

_CURL_LANG_TITLES = {"csharp": "C#", "go": "Go", "java": "Java", "javascript": "JavaScript",
                     "kotlin": "Kotlin", "php": "PHP", "python": "Python", "ruby": "Ruby",
                     "rust": "Rust", "swift": "Swift", "typescript": "TypeScript"}
for lang in generators.CURL_CODE_LANGS:
    _add(Tool(f"curl-to-{lang}", f"cURL to {_CURL_LANG_TITLES[lang]}", "Code Converters",
              description=f"Turn a cURL command into {_CURL_LANG_TITLES[lang]} HTTP client code.",
              func=(lambda l: lambda t, o: generators.curl_to_code(generators.parse_curl(t), l))(lang),
              sample=SAMPLES["curl"]))



# ---------------------------------------------------------------- formatters / minifiers

def _formatter(tid, title, desc, fn, fmt_sample, opts=()):
    _add(Tool(tid, title, "Formatters", description=desc, func=fn,
              options=list(opts), sample=fmt_sample))


_formatter("json-format", "JSON Formatter", "Pretty-print JSON.",
            lambda t, o: engine.format_json(t, o.get("indent", "2")), SAMPLES["json"], [INDENT_OPT])
_formatter("xml-format", "XML Formatter", "Pretty-print XML.",
            lambda t, o: engine.format_xml(t, o.get("indent", "2")), SAMPLES["xml"], [INDENT_OPT])
_formatter("yaml-format", "YAML Formatter", "Normalise and pretty-print YAML.",
            lambda t, o: engine.format_yaml(t, o.get("indent", "2")), SAMPLES["yaml"], [INDENT_OPT])
_formatter("toml-format", "TOML Formatter", "Normalise TOML layout.",
            lambda t, o: engine.format_toml(t), SAMPLES["toml"])
_formatter("toon-format", "TOON Formatter", "Normalise TOON layout.",
            lambda t, o: engine.format_toon(t, o.get("indent", "2")), SAMPLES["toon"], [INDENT_OPT])
_formatter("sql-format", "SQL Formatter", "Format SQL statements.",
            lambda t, o: engine.format_sql(t, o.get("uppercase", True)), SAMPLES["sql"],
            [opt("uppercase", "Uppercase keywords", "bool", True)])
_formatter("html-format", "HTML Formatter", "Pretty-print HTML.",
            lambda t, o: engine.format_html(t, o.get("indent", "2")), SAMPLES["html"], [INDENT_OPT])
_formatter("css-format", "CSS Formatter", "Format CSS.",
            lambda t, o: engine.format_css(t),
            "body { color: #333; font-family: sans-serif; }\n.btn { background: #007bff; }")
_formatter("js-format", "JavaScript Formatter", "Format JavaScript.",
            lambda t, o: engine.format_js(t),
            'function greet(name) { console.log("Hello, " + name); }\ngreet("World");')

_add(Tool("json-minify", "JSON Minifier", "Minifiers", description="Minify JSON.",
          func=lambda t, o: engine.minify_json(t), sample=SAMPLES["json"]))
_add(Tool("xml-minify", "XML Minifier", "Minifiers", description="Minify XML.",
          func=lambda t, o: engine.minify_xml(t), sample=SAMPLES["xml"]))
_add(Tool("toml-minify", "TOML Minifier", "Minifiers",
          description="Minify TOML by removing comments and unnecessary whitespace.",
          func=lambda t, o: engine.minify_toml(t), sample=SAMPLES["toml"]))


# ---------------------------------------------------------------- validators

def _validator_func(fmt):
    def run(text, o):
        schema = o.get("schema", "") or ""
        kind = o.get("schema_kind", "auto")
        if schema and kind == "auto":
            kind = "xsd" if fmt == "xml" else "jsonschema"
        errors = engine.validate_format(fmt, text, schema, "" if kind == "auto" else kind)
        if errors:
            raise ToolError("\n".join(errors))
        return "Valid ✓\n"
    return run


for fmt, title in [("json", "JSON"), ("xml", "XML"), ("yaml", "YAML"),
                   ("toml", "TOML"), ("toon", "TOON")]:
    sample = SAMPLES[fmt]
    desc = (f"Check {title} syntax" + (" and an optional schema." if fmt in ("json", "yaml", "xml") else "."))
    _add(Tool(f"{fmt}-validate", f"{title} Validator", "Validators", description=desc,
              func=_validator_func(fmt),
              options=[opt("schema", "Schema (JSON Schema or XSD, optional)", "multi", ""),
                       opt("schema_kind", "Schema type", "choice", "auto", ["auto", "jsonschema", "xsd"])],
              sample=sample))


# ---------------------------------------------------------------- viewers

for fmt in engine.FORMATS:
    _add(Tool(f"{fmt}-viewer", f"{FMT_TITLES[fmt]} Viewer", "Viewers", kind="viewer",
              description=f"Browse {FMT_TITLES[fmt]} as a tree.",
              func=lambda t, o, f=fmt: json.dumps(engine.parse_format(f, t), indent=2, ensure_ascii=False),
              sample=SAMPLES[fmt]))


# ---------------------------------------------------------------- encoders / decoders

def _enc(tid, title, desc, fn, sample="", opts=(), file_mode=None):
    _add(Tool(tid, title, "Encoders/Decoders", description=desc, func=fn,
              options=list(opts), sample=sample, file_mode=file_mode))


_enc("url-encode", "URL Encoder", "Percent-encode text for use in a URL.",
     lambda t, o: engine.url_encode(t, o.get("safe", "-_.~")) + "\n", "https://example.com/a b?x=1&y=2",
     [opt("safe", "Safe characters", "text", "-_.~")])
_enc("url-decode", "URL Decoder", "Decode percent-encoded text.",
     lambda t, o: engine.url_decode(t) + "\n", "https%3A%2F%2Fexample.com%2Fa%20b%3Fx%3D1%26y%3D2")
_enc("url-parser", "URL Parser", "Split a URL into scheme/host/path/query parts.",
     lambda t, o: engine.url_parse(t), "https://user@example.com:8080/path?q=1&name=Ann#frag")
_enc("base64-encode", "Base64 Encoder", "Encode UTF-8 text as Base64.",
     lambda t, o: engine.base64_encode(t) + "\n", "Hello, World!")
_enc("base64-decode", "Base64 Decoder", "Decode Base64 into UTF-8 text.",
     lambda t, o: engine.base64_decode(t) + ("\n" if not t.endswith("\n") else ""), "SGVsbG8sIFdvcmxkIQ==")
_enc("base64-file-encode", "Base64 File Encoder", "Encode a file's bytes as Base64.",
     lambda t, o: t.strip() + "\n", "", file_mode="encode_file")
_enc("base64-file-decode", "Base64 File Decoder", "Decode Base64 text back to a file.",
     lambda t, o: "Use Save output to write the decoded bytes to a file.\n", "", file_mode="decode_file")
_enc("html-entity-encode", "HTML Entity Encoder", "Escape text as HTML entities.",
     lambda t, o: engine.html_entity_encode(t) + "\n", '<a href="x">Tom & Jerry</a>')
_enc("html-entity-decode", "HTML Entity Decoder", "Decode HTML entities.",
     lambda t, o: engine.html_entity_decode(t) + "\n", "&lt;a href=&quot;x&quot;&gt;Tom &amp; Jerry&lt;/a&gt;")
_enc("hex-encode", "Hex Encoder", "Convert text to hexadecimal bytes.",
     lambda t, o: engine.hex_encode(t, o.get("style", "plain")) + "\n", "Hello",
     [opt("style", "Style", "choice", "plain", ["plain", "spaces", "0x", "backslash"])])
_enc("hex-decode", "Hex Decoder", "Convert hexadecimal bytes (spaces, 0x and \\x allowed) to text.",
     lambda t, o: engine.hex_decode(t) + "\n", "48 65 6c 6c 6f")
_enc("hex-ascii-converter", "Hex/ASCII Converter", "Convert between hex bytes and ASCII text.",
     lambda t, o: engine.hex_encode(t) + "\n" if o.get("mode") == "encode" else engine.hex_decode(t) + "\n",
     "Hello", [opt("mode", "Mode", "choice", "encode", ["encode", "decode"])])
_enc("jwt-decoder", "JWT Decoder", "Decode a JWT and optionally verify an HMAC signature.",
     lambda t, o: engine.jwt_decode(t, o.get("secret", ""), o.get("verify", False)), SAMPLES["jwt"],
     [opt("secret", "HMAC secret (for verification)", "text", ""),
      opt("verify", "Verify signature", "bool", False)])
_enc("backslash-escape", "Backslash Escape", "Escape special characters for a string literal.",
     lambda t, o: engine.backslash_escape(t) + "\n", 'Say "hi"\n\tpath\\file')
_enc("backslash-unescape", "Backslash Unescape", "Unescape a string literal.",
     lambda t, o: engine.backslash_unescape(t) + "\n", 'Say \\"hi\\"\\n\\tpath\\\\file')
_enc("number-format-converter", "Number Format Converter", "Convert a number between decimal/hex/octal/binary.",
     lambda t, o: engine.number_format(t, o.get("input_base", "auto")), "255",
     [opt("input_base", "Input base", "choice", "auto", ["auto", "dec", "hex", "oct", "bin"])])


# ---------------------------------------------------------------- cryptography

_add(Tool("hash", "Hash Generator", "Cryptography",
          description="Hash text with MD5, SHA-1/2/3, RIPEMD-160 or HMAC.",
          func=lambda t, o: engine.hash_text(t, o.get("algorithms", "sha256"), o.get("format", "hex"),
                                             o.get("hmac_key", ""), o.get("trim", True)),
          options=[opt("algorithms", "Algorithms (comma-separated or 'all')", "text", "sha256"),
                   opt("format", "Digest encoding", "choice", "hex", ["hex", "hex-upper", "base64"]),
                   opt("hmac_key", "HMAC key (optional)", "text", ""),
                   opt("trim", "Trim surrounding whitespace", "bool", True)],
          sample="hello world", auto=False))


def _encrypt(text, o):
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.padding import PKCS7
    except ImportError:
        raise ToolError("The 'cryptography' library is not available (vendor/ missing).")
    password = o.get("password", "")
    if not password:
        raise ToolError("Enter an encryption password/key.")
    algo = o.get("algorithm", "aes")
    action = o.get("action", "encrypt")
    salt = os.urandom(16)
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=600_000)
    key = kdf.derive(password.encode())
    raw = text.encode("utf-8")
    if action == "encrypt":
        if algo == "aes":
            nonce = os.urandom(12)
            enc = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
            ct = enc.update(raw) + enc.finalize()
            blob = salt + nonce + enc.tag + ct
        elif algo == "chacha20":
            from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
            nonce = os.urandom(12)
            ct = ChaCha20Poly1305(key).encrypt(nonce, raw, None)
            blob = salt + nonce + ct
        elif algo == "rc4":
            try:
                from cryptography.hazmat.decrepit.ciphers.algorithms import ARC4
            except ImportError:
                from cryptography.hazmat.primitives.ciphers.algorithms import ARC4
            enc = Cipher(ARC4(key[:16]), None).encryptor()
            blob = salt + enc.update(raw) + enc.finalize()
        elif algo == "des3":
            from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
            iv = os.urandom(8)
            padder = PKCS7(64).padder()
            padded = padder.update(raw) + padder.finalize()
            enc = Cipher(TripleDES(key[:24]), modes.CBC(iv)).encryptor()
            blob = salt + iv + enc.update(padded) + enc.finalize()
        else:
            raise ToolError(f"Unknown algorithm: {algo}")
        return base64.b64encode(blob).decode() + "\n"
    # decrypt
    try:
        blob = base64.b64decode(re.sub(r"\s+", "", text))
    except Exception as e:
        raise ToolError(f"Invalid encrypted input (Base64 expected): {e}")
    use_salt, rest = blob[:16], blob[16:]
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=use_salt, iterations=600_000)
    key = kdf.derive(password.encode())
    try:
        if algo == "aes":
            nonce, tag, ct = rest[:12], rest[12:28], rest[28:]
            dec = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
            out = dec.update(ct) + dec.finalize()
        elif algo == "chacha20":
            from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
            out = ChaCha20Poly1305(key).decrypt(rest[:12], rest[12:], None)
        elif algo == "rc4":
            try:
                from cryptography.hazmat.decrepit.ciphers.algorithms import ARC4
            except ImportError:
                from cryptography.hazmat.primitives.ciphers.algorithms import ARC4
            dec = Cipher(ARC4(key[:16]), None).decryptor()
            out = dec.update(rest) + dec.finalize()
        elif algo == "des3":
            from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
            iv, ct = rest[:8], rest[8:]
            dec = Cipher(TripleDES(key[:24]), modes.CBC(iv)).decryptor()
            padded = dec.update(ct) + dec.finalize()
            unpadder = PKCS7(64).unpadder()
            out = unpadder.update(padded) + unpadder.finalize()
        else:
            raise ToolError(f"Unknown algorithm: {algo}")
    except ToolError:
        raise
    except Exception as e:
        raise ToolError(f"Decryption failed (wrong key or algorithm?): {e}")
    return out.decode("utf-8") + "\n"


_add(Tool("encryption", "Encryption", "Cryptography",
          description="Encrypt and decrypt text (AES-GCM, ChaCha20, RC4, 3DES).",
          func=_encrypt,
          options=[opt("action", "Action", "choice", "encrypt", ["encrypt", "decrypt"]),
                   opt("algorithm", "Algorithm", "choice", "aes", ["aes", "chacha20", "rc4", "des3"]),
                   opt("password", "Password / key", "text", "")],
          sample="Secret message", auto=False))


def _passwords(text, o):
    mode = o.get("mode", "password")
    count = max(1, min(100, int(o.get("count", 5))))
    length = max(1, int(o.get("length", 16)))
    if mode == "secret-key":
        return "".join(secrets.token_hex(max(1, length // 2)) if i == 0 else "" for i in range(1)) + \
            "".join("\n" + secrets.token_hex(max(1, length // 2)) for _ in range(count - 1)) + "\n"
    alphabet = string.ascii_lowercase
    if o.get("include_upper", True):
        alphabet += string.ascii_uppercase
    if o.get("include_digits", True):
        alphabet += string.digits
    if o.get("include_symbols", True):
        alphabet += "!@#$%^&*()-_=+[]{}<>?"
    return "".join("".join(secrets.choice(alphabet) for _ in range(length)) + "\n" for _ in range(count))


_add(Tool("password-generator", "Password / Secret Key Generator", "Cryptography",
          description="Generate cryptographically strong passwords and secret tokens.",
          func=_passwords,
          options=[opt("mode", "Mode", "choice", "password", ["password", "secret-key"]),
                   opt("length", "Length (secret-key: hex chars)", "int", 16),
                   opt("count", "Count", "int", 5),
                   opt("include_upper", "Include uppercase", "bool", True),
                   opt("include_digits", "Include digits", "bool", True),
                   opt("include_symbols", "Include symbols", "bool", True)],
          sample="", auto=False))


# ---------------------------------------------------------------- utilities

def _timestamp(text, o):
    tz = o.get("timezone", "UTC")
    if tz == "Local":
        tz = str(datetime.now().astimezone().tzinfo) or "UTC"
    return engine.convert_timestamp(text, tz)


_TZ_CHOICES = ["UTC", "Local", "Africa/Tunis", "Africa/Algiers", "Africa/Cairo",
               "Europe/Paris", "Europe/London", "America/New_York", "America/Chicago",
               "America/Los_Angeles", "Asia/Dubai", "Asia/Karachi", "Asia/Kolkata",
               "Asia/Singapore", "Asia/Tokyo", "Australia/Sydney"]
_add(Tool("timestamp", "Timestamp Converter", "Utilities",
          description="Convert between Unix timestamps and dates.",
          func=_timestamp,
          options=[opt("timezone", "Display timezone", "choice", "UTC", _TZ_CHOICES)],
          sample="1710000000", auto=False))


_add(Tool("uuid", "UUID / ULID Generator", "Utilities",
          description="Generate UUIDs (v1/v4/v5/v6/v7/v8), ULIDs, KSUIDs or Snowflake IDs.",
          func=lambda t, o: engine.generate_ids(o.get("type", "v4"), int(o.get("count", 1)),
                                                 o.get("hyphens", True), o.get("uppercase", False),
                                                 o.get("namespace", "url"), o.get("name", "example.com"),
                                                 int(o.get("worker_id", 0))),
          options=[opt("type", "ID type", "choice", "v4",
                       ["v1", "v4", "v5", "v6", "v7", "v8", "ulid", "nil", "max", "ksuid", "snowflake"]),
                   opt("count", "Count (1-1000)", "int", 1),
                   opt("namespace", "v5 namespace (url/dns/oid/x500 or UUID)", "text", "url"),
                   opt("name", "v5 name", "text", "example.com"),
                   opt("hyphens", "Keep hyphens", "bool", True),
                   opt("uppercase", "Uppercase", "bool", False),
                   opt("worker_id", "Snowflake worker id", "int", 0)],
          sample="", auto=False))


def _uuid_validate(text, o):
    lines = []
    for raw in text.splitlines():
        v = raw.strip()
        if not v:
            continue
        try:
            u = uuid_module.UUID(v)
            lines.append(f"{v}: valid (version {u.version}, variant {u.variant})")
        except Exception:
            lines.append(f"{v}: invalid")
    if not lines:
        raise ToolError("Enter at least one UUID.")
    return "\n".join(lines) + "\n"


_add(Tool("uuid-validate", "UUID Validator", "Utilities", description="Validate UUIDs.",
          func=_uuid_validate, sample="550e8400-e29b-41d4-a716-446655440000\nnot-a-uuid"))


def _split_words(text):
    words = []
    for chunk in re.split(r"[^A-Za-z0-9]+", text):
        if not chunk:
            continue
        parts = re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z][a-z0-9]*|[a-z0-9]+", chunk)
        words.extend(p.lower() for p in parts if p)
    return words


def _text_case(text, o):
    target = o.get("target", "snake_case")
    words = _split_words(text.strip())
    if not words:
        return ""
    def cap(w):
        return w[:1].upper() + w[1:].lower()
    if target == "camelCase":
        out = words[0] + "".join(cap(w) for w in words[1:])
    elif target == "PascalCase":
        out = "".join(cap(w) for w in words)
    elif target == "snake_case":
        out = "_".join(words)
    elif target == "SCREAMING_SNAKE_CASE":
        out = "_".join(words).upper()
    elif target == "kebab-case":
        out = "-".join(words)
    elif target == "SCREAMING-KEBAB-CASE":
        out = "-".join(words).upper()
    elif target == "Title Case":
        out = " ".join(cap(w) for w in words)
    elif target == "Sentence case":
        s = " ".join(words)
        out = s[:1].upper() + s[1:]
    elif target == "UPPERCASE":
        out = text.upper()
    elif target == "lowercase":
        out = text.lower()
    elif target == "aLtErNaTiNg cAsE":
        out = "".join(c.upper() if i % 2 else c.lower() for i, c in enumerate(text))
    else:
        out = text
    return out + "\n"


_add(Tool("text-case", "Text Case Converter", "Utilities",
          description="Convert text between camelCase, snake_case, kebab-case, etc.",
          func=_text_case,
          options=[opt("target", "Target case", "choice", "snake_case",
                       ["camelCase", "PascalCase", "snake_case", "SCREAMING_SNAKE_CASE",
                        "kebab-case", "SCREAMING-KEBAB-CASE", "Title Case", "Sentence case",
                        "UPPERCASE", "lowercase", "aLtErNaTiNg cAsE"])],
          sample="convert this Text to snake-case_example"))


_LOREM_WORDS = ("lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor "
                "incididunt ut labore et dolore magna aliqua enim ad minim veniam quis nostrud "
                "exercitation ullamco laboris nisi aliquip ex ea commodo consequat duis aute "
                "irure in reprehenderit voluptate velit esse cillum fugiat nulla pariatur "
                "excepteur sint occaecat cupidatat non proident sunt culpa qui officia deserunt "
                "mollit anim id est laborum perspiciatis unde omnis iste natus error voluptatem "
                "accusantium doloremque laudantium totam rem aperiam eaque ipsa quae ab illo "
                "inventore veritatis et quasi architecto beatae vitae dicta explicabo nemo enim").split()


def _lorem(text, o):
    paras = max(1, min(50, int(o.get("paragraphs", 3))))
    sents = max(1, min(20, int(o.get("sentences", 4))))
    out = []
    for _ in range(paras):
        ss = []
        for _ in range(sents):
            n = secrets.randbelow(8) + 5
            words = [secrets.choice(_LOREM_WORDS) for _ in range(n)]
            s = " ".join(words)
            ss.append(s[:1].upper() + s[1:] + ".")
        out.append(" ".join(ss))
    return "\n\n".join(out) + "\n"


_add(Tool("lorem-ipsum", "Lorem Ipsum Generator", "Utilities",
          description="Generate placeholder lorem ipsum text.",
          func=_lorem,
          options=[opt("paragraphs", "Paragraphs", "int", 3),
                   opt("sentences", "Sentences per paragraph", "int", 4)],
          sample="", auto=False))


def _token_counter(text, o):
    # tiktoken is vendored; its BPE encoding files download on first use per
    # encoding, so offline first-runs fall back to the ~4 chars/token estimate.
    chars = len(text)
    words = len(text.split())
    lines = text.count("\n") + (1 if text else 0)
    try:
        import tiktoken
        enc_name = {"cl100k (GPT-4o/GPT-4)": "cl100k_base", "o200k (GPT-4o)": "o200k_base",
                    "gpt2": "gpt2"}.get(o.get("encoding", "cl100k (GPT-4o/GPT-4)"), "cl100k_base")
        tokens = len(tiktoken.get_encoding(enc_name).encode(text))
        note = f"(exact, tiktoken {o.get('encoding')})"
    except Exception:
        tokens = math.ceil(chars / 4) if chars else 0
        note = "(estimate: ~4 chars/token; install tiktoken for exact counts)"
    return (f"characters: {chars}\nwords: {words}\nlines: {lines}\n"
            f"tokens: {tokens} {note}\n")


_add(Tool("token-counter", "Token Counter", "Utilities",
          description="Count characters, words and (estimated) LLM tokens.",
          func=_token_counter,
          options=[opt("encoding", "Encoding", "choice", "cl100k (GPT-4o/GPT-4)",
                       ["cl100k (GPT-4o/GPT-4)", "o200k (GPT-4o)", "gpt2"])],
          sample="The quick brown fox jumps over the lazy dog."))


UNITS = {
    "length": {"mm": 1, "cm": 10, "m": 1000, "km": 1_000_000, "in": 25.4, "ft": 304.8, "yd": 914.4, "mi": 1_609_344},
    "mass": {"mg": 0.001, "g": 1, "kg": 1000, "oz": 28.349523125, "lb": 453.59237, "t": 1_000_000},
    "time": {"ms": 0.001, "s": 1, "min": 60, "h": 3600, "d": 86400, "wk": 604800},
    "data": {"B": 1, "KB": 1000, "MB": 1000**2, "GB": 1000**3, "TB": 1000**4,
             "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4},
}


def _unit_convert(text, o):
    cat = o.get("category", "length")
    target = (o.get("target", "") or "").strip().lower()
    t = text.strip().lower()
    m = re.match(r"^([0-9]*\.?[0-9]+(?:e[-+]?\d+)?)\s*([a-zµμ]+)$", t)
    if not m:
        raise ToolError("Enter a value and unit, e.g. '10 km' or '2.5 lb'.")
    value, src = float(m.group(1)), m.group(2).replace("µ", "u").replace("μ", "u")
    table = UNITS[cat]
    norm = {k.lower(): v for k, v in table.items()}
    if src not in norm:
        raise ToolError(f"Unknown {cat} unit: {src} (known: {', '.join(table)})")
    if cat == "temperature":
        raise ToolError("Use the temperature options below.")
    if not target:
        target = list(table)[0].lower()
    if target not in norm:
        raise ToolError(f"Unknown target unit: {target} (known: {', '.join(table)})")
    result = value * norm[src] / norm[target]
    return f"{value:g} {src} = {result:.10g} {target}\n"


def _temperature(text, o):
    t = (text or "").strip().lower()
    m = re.match(r"^(-?\d+(?:\.\d+)?)\s*(c|f|k)$", t)
    if not m:
        raise ToolError("Enter a temperature like '100c', '32f' or '273.15k'.")
    v, unit = float(m.group(1)), m.group(2)
    celsius = v if unit == "c" else (v - 32) * 5 / 9 if unit == "f" else v - 273.15
    return f"{v:g}°{unit.upper()} = {celsius:.10g}°C = {celsius * 9 / 5 + 32:.10g}°F = {celsius + 273.15:.10g}K\n"


_add(Tool("unit-converter", "Unit Converter", "Utilities",
          description="Convert between length, mass, time, data and temperature units.",
          func=lambda t, o: _temperature(t, o) if o.get("category") == "temperature" else _unit_convert(t, o),
          options=[opt("category", "Category", "choice", "length",
                       ["length", "mass", "time", "data", "temperature"]),
                   opt("target", "Target unit (length/mass/time/data)", "text", "")],
          sample="10 km"))


def _date_calc(text, o):
    start = _parse_date(text, "start date")
    op = o.get("operation", "add")
    if op == "difference":
        other_raw = o.get("compare_date", "") or ""
        if not other_raw.strip():
            raise ToolError("Enter a compare date for the difference operation.")
        other = _parse_date(other_raw, "compare date")
        y, m, d = _date_breakdown(start, other)
        total = (other - start).days
        sign = "" if total >= 0 else " (negative)"
        return (f"{start.isoformat()} -> {other.isoformat()}\n"
                f"difference: {abs(y)} year(s), {m} month(s), {d} day(s)\n"
                f"total days: {total}{sign}\n")
    amount = int(o.get("amount", 1))
    unit = o.get("unit", "days")
    delta = amount if op == "add" else -amount
    if unit == "days":
        result = start + timedelta(days=delta)
    elif unit == "weeks":
        result = start + timedelta(weeks=delta)
    elif unit == "months":
        result = _add_months(start, delta)
    else:
        result = _add_months(start, delta * 12)
    return f"{start.isoformat()} {'+' if delta >= 0 else '-'} {abs(delta)} {unit} = {result.isoformat()} ({result.strftime('%A')})\n"


_add(Tool("date-calculator", "Date Calculator", "Utilities",
          description="Add/subtract time from a date, or compute the difference between dates.",
          func=_date_calc,
          options=[opt("operation", "Operation", "choice", "add", ["add", "subtract", "difference"]),
                   opt("amount", "Amount", "int", 1),
                   opt("unit", "Unit", "choice", "days", ["days", "weeks", "months", "years"]),
                   opt("compare_date", "Compare date (difference)", "text", "")],
          sample="2026-01-15"))


def _age_calc(text, o):
    birth = _parse_date(text, "birth date")
    as_of_raw = (o.get("as_of", "") or "").strip()
    ref = _parse_date(as_of_raw, "as-of date") if as_of_raw else date.today()
    if ref < birth:
        raise ToolError("As-of date is before the birth date.")
    y, m, d = _date_breakdown(birth, ref)
    total_days = (ref - birth).days
    next_bday = _add_months(birth, (ref.year - birth.year) * 12)
    if next_bday < ref:
        next_bday = _add_months(birth, (ref.year - birth.year + 1) * 12)
    return (f"born: {birth.isoformat()} ({birth.strftime('%A')})\n"
            f"as of: {ref.isoformat()}\n"
            f"age: {y} year(s), {m} month(s), {d} day(s)\n"
            f"total days: {total_days} ({total_days // 7} weeks)\n"
            f"next birthday: {next_bday.isoformat()} (in {(next_bday-ref).days} day(s))\n")


_add(Tool("age-calculator", "Age Calculator", "Utilities",
          description="Calculate an exact age (years/months/days) from a birth date.",
          func=_age_calc,
          options=[opt("as_of", "As-of date (blank = today)", "text", "")],
          sample="1995-06-15"))


def _chmod_parse(value):
    v = value.strip()
    if re.fullmatch(r"[0-7]{3,4}", v):
        return int(v, 8)
    if re.fullmatch(r"[dl\-bcps]?[rwx\-]{9}", v):
        bits = v[-9:]
        mode = 0
        for i, ch in enumerate(bits):
            if ch != "-":
                mode |= (4 >> (i % 3)) << (6 - 3 * (i // 3))
        return mode
    if "," in v or "=" in v or "+" in v or "-" in v:
        mode = 0
        class_shift = {"u": 6, "g": 3, "o": 0}
        perm = {"r": 4, "w": 2, "x": 1}
        for clause in v.split(","):
            clause = clause.strip()
            m = re.match(r"^([ugoa]*)([=+\-])([rwx]*)$", clause)
            if not m:
                raise ToolError(f"Cannot parse symbolic chmod clause: {clause!r}")
            who, oper, perms = m.group(1) or "a", m.group(2), m.group(3)
            targets = [0, 3, 6] if "a" in who else [class_shift[c] for c in who]
            bits = 0
            for p in perms:
                bits |= perm[p]
            for shift in targets:
                field = bits << shift
                if oper == "=":
                    mode &= ~(0o7 << shift)
                    mode |= field
                elif oper == "+":
                    mode |= field
                else:
                    mode &= ~field
        return mode
    raise ToolError("Enter octal (755), an rwx string (rwxr-xr-x) or symbolic form (u=rwx,go=rx).")


def _chmod_calc(text, o):
    mode = _chmod_parse(text)
    perms = {6: "rwx", 3: "rwx", 0: "rwx"}
    rwx = ""
    labels = []
    for shift, label in ((6, "user"), (3, "group"), (0, "others")):
        field = (mode >> shift) & 0o7
        s = ("r" if field & 4 else "-") + ("w" if field & 2 else "-") + ("x" if field & 1 else "-")
        rwx += s
        labels.append(f"{label}: {s} ({field})")
    special = (mode >> 9) & 0o7
    symbolic_parts = []
    for who, shift in (("u", 6), ("g", 3), ("o", 0)):
        field = (mode >> shift) & 0o7
        s = ("r" if field & 4 else "") + ("w" if field & 2 else "") + ("x" if field & 1 else "")
        symbolic_parts.append(f"{who}={s}")
    umask = 0o777 & ~mode
    octal_str = f"{mode:04o}" if special else f"{mode:03o}"
    return (f"octal: {octal_str}\n"
            f"symbolic: {','.join(symbolic_parts)}\n"
            f"rwx: {rwx}\n"
            + "\n".join(labels) + "\n"
            f"umask equivalent: {umask:03o}\n"
            f"chmod command: chmod {mode:03o} <file>\n")


_add(Tool("chmod-calculator", "Chmod Calculator", "Utilities",
          description="Convert between octal, symbolic and rwx permission notation (incl. umask).",
          func=lambda t, o: _chmod_calc(t, o), sample="755"))


_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
           "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
_DAYS = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}


def _cron_field(spec, lo, hi, names=None):
    out = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        had_step = False
        if "/" in part:
            part, step_s = part.split("/", 1)
            had_step = True
            try:
                step = int(step_s)
            except ValueError:
                raise ToolError(f"Invalid cron step: {step_s!r}")
            if step < 1:
                raise ToolError(f"Invalid cron step: {step_s!r} (must be >= 1)")
        def val(x):
            x = x.strip().lower()
            if names and x[:3] in names:
                return names[x[:3]]
            try:
                return int(x)
            except ValueError:
                raise ToolError(f"Invalid cron value: {x!r}")
        if part == "*":
            start, end = lo, hi
        elif "-" in part:
            a, b = part.split("-", 1)
            start, end = val(a), val(b)
        else:
            start = val(part)
            end = hi if had_step else start
        if not (lo <= start <= hi and lo <= end <= hi) or start > end:
            raise ToolError(f"Cron value out of range ({lo}-{hi}): {part!r}")
        for v in range(start, end + 1, step):
            out.add(v)
    return out


def _cron_parts(expr):
    fields = expr.strip().split()
    if len(fields) == 5:
        sec_spec = "0"
        minute, hour, dom, month, dow = fields
    elif len(fields) == 6:
        sec_spec, minute, hour, dom, month, dow = fields
    else:
        raise ToolError("Cron expression must have 5 fields (minute hour day-of-month month day-of-week) "
                        "or 6 with seconds first.")
    return {
        "second": _cron_field(sec_spec, 0, 59),
        "minute": _cron_field(minute, 0, 59),
        "hour": _cron_field(hour, 0, 23),
        "dom": _cron_field(dom, 1, 31),
        "month": _cron_field(month, 1, 12, _MONTHS),
        "dow": {0 if v == 7 else v for v in _cron_field(dow, 0, 7, _DAYS)},
        "dom_star": dom.strip() == "*",
        "dow_star": dow.strip() == "*",
        "raw": fields,
    }


def cron_describe_and_next(expr, count=5):
    c = _cron_parts(expr)
    day_names = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    month_names = ["", "January", "February", "March", "April", "May", "June",
                   "July", "August", "September", "October", "November", "December"]
    def fmt(vals, names=None):
        vals = sorted(vals)
        if len(vals) > 6:
            return f"every ({len(vals)} values)"
        return ", ".join(str(names[v]) if names else str(v) for v in vals)
    lines = [f"expression: {' '.join(c['raw'])}", "",
             f"minute: {fmt(c['minute'])}",
             f"hour: {fmt(c['hour'])}",
             f"day of month: {'any' if c['dom_star'] else fmt(c['dom'])}",
             f"month: {fmt(c['month'], month_names)}",
             f"day of week: {'any' if c['dow_star'] else fmt(c['dow'], day_names)}"]
    if c["second"] == {0} and len(c["raw"]) == 6:
        lines.append("second: 0")
    now = datetime.now().replace(microsecond=0)
    start = now + timedelta(minutes=1)
    start = start.replace(second=0)
    results = []
    day = start.date()
    hours = sorted(c["hour"])
    minutes = sorted(c["minute"])
    seconds = sorted(c["second"]) if len(c["raw"]) == 6 else [0]
    for _ in range(366 * 5):
        if len(results) >= count:
            break
        cron_dow = (day.weekday() + 1) % 7
        dom_ok = day.day in c["dom"]
        dow_ok = cron_dow in c["dow"]
        if c["dom_star"] and c["dow_star"]:
            day_ok = True
        elif c["dom_star"]:
            day_ok = dow_ok
        elif c["dow_star"]:
            day_ok = dom_ok
        else:
            day_ok = dom_ok or dow_ok
        if day_ok and day.month in c["month"]:
            for h in hours:
                for mi in minutes:
                    for s in seconds:
                        cand = datetime.combine(day, time(h, mi, s))
                        if cand >= start:
                            results.append(cand)
                            if len(results) >= count:
                                break
                    if len(results) >= count:
                        break
                if len(results) >= count:
                    break
        day += timedelta(days=1)
    lines.append("")
    lines.append("next runs:")
    if results:
        lines.extend("  " + r.strftime("%Y-%m-%d %H:%M:%S (%A)") for r in results)
    else:
        lines.append("  (none within 5 years)")
    return "\n".join(lines) + "\n"


_add(Tool("cron-parser", "Cronjob Parser", "Utilities",
          description="Explain a cron expression and list its next runs.",
          func=lambda t, o: cron_describe_and_next(t), sample="0 9 * * MON-FRI"))


_NAMED_COLORS = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0), "green": (0, 128, 0),
    "lime": (0, 255, 0), "blue": (0, 0, 255), "yellow": (255, 255, 0), "cyan": (0, 255, 255),
    "magenta": (255, 0, 255), "orange": (255, 165, 0), "purple": (128, 0, 128),
    "pink": (255, 192, 203), "brown": (165, 42, 42), "gray": (128, 128, 128),
    "grey": (128, 128, 128), "silver": (192, 192, 192), "navy": (0, 0, 128),
    "teal": (0, 128, 128), "maroon": (128, 0, 0), "olive": (128, 128, 0),
}


def _parse_color(value):
    v = value.strip().lower()
    if v in _NAMED_COLORS:
        return _NAMED_COLORS[v]
    m = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})", v)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    m = re.fullmatch(r"rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,[^)]*)?\)", v)
    if m:
        return tuple(int(m.group(i)) for i in (1, 2, 3))
    m = re.fullmatch(r"hsla?\((\d+(?:\.\d+)?)(?:deg)?,\s*(\d+(?:\.\d+)?)%,\s*(\d+(?:\.\d+)?)%(?:,[^)]*)?\)", v)
    if m:
        import colorsys
        h, s, l = float(m.group(1)) / 360.0, float(m.group(2)) / 100.0, float(m.group(3)) / 100.0
        r, g, b = colorsys.hls_to_rgb(h, l, s)
        return tuple(round(x * 255) for x in (r, g, b))
    m = re.fullmatch(r"hsva?\((\d+(?:\.\d+)?)(?:deg)?,\s*(\d+(?:\.\d+)?)%,\s*(\d+(?:\.\d+)?)%(?:,[^)]*)?\)", v)
    if m:
        import colorsys
        h, s, val = float(m.group(1)) / 360.0, float(m.group(2)) / 100.0, float(m.group(3)) / 100.0
        r, g, b = colorsys.hsv_to_rgb(h, s, val)
        return tuple(round(x * 255) for x in (r, g, b))
    raise ToolError(f"Cannot parse color: {value!r} (try #ff8800, rgb(255,136,0), hsl(32,100%,50%) or a color name)")


def _luminance(rgb):
    def lin(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(x) for x in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _color_convert(text, o):
    import colorsys
    r, g, b = _parse_color(text)
    h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    hh, ss, vv = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    k = 1 - max(r, g, b) / 255
    lum = _luminance((r, g, b))
    vs_white = (1.0 + 0.05) / (lum + 0.05)
    vs_black = (lum + 0.05) / 0.05
    return (f"hex: #{r:02X}{g:02X}{b:02X}\n"
            f"rgb: rgb({r}, {g}, {b})\n"
            f"hsl: hsl({round(h*360)}, {round(s*100)}%, {round(l*100)}%)\n"
            f"hsv: hsv({round(hh*360)}, {round(ss*100)}%, {round(vv*100)}%)\n"
            f"cmyk: ({round((1-r/255-k)/(1-k)*100) if k<1 else 0}%, "
            f"{round((1-g/255-k)/(1-k)*100) if k<1 else 0}%, "
            f"{round((1-b/255-k)/(1-k)*100) if k<1 else 0}%, {round(k*100)}%)\n"
            f"contrast vs white: {vs_white:.2f}:1 {'(AA)' if vs_white>=4.5 else ''}\n"
            f"contrast vs black: {vs_black:.2f}:1 {'(AA)' if vs_black>=4.5 else ''}\n")


_add(Tool("color-converter", "Color Converter", "Utilities",
          description="Convert colors between HEX/RGB/HSL/HSV/CSS names, with contrast ratios.",
          func=_color_convert, sample="#ff8800"))


def _http_parser(text, o):
    t = text.strip()
    if t.lower().startswith("curl"):
        req = generators.parse_curl(t)
        body_kind, body = generators._body_of(req)
        data = None
        if body:
            try:
                data = json.loads(body)
            except Exception:
                data = body
        query = {}
        if "?" in req["url"]:
            from urllib.parse import parse_qsl, urlparse
            query = dict(parse_qsl(urlparse(req["url"]).query))
        out = {"method": req["method"], "url": req["url"], "query": query,
               "headers": dict(req["headers"]), "form": req["form"], "body": data}
        if req["user"]:
            out["auth"] = req["user"]
        return json.dumps(out, indent=2, ensure_ascii=False) + "\n"
    lines = text.splitlines()
    if not lines:
        raise ToolError("Enter an HTTP request or a cURL command.")
    first = lines[0].split()
    headers = {}
    body_lines = []
    in_body = False
    for ln in lines[1:]:
        if not in_body and ln.strip() == "":
            in_body = True
            continue
        if in_body:
            body_lines.append(ln)
        elif ":" in ln:
            k, v = ln.split(":", 1)
            headers[k.strip()] = v.strip()
    body = "\n".join(body_lines).strip()
    parsed_body = None
    if body:
        try:
            parsed_body = json.loads(body)
        except Exception:
            parsed_body = body
    out = {"method": first[0] if first else "", "path": " ".join(first[1:-1]) if len(first) > 2 else (first[1] if len(first) > 1 else ""),
           "headers": headers, "body": parsed_body}
    return json.dumps(out, indent=2, ensure_ascii=False) + "\n"


_add(Tool("http-request-parser", "HTTP Request Parser", "Utilities",
          description="Parse a raw HTTP request or cURL command into structured JSON.",
          func=_http_parser,
          sample="POST /users?active=true HTTP/1.1\nHost: example.com\nContent-Type: application/json\n\n{\"name\": \"Alice\"}"))


# ---------------------------------------------------------------- special tools (GUI panels)

def regex_test(pattern, flags, subject, replacement=""):
    try:
        import regex as _rxmod
        _mod, _label = _rxmod, "PCRE-like (regex module)"
    except Exception:
        _mod, _label = re, "Python re"
    flagmap = {"i": _mod.IGNORECASE, "m": _mod.MULTILINE, "s": _mod.DOTALL, "x": _mod.VERBOSE}
    fl = 0
    for f in flags:
        fl |= flagmap.get(f, 0)
    try:
        rx = _mod.compile(pattern, fl)
    except Exception as e:
        raise ToolError(f"Invalid regex: {e}")
    matches = list(rx.finditer(subject))
    lines = [f"{len(matches)} match(es) ({_label} flavor)"]
    for i, m in enumerate(matches[:200], 1):
        groups = ", ".join(f"g{j}={g!r}" for j, g in enumerate(m.groups(), 1) if g is not None)
        lines.append(f"#{i} [{m.start()}:{m.end()}] {m.group(0)!r}" + (f"  ({groups})" if groups else ""))
    if replacement:
        try:
            lines.append("")
            lines.append("Result:")
            lines.append(rx.sub(replacement, subject))
        except Exception as e:
            raise ToolError(f"Invalid replacement: {e}")
    return "\n".join(lines) + "\n"


_add(Tool("regex-tester", "Regex Tester", "Utilities", kind="regex",
          description="Test regular expressions (PCRE-style patterns via Python re).",
          sample="(\\w+)@(\\w+)\\.(\\w+)"))


def diff_texts(a, b, context=3):
    al, bl = a.splitlines(), b.splitlines()
    diff = list(difflib.unified_diff(al, bl, fromfile="original", tofile="modified",
                                     n=max(0, int(context)), lineterm=""))
    if not diff:
        return "(no differences)\n"
    return "\n".join(diff) + "\n"


_add(Tool("diff-viewer", "Diff Viewer", "Utilities", kind="diff",
          description="Compare two texts line by line."))


ZONE_NAMES = ["UTC", "Africa/Tunis", "Africa/Algiers", "Africa/Cairo", "Europe/Paris",
              "Europe/London", "America/New_York", "America/Chicago", "America/Los_Angeles",
              "Asia/Dubai", "Asia/Kolkata", "Asia/Singapore", "Asia/Tokyo", "Australia/Sydney"]

_add(Tool("world-clock", "World Clock", "Utilities", kind="clock",
          description="Current time in multiple time zones."))


def qr_payload(kind, content):
    c = content.strip()
    if kind == "url":
        return c if re.match(r"^[a-z]+://", c) else "https://" + c
    if kind == "email":
        return c if c.lower().startswith("mailto:") else f"mailto:{c}"
    if kind == "phone":
        return c if c.lower().startswith("tel:") else f"tel:{c}"
    if kind == "sms":
        return c if c.lower().startswith("sms:") else f"sms:{c}"
    if kind == "wifi":
        parts = dict(p.split(":", 1) for p in c.split(";") if ":" in p) if ";" in c else {}
        if parts and ("ssid" in {k.lower() for k in parts}):
            get = lambda k: next((v for kk, v in parts.items() if kk.lower() == k), "")
            esc = lambda s: re.sub(r"([\\;,:\"']fixed)", r"\\\1", s) if False else s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace(":", "\\:")
            return f"WIFI:T:{esc(get('auth') or 'WPA')};S:{esc(get('ssid'))};P:{esc(get('password'))};;"
        segs = c.split(":")
        if len(segs) >= 2:
            esc = lambda s: s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace(":", "\\:")
            return f"WIFI:T:WPA;S:{esc(segs[0])};P:{esc(':'.join(segs[1:]))};;"
        return c
    if kind == "geo":
        return c if c.lower().startswith("geo:") else f"geo:{c}"
    return c


def qr_save_png(payload, path, scale=8, dark="#000000", light="#ffffff", border=2, error="M"):
    try:
        import segno
    except ImportError:
        raise ToolError("The 'segno' library is not available (vendor/ missing).")
    qr = segno.make(payload, error=error)
    qr.save(path, kind="png", scale=int(scale), border=int(border), dark=dark, light=light)


def qr_read_file(path):
    try:
        from PIL import Image
        import zxingcpp
    except ImportError as e:
        raise ToolError(f"QR reader libraries not available: {e}")
    try:
        img = Image.open(path)
    except Exception as e:
        raise ToolError(f"Cannot open image: {e}")
    result = zxingcpp.read_barcode(img)
    if result is None or not result.text:
        raise ToolError("No QR/barcode found in this image.")
    return f"format: {result.format}\ncontent:\n{result.text}\n"


_add(Tool("qr-generator", "QR Code Generator", "QR Code", kind="qrgen",
          description="Generate QR codes (text, URL, Wi-Fi, email, phone…)."))
_add(Tool("qr-reader", "QR Code Reader", "QR Code", kind="qrread",
          description="Decode a QR code from an image file."))


def rest_send(method, url, headers, body):
    req = urllib.request.Request(url, data=(body.encode("utf-8") if body else None),
                                 headers=headers, method=method.upper())
    cap = 10 * 1024 * 1024

    def _capped(raw):
        text = raw[:cap].decode("utf-8", "replace")
        return text + "\n…[truncated at 10 MB]" if len(raw) > cap else text

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.reason, dict(resp.headers.items()), _capped(resp.read(cap + 1))
    except urllib.error.HTTPError as e:
        raw = e.read(cap + 1) if hasattr(e, "read") else b""
        return e.code, e.reason, dict(e.headers.items()) if e.headers else {}, _capped(raw)


_add(Tool("rest-client", "REST Client", "REST Client", kind="rest",
          description="Build and send HTTP requests; save them for later."))


def md_to_html(text):
    try:
        import markdown as md_lib
        body = md_lib.markdown(text, extensions=["extra"])
    except Exception:
        body = "<pre>" + engine.html_module.escape(text) + "</pre>"
    return ("<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
            "<style>body{font-family:system-ui,sans-serif;max-width:860px;margin:2em auto;"
            "padding:0 1em;line-height:1.55}pre{background:#f4f4f4;padding:1em;overflow:auto}"
            "code{background:#f4f4f4;padding:.1em .3em}</style></head><body>"
            + body + "</body></html>\n")


_add(Tool("html-preview", "HTML Preview", "Previewers", kind="preview_html",
          description="Render HTML in your browser.", sample=SAMPLES["html"]))
_add(Tool("md-preview", "Markdown Preview", "Previewers", kind="preview_md",
          description="Render Markdown in your browser.", sample=SAMPLES["md"]))


# ---------------------------------------------------------------- added tools (it-tools parity, clean-room)

def _float_opt(value, label):
    try:
        return float(str(value).strip())
    except Exception:
        raise ToolError(f"Invalid number for {label}: {value!r}")


def _int_opt(value, label):
    try:
        return int(float(str(value).strip()))
    except Exception:
        raise ToolError(f"Invalid integer for {label}: {value!r}")


# ---- Cryptography additions ----

def _bcrypt_tool(text, o):
    import bcrypt as _bcrypt
    action = o.get("action", "hash")
    if action == "verify":
        stored = (o.get("hash") or "").strip()
        if not stored:
            raise ToolError("Enter a bcrypt hash to verify against.")
        try:
            ok = _bcrypt.checkpw(text.encode(), stored.encode())
        except Exception as e:
            raise ToolError(f"Invalid bcrypt hash: {e}")
        return ("Match: yes\n" if ok else "Match: no\n")
    rounds = _int_opt(o.get("rounds", 12), "rounds")
    if not 4 <= rounds <= 31:
        raise ToolError("Rounds must be between 4 and 31.")
    try:
        hashed = _bcrypt.hashpw(text.encode(), _bcrypt.gensalt(rounds=rounds))
    except Exception as e:
        raise ToolError(f"bcrypt failed: {e}")
    return hashed.decode() + "\n"


_add(Tool("bcrypt", "bcrypt", "Cryptography",
          description="Hash a password with bcrypt (cost rounds), or verify against a hash.",
          func=_bcrypt_tool,
          options=[opt("action", "Action", "choice", "hash", ["hash", "verify"]),
                   opt("rounds", "Rounds (cost)", "int", 12),
                   opt("hash", "Stored hash (verify mode)", "text", "")],
          sample="correct horse battery staple", auto=False))


def _bip39_tool(text, o):
    try:
        from mnemonic import Mnemonic
    except ImportError:
        raise ToolError("The 'mnemonic' library is not available (vendor/ missing).")
    mn = Mnemonic("english")
    if o.get("action", "generate") == "validate":
        phrase = " ".join(text.strip().lower().split())
        if not phrase:
            raise ToolError("Enter a mnemonic phrase to validate.")
        if not mn.check(phrase):
            raise ToolError("Invalid mnemonic: checksum or wordlist mismatch.")
        return f"Valid ✓\nWords: {len(phrase.split())}\nEntropy (hex): {mn.to_entropy(phrase).hex()}\n"
    strength = _int_opt(o.get("strength", 128), "strength")
    if strength not in (128, 160, 192, 224, 256):
        raise ToolError("Strength must be 128, 160, 192, 224 or 256.")
    phrase = mn.generate(strength=strength)
    return f"{phrase}\n\nEntropy (hex): {mn.to_entropy(phrase).hex()}\n"


_add(Tool("bip39-generator", "BIP39 Generator", "Cryptography",
          description="Generate or validate BIP39 mnemonics (English wordlist).",
          func=_bip39_tool,
          options=[opt("action", "Action", "choice", "generate", ["generate", "validate"]),
                   opt("strength", "Entropy bits", "choice", "128", ["128", "160", "192", "224", "256"])],
          sample="legal winner thank year wave sausage worth useful legal winner thank yellow", auto=False))


def _password_strength(text, o):
    if not text:
        return "Score: 0/4\nEntropy: 0 bits\nCrack time (offline fast): instant\n"
    try:
        from zxcvbn import zxcvbn
    except ImportError:
        raise ToolError("The 'zxcvbn' library is not available (vendor/ missing).")
    result = zxcvbn(text)
    guesses_log10 = result.get("guesses_log10") or 0.0
    bits = round(float(guesses_log10) * 3.32192809489)
    lines = [f"Score: {result.get('score', 0)}/4", f"Entropy: ~{bits} bits",
             f"Guesses (log10): {guesses_log10}"]
    for key, label in (("offline_fast_hashing_1e10_per_second", "Crack time (offline fast)"),
                       ("offline_slow_hashing_1e4_per_second", "Crack time (offline slow hash)"),
                       ("online_no_throttling_10_per_second", "Crack time (online, no throttle)"),
                       ("online_throttling_100_per_hour", "Crack time (online, throttled)")):
        val = (result.get("crack_times_display") or {}).get(key)
        if val:
            lines.append(f"{label}: {val}")
    fb = result.get("feedback") or {}
    if fb.get("warning"):
        lines.append(f"Warning: {fb['warning']}")
    for sug in fb.get("suggestions") or []:
        lines.append(f"Suggestion: {sug}")
    return "\n".join(lines) + "\n"


_add(Tool("password-strength-analyser", "Password Strength Analyser", "Cryptography",
          description="Estimate password strength and crack time (zxcvbn model).",
          func=_password_strength, sample="correct horse battery staple"))


def _rsa_gen(text, o):
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
    except ImportError:
        raise ToolError("The 'cryptography' library is not available (vendor/ missing).")
    bits = _int_opt(o.get("bits", 2048), "bits")
    if bits not in (1024, 2048, 3072, 4096):
        raise ToolError("Bits must be 1024, 2048, 3072 or 4096.")
    key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    priv = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()
    pub = key.public_key().public_bytes(serialization.Encoding.PEM,
                                        serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return f"-----BEGIN PRIVATE KEY-----\n{priv.split('-----BEGIN PRIVATE KEY-----')[1]}{pub}"


_add(Tool("rsa-key-pair-generator", "RSA Key Pair Generator", "Cryptography",
          description="Generate an RSA key pair (PEM public + private keys).",
          func=_rsa_gen,
          options=[opt("bits", "Bits", "choice", "2048", ["1024", "2048", "3072", "4096"])],
          sample="", auto=False))


def _der_trim(b):
    if len(b) < 2:
        return b
    first = b[1]
    if first & 0x80:
        n = first & 0x7F
        if n == 0 or len(b) < 2 + n:
            return b
        total = 2 + n + int.from_bytes(b[2:2 + n], "big")
    else:
        total = 2 + first
    return b[:total] if total <= len(b) else b


def pdf_signature_report(data):
    if not data[:4] == b"%PDF":
        raise ToolError("Not a PDF file (missing %PDF header).")
    ranges = re.findall(rb"/ByteRange\s*\[\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*\]", data)
    contents = re.findall(rb"/Contents\s*<([0-9A-Fa-f\s]+)>", data)
    if not ranges:
        return "No signatures found in this PDF.\n"
    lines = [f"Signatures found: {len(ranges)}"]
    for idx, match in enumerate(ranges, 1):
        a, b, c, d = (int(x) for x in match)
        signed = data[a:a + b] + data[c:c + d]
        lines.append(f"\nSignature {idx}: ByteRange [{a} {b} {c} {d}]")
        lines.append(f"Signed content SHA-256: {hashlib.sha256(signed).hexdigest()}")
        hexs = re.sub(rb"\s", b"", contents[idx - 1]) if idx - 1 < len(contents) else b""
        if not hexs:
            lines.append("Signature contents: (not found)")
            continue
        try:
            der = bytes.fromhex(hexs.decode("ascii"))
        except Exception:
            lines.append("Signature contents: (invalid hex)")
            continue
        try:
            from cryptography.hazmat.primitives.serialization import pkcs7
            from cryptography.x509.oid import NameOID
            p7 = pkcs7.load_der_pkcs7_data(_der_trim(der), pkcs7.PKCS7Options.Binary)
            certs = list(p7.certificates())
            if not certs:
                lines.append("PKCS#7 parsed: no signer certificates found")
            for cert in certs:
                def _attr(oid):
                    vals = cert.subject.get_attributes_for_oid(oid)
                    return vals[0].value if vals else "-"
                lines.append(f"  Issued by: {cert.issuer.rfc4514_string()}")
                lines.append(f"  Issued to: {cert.subject.rfc4514_string()}")
                lines.append(f"  Common name: {_attr(NameOID.COMMON_NAME)}")
                lines.append(f"  Organization: {_attr(NameOID.ORGANIZATION_NAME)}")
                lines.append(f"  Country: {_attr(NameOID.COUNTRY_NAME)}")
                try:
                    nb, na = cert.not_valid_before_utc, cert.not_valid_after_utc
                except AttributeError:  # older cryptography: naive UTC
                    nb, na = cert.not_valid_before, cert.not_valid_after
                lines.append(f"  Not before: {nb.isoformat()}")
                lines.append(f"  Not after:  {na.isoformat()}")
        except Exception as e:
            lines.append(f"PKCS#7 parse failed: {e}")
    return "\n".join(lines) + "\n"


_add(Tool("pdf-signature-checker", "PDF Signature Checker", "Cryptography", kind="pdfcheck",
          description="Inspect embedded PDF signatures and signer certificates."))


# ---- Converter additions ----

def _base_converter(text, o):
    t = text.strip().replace("_", "").replace(" ", "")
    if not t:
        raise ToolError("Enter a number to convert.")
    base = _int_opt(o.get("input_base", 10), "input base")
    if not 2 <= base <= 36:
        raise ToolError("Input base must be between 2 and 36.")
    try:
        value = int(t, base)
    except ValueError:
        raise ToolError(f"Invalid number for base {base}: {text.strip()!r}")

    def fmt(v, b, prefix=""):
        sign = "-" if v < 0 else ""
        digits = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        v = abs(v)
        if v == 0:
            body = "0"
        else:
            body = ""
            while v:
                body = digits[v % b] + body
                v //= b
        return f"{sign}{prefix}{body}"

    return (f"Decimal: {value}\nHexadecimal: {fmt(value, 16, '0x')}\n"
            f"Octal: {fmt(value, 8, '0o')}\nBinary: {fmt(value, 2, '0b')}\n"
            f"Base36: {fmt(value, 36)}\n")


_add(Tool("base-converter", "Base Converter", "Converters",
          description="Convert an integer between number bases (2-36).",
          func=_base_converter,
          options=[opt("input_base", "Input base", "int", 10)],
          sample="42"))


def _decode_escapes(s):
    return (s or "").replace("\\n", "\n").replace("\\t", "\t").replace("\\r", "\r").replace("\\\\", "\\")


def _list_converter(text, o):
    items = text.splitlines()
    if o.get("trim", True):
        items = [it.strip() for it in items]
    trunc = _int_opt(o.get("truncate_length", 0), "truncate length")
    if trunc and trunc > 0:
        items = [it[:trunc] for it in items]
    if o.get("lowercase", False):
        items = [it.lower() for it in items]
    if o.get("transpose", False):
        rows = [it.split() for it in items]
        if rows:
            width = max(len(r) for r in rows)
            items = [" ".join(row[i] if i < len(row) else "" for row in rows).strip() for i in range(width)]
    sort_mode = o.get("sort", "none")
    if sort_mode == "asc":
        items = sorted(items)
    elif sort_mode == "desc":
        items = sorted(items, reverse=True)
    if o.get("reverse", False):
        items = list(reversed(items))
    suffix = _decode_escapes(o.get("item_suffix", ""))
    body = "\n".join(it + suffix for it in items)
    return _decode_escapes(o.get("list_prefix", "")) + body + _decode_escapes(o.get("list_suffix", "")) + "\n"


_add(Tool("list-converter", "List Converter", "Converters",
          description="Transform a list: trim, sort, reverse, case, truncate, transpose, affixes.",
          func=_list_converter,
          options=[opt("trim", "Trim items", "bool", True),
                   opt("lowercase", "Convert to lowercase", "bool", False),
                   opt("sort", "Sort", "choice", "none", ["none", "asc", "desc"]),
                   opt("reverse", "Reverse list", "bool", False),
                   opt("transpose", "Transpose columns", "bool", False),
                   opt("truncate_length", "Truncate to length (0 = off)", "int", 0),
                   opt("item_suffix", "Item suffix", "text", ""),
                   opt("list_prefix", "List prefix", "text", ""),
                   opt("list_suffix", "List suffix", "text", "")],
          sample="banana\nApple\ncherry"))


def _md_to_html_tool(text, o):
    if o.get("full_page", False):
        return md_to_html(text)
    import markdown as _md
    return _md.markdown(text, extensions=["extra"]) + "\n"


_add(Tool("markdown-to-html", "Markdown to HTML", "Converters",
          description="Convert Markdown source to HTML.",
          func=_md_to_html_tool,
          options=[opt("full_page", "Wrap in full HTML page", "bool", False)],
          sample=SAMPLES["md"]))


_ROMAN_TABLE = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
                (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]
_ROMAN_RE = re.compile(r"^M{0,3}(C[MD]|D?C{0,3})(X[CL]|L?X{0,3})(I[XV]|V?I{0,3})$")
_ROMAN_VALS = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def _int_to_roman(n):
    out = []
    for val, sym in _ROMAN_TABLE:
        while n >= val:
            out.append(sym)
            n -= val
    return "".join(out)


def _roman_tool(text, o):
    t = text.strip()
    if o.get("direction", "arabic-to-roman") == "arabic-to-roman":
        try:
            n = int(t)
        except ValueError:
            raise ToolError(f"Not an Arabic number: {t!r}")
        if not 1 <= n <= 3999:
            raise ToolError("Arabic number must be between 1 and 3999.")
        return _int_to_roman(n) + "\n"
    r = t.upper()
    if not r or not _ROMAN_RE.match(r):
        raise ToolError("The input you entered is not a valid roman number")
    total = 0
    prev = 0
    for ch in reversed(r):
        v = _ROMAN_VALS[ch]
        total += v if v >= prev else -v
        prev = max(prev, v)
    return f"{total}\n"


_add(Tool("roman-numeral-converter", "Roman Numeral Converter", "Converters",
          description="Convert between Arabic and Roman numerals.",
          func=_roman_tool,
          options=[opt("direction", "Direction", "choice", "arabic-to-roman",
                       ["arabic-to-roman", "roman-to-arabic"])],
          sample="2026"))


def _text_binary(text, o):
    if o.get("direction", "text-to-binary") == "text-to-binary":
        return " ".join(f"{b:08b}" for b in text.encode("utf-8")) + "\n"
    bits = re.sub(r"\s+", "", text.strip())
    if not bits or re.fullmatch(r"[01]+", bits) is None or len(bits) % 8:
        raise ToolError("Invalid binary input: expected groups of 8 bits (0/1).")
    try:
        return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)).decode("utf-8") + "\n"
    except Exception as e:
        raise ToolError(f"Invalid binary text: {e}")


_add(Tool("text-to-binary", "Text to Binary", "Converters",
          description="Convert text to ASCII binary and back.",
          func=_text_binary,
          options=[opt("direction", "Direction", "choice", "text-to-binary",
                       ["text-to-binary", "binary-to-text"])],
          sample="Hello"))


_NATO_WORDS = {c: w for c, w in zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                                  "Alfa Bravo Charlie Delta Echo Foxtrot Golf Hotel India Juliett Kilo Lima "
                                  "Mike November Oscar Papa Quebec Romeo Sierra Tango Uniform Victor Whiskey "
                                  "Xray Yankee Zulu".split())}
_NATO_WORDS.update({str(d): w for d, w in zip(range(10),
                    "Zero One Two Three Four Five Six Seven Eight Nine".split())})


def _text_nato(text, o):
    out = []
    for ch in text:
        up = ch.upper()
        if up in _NATO_WORDS:
            out.append(_NATO_WORDS[up])
        elif ch == " ":
            out.append("/")
        else:
            out.append(ch)
    return " ".join(out) + "\n"


_add(Tool("text-to-nato-alphabet", "Text to NATO Alphabet", "Converters",
          description="Convert text to the NATO phonetic alphabet.",
          func=_text_nato, sample="Hello 123"))


def _text_unicode(text, o):
    if o.get("direction", "text-to-unicode") == "text-to-unicode":
        raw = text.encode("utf-16-be")
        units = [raw[i:i + 2].hex().upper() for i in range(0, len(raw), 2)]
        return "".join(f"\\u{u}" for u in units) + "\n"
    # Decode: walk the text, buffering consecutive \uXXXX units so surrogate
    # pairs recombine via a single utf-16-be decode.
    out = []
    buf = b""
    i = 0
    token_re = re.compile(r"\\u([0-9A-Fa-f]{4})")

    def flush_buf():
        nonlocal buf
        if buf:
            out.append(buf.decode("utf-16-be", "replace"))
            buf = b""

    while i < len(text):
        m = token_re.match(text, i)
        if m:
            buf += int(m.group(1), 16).to_bytes(2, "big")
            i += 6
        else:
            flush_buf()
            out.append(text[i])
            i += 1
    flush_buf()
    return "".join(out) + "\n"


_add(Tool("text-to-unicode", "Text to Unicode", "Converters",
          description="Convert text to \\uXXXX escapes and back.",
          func=_text_unicode,
          options=[opt("direction", "Direction", "choice", "text-to-unicode",
                       ["text-to-unicode", "unicode-to-text"])],
          sample="Hello ☃"))


# ---- Web additions (text tools) ----

def _basic_auth(text, o):
    user = o.get("username", "")
    pw = o.get("password", "")
    token = base64.b64encode(f"{user}:{pw}".encode()).decode()
    return f"Authorization: Basic {token}\n"


_add(Tool("basic-auth-generator", "Basic Auth Generator", "Utilities",
          description="Build an HTTP Basic Authorization header.",
          func=_basic_auth,
          options=[opt("username", "Username", "text", ""), opt("password", "Password", "text", "")],
          sample="", auto=False))


_HTTP_STATUS = {
    100: ("Continue", "Server received the start of the request and is waiting for the rest."),
    101: ("Switching Protocols", "Client asks the server to switch protocols."),
    102: ("Processing", "Server is processing the request (WebDAV)."),
    103: ("Early Hints", "Preliminary response with headers while the final response loads."),
    200: ("OK", "Request succeeded."),
    201: ("Created", "Request succeeded and a new resource was created."),
    202: ("Accepted", "Request accepted for later processing."),
    204: ("No Content", "Success with no response body."),
    206: ("Partial Content", "Response to a range request."),
    301: ("Moved Permanently", "Resource has a new permanent URI."),
    302: ("Found", "Resource temporarily at another URI."),
    304: ("Not Modified", "Cached copy is still valid."),
    307: ("Temporary Redirect", "Temporary redirect preserving the method."),
    308: ("Permanent Redirect", "Permanent redirect preserving the method."),
    400: ("Bad Request", "Malformed request syntax."),
    401: ("Unauthorized", "Authentication is required or failed."),
    403: ("Forbidden", "Server understood but refuses to authorize."),
    404: ("Not Found", "Resource not found on this server."),
    405: ("Method Not Allowed", "Method not supported for this resource."),
    408: ("Request Timeout", "Server timed out waiting for the request."),
    409: ("Conflict", "Request conflicts with current state."),
    410: ("Gone", "Resource is permanently gone."),
    418: ("I'm a teapot", "April Fools' joke status from RFC 2324."),
    422: ("Unprocessable Content", "Well-formed but semantically invalid."),
    429: ("Too Many Requests", "Rate limit exceeded."),
    500: ("Internal Server Error", "Generic server error."),
    501: ("Not Implemented", "Server does not support the functionality."),
    502: ("Bad Gateway", "Invalid response from an upstream server."),
    503: ("Service Unavailable", "Server temporarily down for maintenance or overload."),
    504: ("Gateway Timeout", "Upstream server did not respond in time."),
}


def _http_status(text, o):
    q = text.strip().lower()
    if not q:
        raise ToolError("Enter a status code or search text.")
    lines = []
    for code in sorted(_HTTP_STATUS):
        name, desc = _HTTP_STATUS[code]
        if q == str(code) or q in name.lower() or q in desc.lower():
            lines.append(f"{code} {name} — {desc}")
    if not lines:
        raise ToolError(f"No HTTP status code matches {q!r}")
    return "\n".join(lines) + "\n"


_add(Tool("http-status-codes", "HTTP Status Codes", "Utilities",
          description="Look up HTTP status codes by number or keywords.",
          func=_http_status, sample="404"))


def _json_diff_lines(a, b, path, only_diff, out):
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b), key=str):
            p = f"{path}.{key}" if path else str(key)
            if key not in a:
                out.append(f"+ {p}: {json.dumps(b[key], ensure_ascii=False, default=str)}")
            elif key not in b:
                out.append(f"- {p}: {json.dumps(a[key], ensure_ascii=False, default=str)}")
            else:
                _json_diff_lines(a[key], b[key], p, only_diff, out)
    elif isinstance(a, list) and isinstance(b, list):
        for i in range(max(len(a), len(b))):
            p = f"{path}[{i}]"
            if i >= len(a):
                out.append(f"+ {p}: {json.dumps(b[i], ensure_ascii=False, default=str)}")
            elif i >= len(b):
                out.append(f"- {p}: {json.dumps(a[i], ensure_ascii=False, default=str)}")
            else:
                _json_diff_lines(a[i], b[i], p, only_diff, out)
    elif a != b:
        out.append(f"~ {path or '$'}: {json.dumps(a, ensure_ascii=False, default=str)} -> {json.dumps(b, ensure_ascii=False, default=str)}")
    elif not only_diff:
        out.append(f"  {path or '$'}: {json.dumps(a, ensure_ascii=False, default=str)}")


def _json_diff_tool(text, o):
    try:
        a = json.loads(text)
    except Exception as e:
        raise ToolError(f"Invalid JSON (first document): {e}")
    other = o.get("other_json", "") or ""
    try:
        b = json.loads(other)
    except Exception as e:
        raise ToolError(f"Invalid JSON (second document): {e}")
    out = []
    _json_diff_lines(a, b, "", o.get("only_differences", True), out)
    return ("\n".join(out) + "\n") if out else "(no differences)\n"


_add(Tool("json-diff", "JSON Diff", "Utilities",
          description="Structural diff of two JSON documents.",
          func=_json_diff_tool,
          options=[opt("other_json", "Other JSON document", "multi", ""),
                   opt("only_differences", "Only show differences", "bool", True),
                   INDENT_OPT],
          sample='{\n  "name": "Alice",\n  "age": 30\n}'))


def _mime_tool(text, o):
    import mimetypes as _mt
    q = text.strip()
    if not q:
        raise ToolError("Enter a file extension or a MIME type.")
    if o.get("mode", "extension-to-mime") == "extension-to-mime":
        ext = q if q.startswith(".") else "." + q.lstrip(".")
        mime, _enc = _mt.guess_type("file" + ext)
        if not mime:
            raise ToolError(f"Unknown extension: {ext}")
        return f"{ext} -> {mime}\n"
    mime = q.lower()
    exts = sorted(set(_mt.guess_all_extensions(mime) or []))
    if not exts:
        exts = sorted(ext for ext, m in _mt.types_map.items() if m == mime)
    if not exts:
        raise ToolError(f"No known extensions for MIME type: {mime}")
    return "\n".join(exts) + "\n"


_add(Tool("mime-types", "MIME Types", "Utilities",
          description="Map between file extensions and MIME types.",
          func=_mime_tool,
          options=[opt("mode", "Direction", "choice", "extension-to-mime",
                       ["extension-to-mime", "mime-to-extension"])],
          sample="png"))


def _og_meta(text, o):
    esc = lambda s: engine.html_module.escape(str(s or ""), quote=True)
    lines = []
    title = o.get("title", "")
    if title:
        lines.append(f'<meta property="og:title" content="{esc(title)}">')
        lines.append(f'<meta name="twitter:title" content="{esc(title)}">')
    desc = o.get("description", "")
    if desc:
        lines.append(f'<meta property="og:description" content="{esc(desc)}">')
        lines.append(f'<meta name="twitter:description" content="{esc(desc)}">')
    url = o.get("url", "")
    if url:
        lines.append(f'<meta property="og:url" content="{esc(url)}">')
    image = o.get("image", "")
    if image:
        lines.append(f'<meta property="og:image" content="{esc(image)}">')
        lines.append(f'<meta name="twitter:image" content="{esc(image)}">')
    lines.append(f'<meta property="og:type" content="{esc(o.get("type", "website"))}">')
    site = o.get("site_name", "")
    if site:
        lines.append(f'<meta property="og:site_name" content="{esc(site)}">')
    lines.append(f'<meta name="twitter:card" content="{"summary_large_image" if image else "summary"}">')
    return "\n".join(lines) + "\n"


_add(Tool("og-meta-generator", "Open Graph Meta Generator", "Utilities",
          description="Generate Open Graph / Twitter Card meta tags.",
          func=_og_meta,
          options=[opt("title", "Title", "text", ""), opt("description", "Description", "text", ""),
                   opt("url", "URL", "text", ""), opt("image", "Image URL", "text", ""),
                   opt("type", "Type", "choice", "website", ["website", "article", "profile"]),
                   opt("site_name", "Site name", "text", "")],
          sample="", auto=False))


def _hotp_code(secret_bytes, counter, digits, alg_name):
    digestmod = getattr(hashlib, alg_name)
    mac = hmac_module.new(secret_bytes, counter.to_bytes(8, "big"), digestmod).digest()
    offset = mac[-1] & 0x0F
    code_int = (int.from_bytes(mac[offset:offset + 4], "big") & 0x7FFFFFFF) % (10 ** digits)
    return str(code_int).zfill(digits)


def _secret_bytes(s):
    t = re.sub(r"[\s\-]", "", (s or "").upper())
    t += "=" * (-len(t) % 8)
    try:
        return base64.b32decode(t)
    except Exception:
        raise ToolError("Invalid base32 secret.")


def _otp_tool(text, o):
    secret_text = (o.get("secret", "") or "").strip()
    generated = False
    if secret_text:
        secret = _secret_bytes(secret_text)
    else:
        secret = secrets.token_bytes(20)
        secret_text = base64.b32encode(secret).decode()
        generated = True
    digits = _int_opt(o.get("digits", 6), "digits")
    if not 4 <= digits <= 10:
        raise ToolError("Digits must be between 4 and 10.")
    alg = o.get("algorithm", "sha1")
    lines = []
    if generated:
        lines.append(f"Secret (base32): {secret_text}")
    if o.get("action", "generate") == "verify":
        code = (o.get("code", "") or "").strip()
        if not code:
            raise ToolError("Enter a code to verify.")
        if o.get("mode", "totp") == "totp":
            period = _int_opt(o.get("period", 30), "period")
            cur = int(time_module.time()) // max(1, period)
            ok = any(_hotp_code(secret, c, digits, alg) == code for c in (cur - 1, cur, cur + 1))
        else:
            ok = _hotp_code(secret, _int_opt(o.get("counter", 0), "counter"), digits, alg) == code
        lines.append("Valid ✓" if ok else "Invalid ✗")
        return "\n".join(lines) + "\n"
    if o.get("mode", "totp") == "totp":
        period = _int_opt(o.get("period", 30), "period")
        if period < 1:
            raise ToolError("Period must be >= 1 second.")
        cur = int(time_module.time()) // period
        for label, c in (("Previous", cur - 1), ("Current", cur), ("Next", cur + 1)):
            when = datetime.fromtimestamp(c * period, timezone.utc).isoformat()
            lines.append(f"{label} OTP: {_hotp_code(secret, c, digits, alg)}  (window start {when})")
    else:
        start = _int_opt(o.get("counter", 0), "counter")
        for c in range(start, start + 3):
            lines.append(f"Counter {c}: {_hotp_code(secret, c, digits, alg)}")
    return "\n".join(lines) + "\n"


_add(Tool("otp-generator", "OTP Generator", "Utilities",
          description="Generate and verify TOTP/HOTP one-time codes.",
          func=_otp_tool,
          options=[opt("action", "Action", "choice", "generate", ["generate", "verify"]),
                   opt("mode", "Mode", "choice", "totp", ["totp", "hotp"]),
                   opt("secret", "Secret (base32; blank = generate)", "text", ""),
                   opt("period", "Period seconds (TOTP)", "int", 30),
                   opt("counter", "Counter (HOTP)", "int", 0),
                   opt("digits", "Digits", "int", 6),
                   opt("algorithm", "Algorithm", "choice", "sha1", ["sha1", "sha256", "sha512"]),
                   opt("code", "Code to verify", "text", "")],
          sample="", auto=False))


def _safelink(text, o):
    from urllib.parse import urlparse as _up, parse_qs as _qs
    q = _qs(_up(text.strip()).query)
    target = (q.get("url") or [None])[0]
    if not target:
        raise ToolError("Invalid SafeLinks URL provided")
    return target + "\n"


_add(Tool("safelink-decoder", "Outlook Safelink Decoder", "Encoders/Decoders",
          description="Decode the target URL from an Outlook SafeLinks URL.",
          func=_safelink,
          sample="https://nam12.safelinks.protection.outlook.com/?url=https%3A%2F%2Fexample.com%2Fpage&data=04"))


def _slugify(text, o):
    sep = o.get("separator", "-") or "-"
    folded = unicodedata.normalize("NFD", text)
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    folded = folded.encode("ascii", "ignore").decode()
    if o.get("lowercase", True):
        folded = folded.lower()
    slug = re.sub(r"[^a-zA-Z0-9]+", sep, folded)
    return slug.strip(sep) + "\n"


_add(Tool("slugify-string", "Slugify String", "Utilities",
          description="Convert text to a URL slug (diacritic folding).",
          func=_slugify,
          options=[opt("separator", "Separator", "text", "-"),
                   opt("lowercase", "Lowercase", "bool", True)],
          sample="Héllo Wörld! This is a Test"))


def _ua_report(text, o):
    if not text.strip():
        raise ToolError("Enter a User-Agent string.")
    try:
        from ua_parser import user_agent_parser
        parsed = user_agent_parser.Parse(text.strip())
    except Exception as e:
        raise ToolError(f"Cannot parse User-Agent: {e}")

    def fmt(section):
        parts = [section.get("family") or "-"]
        ver = ".".join(str(section[k]) for k in ("major", "minor", "patch", "patch_minor") if section.get(k))
        if ver:
            parts.append(ver)
        return " ".join(p if i == 0 else p for i, p in enumerate(parts)).strip()

    ua, os_, dev = parsed.get("user_agent", {}), parsed.get("os", {}), parsed.get("device", {})
    device = " ".join(str(x) for x in (dev.get("brand"), dev.get("model")) if x) or dev.get("family") or "-"
    return (f"Browser: {fmt(ua)}\nOS: {fmt(os_)}\nDevice: {device}\n"
            f"Raw: {text.strip()}\n")


_add(Tool("user-agent-parser", "User-Agent Parser", "Utilities",
          description="Parse browser / OS / device from a User-Agent string.",
          func=_ua_report,
          sample="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"))


# ---- Development additions ----

def _docker_convert(text, o):
    cleaned = text.replace("\\\r\n", " ").replace("\\\n", " ").strip()
    if cleaned.startswith("$"):
        cleaned = cleaned[1:].lstrip()
    import shlex as _shlex
    try:
        tokens = _shlex.split(cleaned)
    except ValueError as e:
        raise ToolError(f"Cannot parse docker command: {e}")
    if len(tokens) < 2 or tokens[0] != "docker" or tokens[1] != "run":
        raise ToolError("Input must be a 'docker run ...' command.")
    list_flags = {"-p": "ports", "--publish": "ports", "-v": "volumes", "--volume": "volumes",
                  "--network": "networks", "--add-host": "extra_hosts", "--dns": "dns"}
    kv_flags = {"-e": "environment", "--env": "environment", "--label": "labels", "-l": "labels"}
    value_flags = {"--name": "container_name", "-u": "user", "--user": "user",
                   "-w": "working_dir", "--workdir": "working_dir", "--restart": "restart",
                   "--entrypoint": "entrypoint", "--hostname": "hostname",
                   "--memory": "mem_limit", "--cpus": "cpus"}
    bool_flags = {"-d", "--detach", "--rm", "-i", "-t", "-it", "-ti", "--init"}
    service = {}
    image = None
    command = []
    i = 2
    while i < len(tokens):
        tok = tokens[i]
        if image is not None:
            command.append(tok)
            i += 1
            continue
        name, eq, inline = tok.partition("=")
        if tok in bool_flags:
            i += 1
            continue
        if tok == "--privileged":
            service["privileged"] = True
            i += 1
            continue
        if tok == "-P" or tok == "--publish-all":
            service["publish_all_ports"] = True
            i += 1
            continue
        if name in list_flags or name in kv_flags or name in value_flags:
            value = inline if eq else (tokens[i + 1] if i + 1 < len(tokens) else "")
            if not eq:
                i += 1
            if name in list_flags:
                service.setdefault(list_flags[name], []).append(value)
            elif name in kv_flags:
                key = kv_flags[name]
                cur = service.get(key)
                if "=" in value:
                    k, v = value.split("=", 1)
                    if not isinstance(cur, dict):
                        cur = {}
                    cur[k] = v
                    service[key] = cur
                else:
                    if isinstance(cur, dict):
                        cur = [f"{k}={v}" for k, v in cur.items()]
                    elif cur is None:
                        cur = []
                    cur.append(value)
                    service[key] = cur
            else:
                service[value_flags[name]] = value
            i += 1
            continue
        if tok.startswith("-") and tok != "-":
            # unknown flag: consume a following value token if present
            if not eq and i + 1 < len(tokens) and not tokens[i + 1].startswith("-"):
                service[tok.lstrip("-").replace("-", "_")] = tokens[i + 1]
                i += 2
            else:
                service[tok.lstrip("-").replace("-", "_")] = True
                i += 1
            continue
        image = tok
        i += 1
    if not image:
        raise ToolError("No image found in docker run command.")
    svc_name = (o.get("service_name", "") or "").strip()
    if not svc_name:
        base = image.rsplit("/", 1)[-1].split(":", 1)[0]
        svc_name = re.sub(r"[^a-zA-Z0-9_-]", "-", base).strip("-").lower() or "app"
    ordered = {"image": image}
    ordered.update(service)
    if command:
        ordered["command"] = command
    return engine._yaml_dump({"services": {svc_name: ordered}}, 2)


_add(Tool("docker-run-to-docker-compose-converter", "Docker Run to Compose Converter", "Utilities",
          description="Convert a 'docker run' command to docker-compose YAML.",
          func=_docker_convert,
          options=[opt("service_name", "Service name (blank = derive)", "text", "")],
          sample="docker run -d --name web -p 8080:80 -e MODE=prod -v /host:/data myimage:latest"))


def _email_normalizer(text, o):
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if re.match(r"^[\w.%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}$", line, re.I) is None:
            out.append(f"invalid: {line}")
            continue
        local, domain = line.rsplit("@", 1)
        local = local.split("+")[0].replace(".", "").lower()
        out.append(f"{local}@{domain.lower()}")
    return "\n".join(out) + ("\n" if out else "")


_add(Tool("email-normalizer", "Email Normalizer", "Utilities",
          description="Normalize emails: lowercase, strip dots and +tags from the local part.",
          func=_email_normalizer, sample="John.Doe+news@Example.COM\nnot-an-email"))


_GIT_MEMO = """Git cheat sheet (everyday commands)

Setup:      git init | git clone <url>
Status:     git status | git diff | git log --oneline -10 | git branch -a
Stage/commit: git add <path> | git add -p | git commit -m "msg" | git commit --amend
Undo:       git restore <path> | git restore --staged <path> | git reset --soft HEAD~1
            git revert <sha> (public) | git reset --hard <sha> (destructive)
Branches:   git switch -c feature | git switch main | git merge feature
            git rebase main | git branch -d <name>
Remote:     git fetch | git pull | git push | git push -u origin <branch>
            git remote -v | git remote add origin <url>
Stash:      git stash push -m "wip" | git stash list | git stash pop | git stash apply
Fix-ups:    git blame <file> | git bisect start | git cherry-pick <sha>
"""


def _static_text(constant):
    return lambda t, o: constant


_add(Tool("git-memo", "Git Memo", "Utilities", description="Everyday Git command cheat sheet.",
          func=_static_text(_GIT_MEMO), sample="", auto=False))


_REGEX_MEMO = """Regex cheat sheet

.        any char (except newline)      \\d  digit        \\D  non-digit
\\w       word char [A-Za-z0-9_]        \\s  whitespace   \\S  non-whitespace
\\b       word boundary                  ^   start        $   end
* + ?    0+, 1+, 0/1 quantifiers        {n,m} between n and m times
*? +?    lazy quantifiers               ( )  capturing group   (?: ) non-capturing
(?= )    lookahead                       (?<= ) lookbehind     (?i) case-insensitive
[abc]    character class                 [^abc] negated         [a-z] range
|        alternation                     \\n   captured group n  \\R   any line break
Examples:
  email-ish:  [\\w.+-]+@[\\w-]+\\.[\\w.]+
  integer:    -?\\d+
  IPv4:       \\b(?:\\d{1,3}\\.){3}\\d{1,3}\\b
"""


_add(Tool("regex-memo", "Regex Memo", "Utilities", description="Regular-expression cheat sheet.",
          func=_static_text(_REGEX_MEMO), sample="", auto=False))


def _random_port(text, o):
    lo = _int_opt(o.get("min_port", 1024), "min port")
    hi = _int_opt(o.get("max_port", 65535), "max port")
    count = _int_opt(o.get("count", 1), "count")
    if not (1 <= lo <= 65535 and 1 <= hi <= 65535):
        raise ToolError("Ports must be between 1 and 65535.")
    if lo > hi:
        raise ToolError("Min port must be <= max port.")
    if not 1 <= count <= 1000:
        raise ToolError("Count must be between 1 and 1000.")
    return "".join(str(secrets.randbelow(hi - lo + 1) + lo) + "\n" for _ in range(count))


_add(Tool("random-port-generator", "Random Port Generator", "Utilities",
          description="Generate random TCP/UDP port numbers in a range.",
          func=_random_port,
          options=[opt("min_port", "Min port", "int", 1024),
                   opt("max_port", "Max port", "int", 65535),
                   opt("count", "Count", "int", 1)],
          sample="", auto=False))


def _c_lib(text, o):
    return _C_LIB_TEXT


_C_LIB_TEXT = """C snippets library (small self-contained helpers)

--- reverse a string in place ---
static void str_reverse(char *s) {
    for (char *a = s, *b = s + strlen(s) - 1; a < b; a++, b--) {
        char t = *a; *a = *b; *b = t;
    }
}

--- swap two ints ---
#define SWAP_INT(a, b) do { int _t = (a); (a) = (b); (b) = _t; } while (0)

--- is prime (trial division) ---
static int is_prime(long n) {
    if (n < 2) return 0;
    for (long i = 2; i * i <= n; i++)
        if (n % i == 0) return 0;
    return 1;
}

--- factorial (unsigned long, n <= 20) ---
static unsigned long factorial(int n) {
    unsigned long r = 1;
    for (int i = 2; i <= n; i++) r *= (unsigned long)i;
    return r;
}

--- copy a file (streaming) ---
static int copy_file(const char *src, const char *dst) {
    FILE *in = fopen(src, "rb"), *out = fopen(dst, "wb");
    if (!in || !out) { if (in) fclose(in); if (out) fclose(out); return -1; }
    unsigned char buf[8192]; size_t n;
    while ((n = fread(buf, 1, sizeof buf, in)) > 0)
        if (fwrite(buf, 1, n, out) != n) { fclose(in); fclose(out); return -1; }
    fclose(in); fclose(out); return 0;
}

--- min / max macros ---
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define MAX(a, b) ((a) > (b) ? (a) : (b))
#define ARRAY_LEN(a) (sizeof(a) / sizeof((a)[0]))
"""


_add(Tool("c-lib", "C Snippets Library", "Utilities",
          description="Small, self-contained C helper snippets.",
          func=_c_lib, sample="", auto=False))


# ---- Network additions ----

def _ipv4_parse(text):
    try:
        return ipaddress.IPv4Address(text.strip())
    except Exception:
        raise ToolError(f"Invalid IPv4 address: {text.strip()!r}")


def _ipv4_converter(text, o):
    ip = _ipv4_parse(text)
    mapped = ipaddress.IPv6Address(int(ip) + 0xFFFF00000000)
    return (f"Decimal: {int(ip)}\n"
            f"Hexadecimal: 0x{int(ip):08X}\n"
            f"Binary: {int(ip):032b}\n"
            f"Octal: 0o{int(ip):o}\n"
            f"Ipv6: {mapped.exploded}\n"
            f"Ipv6 (short): ::ffff:{ip}\n")


_add(Tool("ipv4-address-converter", "IPv4 Address Converter", "Network",
          description="Convert an IPv4 address to decimal/hex/binary/IPv6-mapped forms.",
          func=_ipv4_converter, sample="192.168.1.1"))


def _ipv4_range(text, o):
    t = text.strip()
    cap = _int_opt(o.get("max_addresses", 65536), "max addresses")
    if "/" in t:
        try:
            net = ipaddress.IPv4Network(t, strict=False)
        except Exception:
            raise ToolError(f"Invalid CIDR range: {t!r}")
        start, end = int(net.network_address), int(net.broadcast_address)
    elif "-" in t:
        a, b = t.split("-", 1)
        start, end = int(_ipv4_parse(a)), int(_ipv4_parse(b))
        if end < start:
            start, end = end, start
    else:
        return str(_ipv4_parse(t)) + "\n"
    count = end - start + 1
    if count > cap:
        raise ToolError(f"Range has {count} addresses, exceeding the cap of {cap}. Increase 'Max addresses' to expand it anyway.")
    return "".join(str(ipaddress.IPv4Address(n)) + "\n" for n in range(start, end + 1))


_add(Tool("ipv4-range-expander", "IPv4 Range Expander", "Network",
          description="Expand a CIDR range or start-end range into every IPv4 address.",
          func=_ipv4_range,
          options=[opt("max_addresses", "Max addresses", "int", 65536)],
          sample="192.168.1.0/24"))


def _ipv4_subnet(text, o):
    ip = _ipv4_parse(text)
    prefix = _int_opt(o.get("prefix_length", 24), "prefix length")
    if not 0 <= prefix <= 32:
        raise ToolError("Prefix length must be between 0 and 32.")
    net = ipaddress.IPv4Network(f"{ip}/{prefix}", strict=False)
    total = net.num_addresses
    if prefix >= 31:
        first, last, usable = net.network_address, net.broadcast_address, total
    else:
        first = ipaddress.IPv4Address(int(net.network_address) + 1)
        last = ipaddress.IPv4Address(int(net.broadcast_address) - 1)
        usable = total - 2
    return (f"Network: {net.network_address}\nBroadcast: {net.broadcast_address}\n"
            f"Netmask: {net.netmask} ({int(net.netmask):032b})\n"
            f"Wildcard: {net.hostmask}\nFirst host: {first}\nLast host: {last}\n"
            f"Total addresses: {total}\nUsable hosts: {usable}\nCIDR: {net.with_prefixlen}\n")


_add(Tool("ipv4-subnet-calculator", "IPv4 Subnet Calculator", "Network",
          description="Compute network, broadcast, hosts and netmask for an IPv4/CIDR pair.",
          func=_ipv4_subnet,
          options=[opt("prefix_length", "Prefix length", "int", 24)],
          sample="192.168.1.42"))


def _ipv6_ula(text, o):
    subnet_raw = str(o.get("subnet_id", "") or "").strip()
    if subnet_raw:
        try:
            subnet = int(subnet_raw, 0)
        except ValueError:
            raise ToolError(f"Invalid subnet id: {subnet_raw!r}")
        if not 0 <= subnet <= 0xFFFF:
            raise ToolError("Subnet id must be between 0 and 65535 (0xFFFF).")
    else:
        subnet = secrets.randbelow(0x10000)
    gid = secrets.token_bytes(5)
    prefix_int = int.from_bytes(bytes([0xFD]) + gid + subnet.to_bytes(2, "big"), "big") << 64
    network = ipaddress.IPv6Address(prefix_int)
    last = ipaddress.IPv6Address(prefix_int + (1 << 64) - 1)
    return f"IPv6 ULA: {network.compressed}/48\nFirst routable block: {network.compressed}\nLast routable block: {last.compressed}\n"


_add(Tool("ipv6-ula-generator", "IPv6 ULA Generator", "Network",
          description="Generate a random IPv6 Unique Local Address (ULA) prefix.",
          func=_ipv6_ula,
          options=[opt("subnet_id", "Subnet ID (blank = random)", "text", "")],
          sample="", auto=False))


def _mac_gen(text, o):
    quantity = _int_opt(o.get("quantity", 1), "quantity")
    if not 1 <= quantity <= 1000:
        raise ToolError("Quantity must be between 1 and 1000.")
    sep = {"colon": ":", "dash": "-", "dot": "."}[o.get("separator", "colon")]
    upper = o.get("uppercase", True)
    out = []
    for _ in range(quantity):
        raw = bytearray(secrets.token_bytes(6))
        raw[0] = (raw[0] & 0xFE) | 0x02  # locally administered, unicast
        if sep == ".":
            s = "".join(f"{raw[i]:02X}{raw[i + 1]:02X}." for i in (0, 2, 4))[:-1]
        else:
            s = sep.join(f"{b:02X}" for b in raw)
        out.append(s if upper else s.lower())
    return "\n".join(out) + "\n"


_add(Tool("mac-address-generator", "MAC Address Generator", "Network",
          description="Generate random locally-administered MAC addresses.",
          func=_mac_gen,
          options=[opt("quantity", "Quantity", "int", 1),
                   opt("separator", "Separator", "choice", "colon", ["colon", "dash", "dot"]),
                   opt("uppercase", "Uppercase", "bool", True)],
          sample="", auto=False))


_OUI_CACHE = None


def _oui_data():
    global _OUI_CACHE
    if _OUI_CACHE is None:
        import json as _json
        from pathlib import Path as _P
        path = _P(__file__).resolve().parent / "data" / "oui.json"
        if not path.is_file():
            raise ToolError("The OUI dataset is not included in this build (devtoolbox/data/oui.json missing).")
        _OUI_CACHE = _json.loads(path.read_text(encoding="utf-8"))
    return _OUI_CACHE


def _mac_lookup(text, o):
    cleaned = re.sub(r"[^0-9A-Fa-f]", "", text.strip()).upper()
    if len(cleaned) < 6:
        raise ToolError(f"Enter a MAC address (got {len(cleaned)} hex chars, need at least 6 for the OUI).")
    oui = _oui_data()
    prefix = cleaned[:6]
    vendor = oui.get(prefix)
    if not vendor:
        raise ToolError(f"Vendor info: not found for OUI {prefix[:2]}-{prefix[2:4]}-{prefix[4:]}")
    return f"OUI: {prefix[:2]}-{prefix[2:4]}-{prefix[4:]}\nVendor info: {vendor}\n"


_add(Tool("mac-address-lookup", "MAC Address Lookup", "Network",
          description="Look up the vendor of a MAC address OUI (IEEE registry data).",
          func=_mac_lookup, sample="00-00-0C-12-34-56"))


# ---- Text additions ----

def _ascii_drawer(text, o):
    if not text.strip():
        raise ToolError("Enter text to draw.")
    if len(text) > 500:
        raise ToolError("Text is too long for ASCII drawing (max 500 chars).")
    try:
        import pyfiglet
        return pyfiglet.figlet_format(text.rstrip("\n"), font=(o.get("font") or "standard").strip() or "standard") + "\n"
    except Exception as e:
        raise ToolError(f"Cannot render ASCII art (check the font name): {e}")


_add(Tool("ascii-text-drawer", "ASCII Text Drawer", "Utilities",
          description="Render text as ASCII art (figlet fonts).",
          func=_ascii_drawer,
          options=[opt("font", "Font (e.g. standard, slant, big, doom)", "text", "standard")],
          sample="Hello"))


def _numeronym_word(m):
    w = m.group(0)
    if len(w) <= 3:
        return w
    return f"{w[0]}{len(w) - 2}{w[-1]}"


def _numeronym(text, o):
    return re.sub(r"[A-Za-z]+", _numeronym_word, text) + "\n"


_add(Tool("numeronym-generator", "Numeronym Generator", "Utilities",
          description="Shorten words to numeronyms (internationalization -> i18n).",
          func=_numeronym, sample="internationalization accessibility"))


def _obfuscator(text, o):
    first = _int_opt(o.get("show_first", 0), "show first")
    last = _int_opt(o.get("show_last", 0), "show last")
    mask = (o.get("mask_char", "*") or "*")[0]
    out = []
    for line in text.splitlines():
        if len(line) <= first + last:
            out.append(line)
            continue
        head = line[:first] if first else ""
        tail = line[len(line) - last:] if last else ""
        out.append(head + mask * (len(line) - first - last) + tail)
    return "\n".join(out) + ("\n" if out else "")


_add(Tool("string-obfuscator", "String Obfuscator", "Utilities",
          description="Mask the middle of each line, keeping first/last N characters visible.",
          func=_obfuscator,
          options=[opt("show_first", "Show first N chars", "int", 0),
                   opt("show_last", "Show last N chars", "int", 0),
                   opt("mask_char", "Mask character", "text", "*")],
          sample="4111111111111111\nsecret-password"))


def _text_stats(text, o):
    chars = len(text)
    chars_no_space = len(text.replace(" ", "").replace("\t", "").replace("\n", "").replace("\r", ""))
    words = re.findall(r"\S+", text)
    lines = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    sentences = [s for s in re.split(r"[.!?]+", text) if s.strip()]
    paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    unique = len(set(w.lower().strip(".,;:!?()[]{}<>\"'") for w in words))
    word_lens = [len(w) for w in words]
    avg = round(sum(word_lens) / len(word_lens), 2) if word_lens else 0
    longest = max(words, key=len) if words else "-"
    minutes = round(len(words) / 200, 1) if words else 0
    return (f"Characters: {chars}\nCharacters (no whitespace): {chars_no_space}\n"
            f"Words: {len(words)}\nLines: {lines}\nSentences: {len(sentences)}\n"
            f"Paragraphs: {len(paragraphs)}\nUnique words: {unique}\n"
            f"Average word length: {avg}\nLongest word: {longest}\nReading time: ~{minutes} min\n")


_add(Tool("text-statistics", "Text Statistics", "Utilities",
          description="Counts: characters, words, lines, sentences, reading time, and more.",
          func=_text_stats, sample="The quick brown fox jumps over the lazy dog. It was a bright day!"))


# ---- Math / Measurement / Images / Data additions ----

def _eta_calc(text, o):
    remaining = _float_opt(o.get("remaining", ""), "remaining amount")
    rate = _float_opt(o.get("rate", ""), "rate")
    if remaining < 0:
        raise ToolError("Remaining amount cannot be negative.")
    if rate <= 0:
        raise ToolError("Rate must be greater than zero.")
    unit_seconds = {"seconds": 1, "minutes": 60, "hours": 3600, "days": 86400}[o.get("unit", "seconds")]
    start_raw = (o.get("start_from", "") or "").strip()
    if start_raw:
        try:
            start = datetime.fromisoformat(start_raw.replace("Z", "+00:00"))
        except ValueError:
            try:
                start = datetime.combine(_parse_date(start_raw, "start date"), time(0, 0))
            except ToolError:
                raise
            start = start.replace(tzinfo=timezone.utc)
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
    else:
        start = datetime.now(timezone.utc)
    seconds = remaining / rate * unit_seconds
    eta = start + timedelta(seconds=seconds)
    total = int(round(seconds))
    d, rem = divmod(total, 86400)
    h, rem = divmod(rem, 3600)
    mi, s = divmod(rem, 60)
    human = " ".join(part for part in (f"{d}d" if d else "", f"{h}h" if h else "",
                                       f"{mi}m" if mi else "", f"{s}s" if s or total == 0 else "") if part)
    return f"Duration: {human} ({total} seconds)\nETA: {eta.isoformat()}\n"


_add(Tool("eta-calculator", "ETA Calculator", "Utilities",
          description="Estimate completion time from remaining work and rate.",
          func=_eta_calc,
          options=[opt("remaining", "Remaining amount", "text", ""),
                   opt("rate", "Rate per unit", "text", ""),
                   opt("unit", "Unit", "choice", "seconds", ["seconds", "minutes", "hours", "days"]),
                   opt("start_from", "Start from (ISO date/time, blank = now)", "text", "")],
          sample="", auto=False))


_MATH_FUNCS = {name: getattr(math, name) for name in
               ("sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sinh", "cosh", "tanh",
                "log", "log2", "log10", "exp", "floor", "ceil")}
_MATH_FUNCS.update({"abs": abs, "min": min, "max": max, "round": round, "pow": pow})
_MATH_CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau}


def _math_eval(text, o):
    expr = text.strip()
    if not expr:
        raise ToolError("Enter a mathematical expression.")

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise ToolError(f"Unsupported constant: {node.value!r}")
            return node.value
        if isinstance(node, ast.BinOp):
            left, right = ev(node.left), ev(node.right)
            ops = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
                   ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b,
                   ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b,
                   ast.Pow: lambda a, b: a ** b}
            fn = ops.get(type(node.op))
            if fn is None:
                raise ToolError(f"Unsupported operator: {type(node.op).__name__}")
            return fn(left, right)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            v = ev(node.operand)
            return v if isinstance(node.op, ast.UAdd) else -v
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.keywords is not None:
            if node.keywords:
                raise ToolError("Keyword arguments are not supported.")
            fn = _MATH_FUNCS.get(node.func.id)
            if fn is None:
                raise ToolError(f"Unsupported function: {node.func.id} (allowed: {', '.join(sorted(_MATH_FUNCS))})")
            return fn(*[ev(a) for a in node.args])
        if isinstance(node, ast.Name) and node.id in _MATH_CONSTS:
            return _MATH_CONSTS[node.id]
        raise ToolError(f"Unsupported expression element: {type(node).__name__}")

    try:
        tree = ast.parse(expr, mode="eval")
        result = ev(tree)
    except ToolError:
        raise
    except ZeroDivisionError:
        raise ToolError("Division by zero.")
    except (SyntaxError, ValueError, OverflowError) as e:
        raise ToolError(f"Invalid expression: {e}")
    if isinstance(result, float) and result.is_integer() and abs(result) < 1e16:
        return f"{int(result)}\n"
    return f"{result:.12g}\n" if isinstance(result, float) else f"{result}\n"


_add(Tool("math-evaluator", "Math Evaluator", "Utilities",
          description="Evaluate a math expression (functions: sqrt, sin, cos, log, abs, min, max, ...).",
          func=_math_eval, sample="sqrt(16) + 2 * 3"))


def _percentage(text, o):
    x = _float_opt(o.get("x", ""), "X")
    y = _float_opt(o.get("y", ""), "Y")
    mode = o.get("mode", "percent-of")
    if mode == "percent-of":
        return f"What is {x:g}% of {y:g}?  {x:g}% × {y:g} = {x * y / 100:g}\n"
    if mode == "percent-of-which":
        if y == 0:
            raise ToolError("Y cannot be zero.")
        return f"{x:g} is what percent of {y:g}?  {x / y * 100:g}%\n"
    if y == 0:
        raise ToolError("Old value (Y) cannot be zero.")
    change = (x - y) / abs(y) * 100
    direction = "increase" if change >= 0 else "decrease"
    return f"Percentage {direction} from {y:g} to {x:g}: {abs(change):g}% ({change:+g}%)\n"


_add(Tool("percentage-calculator", "Percentage Calculator", "Utilities",
          description="Percentage-of, percent-of-which, and percent change calculations.",
          func=_percentage,
          options=[opt("mode", "Mode", "choice", "percent-of",
                       ["percent-of", "percent-of-which", "percent-change"]),
                   opt("x", "X", "text", ""), opt("y", "Y", "text", "")],
          sample="", auto=False))


def _benchmark(text, o):
    # NOTE: executes the user's own snippet locally (same trust model as the
    # original tool's in-browser JS evaluation). Only run code you wrote.
    code = text.strip("\n")
    if not code.strip():
        raise ToolError("Enter Python code to benchmark (executed locally).")
    iterations = _int_opt(o.get("iterations", 100), "iterations")
    warmup = _int_opt(o.get("warmup", 0), "warmup")
    if not 1 <= iterations <= 100000 or not 0 <= warmup <= 100000:
        raise ToolError("Iterations/warmup must be within 1..100000 / 0..100000.")
    try:
        code_obj = compile(code, "<benchmark>", "exec")
    except SyntaxError as e:
        raise ToolError(f"Invalid Python code: {e}")
    ns = {"__name__": "__benchmark__"}
    try:
        for _ in range(warmup):
            exec(code_obj, ns)
        times = []
        for idx in range(iterations):
            ns["i"] = idx
            t0 = time_module.perf_counter_ns()
            exec(code_obj, ns)
            times.append(time_module.perf_counter_ns() - t0)
    except (Exception, SystemExit) as e:
        raise ToolError(f"Benchmark code failed: {type(e).__name__}: {e}")
    ms = [t / 1e6 for t in times]
    mean = statistics.fmean(ms)
    sd = statistics.pstdev(ms) if len(ms) > 1 else 0.0
    return (f"Iterations: {iterations}\nTotal: {sum(ms):.3f} ms\nMean: {mean:.4f} ms\n"
            f"Min: {min(ms):.4f} ms\nMax: {max(ms):.4f} ms\nStdev: {sd:.4f} ms\n")


_add(Tool("benchmark-builder", "Benchmark Builder", "Utilities",
          description="Time a Python snippet over N iterations (executes your code locally).",
          func=_benchmark,
          options=[opt("iterations", "Iterations", "int", 100),
                   opt("warmup", "Warmup runs", "int", 0)],
          sample="total = sum(range(1000))"))


def _svg_placeholder(text, o):
    w = _int_opt(o.get("width", 800), "width")
    h = _int_opt(o.get("height", 600), "height")
    if not (1 <= w <= 10000 and 1 <= h <= 10000):
        raise ToolError("Width/height must be between 1 and 10000.")
    bg = (o.get("bg_color", "#CCCCCC") or "").strip()
    fg = (o.get("text_color", "#888888") or "").strip()
    for label, col in (("background", bg), ("text", fg)):
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", col):
            raise ToolError(f"Invalid {label} color (expected #RRGGBB): {col!r}")
    label_text = (o.get("text", "") or "").strip() or f"{w} x {h}"
    esc = lambda s: engine.html_module.escape(str(s), quote=True)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}"><rect width="100%" height="100%" fill="{esc(bg)}"/>'
            f'<text x="50%" y="50%" dominant-baseline="middle" text-anchor="middle" '
            f'font-family="sans-serif" font-size="24" fill="{esc(fg)}">{esc(label_text)}</text></svg>\n')


_add(Tool("svg-placeholder-generator", "SVG Placeholder Generator", "Utilities",
          description="Generate an SVG placeholder image snippet.",
          func=_svg_placeholder,
          options=[opt("width", "Width", "int", 800), opt("height", "Height", "int", 600),
                   opt("text", "Text (blank = dimensions)", "text", ""),
                   opt("bg_color", "Background (#RRGGBB)", "text", "#CCCCCC"),
                   opt("text_color", "Text color (#RRGGBB)", "text", "#888888")],
          sample="", auto=False))


def _iban_report(text, o):
    from stdnum.iban import compact as _compact, validate as _validate
    raw = (text or "").strip()
    if not raw:
        raise ToolError("No IBAN provided")
    try:
        number = _validate(_compact(raw))
    except Exception as e:
        raise ToolError(str(e) or "Invalid IBAN")
    pretty = " ".join(number[i:i + 4] for i in range(0, len(number), 4))
    return (f"Valid ✓\nIBAN: {pretty}\nCompact: {number}\nCountry: {number[:2]}\n"
            f"Check digits: {number[2:4]}\nBBAN: {number[4:]}\n")


_add(Tool("iban-validator-and-parser", "IBAN Validator and Parser", "Utilities",
          description="Validate IBANs (mod-97 + national rules) and show their structure.",
          func=_iban_report, sample="DE89 3704 0044 0532 0130 00"))


def _phone_report(text, o):
    import phonenumbers
    from phonenumbers import geocoder, carrier
    raw = (text or "").strip()
    if not raw:
        raise ToolError("Enter a phone number.")
    region = (o.get("region", "") or "").strip().upper() or None
    try:
        num = phonenumbers.parse(raw, region)
    except Exception as e:
        raise ToolError(f"Cannot parse phone number: {e}")
    type_names = {0: "FIXED_LINE", 1: "MOBILE", 2: "FIXED_LINE_OR_MOBILE", 3: "TOLL_FREE",
                  4: "PREMIUM_RATE", 5: "SHARED_COST", 6: "VOIP", 7: "PERSONAL_NUMBER",
                  8: "PAGER", 9: "UAN", 10: "VOICEMAIL", 99: "UNKNOWN"}
    return (f"E.164: {phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)}\n"
            f"International: {phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.INTERNATIONAL)}\n"
            f"National: {phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.NATIONAL)}\n"
            f"RFC3966: {phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.RFC3966)}\n"
            f"Country code: {num.country_code}\nNational number: {num.national_number}\n"
            f"Region: {geocoder.country_name_for_number(num, 'en') or '-'}\n"
            f"Carrier: {carrier.name_for_number(num, 'en') or '-'}\n"
            f"Type: {type_names.get(phonenumbers.number_type(num), '?')}\n"
            f"Possible: {phonenumbers.is_possible_number(num)}\nValid: {phonenumbers.is_valid_number(num)}\n")


_add(Tool("phone-parser-and-formatter", "Phone Parser and Formatter", "Utilities",
          description="Parse and format phone numbers (E.164/international/national).",
          func=_phone_report,
          options=[opt("region", "Default region (e.g. US)", "text", "")],
          sample="+1 415-555-2671"))


# ---- Partials: crontab generator + date converter ----

def _crontab_gen(text, o):
    fields = [o.get("minute", "*"), o.get("hour", "*"), o.get("day_of_month", "*"),
              o.get("month", "*"), o.get("day_of_week", "*")]
    specs = [(0, 59, None), (0, 23, None), (1, 31, None), (1, 12, _MONTHS), (0, 7, _DAYS)]
    for (lo, hi, names), spec in zip(specs, fields):
        _cron_field(str(spec), lo, hi, names)
    expr = " ".join(str(f).strip() for f in fields)
    return expr + "\n\n" + cron_describe_and_next(expr)


_add(Tool("crontab-generator", "Crontab Generator", "Utilities",
          description="Build a cron expression from fields and see its meaning + next runs.",
          func=_crontab_gen,
          options=[opt("minute", "Minute", "text", "*"), opt("hour", "Hour", "text", "*"),
                   opt("day_of_month", "Day of month", "text", "*"),
                   opt("month", "Month", "text", "*"), opt("day_of_week", "Day of week", "text", "*")],
          sample="", auto=False))


def _date_convert(text, o):
    from email.utils import format_datetime as _rfc2822
    raw = text.strip()
    if not raw:
        raise ToolError("Enter a date/time.")
    in_fmt = (o.get("input_format", "") or "").strip()
    dt = None
    if in_fmt:
        try:
            dt = datetime.strptime(raw, in_fmt)
        except ValueError as e:
            raise ToolError(f"Date does not match format {in_fmt!r}: {e}")
    else:
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d"):
                try:
                    dt = datetime.strptime(raw, fmt)
                    break
                except ValueError:
                    continue
        if dt is None:
            raise ToolError(f"Cannot parse date/time: {raw!r}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    out_fmt = (o.get("output_format", "") or "").strip()
    lines = [f"ISO 8601: {dt.isoformat()}", f"RFC 2822: {_rfc2822(dt.astimezone(timezone.utc))}",
             f"Unix seconds: {int(dt.timestamp())}", f"Unix milliseconds: {int(dt.timestamp() * 1000)}"]
    if out_fmt:
        lines.append(f"Custom ({out_fmt}): {dt.strftime(out_fmt)}")
    return "\n".join(lines) + "\n"


_add(Tool("date-converter", "Date Converter", "Utilities",
          description="Parse a date/time and reformat it (ISO, RFC 2822, Unix, custom pattern).",
          func=_date_convert,
          options=[opt("input_format", "Input format (blank = auto)", "text", ""),
                   opt("output_format", "Output format (strftime)", "text", "")],
          sample="2026-12-18 10:30:00"))


# ---- Browser-oriented special panels (web GUI primary; Tk fallbacks) ----

_add(Tool("device-information", "Device Information", "Utilities", kind="deviceinfo",
          description="Browser/screen/device details (web GUI panel)."))
_add(Tool("keycode-info", "Keycode Info", "Utilities", kind="keycode",
          description="Inspect keyboard events: key, code, location, modifiers."))
_add(Tool("camera-recorder", "Camera Recorder", "Utilities", kind="camera",
          description="Record from your camera (web GUI, browser permission required)."))
_add(Tool("emoji-picker", "Emoji Picker", "Utilities", kind="emoji",
          description="Search and copy emojis (web GUI panel)."))
_add(Tool("html-wysiwyg-editor", "HTML WYSIWYG Editor", "Previewers", kind="wysiwyg",
          description="Rich-text editor producing HTML (web GUI panel)."))
_add(Tool("chronometer", "Chronometer", "Utilities", kind="stopwatch",
          description="Stopwatch: start, stop, reset."))


__all__ = [t.id for t in TOOLS]
