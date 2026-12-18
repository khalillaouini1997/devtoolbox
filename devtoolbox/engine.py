"""Core text-transform engine for DevToolbox (clean-room implementation).

Pure functions: text + options -> text. Raises ToolError with a human
readable message on invalid input. Used identically by the GUI, CLI and MCP.
"""
import base64
import binascii
import csv
import hashlib
import hmac
import html as html_module
import io
import json
import re
import tomllib
import uuid as uuid_module
import warnings
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urlparse, parse_qs
from xml.etree import ElementTree as ET

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


def _yaml_load(text):
    # libyaml C loader is ~5-10x faster than the pure-Python SafeLoader.
    loader = getattr(yaml, "CSafeLoader", None) or yaml.SafeLoader
    return yaml.load(text, Loader=loader)


def _yaml_dump(data, indent):
    kw = dict(default_flow_style=False, sort_keys=False, allow_unicode=True, indent=indent)
    dumper = getattr(yaml, "CSafeDumper", None)
    if dumper is not None:
        try:
            return yaml.dump(data, Dumper=dumper, **kw)
        except Exception:
            pass
    return yaml.dump(data, Dumper=yaml.SafeDumper, **kw)


_LXML_MODULE = "unset"
_LXML_WARNED = False


def _lxml():
    global _LXML_MODULE, _LXML_WARNED
    if _LXML_MODULE == "unset":
        try:
            from lxml import etree
            _LXML_MODULE = etree
        except Exception:
            _LXML_MODULE = None
            if not _LXML_WARNED:
                _LXML_WARNED = True
                warnings.warn("lxml not available: falling back to slower pure-Python XML "
                              "handling (make sure lxml is vendored/installed)", RuntimeWarning, stacklevel=2)
    return _LXML_MODULE


def _xml_parser(etree):
    # no_network + no entity/DTD resolution: safe against XXE on untrusted input
    return etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)


class ToolError(Exception):
    pass


FORMATS = ["json", "xml", "yaml", "csv", "tsv", "toml", "toon"]

# ---------------------------------------------------------------- utilities

_INT_RE = re.compile(r"^-?(0|[1-9]\d*)$")
_FLOAT_RE = re.compile(r"^-?\d+\.\d+([eE][-+]?\d+)?$|^-?\d+[eE][-+]?\d+$")


def infer_scalar(s):
    if not isinstance(s, str):
        return s
    t = s.strip()
    if t == "true":
        return True
    if t == "false":
        return False
    if t in ("", "null"):
        return None if t == "null" else s
    if _INT_RE.match(t):
        try:
            return int(t)
        except ValueError:
            return s
    if _FLOAT_RE.match(t):
        try:
            return float(t)
        except ValueError:
            return s
    return s


def scalar_to_str(v):
    if v is None:
        return ""
    if v is True:
        return "true"
    if v is False:
        return "false"
    return str(v)


def normalize(data):
    """Make parsed data JSON-friendly (datetimes, bytes, etc.)."""
    if isinstance(data, dict):
        return {str(k): normalize(v) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return [normalize(v) for v in data]
    if isinstance(data, (datetime,)):
        return data.isoformat()
    if hasattr(data, "isoformat") and not isinstance(data, (str, int, float, bool)):
        try:
            return data.isoformat()
        except Exception:
            return str(data)
    if isinstance(data, bytes):
        return data.decode("utf-8", "replace")
    return data


def flatten(data, parent="", sep="."):
    out = {}
    if isinstance(data, dict):
        if not data:
            out[parent] = {}
        for k, v in data.items():
            key = f"{parent}{sep}{k}" if parent else str(k)
            out.update(flatten(v, key, sep))
    elif isinstance(data, list):
        out[parent] = json.dumps(data, ensure_ascii=False)
    else:
        out[parent] = data
    return out


def to_records(data):
    """Convert arbitrary data to a list of flat dicts for CSV/TSV output."""
    if isinstance(data, list):
        records = []
        for item in data:
            if isinstance(item, dict):
                records.append(flatten(item))
            else:
                records.append({"value": item if not isinstance(item, list) else json.dumps(item)})
        return records
    if isinstance(data, dict):
        # A dict of scalars is one record; a dict of lists (column form) zips.
        if data and all(isinstance(v, list) for v in data.values()):
            n = max(len(v) for v in data.values())
            return [{k: (v[i] if i < len(v) else "") for k, v in data.items()} for i in range(n)]
        return [flatten(data)]
    return [{"value": data}]


# ---------------------------------------------------------------- XML mapping

def _xml_tag(name):
    tag = re.sub(r"[^A-Za-z0-9_.\-]", "_", str(name))
    if not tag or tag[0].isdigit():
        tag = "n_" + tag
    return tag


def _elem_to_data(el):
    children = list(el)
    if not children and not el.attrib:
        return infer_scalar(el.text or "")
    out = {}
    for k, v in el.attrib.items():
        out[f"@{k}"] = infer_scalar(v)
    groups = {}
    order = []
    for child in children:
        if child.tag not in groups:
            groups[child.tag] = []
            order.append(child.tag)
        groups[child.tag].append(_elem_to_data(child))
    for tag in order:
        vals = groups[tag]
        out[tag] = vals[0] if len(vals) == 1 else vals
    text = (el.text or "").strip()
    if text:
        out["#text"] = infer_scalar(text)
    return out


def _data_to_elem(tag, value):
    el = ET.Element(_xml_tag(tag))
    if isinstance(value, dict):
        for k, v in value.items():
            if str(k).startswith("@"):
                el.set(_xml_tag(str(k)[1:]), scalar_to_str(v))
            elif k == "#text":
                el.text = scalar_to_str(v)
            elif isinstance(v, list):
                for item in v:
                    el.append(_data_to_elem(k, item))
            else:
                el.append(_data_to_elem(k, v))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            el.append(_data_to_elem(f"item{i+1}", item))
    else:
        el.text = scalar_to_str(value)
    return el


def xml_to_data(text):
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ToolError(f"Invalid XML: {e}")
    return {root.tag: _elem_to_data(root)}


def data_to_xml(data, indent="  "):
    if isinstance(data, dict) and len(data) == 1:
        tag, value = next(iter(data.items()))
        root = _data_to_elem(tag, value)
    elif isinstance(data, dict):
        root = _data_to_elem("root", data)
    elif isinstance(data, list):
        root = ET.Element("root")
        for item in data:
            root.append(_data_to_elem("item", item))
    else:
        root = _data_to_elem("root", data)
    ET.indent(root, space=indent)
    return ET.tostring(root, encoding="unicode")


# ---------------------------------------------------------------- TOML writer

def _toml_key(k):
    k = str(k)
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k, ensure_ascii=False)


