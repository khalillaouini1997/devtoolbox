# Logic spec — it-tools.tech missing tools (for approval before Python implementation)

Source: public bundle analysis (research/it-tools-logic-digest.json +
it-tools-inventory.json), 2026-12-19. Algorithms below are standard
descriptions of each tool's behavior, needed to reimplement cleanly in
Python. No source code is copied; implementation will be original.

## Crypto
- **bcrypt** (partial): password + cost rounds (default ~12) -> `$2b$` hash via
  bcrypt algorithm; verify mode compares password against a stored hash.
- **bip39-generator**: entropy 128/192/256 bits + SHA-256 checksum bits
  (entropy_bits/32) -> 12/18/24-word mnemonic (English 2048-word list);
  reverse validation mnemonic -> entropy.
- **password-strength-analyser**: password -> score + crack-time estimates
  per algorithm (MD5/SHA1/SHA2/bcrypt/scrypt/Argon2 variants at published
  guess rates). Ours: zxcvbn-style entropy scoring; crack times are
  model estimates and will differ numerically from theirs.
- **pdf-signature-checker**: upload PDF -> for each signature: extract
  /Contents PKCS#7 + /ByteRange, hash the byte ranges, compare with
  signed messageDigest, show signer cert fields (issuer, subject CN/O/C/
  L/OU/ST, validity window). Full chain-of-trust validation: limited.
- **rsa-key-pair-generator**: bit size option -> RSA keypair, PEM
  public/private output (theirs generates in a Web Worker).

## Converter
- **base-converter**: numeric string in base B (2..36, validated digits,
  sign) -> decimal/hex/octal/binary outputs.
- **list-converter**: lines input; pipeline options: trim items,
  lowercase, add list prefix/suffix, item suffix, sort, reverse,
  transpose (columns), truncate values -> transformed lines.
- **markdown-to-html**: Markdown source -> standalone HTML (ours reuses the
  vendored markdown renderer, returns HTML source, not just preview).
- **roman-numeral-converter**: Arabic <-> Roman with strict Roman syntax
  validation (invalid input error), bidirectional copy actions.
- **text-to-binary**: text <-> 8-bit binary groups (space-separated),
  both directions.
- **text-to-nato-alphabet**: A-Z/0-9 -> NATO words (Alfa, Bravo, ...),
  other characters passed through.
- **text-to-unicode**: text <-> `\uXXXX` escapes (and codepoint listing),
  both directions.

## Web
- **basic-auth-generator**: username + password ->
  `Authorization: Basic base64(user:pass)` (extracted verbatim logic).
- **device-information**: browser-only panel listing navigator/screen
  fields (screen size, orientation angle, color depth, pixel ratio,
  window size, vendor, platform, ...). Web GUI JS panel; Tk shows note.
- **html-wysiwyg-editor**: contenteditable rich text with formatting
  buttons -> HTML source output. Web GUI panel (execCommand toolbar);
  Tk fallback: plain textarea.
- **http-status-codes**: searchable static table 1xx-5xx code -> name +
  short description (ours: own concise dataset).
- **json-diff**: two JSON documents -> recursive structural diff
  (added/removed/changed paths), option "Only show differences".
- **keycode-info**: browser-only keydown listener showing key, name,
  keyCode, code, location, modifiers. Web GUI JS panel.
- **mime-types**: bidirectional lookup extension <-> MIME type
  (stdlib `mimetypes` + small custom table).
- **og-meta-generator**: form fields (title, description, url, image,
  type, site...) -> Open Graph/Twitter `<meta>` snippet.
- **otp-generator**: TOTP/HOTP (RFC 4226/6238): base32 secret, period
  (default 30s), digits (default 6), SHA-1; shows Previous/Current/Next
  codes and verifies a supplied code.
- **safelink-decoder**: Outlook SafeLinks URL -> decoded target URL
  (extracts/percent-decodes the `url` parameter; invalid-input error).
- **slugify-string**: Unicode NFD fold + strip diacritics, lowercase,
  collapse non-alphanumerics to separator (option, default `-`).
- **user-agent-parser**: UA string -> browser/engine/os/device/cpu
  fields (ours: vendored `ua-parser` package).

## Development
- **docker-run-to-docker-compose-converter**: tokenize `docker run` args
  (shlex), map flags (-d, -p/--publish, -v/--volume, -e/--env,
  --name, -u, --network, --restart, --entrypoint, image, command) to a
  compose service, emit YAML.
- **email-normalizer**: per line: trim, validate with
  `/^[\w.%+-]+@[a-z0-9.-]+\.[a-z]{2,}$/i`, lowercase, remove dots in
  local part, strip `+tag` suffix (extracted logic fragments).
