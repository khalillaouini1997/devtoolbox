#!/usr/bin/env python3
"""Self-check for DevToolbox engine/registry. Run: python3 run_tests.py"""
import json
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from devtoolbox import engine, generators
from devtoolbox.engine import ToolError
from devtoolbox.tools import TOOLS, tool_by_id, CATEGORIES
from devtoolbox import tools as T

passed = 0


def check(name, cond, extra=""):
    global passed
    assert cond, f"FAIL: {name} {extra}"
    passed += 1


def run(tid, text="", **opts):
    tool = tool_by_id(tid)
    assert tool is not None, f"missing tool {tid}"
    merged = tool.defaults()
    merged.update(opts)
    return tool.func(text, merged)


def raises(tid, text="", **opts):
    try:
        run(tid, text, **opts)
    except ToolError:
        return True
    return False


# registry sanity
ids = [t.id for t in TOOLS]
check("unique ids", len(ids) == len(set(ids)))
check("tool count >= 120", len(TOOLS) >= 120, str(len(TOOLS)))
check("all categories present", all(any(t.category == c for t in TOOLS) for c in CATEGORIES))
check("text tools >= 100", sum(1 for t in TOOLS if t.kind == "text") >= 100)

# converters round trips
data = [{"id": 1, "name": "Alice", "role": "Admin"}, {"id": 2, "name": "Bob", "role": "User"}]
for fmt in ("yaml", "csv", "tsv", "xml", "toml", "toon"):
    out = run(f"json-to-{fmt}", json.dumps(data))
    back = json.loads(run(f"{fmt}-to-json", out))
    # XML wraps a list root in <root><item>…</item></root>; TOML wraps it as [[items]].
    expected = {"root": {"item": data}} if fmt == "xml" else {"items": data} if fmt == "toml" else data
    check(f"json->{fmt}->json", back == expected, f"{out!r} -> {back!r}")

obj = {"title": "Sample", "owner": {"name": "Alice", "role": "Admin"}, "count": 3,
       "tags": ["a", "b"], "users": data}
for fmt in ("yaml", "toml", "toon"):
    out = run("json-to-" + fmt, json.dumps(obj))
    back = json.loads(run(fmt + "-to-json", out))
    check(f"nested json->{fmt}->json", back == obj, f"{out!r} -> {back!r}")

check("xml attrs", json.loads(run("xml-to-json", '<user id="1"><name>Alice</name></user>')) == {"user": {"@id": 1, "name": "Alice"}})
check("csv types", json.loads(run("csv-to-json", "id,score,ok\n1,9.5,true")) == [{"id": 1, "score": 9.5, "ok": True}])
check("json invalid raises", raises("json-to-yaml", "{oops"))

# formatters / minifiers
check("json-format", run("json-format", '{"a":[1,2]}').startswith('{\n  "a"'))
check("json-minify", run("json-minify", '{\n "a" : 1 }').strip() == '{"a":1}')
check("xml-format", "<root>" in run("xml-format", "<root><a>1</a></root>"))
_sql_out = run("sql-format", "select id from users where id = 1;")
check("sql-format", "FROM users" in _sql_out and _sql_out.count("\n") >= 2, repr(_sql_out))
check("toml-format", "title =" in run("toml-format", 'title="x"'))
check("toon-format", "users[2]" in run("toon-format", T.SAMPLES["toon"]))

# validators
check("json valid", run("json-validate", '{"a":1}').startswith("Valid"))
check("json invalid", raises("json-validate", "{bad"))
schema = '{"type":"object","required":["id"],"properties":{"id":{"type":"integer"}}}'
check("jsonschema ok", run("json-validate", '{"id":1}', schema=schema).startswith("Valid"))
check("jsonschema bad type", raises("json-validate", '{"id":"x"}', schema=schema))
check("jsonschema missing", raises("json-validate", '{"name":"x"}', schema=schema))
xsd = generators.xml_to_xsd('<user id="1"><name>Alice</name></user>')
check("xsd generated validates", run("xml-validate", '<user id="1"><name>Alice</name></user>', schema=xsd, schema_kind="xsd").startswith("Valid"))
check("xml invalid", raises("xml-validate", "<a><b></a>"))
check("yaml invalid", raises("yaml-validate", "a: [1,\n"))

