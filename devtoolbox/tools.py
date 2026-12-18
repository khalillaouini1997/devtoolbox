"""Tool registry for DevToolbox (clean-room).

One registry drives the GUI sidebar/tabs, the CLI subcommands and the
MCP server tool list. Text tools are pure text+options -> text functions.
"""
import base64
import difflib
import hashlib
import hmac as hmac_module
import io
import json
import math
import os
import re
import secrets
import string
import sys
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
              "Utilities", "QR Code", "REST Client", "Previewers"]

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


__all__ = [t.id for t in TOOLS]
