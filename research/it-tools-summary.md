# it-tools.tech crawl — inventory & comparison with DevToolbox

Crawled 2026-12-19 from the public site https://it-tools.tech (robots.txt:
`User-agent: * Allow: /`, `Content-Signal: search=yes, ai-train=no,
use=reference`). The site is a Vue SPA with no sitemap routes, so the
inventory was extracted from its public JS bundle (`/assets/index-*.js`):
route definitions (path, keywords, component chunk), the inlined English
locale (titles/descriptions), and the category group arrays.
Full machine-readable inventory: `it-tools-inventory.json` (87 tools).
The downloaded bundle itself is git-ignored and not redistributed here;
only factual metadata (names, routes, categories, short descriptions) is kept.

## it-tools categories (87 tools)

- **Converter (20):** base-converter, base64-file-converter,
  base64-string-converter, case-converter, color-converter, date-converter,
  json-to-toml, json-to-xml, json-to-yaml-converter, list-converter,
  markdown-to-html, roman-numeral-converter, text-to-binary,
  text-to-nato-alphabet, text-to-unicode, toml-to-json, toml-to-yaml,
  xml-to-json, yaml-to-json-converter, yaml-to-toml
- **Web (16):** basic-auth-generator, device-information, html-entities,
  html-wysiwyg-editor, http-status-codes, json-diff, jwt-parser,
  keycode-info, mime-types, og-meta-generator, otp-generator,
  safelink-decoder, slugify-string, url-encoder, url-parser,
  user-agent-parser
- **Development (14):** chmod-calculator, crontab-generator,
  docker-run-to-docker-compose-converter, email-normalizer, git-memo,
  json-minify, json-prettify, json-to-csv, random-port-generator,
  regex-memo, regex-tester, sql-prettify, xml-formatter, yaml-prettify
- **Crypto (11):** bcrypt, bip39-generator, encryption, hash-text,
  hmac-generator, password-strength-analyser, pdf-signature-checker,
  rsa-key-pair-generator, token-generator, ulid-generator, uuid-generator
- **Text (7):** ascii-text-drawer, emoji-picker, lorem-ipsum-generator,
  numeronym-generator, string-obfuscator, text-diff, text-statistics
- **Network (6):** ipv4-address-converter, ipv4-range-expander,
  ipv4-subnet-calculator, ipv6-ula-generator, mac-address-generator,
  mac-address-lookup
- **Images and videos (4):** camera-recorder, qrcode-generator,
  svg-placeholder-generator, wifi-qrcode-generator
- **Math (3):** eta-calculator, math-evaluator, percentage-calculator
- **Measurement (3):** benchmark-builder, chronometer, temperature-converter
- **Data (2):** iban-validator-and-parser, phone-parser-and-formatter
- Unclassified in bundle groups: c-lib (1)

## Overlap with DevToolbox (129 tools)

Equivalent (38, incl. partials): converters json↔csv/toml/xml/yaml,
base64 string/file, case, chmod, color, cron (theirs generates, ours
parses + next runs), date/time, encryption, hash/hmac (bcrypt algorithm
missing in ours), html entities, json minify/prettify, jwt, lorem ipsum,
qr (+wifi payload), regex tester, sql prettify, temperature (unit
category), text diff, token/password generator, toml/yaml/xml formats,
ulid/uuid, url encode/parse.

DevToolbox-only highlights: full 7×6 converter matrix incl. TSV/TOON,
HTML/CSS/JS/TOML/TOON formatters + minifiers, validators with JSON
Schema + XSD and source locations, tree/table viewers, JSON→code
(8 languages) and cURL→code (11 languages), REST client, JWT HMAC
verify, multi-algorithm hashing (SHA-3/RIPEMD), UUID v1/v5/v6/v7/v8/
KSUID/Snowflake + validator, date/age calculators, color contrast,
world clock, token counter, desktop app + CLI + MCP server.

## Candidate additions for DevToolbox (ranked by effort/value)

Easy (stdlib / small): base-converter, roman numerals, percentage
calculator, ETA calculator, slugify, email normalizer, text statistics,
text-to-binary/unicode/nato-alphabet, numeronym generator, mime-types
lookup (stdlib `mimetypes`), random port, string obfuscator, basic-auth
generator, safelink decoder, markdown-to-HTML (already have renderer),
IPv4 subnet/range/converter (`ipaddress`), IPv6 ULA generator,
MAC address generator, OTP/TOTP generator, RSA key-pair generator
(vendored `cryptography`), bcrypt hashing (add algorithm), IBAN
validator (mod-97).
Medium: JSON diff (structured), safe math evaluator (AST walker),
phone formatter (`phonenumbers`), user-agent parser (`ua-parser`),
password strength analyser (`zxcvbn`-style scoring), docker
run→compose converter, benchmark builder, BIP39 generator
(2048-word list embed).
Browser-only / skip for desktop: camera recorder, device information,
keycode info, emoji picker data, pdf signature checker, MAC lookup
(OUI database), ascii-text-drawer font sets, git/regex memo sheets.