# encoders
check("base64", run("base64-encode", "Hello") == "SGVsbG8=\n" and run("base64-decode", "SGVsbG8=") == "Hello\n")
check("url", run("url-encode", "a b&c") == "a%20b%26c\n" and run("url-decode", "a%20b%26c") == "a b&c\n")
check("url parser", "host: example.com" in run("url-parser", "https://example.com:8080/p?q=1"))
check("html entities", run("html-entity-decode", "&lt;a&gt;") == "<a>\n")
check("hex", run("hex-decode", "48 65 6c 6c 6f").strip() == "Hello")
check("hex 0x", run("hex-decode", "0x48\\x65").strip() == "He")
check("backslash", run("backslash-unescape", 'a\\nb\\\\c') == "a\nb\\c\n")
jwt = T.SAMPLES["jwt"]
check("jwt payload", '"name": "John Doe"' in run("jwt-decoder", jwt))
check("jwt verify", "Signature valid: yes" in run("jwt-decoder", jwt, secret="your-256-bit-secret", verify=True))
check("number format", "0xFF" in run("number-format-converter", "255"))

# hash / uuid / timestamp
check("sha256", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad" in run("hash", "abc"))
check("hmac", "HMAC" in run("hash", "abc", hmac_key="key"))
check("uuid v4", bool(re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
                                   run("uuid", "").strip())))
check("uuid v5 deterministic", run("uuid", "", type="v5") == run("uuid", "", type="v5"))
check("ulid", len(run("uuid", "", type="ulid").strip()) == 26)
check("ksuid", len(run("uuid", "", type="ksuid").strip()) == 27)
check("uuid validate", "valid" in run("uuid-validate", "550e8400-e29b-41d4-a716-446655440000"))
check("timestamp epoch", "1970-01-01" in run("timestamp", "0"))
check("timestamp date", "1710000000" in run("timestamp", "2024-03-09T16:00:00Z") or
      "epoch seconds" in run("timestamp", "2024-03-09T16:00:00Z"))

# code generators
check("json->python", "class Root" in run("json-to-python", '{"name":"x","tags":["a"]}'))
check("json->java", "public class Root" in run("json-to-java", '{"name":"x"}'))
check("json->typescript", "export interface Root" in run("json-to-typescript", '{"name":"x"}'))
check("json->dart", "class Root" in run("json-to-dart", '{"name":"x"}'))
check("json->go", "type Root struct" in run("json-to-go", '{"name":"x"}'))
check("json->schema", json.loads(run("json-to-schema", '{"id":1}'))["properties"]["id"]["type"] == "integer")
check("xml->xsd", "<xs:schema" in run("xml-to-xsd", "<root><a>1</a></root>"))
curl = T.SAMPLES["curl"]
for lang in ("python", "java", "go", "php", "rust", "typescript"):
    out = run(f"curl-to-{lang}", curl)
    check(f"curl->{lang}", "api.example.com" in out, lang)
check("curl python json body", "Alice" in run("curl-to-python", curl))