def _toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v != v:
            return "nan"
        if v in (float("inf"), float("-inf")):
            return "inf" if v > 0 else "-inf"
        return repr(v)
    if v is None:
        return '""'
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        inner = ", ".join(f"{_toml_key(k)} = {_toml_value(x)}" for k, x in v.items())
        return "{" + inner + "}"
    return json.dumps(str(v), ensure_ascii=False)


def _is_table_array(v):
    return isinstance(v, list) and len(v) > 0 and all(isinstance(x, dict) for x in v)


def _toml_table(d, path, out):
    if path:
        out.append(f"[{path}]")
    for k, v in d.items():
        if not isinstance(v, dict) and not _is_table_array(v):
            out.append(f"{_toml_key(k)} = {_toml_value(v)}")
    for k, v in d.items():
        if isinstance(v, dict):
            if out and out[-1] != "":
                out.append("")
            _toml_table(v, f"{path}.{_toml_key(k)}" if path else _toml_key(k), out)
    for k, v in d.items():
        if _is_table_array(v):
            for item in v:
                out.append("")
                base = f"{path}.{_toml_key(k)}" if path else _toml_key(k)
                out.append(f"[[{base}]]")
                for ik, iv in item.items():
                    if not isinstance(iv, dict):
                        out.append(f"{_toml_key(ik)} = {_toml_value(iv)}")
                for ik, iv in item.items():
                    if isinstance(iv, dict):
                        out.append("")
                        base = f"{path}.{_toml_key(k)}" if path else _toml_key(k)
                        _toml_table(iv, f"{base}.{_toml_key(ik)}", out)


def data_to_toml(data):
    out = []
    if isinstance(data, dict):
        _toml_table(data, "", out)
    elif isinstance(data, list) and _is_table_array(data):
        _toml_table({"items": data}, "", out)
    else:
        out.append(f"value = {_toml_value(data)}")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- TOON (subset)

def _toon_scalar(v):
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str) and v.isalnum() and v not in ("null", "true", "false") \
            and not _INT_RE.match(v) and not _FLOAT_RE.match(v):
        return v
    s = str(v)
    if s == "" or re.search(r"[,\[\]{}:\"]", s) or s != s.strip() or s in ("null", "true", "false") or _INT_RE.match(s) or _FLOAT_RE.match(s):
        return json.dumps(s, ensure_ascii=False)
    return s


def _toon_uniform_table(v):
    if not isinstance(v, list) or not v or not all(isinstance(x, dict) for x in v):
        return None
    fields = list(v[0].keys())
    if not fields:
        return None
    for row in v:
        if set(row.keys()) != set(fields):
            return None
        if any(isinstance(c, (dict, list)) for c in row.values()):
            return None
    return fields


def _toon_encode(value, unit="  ", level=0):
    pad = unit * level
    lines = []
    if isinstance(value, dict):
        if not value:
            return [pad + "{}"]
        for k, v in value.items():
            key = _toon_key(k)
            if isinstance(v, dict):
                if not v:
                    lines.append(f"{pad}{key}: {{}}")
                else:
                    lines.append(f"{pad}{key}:")
                    lines.extend(_toon_encode(v, unit, level + 1))
            elif isinstance(v, list):
                fields = _toon_uniform_table(v)
                if fields is not None:
                    lines.append(f"{pad}{key}[{len(v)}]{{{','.join(_toon_key(f) for f in fields)}}}:" )
                    for row in v:
                        lines.append(pad + unit + ",".join(_toon_scalar(row[f]) for f in fields))
                elif all(not isinstance(x, (dict, list)) for x in v):
                    lines.append(f"{pad}{key}[{len(v)}]: " + ",".join(_toon_scalar(x) for x in v))
                elif not v:
                    lines.append(f"{pad}{key}[0]:")
                else:
                    lines.append(f"{pad}{key}[{len(v)}]:")
                    lines.extend(_toon_encode_list(v, unit, level + 1))
            else:
                lines.append(f"{pad}{key}: {_toon_scalar(v)}")
        return lines
    if isinstance(value, list):
        fields = _toon_uniform_table(value)
        if fields is not None:
            lines.append(f"[{len(value)}]{{{','.join(_toon_key(f) for f in fields)}}}:" )
            for row in value:
                lines.append(unit + ",".join(_toon_scalar(row[f]) for f in fields))
            return lines
        if all(not isinstance(x, (dict, list)) for x in value):
            return [f"[{len(value)}]: " + ",".join(_toon_scalar(x) for x in value)]
        return _toon_encode_list(value, unit, level)
    return [pad + _toon_scalar(value)]


def _toon_encode_list(v, unit, level):
    pad = unit * level
    lines = []
    for item in v:
        if isinstance(item, dict):
            complex_first = False
            if item:
                first_val = next(iter(item.values()))
                complex_first = isinstance(first_val, dict) or (
                    isinstance(first_val, list)
                    and not all(not isinstance(x, (dict, list)) for x in first_val))
            if complex_first:
                # Dash-alone form: keeps indent levels unambiguous for parsers.
                lines.append(f"{pad}-")
                lines.extend(_toon_encode(item, unit, level + 1))
                continue
            sub = _toon_encode(item, unit, level + 1)
            first = sub[0]
            lines.append(pad + "- " + first[len(pad + unit):] if first.startswith(pad + unit) else pad + "- " + first.strip())
            lines.extend(sub[1:])
        elif isinstance(item, list):
            fields = _toon_uniform_table(item)
            if fields is not None:
                lines.append(f"{pad}- [{len(item)}]{{{','.join(_toon_key(f) for f in fields)}}}:" )
                for row in item:
                    lines.append(pad + unit + ",".join(_toon_scalar(row[f]) for f in fields))
            elif all(not isinstance(x, (dict, list)) for x in item):
                lines.append(f"{pad}- [{len(item)}]: " + ",".join(_toon_scalar(x) for x in item))
            elif not item:
                lines.append(f"{pad}- [0]:")
            else:
                lines.append(f"{pad}- [{len(item)}]:")
                lines.extend(_toon_encode_list(item, unit, level + 1))
        else:
            lines.append(f"{pad}- {_toon_scalar(item)}")
    return lines


