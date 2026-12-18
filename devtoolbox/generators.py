"""Code generators: JSON -> classes, cURL -> HTTP client code,
JSON -> JSON Schema, XML -> XSD. All clean-room templates."""
import json
import re
import shlex
from xml.etree import ElementTree as ET

from .engine import ToolError, infer_scalar


# ---------------------------------------------------------------- JSON -> code

def _pascal(name, fallback="Item"):
    parts = re.split(r"[^A-Za-z0-9]+", str(name))
    out = "".join(p[:1].upper() + p[1:] for p in parts if p)
    if not out or out[0].isdigit():
        out = fallback if out else fallback
        out = out + ("" if out[:1].isalpha() else "")
    return out or fallback


def _camel(name):
    p = _pascal(name)
    return p[:1].lower() + p[1:] if p else "field"


def _singular(name):
    s = str(name)
    if s.endswith("ies") and len(s) > 3:
        return s[:-3] + "y"
    if s.endswith("s") and len(s) > 1:
        return s[:-1]
    return s


class _ClassBuilder:
    """Collect object shapes from a parsed JSON value."""

    def __init__(self):
        self.classes = []          # (class_name, [(json_key, type_node), ...])
        self._used = {}

    def _unique(self, name):
        if name not in self._used:
            self._used[name] = 1
            return name
        self._used[name] += 1
        return f"{name}{self._used[name]}"

    def node(self, value, hint):
        if isinstance(value, dict):
            cname = self._unique(_pascal(_singular(hint) or "Root", "Root"))
            fields = [(k, self.node(v, k)) for k, v in value.items()]
            self.classes.insert(0, (cname, fields)) if cname == "Root" else self.classes.append((cname, fields))
            return ("object", cname)
        if isinstance(value, list):
            elem = ("scalar", "any")
            for item in value:
                if item is not None:
                    elem = self.node(item, hint)
                    break
            return ("list", elem)
        if value is None:
            return ("scalar", "any")
        if isinstance(value, bool):
            return ("scalar", "bool")
        if isinstance(value, int):
            return ("scalar", "int")
        if isinstance(value, float):
            return ("scalar", "float")
        return ("scalar", "str")


_SCALARS = {
    "python": {"str": "str", "int": "int", "float": "float", "bool": "bool", "any": "Any"},
    "java": {"str": "String", "int": "int", "float": "double", "bool": "boolean", "any": "Object"},
    "csharp": {"str": "string", "int": "int", "float": "double", "bool": "bool", "any": "object"},
    "typescript": {"str": "string", "int": "number", "float": "number", "bool": "boolean", "any": "any"},
    "dart": {"str": "String", "int": "int", "float": "double", "bool": "bool", "any": "dynamic"},
    "kotlin": {"str": "String", "int": "Int", "float": "Double", "bool": "Boolean", "any": "Any"},
    "swift": {"str": "String", "int": "Int", "float": "Double", "bool": "Bool", "any": "Any"},
    "go": {"str": "string", "int": "int", "float": "float64", "bool": "bool", "any": "interface{}"},
}
_LIST_WRAP = {"python": "List[{t}]", "java": "List<{t}>", "csharp": "List<{t}>",
              "typescript": "Array<{t}>", "dart": "List<{t}>", "kotlin": "List<{t}>",
              "swift": "[{t}]", "go": "[]{t}"}
_BOXED = {"java": {"int": "Integer", "float": "Double", "bool": "Boolean"},
          "csharp": {"int": "int?", "float": "double?", "bool": "bool?"}}


def _type_name(node, lang, in_list=False):
    kind, val = node
    if kind == "object":
        return val
    if kind == "list":
        if in_list:
            return _type_name(val, lang, in_list=True)
        elem = _type_name(val, lang, in_list=True)
        if lang == "java" and val[0] == "scalar" and val[1] in _BOXED["java"]:
            elem = _BOXED["java"][val[1]]
        return _LIST_WRAP[lang].format(t=elem)
    return _SCALARS[lang][val]


def _snake(name):
    name = re.sub(r"[^A-Za-z0-9]+", "_", str(name))
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    name = name.strip("_").lower()
    return name or "field"