# utilities
check("text-case", run("text-case", "HelloWorld example").strip() == "hello_world_example")
check("lorem", run("lorem-ipsum", "", paragraphs=2).count("\n\n") == 1)
check("token counter", run("token-counter", "hello world").startswith("characters: 11"))
check("unit km->m", "10000" in run("unit-converter", "10 km", target="m"))
check("temperature", "212" in run("unit-converter", "100c", category="temperature"))
check("date add", "2026-01-16" in run("date-calculator", "2026-01-15", amount=1, unit="days"))
check("date diff", "total days: 9" in run("date-calculator", "2026-01-01", operation="difference", compare_date="2026-01-10"))
check("age", "age: 30" in run("age-calculator", "1995-06-15", as_of="2025-06-15"))
check("chmod octal", "octal: 755" in run("chmod-calculator", "755"))
check("chmod symbolic", "octal: 755" in run("chmod-calculator", "u=rwx,go=rx"))
check("chmod rwx", "octal: 755" in run("chmod-calculator", "rwxr-xr-x"))
cron_out = run("cron-parser", "0 9 * * MON-FRI")
check("cron next", "next runs:" in cron_out and "09:00:00" in cron_out)
check("color", "rgb(255, 136, 0)" in run("color-converter", "#ff8800"))
check("color hsl", "rgb(255, 136, 0)" in run("color-converter", "hsl(32, 100%, 50%)"))
check("http parser", '"method": "POST"' in run("http-request-parser", "POST /x HTTP/1.1\nHost: h\n\n{}"))
check("password gen", all(len(x) == 12 for x in run("password-generator", "", length=12, count=3).strip().splitlines()))
check("secret key hex", bool(re.fullmatch(r"[0-9a-f]+", run("password-generator", "", mode="secret-key", length=32, count=1).strip())))

# regex / diff helpers
check("regex tester", "2 match(es)" in T.regex_test(r"(\w+)@(\w+)", "", "a@b c@d"))
check("regex replace", "REPLACED" in T.regex_test(r"\d+", "", "a1b22", "REPLACED"))
check("diff", "-line two" in T.diff_texts("line two", "line 2"))

# encryption round trip
enc = run("encryption", "secret text", password="pw123", algorithm="aes")
check("aes roundtrip", run("encryption", enc, password="pw123", algorithm="aes", action="decrypt").strip() == "secret text")
enc2 = run("encryption", "secret text", password="pw123", algorithm="chacha20")
check("chacha roundtrip", run("encryption", enc2, password="pw123", algorithm="chacha20", action="decrypt").strip() == "secret text")

# csv->html + viewers + previews
check("csv html", "<table>" in run("csv-to-html", "a,b\n1,2"))
check("viewer parse", '"a"' in tool_by_id("json-viewer").func('{"a":1}', {}))
check("md preview", "<h1>" in T.md_to_html("# Hi"))

# QR payload + round trip via segno/zxing
check("qr wifi payload", T.qr_payload("wifi", "MySSID:mypass:").startswith("WIFI:T:WPA;S:MySSID;P:mypass"))
with tempfile.TemporaryDirectory() as td:
    png = str(Path(td) / "q.png")
    T.qr_save_png("hello-qr", png)
    check("qr roundtrip", "hello-qr" in T.qr_read_file(png))

# streaming Base64 file round trips (odd sizes + wrapped whitespace)
import os as _os
import subprocess as _sp
for _n in (0, 1, 2, 3, 4, 5, 100, 100003):
    _raw = _os.urandom(_n)
    with tempfile.TemporaryDirectory() as _td:
        _src, _enc, _back = Path(_td) / "a.bin", Path(_td) / "a.b64", Path(_td) / "a.out"
        _src.write_bytes(_raw)
        engine.base64_encode_file(str(_src), str(_enc))
        if _n > 100:
            _txt = _enc.read_text()
            _enc.write_text("\n".join(_txt[i:i + 76] for i in range(0, len(_txt), 76)))
        engine.base64_decode_file(str(_enc), str(_back))
        check(f"stream b64 {_n}", _back.read_bytes() == _raw)