def data_to_toon(data, unit="  "):
    return "\n".join(_toon_encode(data, unit)) + "\n"


def _toon_parse_scalar(tok):
    tok = tok.strip()
    if tok == "null":
        return None
    if tok == "true":
        return True
    if tok == "false":
        return False
    if tok.startswith('"'):
        try:
            return json.loads(tok)
        except Exception:
            return tok.strip('"')
    if _INT_RE.match(tok):
        return int(tok)
    if _FLOAT_RE.match(tok):
        return float(tok)
    return tok


def _toon_split_row(line):
    # Split on commas outside quotes, RETAINING the quotes so quoted scalars
    # like "true" stay strings (csv.reader would strip them and lose that).
    if '"' not in line:
        return line.split(",")
    cells, buf, in_quotes = [], [], False
    i = 0
    while i < len(line):
        ch = line[i]
        if in_quotes:
            buf.append(ch)
            if ch == "\\" and i + 1 < len(line):
                buf.append(line[i + 1])
                i += 2
                continue
            if ch == '"':
                in_quotes = False
            i += 1
            continue
        if ch == '"':
            in_quotes = True
            buf.append(ch)
        elif ch == ",":
            cells.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    cells.append("".join(buf))
    return cells


def _toon_key(k):
    s = str(k)
    if s and re.fullmatch(r"[A-Za-z0-9_.\-]+", s) and not _INT_RE.match(s) \
            and not _FLOAT_RE.match(s) and s not in ("null", "true", "false"):
        return s
    return json.dumps(s, ensure_ascii=False)


def _toon_unquote(tok):
    tok = tok.strip()
    if tok.startswith('"'):
        try:
            return json.loads(tok)
        except Exception:
            return tok
    return tok


_KEY_RE = re.compile(r"^(\"(?:[^\"\\]|\\.)*\"|[^:\[\]{}]+?)(?:\[(\d+)\](?:\{([^}]*)\})?)?:(?:\s(.*))?$")


class _ToonParser:
    def __init__(self, text):
        self.lines = [ln.rstrip("\n") for ln in text.splitlines() if ln.strip() != ""]
        # Unit = smallest positive indent (the first indented line may be
        # several levels deep, e.g. inside a list-item dict).
        indents = [len(ln) - len(ln.lstrip(" ")) for ln in self.lines if ln[:1] == " "]
        self.unit = min(indents) if indents else 2

    def indent(self, line):
        return (len(line) - len(line.lstrip(" "))) // self.unit

    def parse(self):
        if not self.lines:
            return None
        value, _ = self.block(0, self.indent(self.lines[0]))
        return value

    def block(self, i, level):
        if i >= len(self.lines):
            return None, i
        first = self.lines[i].strip()
        if first.startswith("- ") or first == "-":
            return self.list_block(i, level)
        if first.startswith("["):
            m = re.match(r"^\[(\d+)\](?:\{([^}]*)\})?:\s?(.*)$", first)
            if m:
                fields, rest = m.group(2), m.group(3)
                i += 1
                if fields is not None:
                    cols = [_toon_unquote(c) for c in _toon_split_row(fields)] if fields else []
                    rows = []
                    while i < len(self.lines) and self.indent(self.lines[i]) > level:
                        cells = _toon_split_row(self.lines[i].strip())
                        rows.append({cols[j]: _toon_parse_scalar(cells[j]) if j < len(cells) else None
                                     for j in range(len(cols))})
                        i += 1
                    return rows, i
                if rest:
                    return [_toon_parse_scalar(c) for c in _toon_split_row(rest) if c != ""], i
                if i < len(self.lines) and self.indent(self.lines[i]) > level:
                    return self.block(i, self.indent(self.lines[i]))
                return [], i
        m = _KEY_RE.match(first)
        if m and (m.group(4) is not None or first.endswith(":") or m.group(2) is not None):
            return self.dict_block(i, level)
        return _toon_parse_scalar(self.lines[i].strip()), i + 1

    def list_block(self, i, level):
        items = []
        while i < len(self.lines):
            line = self.lines[i]
            if self.indent(line) != level or not (line.strip().startswith("- ") or line.strip() == "-"):
                break
            content = line.strip()[1:].lstrip()
            if content == "":
                # Body is the following deeper block.
                if i + 1 < len(self.lines) and self.indent(self.lines[i + 1]) > level:
                    value, i = self.block(i + 1, self.indent(self.lines[i + 1]))
                    items.append(value)
                    continue
                items.append(None)
                i += 1
                continue
            if content == "[]":
                items.append([])
                i += 1
                continue
            if content == "{}":
                items.append({})
                i += 1
                continue
            if content.startswith("["):
                m = re.match(r"^\[(\d+)\](?:\{([^}]*)\})?:\s?(.*)$", content)
                if m:
                    fields, rest = m.group(2), m.group(3)
                    i += 1
                    if fields is not None:
                        cols = [_toon_unquote(c) for c in _toon_split_row(fields)] if fields else []
                        rows = []
                        while i < len(self.lines) and self.indent(self.lines[i]) > level:
                            cells = _toon_split_row(self.lines[i].strip())
                            rows.append({cols[j]: _toon_parse_scalar(cells[j]) if j < len(cells) else None
                                         for j in range(len(cols))})
                            i += 1
                        items.append(rows)
                    elif rest:
                        items.append([_toon_parse_scalar(c) for c in _toon_split_row(rest) if c != ""])
                    elif i < len(self.lines) and self.indent(self.lines[i]) > level:
                        value, i = self.block(i, self.indent(self.lines[i]))
                        items.append(value)
                    else:
                        items.append([])
                    continue
            # Synthesize a line at level+1 for the item body.
            fake = " " * (self.unit * (level + 1)) + content
            self.lines[i] = fake
            m = _KEY_RE.match(content)
            if m and (m.group(4) is not None or content.endswith(":") or m.group(2) is not None):
                value, i = self.dict_block(i, level + 1)
                items.append(value)
            else:
                items.append(_toon_parse_scalar(content))
                i += 1
        return items, i

    def dict_block(self, i, level):
        out = {}
        while i < len(self.lines):
            line = self.lines[i]
            if self.indent(line) != level:
                break
            stripped = line.strip()
            if stripped.startswith("- "):
                break
            m = _KEY_RE.match(stripped)
            if not m:
                break
            key = _toon_unquote(m.group(1))
            count, fields, rest = m.group(2), m.group(3), m.group(4)
            i += 1
            if fields is not None:
                cols = [_toon_unquote(c) for c in _toon_split_row(fields)] if fields else []
                rows = []
                while i < len(self.lines) and self.indent(self.lines[i]) > level:
                    cells = _toon_split_row(self.lines[i].strip())
                    rows.append({cols[j]: _toon_parse_scalar(cells[j]) if j < len(cells) else None for j in range(len(cols))})
                    i += 1
                out[key] = rows
            elif count is not None:
                if rest:
                    cells = _toon_split_row(rest)
                    out[key] = [_toon_parse_scalar(c) for c in cells if c != ""] if cells else []
                elif i < len(self.lines) and self.indent(self.lines[i]) > level:
                    value, i = self.block(i, self.indent(self.lines[i]))
                    out[key] = value if isinstance(value, list) else [value]
                else:
                    out[key] = []
            elif rest is not None:
                if rest.strip() == "{}":
                    out[key] = {}
                elif rest.strip() == "[]":
                    out[key] = []
                else:
                    out[key] = _toon_parse_scalar(rest)
            else:
                if i < len(self.lines) and self.indent(self.lines[i]) > level:
                    value, i = self.block(i, self.indent(self.lines[i]))
                    out[key] = value
                else:
                    out[key] = None
        return out, i