def json_to_code(data, lang, root_name="Root"):
    if lang not in _SCALARS:
        raise ToolError(f"Unknown language: {lang}")
    b = _ClassBuilder()
    root_hint = root_name
    if isinstance(data, dict):
        # ensure root gets the requested name: build manually
        fields = [(k, b.node(v, k)) for k, v in data.items()]
        b._used[root_name] = 1
        b.classes.insert(0, (root_name, fields))
    elif isinstance(data, list):
        b.node(data, root_hint)  # ensure nested classes exist
        return _emit_model(b, lang, root_name, b.node(data, root_name)[1] if False else None, data)
    else:
        return _emit_scalar_root(data, lang, root_name)
    return _emit_model(b, lang, root_name, ("object", root_name), data)


def _emit_scalar_root(data, lang, root_name):
    n = _SCALARS[lang][_ClassBuilder().node(data, "x")[1]]
    return f"{root_name} = {n}\n"


def _emit_model(b, lang, root_name, _root_node, _data):
    # order: root first, then discovered nested classes
    classes = sorted(b.classes, key=lambda c: 0 if c[0] == root_name else 1)
    out = []
    if lang == "python":
        out.append("from dataclasses import dataclass, field")
        out.append("from typing import Any, Dict, List, Optional")
        out.append("")
        for cname, fields in classes:
            out.append("@dataclass")
            out.append(f"class {cname}:")
            if not fields:
                out.append("    pass")
            for key, node in fields:
                fname = _snake(key)
                if re.match(r"^\d", fname):
                    fname = "f_" + fname
                t = _type_name(node, lang)
                default = ""
                if node[0] == "list":
                    default = " = field(default_factory=list)"
                out.append(f"    {fname}: {t}{default}")
            out.append("")
    elif lang == "java":
        out.append("import java.util.List;")
        out.append("")
        for cname, fields in classes:
            out.append(f"public class {cname} {{")
            for key, node in fields:
                out.append(f"    private {_type_name(node, lang)} {_camel(key)};")
            for key, node in fields:
                t = _type_name(node, lang)
                f = _camel(key)
                cap = f[:1].upper() + f[1:]
                out.append(f"    public {t} get{cap}() {{ return {f}; }}")
                out.append(f"    public void set{cap}({t} {f}) {{ this.{f} = {f}; }}")
            out.append("}")
            out.append("")
    elif lang == "csharp":
        out.append("using System.Collections.Generic;")
        out.append("")
        for cname, fields in classes:
            out.append(f"public class {cname}")
            out.append("{")
            for key, node in fields:
                out.append(f"    public {_type_name(node, lang)} {_pascal(key)} {{ get; set; }}")
            out.append("}")
            out.append("")
    elif lang == "typescript":
        for cname, fields in classes:
            out.append(f"export interface {cname} {{")
            for key, node in fields:
                out.append(f"  {_camel(key)}: {_type_name(node, lang)};")
            out.append("}")
            out.append("")
    elif lang == "dart":
        for cname, fields in classes:
            out.append(f"class {cname} {{")
            for key, node in fields:
                out.append(f"  final {_type_name(node, lang)} {_camel(key)};")
            params = ", ".join(f"required this.{_camel(k)}" for k, _ in fields)
            out.append(f"  const {cname}({{{params}}});")
            out.append("}")
            out.append("")
    elif lang == "kotlin":
        for cname, fields in classes:
            if not fields:
                out.append(f"data class {cname}(val id: Unit = Unit)")
                out.append("")
                continue
            out.append(f"data class {cname}(")
            for key, node in fields:
                out.append(f"    val {_camel(key)}: {_type_name(node, lang)},")
            out.append(")")
            out.append("")
    elif lang == "swift":
        for cname, fields in classes:
            out.append(f"struct {cname}: Codable {{")
            for key, node in fields:
                out.append(f"    let {_camel(key)}: {_type_name(node, lang)}")
            out.append("}")
            out.append("")
    elif lang == "go":
        for cname, fields in classes:
            out.append(f"type {cname} struct {{")
            for key, node in fields:
                out.append(f'\t{_pascal(key)} {_type_name(node, lang)} `json:"{key}"`')
            out.append("}")
            out.append("")
    return "\n".join(out).rstrip() + "\n"


JSON_CODE_LANGS = ["java", "csharp", "typescript", "python", "dart", "kotlin", "swift", "go"]