# CLI streaming file tools end-to-end
with tempfile.TemporaryDirectory() as _td:
    _raw = _os.urandom(20000)
    _src, _enc, _back = Path(_td) / "x.bin", Path(_td) / "x.b64", Path(_td) / "x.out"
    _src.write_bytes(_raw)
    _root = str(Path(__file__).resolve().parent)
    _sp.run([sys.executable, "-m", "devtoolbox.cli", "base64-file-encode", "-i", str(_src), "-o", str(_enc)],
            cwd=_root, check=True, capture_output=True)
    _sp.run([sys.executable, "-m", "devtoolbox.cli", "base64-file-decode", "-i", str(_enc), "-o", str(_back)],
            cwd=_root, check=True, capture_output=True)
    check("cli stream b64 roundtrip", _back.read_bytes() == _raw)
    check("cli stream needs --input", _sp.run(
        [sys.executable, "-m", "devtoolbox.cli", "base64-file-encode"],
        cwd=_root, capture_output=True).returncode == 2)

# larger XML + XSD validation correctness (lxml path)
_big_xml = "<users>" + "".join(f'<user id="{i}"><name>U{i}</name></user>' for i in range(2000)) + "</users>"
_big_xsd = generators.xml_to_xsd(_big_xml)
check("xsd large valid", run("xml-validate", _big_xml, schema=_big_xsd, schema_kind="xsd").startswith("Valid"))
check("xsd large invalid attr", raises("xml-validate", _big_xml.replace('id="7"', 'id="ABC"', 1),
                                       schema=_big_xsd, schema_kind="xsd"))

# vendored lxml must be present (otherwise XML paths silently fall back to slow pure Python)
check("lxml available in vendor", engine._lxml() is not None)

# medium-size TOON round trip + SQL formatting at scale
_med = [{"id": i, "name": f"user{i}", "score": i * 0.5} for i in range(2000)]
_med_toon = engine.convert("json", "toon", json.dumps(_med))
check("toon medium roundtrip", json.loads(engine.convert("toon", "json", _med_toon)) == _med)
_sql_big = " ".join(f"SELECT id, name FROM users WHERE id = {i} ORDER BY name LIMIT 10;" for i in range(2000))
_sql_out = run("sql-format", _sql_big)
check("sql format 2000 stmts", _sql_out.count("FROM users") == 2000 and "ORDER BY" in _sql_out)

# hardening regressions
check("base64 unicode garbage", raises("base64-decode", "☃☃"))
check("cron invalid range", raises("cron-parser", "99 9 * * *"))
check("cron invalid token", raises("cron-parser", "x 9 * * *"))
check("cron step zero", raises("cron-parser", "*/0 * * * *"))
check("external schema ref blocked",
      raises("json-validate", '{"a":1}', schema='{"$ref":"https://example.com/s.json"}'))
_html1 = run("html-format", "<div><p>hi</p><p>bye</p></div>")
check("html-format", "<p>" in _html1 and run("html-format", _html1) == _html1)
_css1 = run("css-format", "body{color:red;} .a { margin: 0; }")
check("css-format", "color: red;" in _css1 and run("css-format", _css1) == _css1)
_js1 = run("js-format", "function f(){ return 1; }")
check("js-format", "function f" in _js1 and run("js-format", _js1) == _js1)
for _label, _v in [("toon nested A", {"id": [[], 54.6]}),
                   ("toon nested B", {"name": [[False, 1, None], {"x": 1}]}),
                   ("toon nested C", {"name": [449, "Alice", "true"]}),
                   ("toon nested F", [{"note": [-1, {"score": 588}, [167]], "id": "x"}]),
                   ("toon nested G", [{"city": {"x": {"a": 1}, "score": False}, "note": 1}]),
                   ("toon nested H", [{"city": {"x": 1, "y": 2}, "note": 1}])]:
    check(_label, engine.parse_format("toon", engine.serialize_format("toon", _v)) == _v)

# TOON quoted/special keys + tabular field names
for _label, _v in [("toon special keys", {"a b": 1, "x:y": [1, 2], "123": {"a,b": 3}}),
                   ("toon special fields", [{"a b": 1, "x:y": 2}, {"a b": 3, "x:y": 4}])]:
    check(_label, engine.parse_format("toon", engine.serialize_format("toon", _v)) == _v)