def toon_to_data(text):
    if not text.strip():
        raise ToolError("Invalid TOON: empty input")
    return _ToonParser(text).parse()


# ---------------------------------------------------------------- format parse/serialize

def parse_format(fmt, text, lenient=False):
    text = text or ""
    if fmt == "json":
        try:
            return normalize(json.loads(text))
        except Exception as e:
            if lenient and yaml is not None:
                try:
                    return normalize(yaml.safe_load(text))
                except Exception:
                    pass
            raise ToolError(f"Invalid JSON: {e}")
    if fmt == "yaml":
        if yaml is None:
            raise ToolError("PyYAML is not available (vendor/ missing).")
        try:
            return normalize(_yaml_load(text))
        except Exception as e:
            raise ToolError(f"Invalid YAML: {e}")
    if fmt == "toml":
        try:
            return normalize(tomllib.loads(text))
        except Exception as e:
            raise ToolError(f"Invalid TOML: {e}")
    if fmt in ("csv", "tsv"):
        delim = "," if fmt == "csv" else "\t"
        try:
            reader = csv.DictReader(io.StringIO(text), delimiter=delim)
            if reader.fieldnames is None:
                return []
            return [{(k or ""): infer_scalar(v) if v is not None else "" for k, v in row.items() if k is not None}
                    for row in reader if any((v or "").strip() for v in row.values())]
        except Exception as e:
            raise ToolError(f"Invalid {fmt.upper()}: {e}")
    if fmt == "xml":
        return xml_to_data(text)
    if fmt == "toon":
        try:
            return normalize(toon_to_data(text))
        except ToolError:
            raise
        except Exception as e:
            raise ToolError(f"Invalid TOON: {e}")
    raise ToolError(f"Unknown format: {fmt}")


def serialize_format(fmt, data, indent="2", pretty=True):
    unit = "\t" if indent == "tab" else " " * (int(indent) if str(indent).isdigit() else 2)
    if fmt == "json":
        if pretty:
            n = 2 if indent == "tab" else (int(indent) if str(indent).isdigit() else 2)
            return json.dumps(data, ensure_ascii=False, indent=n) + "\n"
        return json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"
    if fmt == "yaml":
        if yaml is None:
            raise ToolError("PyYAML is not available (vendor/ missing).")
        n = 2 if indent == "tab" else (int(indent) if str(indent).isdigit() else 2)
        return _yaml_dump(data, n)
    if fmt == "toml":
        return data_to_toml(data)
    if fmt in ("csv", "tsv"):
        delim = "," if fmt == "csv" else "\t"
        records = to_records(flatten(data) if isinstance(data, dict) and fmt == "csv" and False else data)
        # to_records already flattens nested dicts; column-form dicts handled there.
        fields = []
        for r in records:
            for k in r.keys():
                if k not in fields:
                    fields.append(k)
        out = io.StringIO()
        w = csv.DictWriter(out, fieldnames=fields, delimiter=delim, lineterminator="\n")
        w.writeheader()
        for r in records:
            w.writerow({k: scalar_to_str(r.get(k, "")) for k in fields})
        return out.getvalue()
    if fmt == "xml":
        return data_to_xml(data, indent=unit if pretty else "") + ("\n" if pretty else "")
    if fmt == "toon":
        return data_to_toon(data, unit=unit)
    raise ToolError(f"Unknown format: {fmt}")


def convert(fmt_from, fmt_to, text, indent="2", pretty=True, lenient=False):
    data = parse_format(fmt_from, text, lenient=lenient)
    return serialize_format(fmt_to, data, indent=indent, pretty=pretty)


# ---------------------------------------------------------------- formatters / minifiers

def format_json(text, indent="2"):
    return serialize_format("json", parse_format("json", text), indent=indent)


def format_xml(text, indent="2"):
    unit = "\t" if indent == "tab" else " " * (int(indent) if str(indent).isdigit() else 2)
    LET = _lxml()
    if LET is not None:
        try:
            root = LET.fromstring(text.encode("utf-8"), parser=_xml_parser(LET))
        except Exception as e:
            raise ToolError(f"Invalid XML: {e}")
        try:
            LET.indent(root, space=unit)
        except Exception:
            pass
        return LET.tostring(root, encoding="unicode") + "\n"
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ToolError(f"Invalid XML: {e}")
    ET.indent(root, space=unit)
    return ET.tostring(root, encoding="unicode") + "\n"


def format_toml(text):
    return data_to_toml(parse_format("toml", text))


def format_toon(text, indent="2"):
    unit = "\t" if indent == "tab" else " " * (int(indent) if str(indent).isdigit() else 2)
    return data_to_toon(parse_format("toon", text), unit=unit if unit != "\t" else "  ")


def format_yaml(text, indent="2"):
    return serialize_format("yaml", parse_format("yaml", text), indent=indent)


def minify_json(text):
    return serialize_format("json", parse_format("json", text), pretty=False).strip() + "\n"


def minify_xml(text):
    LET = _lxml()
    if LET is not None:
        try:
            root = LET.fromstring(text.encode("utf-8"), parser=_xml_parser(LET))
        except Exception as e:
            raise ToolError(f"Invalid XML: {e}")
        return LET.tostring(root, encoding="unicode") + "\n"
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ToolError(f"Invalid XML: {e}")
    return ET.tostring(root, encoding="unicode") + "\n"


