"""DevToolbox command line + MCP stdio server.

Every text tool in the registry becomes a CLI subcommand and an MCP tool,
with options exposed as flags / JSON-schema properties.
"""
import argparse
import binascii
import json
import sys

from . import __version__
from . import licensing
from .engine import ToolError, FORMATS
from .tools import TOOLS, CATEGORIES, tool_by_id


def _text_tools():
    return [t for t in TOOLS if t.kind == "text"]


def _add_common(p):
    p.add_argument("text", nargs="?", default=None, help="Input text (or use --input / stdin).")
    p.add_argument("-i", "--input", dest="input_file", default=None,
                   help="Read input from this file ('-' for stdin).")
    p.add_argument("-o", "--output", dest="output_file", default=None,
                   help="Write output to this file instead of stdout.")


def _add_options(p, tool):
    for o in tool.options:
        flag = "--" + o["name"].replace("_", "-")
        kw = {"dest": o["name"], "default": o.get("default", ""), "help": o.get("help", "")}
        if o["type"] == "bool":
            p.add_argument(flag, action=argparse.BooleanOptionalAction, help=kw["help"], **{
                "dest": o["name"], "default": o.get("default", False)})
        elif o["type"] == "int":
            p.add_argument(flag, type=int, **kw)
        elif o["type"] == "choice":
            p.add_argument(flag, choices=o.get("choices"), **kw)
        else:
            p.add_argument(flag, **kw)


def build_parser():
    p = argparse.ArgumentParser(prog="devtoolbox",
                                description="DevToolbox on the command line: convert, format, "
                                            "validate, encode and hash text.")
    p.add_argument("--version", action="version", version=f"devtoolbox {__version__}")
    sub = p.add_subparsers(dest="command")

    lp = sub.add_parser("list", help="List the available tools.")
    lp.set_defaults(func=cmd_list)

    cp = sub.add_parser("convert", help="Shorthand for <from>-to-<to>, e.g. \"convert json yaml\".")
    cp.add_argument("from_fmt", choices=FORMATS)
    cp.add_argument("to_fmt", choices=FORMATS)
    _add_common(cp)
    cp.add_argument("--indent", choices=["2", "4", "tab"], default="2")
    cp.add_argument("--lenient", action="store_true", default=False)
    cp.set_defaults(func=cmd_convert)

    mp = sub.add_parser("mcp", help="Run an MCP server on stdin/stdout so AI agents can use the tools.")
    mp.set_defaults(func=cmd_mcp)

    act = sub.add_parser("activate", help="Activate a license key (when licensing is enabled in this build).")
    act.add_argument("key", help="License key token")
    act.set_defaults(func=cmd_activate)

    for tool in _text_tools():
        sp = sub.add_parser(tool.id, help=tool.description)
        _add_common(sp)
        _add_options(sp, tool)
        sp.set_defaults(func=cmd_tool, tool=tool)
    return p


def _read_input(args):
    if getattr(args, "input_file", None):
        if args.input_file == "-":
            return sys.stdin.read()
        try:
            with open(args.input_file, "r", encoding="utf-8") as f:
                return f.read()
        except OSError as e:
            raise ToolError(f"Cannot read input file: {e}")
    if getattr(args, "text", None) is not None:
        return args.text
    if not sys.stdin.isatty():
        return sys.stdin.read()
    return ""


def _write_output(args, out):
    if getattr(args, "output_file", None):
        with open(args.output_file, "w", encoding="utf-8") as f:
            f.write(out)
    else:
        sys.stdout.write(out)


def cmd_list(args):
    for cat in CATEGORIES:
        items = [t for t in _text_tools() if t.category == cat]
        if not items:
            continue
        print(cat)
        for t in items:
            print(f"  {t.id:<28} {t.description}")
        print()
    return 0


def cmd_convert(args):
    tool = tool_by_id(f"{args.from_fmt}-to-{args.to_fmt}")
    if tool is None:
        print(f"error: no converter {args.from_fmt}-to-{args.to_fmt}", file=sys.stderr)
        return 2
    text = _read_input(args)
    opts = tool.defaults()
    opts["indent"] = args.indent
    if "lenient" in opts:
        opts["lenient"] = args.lenient
    try:
        out = tool.func(text, opts)
    except ToolError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    _write_output(args, out)
    return 0


