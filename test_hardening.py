#!/usr/bin/env python3
"""Hardening sweep for DevToolbox (not a substitute for run_tests.py).

Checks, for every text tool:
  * empty input never raises an unexpected exception (ToolError or str out is OK)
  * garbage input never raises an unexpected exception
  * randomized JSON round-trips through yaml/toml/toon formats
  * formatters/minifiers are idempotent on their samples (format(format(x)) == format(x))

Exit code 1 if any CRASH or MISMATCH is found.
"""
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from devtoolbox.engine import ToolError
from devtoolbox import engine
from devtoolbox.tools import TOOLS, tool_by_id

OVERRIDES = {"encryption": {"password": "test123"}}
problems = []
stats = {"empty_ok": 0, "garbage_ok": 0, "roundtrip_ok": 0, "roundtrip_fail": 0, "idem_ok": 0, "idem_fail": 0}


def opts_for(tool):
    o = tool.defaults()
    o.update(OVERRIDES.get(tool.id, {}))
    return o


def probe(tool, text, label):
    try:
        out = tool.func(text, opts_for(tool))
        if not isinstance(out, str):
            problems.append(f"[{label}] {tool.id}: returned {type(out).__name__}")
            return
        stats["empty_ok" if label == "empty" else "garbage_ok"] += 1
    except ToolError:
        stats["empty_ok" if label == "empty" else "garbage_ok"] += 1
    except Exception as e:
        problems.append(f"[{label}] {tool.id}: CRASH {type(e).__name__}: {e}")


for tool in TOOLS:
    if tool.kind != "text":
        continue
    probe(tool, "", "empty")
    probe(tool, "\x00\xff☃ not valid !!! {{{", "garbage")

# --- randomized round trips -------------------------------------------------
rng = random.Random(42)


def rand_scalar():
    return rng.choice([
        lambda: rng.randint(-1000, 1000),
        lambda: round(rng.uniform(-100, 100), 3),
        lambda: rng.choice(["Alice", "Bob Smith", "x,y:z", "café ☃", "", "true", "123"]),
        lambda: rng.choice([True, False]),
        lambda: None,
    ])()


def rand_value(depth=0):
    r = rng.random()
    if depth > 3 or r < 0.45:
        return rand_scalar()
    if r < 0.7:
        return [rand_value(depth + 1) for _ in range(rng.randint(0, 4))]
    keys = rng.sample(["id", "name", "score", "city", "note", "x"], rng.randint(1, 4))
    return {k: rand_value(depth + 1) for k in keys}


def strip_none(v):
    if isinstance(v, dict):
        return {k: strip_none(x) for k, x in v.items() if x is not None}
    if isinstance(v, list):
        return [strip_none(x) for x in v if x is not None]
    return v


def roundtrip(fmt, value):
    text = engine.serialize_format(fmt, value)
    return engine.parse_format(fmt, text)


N = 200
for i in range(N):
    value = rand_value()
    for fmt, prep in (("yaml", lambda v: v), ("toon", lambda v: v), ("toml", strip_none)):
        v = prep(value)
        # TOML needs a table at the root; skip non-dict roots for toml
        if fmt == "toml" and not isinstance(v, dict):
            continue
        try:
            back = roundtrip(fmt, v)
        except Exception as e:
            stats["roundtrip_fail"] += 1
            if stats["roundtrip_fail"] <= 5:
                problems.append(f"[roundtrip:{fmt}#{i}] CRASH {type(e).__name__}: {e} value={json.dumps(v)[:160]}")
            continue
        if back == v:
            stats["roundtrip_ok"] += 1
        else:
            stats["roundtrip_fail"] += 1
            if stats["roundtrip_fail"] <= 5:
                problems.append(f"[roundtrip:{fmt}#{i}] MISMATCH in={json.dumps(v)[:160]} out={json.dumps(back)[:160]}")

# --- formatter idempotence ---------------------------------------------------
for tool in TOOLS:
    if tool.category not in ("Formatters", "Minifiers"):
        continue
    try:
        once = tool.func(tool.sample or "", opts_for(tool))
        twice = tool.func(once, opts_for(tool))
    except Exception as e:
        problems.append(f"[idem] {tool.id}: CRASH {type(e).__name__}: {e}")
        continue
    if once == twice:
        stats["idem_ok"] += 1
    else:
        stats["idem_fail"] += 1
        problems.append(f"[idem] {tool.id}: format(format(x)) != format(x)")

for p in problems:
    print(p)
print()
print("stats:", stats)
print(f"problems: {len(problems)}")
sys.exit(1 if problems else 0)