def minify_toml(text):
    return data_to_toml(parse_format("toml", text))


_SQL_MAJOR = ("SELECT", "FROM", "WHERE", "GROUP BY", "ORDER BY", "HAVING", "LIMIT",
              "OFFSET", "JOIN", "LEFT JOIN", "RIGHT JOIN", "INNER JOIN", "FULL JOIN",
              "CROSS JOIN", "UNION", "UNION ALL", "INTERSECT", "EXCEPT", "VALUES",
              "INSERT INTO", "UPDATE", "DELETE FROM", "CREATE TABLE", "ALTER TABLE",
              "DROP TABLE", "RETURNING", "WINDOW", "FETCH")

_SQL_PHRASES_BY_FIRST = {}
for _phrase in sorted(_SQL_MAJOR, key=len, reverse=True):
    _parts = tuple(_phrase.split())
    _SQL_PHRASES_BY_FIRST.setdefault(_parts[0], []).append(_parts)
_SQL_KEYWORDS = {"AND", "OR", "NOT", "NULL", "AS", "ON", "IN", "IS", "BETWEEN", "LIKE",
                 "CASE", "WHEN", "THEN", "ELSE", "END", "DISTINCT", "ALL", "EXISTS"}

def format_sql(text, uppercase=True):
    # Hybrid: full-parser formatting (sqlglot) for typical interactive sizes,
    # fast keyword formatter for very large inputs (sqlglot is ~20x slower).
    if not text.strip():
        return text
    if uppercase and len(text) <= 256 * 1024:
        try:
            import sqlglot
            stmts = [s for s in sqlglot.parse(text) if s is not None]
            if stmts:
                out = ";\n".join(s.sql(pretty=True) for s in stmts)
                if text.rstrip().endswith(";"):
                    out += ";"
                return out + "\n"
        except Exception:
            pass
    return _format_sql_fast(text, uppercase)


# shortcut: simple keyword formatter (no full SQL grammar); used for large
# inputs where full parsing is too slow, and as sqlglot fallback on parse errors.
def _format_sql_fast(text, uppercase=True):
    if not text.strip():
        return text
    # tokenize keeping quoted strings intact
    tokens = re.findall(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|`[^`]*`|\w+|\S+|\s+", text)
    words = []
    for tok in tokens:
        if tok.isspace():
            continue
        words.append(tok)
    lines = []
    cur = []
    level = 0

    def flush():
        if cur:
            lines.append("  " * level + " ".join(cur))
            cur.clear()

    i = 0
    while i < len(words):
        tok = words[i]
        phrase = None
        upper_phrase = None
        for parts in _SQL_PHRASES_BY_FIRST.get(tok.upper(), ()):
            cand = words[i:i + len(parts)]
            if len(cand) == len(parts) and all(c.upper() == p for c, p in zip(cand, parts)):
                phrase = " ".join(parts)
                upper_phrase = cand
                break
        if phrase:
            if tok.upper() not in ("SELECT",) or cur:
                flush()
            for w in upper_phrase:
                cur.append(w.upper() if uppercase else w)
            i += len(upper_phrase)
            if phrase == "SELECT":
                level = 1
            continue
        if tok == "(":
            cur.append(tok)
            flush()
            level += 1
            i += 1
            continue
        if tok == ")":
            flush()
            level = max(0, level - 1)
            cur.append(tok)
            i += 1
            continue
        if tok == ",":
            cur.append(tok)
            flush()
            i += 1
            continue
        if tok == ";":
            cur.append(tok)
            flush()
            level = 0
            i += 1
            continue
        cur.append(tok.upper() if uppercase and tok.isalpha() and tok.upper() in _SQL_KEYWORDS else tok)
        i += 1
    flush()
    return "\n".join(lines) + "\n"


def format_html(text, indent="2"):
    if not text.strip():
        return text
    unit = "\t" if indent == "tab" else " " * (int(indent) if str(indent).isdigit() else 2)
    void = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
            "meta", "param", "source", "track", "wbr"}
    lines = []
    level = 0
    for tok in re.split(r"(<[^>]+>)", text):
        if not tok:
            continue
        if tok.startswith("<"):
            m = re.match(r"</\s*([A-Za-z][\w-]*)", tok)
            opening = re.match(r"<\s*([A-Za-z][\w-]*)", tok)
            if m:
                level = max(0, level - 1)
                lines.append(unit * level + tok.strip())
            elif tok.startswith("<!") or tok.rstrip().endswith("/>") or \
                    (opening and opening.group(1).lower() in void):
                lines.append(unit * level + tok.strip())
            else:
                lines.append(unit * level + tok.strip())
                level += 1
        else:
            content = tok.strip()
            if content:
                lines.append(unit * level + content)
    return "\n".join(lines) + "\n"


def format_css(text):
    if not text.strip():
        return text
    tokens = re.findall(r"/\*.*?\*/|[^{};]+|[{};]", text, flags=re.S)
    lines = []
    level = 0
    buf = []

    def flush_buf():
        if buf:
            line = " ".join(buf)
            if level >= 1 and ":" in line and not line.lstrip().startswith("/*"):
                prop, _, rest = line.partition(":")
                if re.fullmatch(r"[-\w]+", prop.strip()):
                    line = prop.strip() + ": " + rest.strip()
            lines.append("  " * level + line)
            buf.clear()

    for tok in tokens:
        t = tok.strip()
        if not t:
            continue
        if t == "{":
            lines.append("  " * level + " ".join(buf) + " {")
            buf.clear()
            level += 1
        elif t == "}":
            flush_buf()
            level = max(0, level - 1)
            lines.append("  " * level + "}")
        elif t == ";":
            if buf:
                buf[-1] += ";"
            flush_buf()
        else:
            buf.append(t)
    flush_buf()
    return "\n".join(lines) + "\n"


def format_js(text):
    if not text.strip():
        return text
    token_re = r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`(?:[^`\\]|\\.)*`|//[^\n]*|/\*.*?\*/|[{}();]|[^\s{}();]+"
    tokens = re.findall(token_re, text, flags=re.S)
    lines = []
    level = 0
    paren = 0
    buf = []

    def flush():
        if buf:
            lines.append("  " * level + " ".join(buf))
            buf.clear()

    for tok in tokens:
        if tok == "{":
            buf.append(tok)
            flush()
            level += 1
        elif tok == "}":
            flush()
            level = max(0, level - 1)
            buf.append(tok)
        elif tok == ";":
            buf.append(tok)
            if paren == 0:
                flush()
        elif tok == "(":
            paren += 1
            buf.append(tok)
        elif tok == ")":
            paren = max(0, paren - 1)
            buf.append(tok)
        else:
            buf.append(tok)
    flush()
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- validators

def _reject_external_schema_refs(node):
    if isinstance(node, dict):
        for key, val in node.items():
            if key == "$ref" and isinstance(val, str) and re.match(r"^(https?|file)://", val):
                raise ToolError("External schema references are blocked (http/https/file $ref); "
                                "inline the schema or use internal #/ refs.")
            _reject_external_schema_refs(val)
    elif isinstance(node, list):
        for item in node:
            _reject_external_schema_refs(item)


def _validate_schema(data, schema_text):
    errors = []
    try:
        schema = json.loads(schema_text)
    except Exception as e:
        raise ToolError(f"Invalid schema JSON: {e}")
    _reject_external_schema_refs(schema)
    # Fast path: compiled validators (fastjsonschema) are several times faster
    # than the pure-Python jsonschema meta-validator on large instances.
    # Trade-off: it reports the first error only; the jsonschema fallback
    # below remains for schemas fastjsonschema cannot compile.
    try:
        import fastjsonschema
        _validate = fastjsonschema.compile(schema)
    except Exception:
        _validate = None
    if _validate is not None:
        try:
            _validate(data)
            return []
        except fastjsonschema.JsonSchemaException as e:
            # Small instances: collect ALL errors via the reference validator.
            try:
                if len(json.dumps(data, default=str)) <= 200_000:
                    import jsonschema as _js
                    _errs = sorted(_js.validators.validator_for(schema)(schema).iter_errors(data),
                                   key=lambda err: list(err.absolute_path))
                    if _errs:
                        return [f"{('/' + '/'.join(str(p) for p in err.absolute_path)) if err.absolute_path else '(root)'}: {err.message}"
                                for err in _errs]
            except Exception:
                pass
            _path = getattr(e, "path", None) or []
            _where = "/" + "/".join(str(p) for p in _path) if _path else "(root)"
            return [f"{_where}: {getattr(e, 'message', str(e))}"]
        except Exception:
            pass
    try:
        import jsonschema
    except ImportError:
        raise ToolError("jsonschema library not available (vendor/ missing).")
    validator_cls = jsonschema.validators.validator_for(schema)
    validator = validator_cls(schema)
    for err in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path)):
        path = "/" + "/".join(str(p) for p in err.absolute_path) if err.absolute_path else "(root)"
        errors.append(f"{path}: {err.message}")
    return errors