# ---------------------------------------------------------------- JSON -> Schema

def _schema_for(samples):
    kinds = []
    for s in samples:
        if s is None:
            k = "null"
        elif isinstance(s, bool):
            k = "boolean"
        elif isinstance(s, int):
            k = "integer"
        elif isinstance(s, float):
            k = "number"
        elif isinstance(s, str):
            k = "string"
        elif isinstance(s, list):
            k = "array"
        elif isinstance(s, dict):
            k = "object"
        else:
            k = "string"
        if k not in kinds:
            kinds.append(k)
    non_null = [k for k in kinds if k != "null"]
    if len(non_null) != 1:
        if not non_null:
            return {}
        return {"anyOf": [_schema_for([s for s in samples if _kind_of(s) == k]) for k in non_null]}
    k = non_null[0]
    if k == "object":
        objs = [s for s in samples if isinstance(s, dict)]
        keys = []
        for o in objs:
            for key in o:
                if key not in keys:
                    keys.append(key)
        props = {}
        for key in keys:
            props[key] = _schema_for([o[key] for o in objs if key in o])
        required = [key for key in keys if all(key in o for o in objs)]
        schema = {"type": "object", "properties": props}
        if required:
            schema["required"] = required
        return schema
    if k == "array":
        elems = [e for s in samples if isinstance(s, list) for e in s]
        schema = {"type": "array"}
        if elems:
            schema["items"] = _schema_for(elems)
        return schema
    if k == "string":
        schema = {"type": "string"}
        strs = [s for s in samples if isinstance(s, str)]
        if strs and all(re.fullmatch(r"\d{4}-\d{2}-\d{2}T.*", s or "x") for s in strs):
            schema["format"] = "date-time"
        return schema
    if k == "number":
        return {"type": "number"}
    if k == "integer":
        return {"type": "integer"}
    if k == "boolean":
        return {"type": "boolean"}
    return {}


def _kind_of(s):
    if s is None:
        return "null"
    if isinstance(s, bool):
        return "boolean"
    if isinstance(s, int):
        return "integer"
    if isinstance(s, float):
        return "number"
    if isinstance(s, str):
        return "string"
    if isinstance(s, list):
        return "array"
    return "object"