- **git-memo**: static Git cheat-sheet page (own concise command list).
- **random-port-generator**: random port in configurable range
  (default 1024-65535), regenerable.
- **regex-memo**: static regex cheat-sheet (own examples per construct).

## Network
- **ipv4-address-converter**: IPv4 -> decimal int, hex, binary,
  IPv6-mapped `::ffff:a.b.c.d` (extracted output labels), with invalid-IP
  error.
- **ipv4-range-expander**: CIDR or start-end range -> every address
  (safeguard cap + warning for huge ranges).
- **ipv4-subnet-calculator**: IP + CIDR/netmask -> network, broadcast,
  first/last host, host count, netmask/wildcard (binary shown).
- **ipv6-ula-generator**: random ULA `fd00::/8`-style prefix + subnet,
  showing first/last routable block (extracted labels).
- **mac-address-generator**: quantity option -> random locally
  administered unicast MACs.
- **mac-address-lookup**: first 3 octets (OUI) -> vendor name from an
  embedded OUI dataset (ours: parse the public IEEE oui.txt at build
  time into a shipped data file; chunk strings confirm embedded list).

## Text
- **ascii-text-drawer**: text + figlet-style font -> ASCII art.
  Ours: vendored `pyfiglet` (standard fonts subset) instead of bundling
  their font set.
- **emoji-picker**: searchable emoji grid, click copies. Web panel;
  data generated from Unicode ranges (subset, not their full dataset).
- **numeronym-generator**: word -> first letter + middle count + last
  letter (internationalization -> i18n); short words unchanged.
- **string-obfuscator**: per line, keep first/last N chars (options),
  mask the middle with a chosen character (default `*`).
- **text-statistics**: characters, words, lines, sentences, paragraphs,
  unique words, average word length, reading time (~200 wpm).

## Math
- **eta-calculator**: remaining amount + rate/unit -> duration and
  completion datetime.
- **math-evaluator**: expression evaluator (their chunk bundles mathjs;
  error strings extracted). Ours: safe AST evaluator: + - * / % **,
  parentheses, constants pi/e, functions sqrt/abs/sin/cos/tan/asin/acos/
  atan/log/ln/exp/floor/ceil/round/min/max...; reject anything else.
- **percentage-calculator**: three modes (extracted labels): "What is
  X% of Y?", "X is what percent of Y?", percentage increase/decrease.

## Measurement
- **benchmark-builder**: user-defined tasks run repeatedly, reporting
  mean/variance (keywords). Theirs execute JS snippets in-browser.
  Ours: Python snippets timed in-process (own code, own machine —
  documented trust note) plus preset operations; stats mean/min/max/SD.
- **chronometer**: stopwatch Start/Stop/Reset, elapsed HH:MM:SS.mmm
  (extracted formatting). UI state machine in web + Tk.

## Images & videos
- **camera-recorder**: browser-only getUserMedia preview + MediaRecorder
  (video/webm) recording/download. Web panel; may be unavailable in some
  webviews (permission prompts vary) — degrade gracefully.
- **svg-placeholder-generator**: width/height/text/colors -> SVG
  placeholder markup (downloadable/copyable).

## Data
- **iban-validator-and-parser**: strip separators, detect country,
  BBAN length/format per country, mod-97 checksum, national bank-branch
  checksums where applicable (error strings extracted: Wrong BBAN
  length/format, Wrong IBAN checksum, ...). Ours: vendored `python-stdnum`.
- **phone-parser-and-formatter**: parse national/international numbers,
  validate, format E.164/international/national, extract country/carrier/
  timezone. Ours: vendored `phonenumbers`.

## Unclassified
- **c-lib**: no route chunk found (static page of C code snippets).
  Ours: small own-written set of common C helper snippets; lowest
  priority, content scope to confirm at approval.

## Partials (already counted as covered, to complete)
- **bcrypt**: add bcrypt algorithm (cost option + verify mode) to the
  hash/crypto area (see Crypto above).
- **crontab-generator**: builder fields for minute/hour/dom/month/dow
  (values, ranges, lists, steps, JAN-DEC/SUN-SAT names; >=5 parts
  validated — extracted errors) -> expression string; ours is the
  inverse (parser). Implement generator logic + GUI option fields.
- **date-converter**: date string + input format pattern ->
  ISO 8601, RFC 2822, Unix s/ms, and custom strftime-pattern outputs
  (their chunk uses date-fns format tokens; ours maps common tokens to
  strftime equivalents).