def validate_format(fmt, text, schema_text="", schema_kind=""):
    """Return list of error strings (empty = valid). Raises ToolError on parse failure."""
    data = parse_format(fmt, text)
    if schema_text and schema_kind == "jsonschema" and fmt in ("json", "yaml"):
        return _validate_schema(data, schema_text)
    if schema_text and schema_kind == "xsd" and fmt == "xml":
        LET = _lxml()
        if LET is not None:
            # libxml2-backed validation: far faster than the pure-Python xmlschema
            try:
                schema_doc = LET.fromstring(schema_text.encode("utf-8"), parser=_xml_parser(LET))
                schema = LET.XMLSchema(schema_doc)
            except Exception as e:
                raise ToolError(f"Invalid XSD schema: {e}")
            doc = LET.fromstring(text.encode("utf-8"), parser=_xml_parser(LET))
            if schema.validate(doc):
                return []
            errors = [f"line {e.line}: {e.message}" for e in schema.error_log]
            return errors or ["XSD validation failed"]
        try:
            import xmlschema
        except ImportError:
            raise ToolError("xmlschema library not available (vendor/ missing).")
        try:
            schema = xmlschema.XMLSchema(io.StringIO(schema_text))
        except Exception as e:
            raise ToolError(f"Invalid XSD schema: {e}")
        errors = []
        try:
            schema.validate(ET.fromstring(text))
        except xmlschema.XMLSchemaValidationError as e:
            errors.append(str(e).splitlines()[0] if str(e) else "XSD validation failed")
        except Exception as e:
            errors.append(str(e))
        return errors
    return []


# ---------------------------------------------------------------- encoders / decoders

def url_encode(text, safe="-_.~"):
    return quote(text, safe=safe)


def url_decode(text):
    return unquote(text)


def base64_encode(text):
    return base64.b64encode(text.encode("utf-8")).decode()


def base64_decode(text):
    t = re.sub(r"\s+", "", text)
    try:
        return base64.b64decode(t, validate=True).decode("utf-8")
    except ValueError as e:  # binascii.Error and UnicodeDecodeError are ValueErrors
        raise ToolError(f"Invalid Base64: {e}")


def iter_base64_encode_chunks(stream, chunk_size=49152):
    """Yield Base64 text chunks from a binary stream (chunk_size % 3 == 0)."""
    leftover = b""
    while True:
        chunk = stream.read(chunk_size)
        if not chunk:
            break
        data = leftover + chunk
        cut = len(data) - (len(data) % 3)
        if cut:
            yield base64.b64encode(data[:cut]).decode("ascii")
        leftover = data[cut:]
    if leftover:
        yield base64.b64encode(leftover).decode("ascii")


def iter_base64_decode_chunks(stream, chunk_size=65536):
    """Yield decoded bytes from a Base64 byte stream (whitespace tolerant)."""
    buf = ""
    while True:
        chunk = stream.read(chunk_size)
        if not chunk:
            break
        if isinstance(chunk, bytes):
            chunk = chunk.decode("ascii", "ignore")
        buf += re.sub(r"\s+", "", chunk)
        cut = len(buf) - (len(buf) % 4)
        if cut:
            yield base64.b64decode(buf[:cut])
        buf = buf[cut:]
    if buf:
        buf += "=" * (-len(buf) % 4)
        yield base64.b64decode(buf)


def base64_encode_file(src, dst):
    """Stream-encode a file to Base64 text file. Returns input size in bytes."""
    with open(src, "rb") as fin, open(dst, "w", encoding="ascii", newline="") as fout:
        for piece in iter_base64_encode_chunks(fin):
            fout.write(piece)
        fin.seek(0, 2)
        return fin.tell()