# SQL full-parser output shape (sqlglot puts SELECT on its own line)
_sql2 = run("sql-format", "select id, name from users where id = 1;")
check("sqlglot pretty output", _sql2.startswith("SELECT\n") and "FROM users" in _sql2)

# JSON Schema: all errors reported for small instances
_errs = engine.validate_format(
    "json", '{"id":"x","name":1}',
    '{"type":"object","properties":{"id":{"type":"integer"},"name":{"type":"string"}}}', "jsonschema")
check("jsonschema multi-error small", len(_errs) >= 2, str(_errs))

# Regex: variable-length lookbehind (PCRE-like flavor via regex module)
check("regex variable lookbehind", T.regex_test(r"(?<=\w{2})@", "", "ab@cd").startswith("1 match"))

# Token counter exactness follows tiktoken availability
try:
    import tiktoken  # noqa: F401
    _tok_expected = "tokens: 2"
except Exception:
    _tok_expected = "tokens: 3"  # ceil(11/4) estimate fallback
check("token counter", _tok_expected in run("token-counter", "hello world"))

# Licensing: sign/verify with a throwaway keypair (never committed), tamper + expiry + gating
from devtoolbox import licensing as _lic
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat
_k = Ed25519PrivateKey.generate()
_priv = _k.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
_pub = _k.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
_tok = _lic.make_license({"licensee": "Test User", "exp": 9999999999}, _priv)
check("license verify", _lic.verify_license(_tok, _pub)["licensee"] == "Test User")
try:
    _lic.verify_license(_tok[:-2] + "aa", _pub)
    _tamper = False
except ValueError:
    _tamper = True
check("license tamper rejected", _tamper)
try:
    _lic.verify_license(_lic.make_license({"licensee": "Old", "exp": 1}, _priv), _pub)
    _expired = False
except ValueError:
    _expired = True
check("license expired rejected", _expired)
check("license gating free tool", _lic.is_allowed("uuid", {"enabled": True, "active": False}))
check("license gating pro blocked", not _lic.is_allowed("hash", {"enabled": True, "active": False}))
check("license gating disabled allows all", _lic.is_allowed("hash", {"enabled": False, "active": False}))