def json_to_schema(data):
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema"}
    schema.update(_schema_for([data]))
    return json.dumps(schema, indent=2, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------- XML -> XSD

_XSD_TYPE = {"int": "xs:integer", "float": "xs:decimal", "bool": "xs:boolean", "str": "xs:string"}


def _xsd_simple(value):
    v = infer_scalar(value if isinstance(value, str) else "")
    if isinstance(v, bool):
        return "xs:boolean"
    if isinstance(v, int):
        return "xs:integer"
    if isinstance(v, float):
        return "xs:decimal"
    return "xs:string"


def _xsd_element(el, indent, out, name_override=None, max_occurs=1):
    pad = "  " * indent
    name = name_override or el.tag
    occ = f' maxOccurs="{max_occurs}"' if max_occurs and max_occurs > 1 else ""
    children = list(el)
    if not children and not el.attrib:
        out.append(f'{pad}<xs:element name="{name}" type="{_xsd_simple(el.text or "")}"{occ}/>')
        return
    out.append(f'{pad}<xs:element name="{name}"{occ}>')
    out.append(f'{pad}  <xs:complexType>')
    if children:
        out.append(f"{pad}    <xs:sequence>")
        seen = {}
        order = []
        for c in children:
            if c.tag not in seen:
                seen[c.tag] = []
                order.append(c.tag)
            seen[c.tag].append(c)
        for tag in order:
            _xsd_element(seen[tag][0], indent + 3, out, max_occurs=len(seen[tag]))
        out.append(f"{pad}    </xs:sequence>")
    for ak, av in el.attrib.items():
        out.append(f'{pad}    <xs:attribute name="{ak}" type="{_xsd_simple(av)}" use="required"/>')
    out.append(f"{pad}  </xs:complexType>")
    out.append(f"{pad}</xs:element>")


def xml_to_xsd(text):
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ToolError(f"Invalid XML: {e}")
    out = ['<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">']
    _xsd_element(root, 1, out)
    out.append("</xs:schema>")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- cURL parsing

_VALUE_FLAGS = {
    "-X": "method", "--request": "method",
    "-H": "header", "--header": "header",
    "-d": "data", "--data": "data", "--data-raw": "data", "--data-binary": "data",
    "--data-ascii": "data", "--json": "json",
    "-F": "form", "--form": "form", "--form-string": "formstring",
    "-u": "user", "--user": "user",
    "-A": "useragent", "--user-agent": "useragent",
    "-e": "referer", "--referer": "referer",
    "-b": "cookie", "--cookie": "cookie",
    "--url": "url",
}
_SKIP_VALUE_FLAGS = {"-o", "--output", "-c", "--cookie-jar", "--max-time", "--connect-timeout",
                     "-m", "--retry", "-w", "--write-out", "--interface", "--local-port",
                     "-x", "--proxy", "-U", "--proxy-user", "--cacert", "--cert", "--key",
                     "-T", "--upload-file", "-K", "--config", "-D", "--dump-header"}
_SKIP_FLAGS = {"-s", "-S", "-k", "--insecure", "-L", "--location", "-v", "--verbose",
               "-i", "-I", "--head", "-G", "--get", "-f", "--fail", "-N", "--no-buffer"}


def parse_curl(text):
    cleaned = text.replace("\\\r\n", " ").replace("\\\n", " ")
    cleaned = cleaned.strip()
    if cleaned.startswith("$"):
        cleaned = cleaned[1:].lstrip()
    if not cleaned.lower().startswith("curl"):
        raise ToolError("Input must be a cURL command (starting with 'curl').")
    try:
        tokens = shlex.split(cleaned)
    except ValueError as e:
        raise ToolError(f"Cannot parse cURL command: {e}")
    if not tokens or tokens[0] != "curl":
        raise ToolError("Input must be a cURL command (starting with 'curl').")
    req = {"method": "", "url": "", "headers": [], "data": [], "form": [], "user": "", "json": False}
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            i += 1
            break
        name, eq, inline = tok.partition("=")
        if name in _VALUE_FLAGS and tok.startswith("-"):
            kind = _VALUE_FLAGS[name]
            value = inline if eq else (tokens[i + 1] if i + 1 < len(tokens) else "")
            if not eq:
                i += 1
            if kind == "method":
                req["method"] = value.upper()
            elif kind == "header":
                if ":" in value:
                    k, v = value.split(":", 1)
                    req["headers"].append((k.strip(), v.strip()))
            elif kind == "data":
                req["data"].append(value)
            elif kind == "json":
                req["data"].append(value)
                req["json"] = True
                if not any(k.lower() == "content-type" for k, _ in req["headers"]):
                    req["headers"].append(("Content-Type", "application/json"))
            elif kind == "form":
                req["form"].append(value)
            elif kind == "formstring":
                req["form"].append(value)
            elif kind == "user":
                req["user"] = value
            elif kind == "useragent":
                req["headers"].append(("User-Agent", value))
            elif kind == "referer":
                req["headers"].append(("Referer", value))
            elif kind == "cookie":
                req["headers"].append(("Cookie", value))
            elif kind == "url":
                req["url"] = value
        elif name in _SKIP_VALUE_FLAGS and tok.startswith("-"):
            if not eq:
                i += 1
        elif tok in _SKIP_FLAGS:
            pass
        elif tok.startswith("http://") or tok.startswith("https://"):
            req["url"] = tok
        i += 1
    while i < len(tokens):
        if (tokens[i].startswith("http") or not req["url"]) and not req["url"]:
            req["url"] = tokens[i]
        i += 1
    if req["user"] and not any(k.lower() == "authorization" for k, _ in req["headers"]):
        import base64 as _b64
        req["headers"].insert(0, ("Authorization", "Basic " + _b64.b64encode(req["user"].encode()).decode()))
    if not req["method"]:
        req["method"] = "POST" if (req["data"] or req["form"]) else "GET"
    if not req["url"]:
        raise ToolError("No URL found in cURL command.")
    return req


def _body_of(req):
    if req["form"]:
        return ("form", req["form"])
    if req["data"]:
        joined = "&".join(req["data"]) if len(req["data"]) > 1 else req["data"][0]
        return ("json" if req["json"] else "data", joined)
    return (None, "")


def curl_to_code(req, lang):
    method, url = req["method"], req["url"]
    headers = req["headers"]
    kind, body = _body_of(req)
    h_py = ", ".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in headers)
    has_body = kind is not None
    if lang == "python":
        lines = ["import requests", ""]
        args = [f"{json.dumps(url)}"]
        call = f'responses = requests.request({json.dumps(method)}, {json.dumps(url)}'
        if headers:
            call += f", headers={{{h_py}}}"
        if kind == "json":
            call += f", json=json.loads({json.dumps(body)})" if body.startswith("{") else f", data={json.dumps(body)}"
            if body.startswith("{"):
                lines.insert(1, "import json")
        elif kind == "form":
            items = ", ".join(json.dumps(p.split("=", 1)[0]) + ": " + json.dumps(p.split("=", 1)[1] if "=" in p else "") for p in body)
            call += f", files={{{items}}}" if any("@" in p for p in body) else f", data={{{items}}}"
        elif has_body:
            pairs = dict(p.split("=", 1) for p in body.split("&") if "=" in p) if "&" in body or re.fullmatch(r"[^=&]+=[^&]*", body or "") else {}
            if pairs and len(pairs) == (body.count("&") + 1):
                inner = ", ".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in pairs.items())
                call += f", data={{{inner}}}"
            else:
                call += f", data={json.dumps(body)}"
        call += ")"
        lines.append(call)
        lines.append("print(responses.status_code)")
        lines.append("print(responses.text)")
        return "\n".join(lines) + "\n"
    if lang in ("javascript", "typescript"):
        opt_head = ""
        if lang == "typescript":
            opt_head = "const options: RequestInit = "
        lines = []
        if lang == "typescript":
            lines.append(f"const url: string = {json.dumps(url)};")
        body_expr = ""
        if kind == "json":
            body_expr = f"JSON.stringify({body if body.startswith('{') else json.dumps(body)})"
        elif kind == "form":
            body_expr = "new URLSearchParams({\n      " + ",\n      ".join(
                f"{json.dumps(p.split('=',1)[0])}: {json.dumps(p.split('=',1)[1] if '=' in p else '')}" for p in body) + "\n    })"
        elif has_body:
            body_expr = json.dumps(body)
        fetch_args = f"{json.dumps(url) if lang == 'javascript' else 'url'}, {{\n  method: {json.dumps(method)},"
        if headers:
            fetch_args += "\n  headers: {\n" + ",\n".join(f"    {json.dumps(k)}: {json.dumps(v)}" for k, v in headers) + "\n  },"
        if body_expr:
            fetch_args += f"\n  body: {body_expr},"
        fetch_args += "\n}"
        if lang == "typescript":
            lines.append(opt_head + "{")
            lines.append(fetch_args.split("{\n", 1)[1])
            lines.append("")
            lines.append("fetch(url, options)")
        else:
            lines.append(f"fetch({fetch_args});")
        lines.append("  .then(response => response.text())" if lang == "javascript" else "  .then((response: Response) => response.text())")
        lines.append("  .then(data => console.log(data));" if lang == "javascript" else "  .then((data: string) => console.log(data));")
        return "\n".join(lines) + "\n"
    if lang == "java":
        lines = ["import java.net.URI;", "import java.net.http.HttpClient;", "import java.net.http.HttpRequest;",
                 "import java.net.http.HttpResponse;", ""]
        lines.append("HttpClient client = HttpClient.newHttpClient();")
        lines.append(f"HttpRequest request = HttpRequest.newBuilder()")
        lines.append(f"    .uri(URI.create({json.dumps(url)}))")
        for k, v in headers:
            lines.append(f"    .header({json.dumps(k)}, {json.dumps(v)})")
        if kind == "form":
            body_str = "&".join(body)
            lines.append(f"    .method({json.dumps(method)}, HttpRequest.BodyPublishers.ofString({json.dumps(body_str)}))")
        elif has_body:
            lines.append(f"    .method({json.dumps(method)}, HttpRequest.BodyPublishers.ofString({json.dumps(body)}))")
        else:
            lines.append(f"    .method({json.dumps(method)}, HttpRequest.BodyPublishers.noBody())")
        lines.append("    .build();")
        lines.append("HttpResponse<String> response = client.send(request, HttpResponse.BodyHandlers.ofString());")
        lines.append("System.out.println(response.statusCode());")
        lines.append("System.out.println(response.body());")
        return "\n".join(lines) + "\n"
    if lang == "kotlin":
        lines = ["val client = java.net.http.HttpClient.newHttpClient()",
                 "val request = java.net.http.HttpRequest.newBuilder()",
                 f"    .uri(java.net.URI.create({json.dumps(url)}))"]
        for k, v in headers:
            lines.append(f'    .header("{k}", "{v}")')
        if kind == "form":
            lines.append(f'    .method("{method}", java.net.http.HttpRequest.BodyPublishers.ofString({json.dumps("&".join(body))}))')
        elif has_body:
            lines.append(f'    .method("{method}", java.net.http.HttpRequest.BodyPublishers.ofString({json.dumps(body)}))')
        else:
            lines.append(f'    .method("{method}", java.net.http.HttpRequest.BodyPublishers.noBody())')
        lines.append("    .build()")
        lines.append("val response = client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString())")
        lines.append("println(response.statusCode())")
        lines.append("println(response.body())")
        return "\n".join(lines) + "\n"
    if lang == "csharp":
        lines = ["var client = new HttpClient();", f'var request = new HttpRequestMessage(HttpMethod.{method.title() if method != "GET" else "Get"}, {json.dumps(url)});']
        for k, v in headers:
            lines.append(f'request.Headers.Add("{k}", "{v}");')
        if kind == "form":
            pairs = ", ".join(f'{{ "{p.split("=",1)[0]}", "{p.split("=",1)[1] if "=" in p else ""}" }}' for p in body)
            lines.append(f"request.Content = new FormUrlEncodedContent(new[] {{ {pairs} }});")
        elif has_body:
            ct = "application/json" if kind == "json" else "application/x-www-form-urlencoded"
            lines.append(f'request.Content = new StringContent({json.dumps(body)}, System.Text.Encoding.UTF8, "{ct}");')
        lines.append("var response = await client.SendAsync(request);")
        lines.append("Console.WriteLine((int)response.StatusCode);")
        lines.append("Console.WriteLine(await response.Content.ReadAsStringAsync());")
        return "\n".join(lines) + "\n"
    if lang == "go":
        lines = ["package main", "", 'import (', '\t"fmt"', '\t"io"', '\t"net/http"', '\t"strings"', ")", "",
                 "func main() {"]
        if kind == "form":
            lines.append(f'\tbody := strings.NewReader({json.dumps("&".join(body))})')
        elif has_body:
            lines.append(f"\tbody := strings.NewReader({json.dumps(body)})")
        else:
            lines.append("\tvar body io.Reader")
        lines.append(f'\treq, err := http.NewRequest({json.dumps(method)}, {json.dumps(url)}, body)')
        lines.append("\tif err != nil { panic(err) }")
        for k, v in headers:
            lines.append(f'\treq.Header.Set({json.dumps(k)}, {json.dumps(v)})')
        lines.append("\tresp, err := http.DefaultClient.Do(req)")
        lines.append("\tif err != nil { panic(err) }")
        lines.append("\tdefer resp.Body.Close()")
        lines.append("\tb, _ := io.ReadAll(resp.Body)")
        lines.append("\tfmt.Println(resp.Status)")
        lines.append("\tfmt.Println(string(b))")
        lines.append("}")
        return "\n".join(lines) + "\n"
    if lang == "php":
        lines = ["<?php", "$ch = curl_init();"]
        lines.append(f"curl_setopt($ch, CURLOPT_URL, {json.dumps(url)});")
        lines.append(f"curl_setopt($ch, CURLOPT_CUSTOMREQUEST, {json.dumps(method)});")
        lines.append("curl_setopt($ch, CURLOPT_RETURNTRANSFER, true);")
        if headers:
            hs = ", ".join(json.dumps(f"{k}: {v}") for k, v in headers)
            lines.append(f"curl_setopt($ch, CURLOPT_HTTPHEADER, [{hs}]);")
        if kind == "form":
            pairs = ", ".join(f"{json.dumps(p.split('=',1)[0])} => {json.dumps(p.split('=',1)[1] if '=' in p else '')}" for p in body)
            lines.append(f"curl_setopt($ch, CURLOPT_POSTFIELDS, [{pairs}]);")
        elif has_body:
            lines.append(f"curl_setopt($ch, CURLOPT_POSTFIELDS, {json.dumps(body)});")
        lines.append("$response = curl_exec($ch);")
        lines.append("echo curl_getinfo($ch, CURLINFO_HTTP_CODE), PHP_EOL;")
        lines.append("echo $response;")
        lines.append("curl_close($ch);")
        return "\n".join(lines) + "\n"
    if lang == "ruby":
        lines = ["require 'net/http'", "require 'uri'", ""]
        lines.append(f"uri = URI({json.dumps(url)})")
        http_method = {"GET": "Net::HTTP::Get", "POST": "Net::HTTP::Post", "PUT": "Net::HTTP::Put",
                       "DELETE": "Net::HTTP::Delete", "PATCH": "Net::HTTP::Patch"}.get(method, "Net::HTTP::Get")
        if method not in ("GET", "POST", "PUT", "DELETE", "PATCH"):
            lines.append(f"request = Net::HTTPGenericRequest.new({json.dumps(method)}, true, true, uri)")
        else:
            lines.append("request = " + http_method + ".new(uri)")
        for k, v in headers:
            lines.append(f"request[{json.dumps(k)}] = {json.dumps(v)}")
        if kind == "form":
            lines.append(f"request.set_form_data({{{', '.join(json.dumps(p.split('=',1)[0]) + ' => ' + json.dumps(p.split('=',1)[1] if '=' in p else '') for p in body)}}})")
        elif has_body:
            lines.append(f"request.body = {json.dumps(body)}")
        lines.append("response = Net::HTTP.start(uri.hostname, uri.port, use_ssl: uri.scheme == 'https') { |http| http.request(request) }")
        lines.append("puts response.code")
        lines.append("puts response.body")
        return "\n".join(lines) + "\n"
    if lang == "rust":
        lines = ["let client = reqwest::blocking::Client::new();"]
        verb = method.lower() if method.lower() in ("get", "post", "put", "delete", "patch") else "request(reqwest::Method::from_bytes(b\"" + method + "\").unwrap())"
        if verb.startswith("request"):
            lines = ["let client = reqwest::blocking::Client::new();",
                     f"let mut builder = client.{verb}.reqwest_placeholder();"]
            # simpler fallback below replaces builder usage
            lines = ["let client = reqwest::blocking::Client::new();",
                     f"let mut req = client.request(reqwest::Method::from_bytes(b\"{method}\").unwrap(), \"{url}\");"]
            req_var = "req"
        else:
            lines.append(f"let mut req = client.{verb}(\"{url}\");")
            req_var = "req"
        for k, v in headers:
            lines.append(f"{req_var} = {req_var}.header(\"{k}\", \"{v}\");")
        if kind == "form":
            lines.append(f"{req_var} = {req_var}.body(\"{'&'.join(body).replace(chr(34), chr(92)+chr(34))}\");")
        elif has_body:
            lines.append(f"{req_var} = {req_var}.body(\"{body.replace(chr(34), chr(92)+chr(34))}\");")
        lines.append("let response = req.send().expect(\"request failed\");")
        lines.append("println!(\"{}\", response.status());")
        lines.append("println!(\"{}\", response.text().unwrap_or_default());")
        return "\n".join(lines) + "\n"
    if lang == "swift":
        lines = ["import Foundation", ""]
        lines.append(f"var request = URLRequest(url: URL(string: {json.dumps(url)})!)")
        lines.append(f'request.httpMethod = "{method}"')
        for k, v in headers:
            lines.append(f'request.setValue("{v}", forHTTPHeaderField: "{k}")')
        if kind == "form":
            lines.append(f'request.httpBody = "{chr(38).join(body)}".data(using: .utf8)')
        elif has_body:
            lines.append(f'request.httpBody = {json.dumps(body)}.data(using: .utf8)')
        lines.append("let task = URLSession.shared.dataTask(with: request) { data, response, error in")
        lines.append("    if let data = data, let text = String(data: data, encoding: .utf8) { print(text) }")
        lines.append("}")
        lines.append("task.resume()")
        return "\n".join(lines) + "\n"
    raise ToolError(f"Unknown target language: {lang}")


CURL_CODE_LANGS = ["csharp", "go", "java", "javascript", "kotlin", "php", "python", "ruby", "rust", "swift", "typescript"]