def base64_decode_file(src, dst):
    """Stream-decode a Base64 text file to binary. Returns output size in bytes."""
    total = 0
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        for piece in iter_base64_decode_chunks(fin):
            fout.write(piece)
            total += len(piece)
    return total


def html_entity_encode(text):
    return html_module.escape(text, quote=True)


def html_entity_decode(text):
    return html_module.unescape(text)


def hex_encode(text, style="plain"):
    h = text.encode("utf-8").hex()
    if style == "spaces":
        return " ".join(h[i:i + 2] for i in range(0, len(h), 2))
    if style == "0x":
        return " ".join("0x" + h[i:i + 2] for i in range(0, len(h), 2))
    if style == "backslash":
        return "".join("\\x" + h[i:i + 2] for i in range(0, len(h), 2))
    return h


def hex_decode(text):
    t = text.strip()
    t = re.sub(r"\\x([0-9a-fA-F]{2})", r"\1", t)
    t = re.sub(r"0x([0-9a-fA-F]{2})", r"\1", t)
    t = re.sub(r"[^0-9a-fA-F]", "", t)
    if len(t) % 2:
        t = "0" + t
    try:
        return bytes.fromhex(t).decode("utf-8")
    except Exception as e:
        raise ToolError(f"Invalid hex: {e}")


def backslash_escape(text):
    out = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "'":
            out.append("\\'")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\0":
            out.append("\\0")
        else:
            out.append(ch)
    return "".join(out)


def backslash_unescape(text):
    out = []
    i = 0
    mapping = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", "\\": "\\", '"': '"', "'": "'"}
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt == "x" and i + 3 < len(text) + 0 and i + 3 <= len(text) - 1:
                hexpart = text[i + 2:i + 4]
                if re.fullmatch(r"[0-9a-fA-F]{2}", hexpart):
                    out.append(chr(int(hexpart, 16)))
                    i += 4
                    continue
            if nxt == "u" and i + 5 <= len(text) - 1:
                hexpart = text[i + 2:i + 6]
                if re.fullmatch(r"[0-9a-fA-F]{4}", hexpart):
                    out.append(chr(int(hexpart, 16)))
                    i += 6
                    continue
            out.append(mapping.get(nxt, nxt))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _b64url_decode(seg):
    seg = seg.strip()
    pad = "=" * (-len(seg) % 4)
    return base64.urlsafe_b64decode(seg + pad)


def jwt_decode(text, secret="", verify=False):
    parts = text.strip().split(".")
    if len(parts) != 3:
        raise ToolError("Invalid JWT: expected header.payload.signature")
    try:
        header = json.loads(_b64url_decode(parts[0]))
        payload = json.loads(_b64url_decode(parts[1]))
    except Exception as e:
        raise ToolError(f"Invalid JWT: {e}")
    lines = ["Header:", json.dumps(header, indent=2, ensure_ascii=False), "", "Payload:",
             json.dumps(payload, indent=2, ensure_ascii=False), "", f"Signature (b64url): {parts[2]}"]
    if verify:
        if not secret:
            raise ToolError("Enter a secret to verify the HMAC signature.")
        alg = str(header.get("alg", "")).upper()
        digestmod = {"HS256": hashlib.sha256, "HS384": hashlib.sha384, "HS512": hashlib.sha512}.get(alg)
        if digestmod is None:
            raise ToolError(f"Unsupported JWT alg for verification: {alg or '(none)'}")
        signing_input = f"{parts[0]}.{parts[1]}".encode()
        expected = hmac.new(secret.encode(), signing_input, digestmod).digest()
        try:
            actual = _b64url_decode(parts[2])
        except Exception as e:
            raise ToolError(f"Invalid signature encoding: {e}")
        lines.append("")
        lines.append("Signature valid: " + ("yes" if hmac.compare_digest(expected, actual) else "NO"))
    return "\n".join(lines) + "\n"


def url_parse(text):
    u = urlparse(text.strip())
    if not u.scheme and not u.netloc:
        raise ToolError("Enter a URL with a scheme (e.g. https://example.com/path?q=1).")
    lines = [f"scheme: {u.scheme}", f"host: {u.hostname or ''}"]
    if u.port:
        lines.append(f"port: {u.port}")
    lines += [f"path: {u.path}", f"query: {u.query}", f"fragment: {u.fragment}"]
    if u.username:
        lines.append(f"username: {u.username}")
    qs = parse_qs(u.query)
    if qs:
        lines += ["", "Query parameters:"]
        for k, vals in qs.items():
            for v in vals:
                lines.append(f"  {k} = {v}")
    return "\n".join(lines) + "\n"


def number_format(text, input_base="auto"):
    t = text.strip().replace("_", "").replace(" ", "")
    if not t:
        raise ToolError("Enter a number.")
    try:
        if input_base == "auto":
            value = int(t, 0)
        else:
            value = int(t, {"dec": 10, "hex": 16, "oct": 8, "bin": 2}[input_base])
    except ValueError:
        try:
            f = float(t)
        except ValueError:
            raise ToolError(f"Not a number: {text!r}")
        return f"decimal: {f!r}\nhex float: {f.hex()}\n"
    return (f"decimal: {value}\nhex: 0x{value:X}\noctal: 0o{value:o}\nbinary: 0b{value:b}\n")


# ---------------------------------------------------------------- hash / uuid / timestamp

HASH_ALGORITHMS = ["md5", "sha1", "sha224", "sha256", "sha384", "sha512",
                   "sha512-224", "sha512-256", "sha3-224", "sha3-256", "sha3-384", "sha3-512",
                   "ripemd160"]
_HASHLIB_NAMES = {"sha512-224": "sha512_224", "sha512-256": "sha512_256"}


def hash_text(text, algorithms="sha256", fmt="hex", hmac_key="", trim=True):
    data = (text.strip() if trim else text).encode("utf-8")
    if algorithms.strip().lower() == "all":
        algos = HASH_ALGORITHMS
    else:
        algos = [a.strip().lower() for a in algorithms.split(",") if a.strip()]
        bad = [a for a in algos if a not in HASH_ALGORITHMS]
        if bad:
            raise ToolError(f"Unknown algorithm(s): {', '.join(bad)}")
    lines = []
    for a in algos:
        lname = _HASHLIB_NAMES.get(a, a)
        try:
            if hmac_key:
                digest = hmac.new(hmac_key.encode("utf-8"), data, getattr(hashlib, lname)).digest()
            else:
                digest = hashlib.new(lname, data).digest()
        except Exception as e:
            lines.append(f"{a}: unavailable ({e})")
            continue
        if fmt == "hex-upper":
            enc = digest.hex().upper()
        elif fmt == "base64":
            enc = base64.b64encode(digest).decode()
        else:
            enc = digest.hex()
        lines.append(f"{a}: {enc}")
    prefix = "HMAC-" if hmac_key else ""
    return (f"{prefix}hash of {len(data)} byte(s):\n" + "\n".join(lines) + "\n")