# --- it-tools parity additions (49 + 3 partials) ---
check("base-converter", "Hexadecimal: 0xFF" in run("base-converter", "255"))
check("roman roundtrip", run("roman-numeral-converter", "2026").strip() == "MMXXVI" and run("roman-numeral-converter", "MMXXVI", direction="roman-to-arabic").strip() == "2026")
check("slugify", run("slugify-string", "Héllo Wörld! Test").strip() == "hello-world-test")
check("email normalizer", "johndoe@example.com" in run("email-normalizer", "John.Doe+tag@Example.COM"))
check("text statistics", "Words: 4" in run("text-statistics", "one two three four"))
check("nato", run("text-to-nato-alphabet", "AB").strip() == "Alfa Bravo")
check("unicode roundtrip", run("text-to-unicode", run("text-to-unicode", "café ☃").strip(), direction="unicode-to-text").strip() == "café ☃")
check("binary roundtrip", run("text-to-binary", run("text-to-binary", "Hi").strip(), direction="binary-to-text").strip() == "Hi")
check("numeronym", run("numeronym-generator", "internationalization").strip() == "i18n")
check("obfuscator", run("string-obfuscator", "secret123", show_first=1, show_last=1).strip() == "s*******3")
check("mime ext", "image/png" in run("mime-types", "png"))
check("basic auth", run("basic-auth-generator", "", username="user", password="pass").strip() == "Authorization: Basic dXNlcjpwYXNz")
check("safelink", run("safelink-decoder", "https://nam12.safelinks.protection.outlook.com/?url=https%3A%2F%2Fexample.com%2Fpage&data=04").strip() == "https://example.com/page")
check("og meta", "og:title" in run("og-meta-generator", "", title="Hello"))
check("otp hotp rfc4226 vector", "755224" in run("otp-generator", "", mode="hotp", secret="GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", counter=0))
check("ipv4 converter", "::ffff:192.168.1.1" in run("ipv4-address-converter", "192.168.1.1"))
check("ipv4 subnet", "Network: 192.168.1.0" in run("ipv4-subnet-calculator", "192.168.1.42", prefix_length=24))
check("ipv4 range count", len(run("ipv4-range-expander", "192.168.1.0/30").strip().splitlines()) == 4)
check("ipv6 ula", run("ipv6-ula-generator", "", subnet_id="4660").strip().startswith("IPv6 ULA: fd"))
check("mac gen", bool(re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", run("mac-address-generator", "").strip())))
check("mac lookup cisco", "Cisco" in run("mac-address-lookup", "00-00-0C-12-34-56"))
check("iban valid", "Valid ✓" in run("iban-validator-and-parser", "DE89 3704 0044 0532 0130 00"))
check("phone e164", "+14155552671" in run("phone-parser-and-formatter", "+1 415-555-2671"))
check("ua parser", "Browser:" in run("user-agent-parser", "Mozilla/5.0 (X11; Linux x86_64; rv:121.0) Gecko/20100101 Firefox/121.0"))
check("math evaluator", run("math-evaluator", "sqrt(16) + 2 * 3").strip() == "10")
check("percentage", "50" in run("percentage-calculator", "", mode="percent-of", x="10", y="500"))
check("eta", "ETA:" in run("eta-calculator", "", remaining="100", rate="10", unit="seconds"))
check("benchmark", "Mean:" in run("benchmark-builder", "x = sum(range(100))", iterations=20))
check("svg placeholder", "<svg" in run("svg-placeholder-generator", "", width="800", height="600"))
check("md to html", "<h1>" in run("markdown-to-html", "# Hi"))
check("list converter", run("list-converter", "Banana\napple", lowercase=True, sort="asc").strip() == "apple\nbanana")
check("docker compose", "services:" in run("docker-run-to-docker-compose-converter", "docker run -d --name web -p 8080:80 myimage:latest"))
check("json diff", "~ a:" in run("json-diff", '{"a": 1}', other_json='{"a": 2, "b": 3}'))
_ascii_out = run("ascii-text-drawer", "Hi")
check("ascii drawer", "|" in _ascii_out and "Hello" not in _ascii_out)
check("bcrypt hash", run("bcrypt", "pw", action="hash", rounds=4).startswith("$2b$04$"))
_bhash = run("bcrypt", "pw", action="hash", rounds=4).strip()
check("bcrypt verify", "yes" in run("bcrypt", "pw", action="verify", hash=_bhash))
_bphrase = run("bip39-generator", "", action="generate", strength="128").strip().splitlines()[0]
check("bip39 generate+validate", len(_bphrase.split()) == 12 and "Valid ✓" in run("bip39-generator", _bphrase, action="validate"))
check("password strength", "Score:" in run("password-strength-analyser", "correct horse battery staple"))
check("rsa gen", "BEGIN PUBLIC KEY" in run("rsa-key-pair-generator", "", bits="1024"))
check("http status", "404 Not Found" in run("http-status-codes", "404"))
check("crontab gen", run("crontab-generator", "", minute="0", hour="9", day_of_week="MON-FRI").splitlines()[0] == "0 9 * * MON-FRI")
check("date converter custom", "2026-12-18" in run("date-converter", "2026-12-18 10:30:00", output_format="%Y-%m-%d"))
check("pdf unsigned", "No signatures" in T.pdf_signature_report(b"%PDF-1.4\n%%EOF"))
check("random port range", all(10000 <= int(x) <= 20000 for x in run("random-port-generator", "", min_port=10000, max_port=20000, count=3).strip().splitlines()))
check("git memo", "git commit" in run("git-memo", ""))
check("regex memo", "lookahead" in run("regex-memo", ""))
check("c-lib", "str_reverse" in run("c-lib", ""))

print(f"ALL PASS ({passed} checks)")