def cmd_file_tool(args, tool):
    """Streaming binary file tools: never loads the whole file into memory."""
    from . import engine as _engine
    if not getattr(args, "input_file", None):
        print("error: this tool needs --input <file> (binary input is streamed)", file=sys.stderr)
        return 2
    close_in = close_out = False
    try:
        fin = sys.stdin.buffer if args.input_file == "-" else open(args.input_file, "rb")
        close_in = args.input_file != "-"
        fout = sys.stdout.buffer if not getattr(args, "output_file", None) else open(args.output_file, "wb")
        close_out = getattr(args, "output_file", None) is not None
        if tool.file_mode == "encode_file":
            for piece in _engine.iter_base64_encode_chunks(fin):
                fout.write(piece.encode("ascii"))
        else:
            for piece in _engine.iter_base64_decode_chunks(fin):
                fout.write(piece)
        fout.flush()
        return 0
    except (binascii.Error, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    finally:
        if close_in:
            fin.close()
        if close_out:
            fout.close()


def _license_gate(tool):
    status = licensing.evaluate()
    if not licensing.is_allowed(tool.id, status):
        print(licensing.LICENSE_REQUIRED_MSG, file=sys.stderr)
        return False
    return True


def cmd_activate(args):
    cfg = licensing.load_config()
    if not cfg.get("enabled"):
        print("Licensing is not enabled in this build; all tools are available.")
        return 0
    pub = cfg.get("public_key_pem") or ""
    if not pub:
        print("error: no public key configured in this build", file=sys.stderr)
        return 1
    try:
        payload = licensing.verify_license(args.key, pub)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    licensing.save_stored_token(args.key.strip())
    who = payload.get("licensee", "")
    print(f"License activated for {who}" if who else "License activated")
    return 0


def cmd_tool(args):
    tool = args.tool
    if not _license_gate(tool):
        return 77
    if tool.file_mode:
        return cmd_file_tool(args, tool)
    text = _read_input(args)
    opts = {}
    for o in tool.options:
        opts[o["name"]] = getattr(args, o["name"], o.get("default", ""))
    try:
        out = tool.func(text, opts)
    except ToolError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    _write_output(args, out)
    return 0


# ---------------------------------------------------------------- MCP server

def _tool_schema(tool):
    props = {"input": {"type": "string", "description": "The text to process."}}
    for o in tool.options:
        schema = {"description": o.get("help") or o["label"]}
        if o["type"] == "int":
            schema["type"] = "integer"
            schema["default"] = o.get("default", 0)
        elif o["type"] == "bool":
            schema["type"] = "boolean"
            schema["default"] = o.get("default", False)
        elif o["type"] == "choice":
            schema["type"] = "string"
            schema["enum"] = o.get("choices", [])
            schema["default"] = o.get("default", "")
        else:
            schema["type"] = "string"
            schema["default"] = o.get("default", "")
        props[o["name"]] = schema
    return {"type": "object", "properties": props}


def _mcp_tools_list():
    return [{"name": t.id.replace("-", "_"), "description": t.description,
             "inputSchema": _tool_schema(t)} for t in _text_tools()]


def cmd_mcp(args):
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        method = msg.get("method", "")
        mid = msg.get("id")
        params = msg.get("params") or {}
        result = None
        error = None
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion", "2024-11-05"),
                      "capabilities": {"tools": {}},
                      "serverInfo": {"name": "devtoolbox", "title": "DevToolbox", "version": __version__}}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": _mcp_tools_list()}
        elif method == "tools/call":
            name = (params.get("name") or "").replace("_", "-")
            tool = tool_by_id(name)
            arguments = params.get("arguments") or {}
            if tool is None or tool.kind != "text":
                error = {"code": -32602, "message": f"Unknown tool: {params.get('name')}"}
            elif not licensing.is_allowed(tool.id, licensing.evaluate()):
                result = {"content": [{"type": "text", "text": licensing.LICENSE_REQUIRED_MSG}], "isError": True}
            else:
                opts = tool.defaults()
                for o in tool.options:
                    if o["name"] in arguments:
                        opts[o["name"]] = arguments[o["name"]]
                try:
                    text_out = tool.func(arguments.get("input", ""), opts)
                    result = {"content": [{"type": "text", "text": text_out}], "isError": False}
                except ToolError as e:
                    result = {"content": [{"type": "text", "text": f"error: {e}"}], "isError": True}
                except Exception as e:  # keep the server alive on unexpected errors
                    result = {"content": [{"type": "text", "text": f"error: {e}"}], "isError": True}
        elif method.startswith("notifications/"):
            continue
        elif mid is not None:
            error = {"code": -32601, "message": f"Method not found: {method}"}
        if mid is None:
            continue
        resp = {"jsonrpc": "2.0", "id": mid}
        if error is not None:
            resp["error"] = error
        else:
            resp["result"] = result
        out.write(json.dumps(resp) + "\n")
        out.flush()
    return 0


def main(argv=None):
    # Windows consoles default to cp1252: force UTF-8 so output like "Valid ✓" works.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 2
    try:
        return args.func(args)
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