_B62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def _b62_encode(n, length):
    out = []
    while n > 0:
        out.append(_B62[n % 62])
        n //= 62
    return "".join(reversed(out)).rjust(length, "0")[-length:]


def _crockford_encode(n, length):
    out = []
    while n > 0:
        out.append(_CROCKFORD[n % 32])
        n //= 32
    return "".join(reversed(out)).rjust(length, "0")[-length:]


_NS = {"dns": uuid_module.NAMESPACE_DNS, "url": uuid_module.NAMESPACE_URL,
       "oid": uuid_module.NAMESPACE_OID, "x500": uuid_module.NAMESPACE_X500}


def generate_ids(id_type="v4", count=1, hyphens=True, uppercase=False,
                 namespace="url", name="example.com", worker_id=0):
    count = max(1, min(1000, int(count)))
    out = []
    now = datetime.now(timezone.utc)
    unix_ms = int(now.timestamp() * 1000)
    for idx in range(count):
        if id_type == "v1":
            val = str(uuid_module.uuid1())
        elif id_type == "v4":
            val = str(uuid_module.uuid4())
        elif id_type == "v5":
            ns = _NS.get(str(namespace).lower())
            if ns is None:
                try:
                    ns = uuid_module.UUID(str(namespace))
                except Exception:
                    raise ToolError(f"Invalid v5 namespace: {namespace!r}")
            nm = name if count == 1 else f"{name}_{idx + 1}"
            val = str(uuid_module.uuid5(ns, nm))
        elif id_type == "nil":
            val = str(uuid_module.UUID(int=0))
        elif id_type == "max":
            val = str(uuid_module.UUID(int=(1 << 128) - 1))
        elif id_type == "v6":
            raw = bytearray(uuid_module.uuid1().bytes)
            # v1 -> v6: move timestamp to the front (60-bit, most significant first)
            ts = int.from_bytes(raw[0:4], "big")
            time_low = int.from_bytes(raw[0:4], "big")
            time_mid = int.from_bytes(raw[4:6], "big")
            time_hi = int.from_bytes(raw[6:8], "big") & 0x0FFF
            full_ts = (time_hi << 48) | (time_mid << 32) | time_low
            b = bytearray(16)
            b[0:8] = full_ts.to_bytes(8, "big")[2:]
            b[0] = (full_ts >> 52) & 0xFF
            b[1] = (full_ts >> 44) & 0xFF
            b[2] = (full_ts >> 36) & 0xFF
            b[3] = (full_ts >> 28) & 0xFF
            b[4] = (full_ts >> 20) & 0xFF
            b[5] = (full_ts >> 12) & 0xFF
            b[6] = 0x60 | ((full_ts >> 8) & 0x0F)
            b[7] = full_ts & 0xFF
            b[8:] = raw[8:16]
            b[8] = (b[8] & 0x3F) | 0x80
            val = str(uuid_module.UUID(bytes=bytes(b)))
        elif id_type == "v7":
            b = bytearray(uuid_module.uuid4().bytes)
            ts48 = unix_ms + idx
            b[0:6] = ts48.to_bytes(6, "big")
            b[6] = 0x70 | (b[6] & 0x0F)
            b[8] = (b[8] & 0x3F) | 0x80
            val = str(uuid_module.UUID(bytes=bytes(b)))
        elif id_type == "v8":
            b = bytearray(uuid_module.uuid4().bytes)
            ts48 = unix_ms + idx
            b[0:6] = ts48.to_bytes(6, "big")
            b[6] = 0x80 | (b[6] & 0x0F)
            b[8] = (b[8] & 0x3F) | 0x80
            val = str(uuid_module.UUID(bytes=bytes(b)))
        elif id_type == "ksuid":
            import time as _time
            ts = int(_time.time()) - 1400000000
            payload = int.from_bytes(uuid_module.uuid4().bytes[:16], "big")
            val = _b62_encode((ts << 128) | payload if False else int.from_bytes(ts.to_bytes(4, "big") + payload.to_bytes(16, "big"), "big"), 27)
        elif id_type == "snowflake":
            seq = idx % 4096
            val = str(((unix_ms - 1288834974657) << 22) | ((int(worker_id) & 0x3FF) << 12) | seq)
        elif id_type == "ulid":
            import os as _os
            rand = int.from_bytes(_os.urandom(10), "big")
            val = _crockford_encode(unix_ms + idx, 10) + _crockford_encode(rand, 16)
        else:
            raise ToolError(f"Unknown ID type: {id_type}")
        if not hyphens:
            val = val.replace("-", "")
        if uppercase:
            val = val.upper()
        out.append(val)
    return "\n".join(out) + "\n"


def convert_timestamp(text, tz_name="UTC"):
    t = (text or "").strip()
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc
    dt = None
    if t:
        # numeric?
        try:
            num = float(t)
            if abs(num) > 1e14:      # microseconds
                dt = datetime.fromtimestamp(num / 1e6, tz=timezone.utc)
            elif abs(num) > 1e12:    # milliseconds
                dt = datetime.fromtimestamp(num / 1e3, tz=timezone.utc)
            else:
                dt = datetime.fromtimestamp(num, tz=timezone.utc)
        except ValueError:
            try:
                dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            except ValueError:
                raise ToolError(f"Cannot parse timestamp/date: {text!r}")
    else:
        dt = datetime.now(timezone.utc)
    local = dt.astimezone(tz)
    return (f"input: {t or '(now)'}\n"
            f"UTC: {dt.astimezone(timezone.utc).isoformat()}\n"
            f"{tz_name}: {local.isoformat()}\n"
            f"epoch seconds: {dt.timestamp():.3f}".rstrip("0").rstrip(".") + "\n"
            f"epoch milliseconds: {int(dt.timestamp() * 1000)}\n"
            f"date: {local.date().isoformat()}\n"
            f"time: {local.strftime('%H:%M:%S')}\n")
