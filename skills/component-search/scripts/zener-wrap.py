#!/usr/bin/env python3
"""Generate a starter Zener component wrapper (.zen) from a KiCad .kicad_sym.

Reads the symbol file, extracts pins (name, number, electrical type), classifies
each by name into Power / Ground / Net, and writes a `.zen` skeleton with
matching `io()` declarations and a `Component(...)` instantiation.

The output is intentionally a starting point. You should:
  - replace the auto docstring with a short integrator-facing one
  - rename ios for clarity where appropriate
  - add `voltage=...` to every Power io per the datasheet
  - upgrade generic Net ios to typed interfaces from @stdlib/interfaces.zen
  - drop no_connect pins from the pins= dict

Usage:
    python3 zener-wrap.py \
        --kicad-sym path/to/<MPN>.kicad_sym \
        --footprint <MPN>.kicad_mod \
        --mpn <MPN> \
        --manufacturer "<Manufacturer>" \
        --output path/to/<MPN>.zen \
        [--datasheet docs/<MPN>.pdf]

No external dependencies — only the Python 3 stdlib.
"""

import argparse
import re
import sys
from pathlib import Path
from typing import List, Optional


# -----------------------------------------------------------------------------
# Tiny S-expression parser (KiCad symbol files are well-formed s-exprs).
# -----------------------------------------------------------------------------

def lex(s: str):
    pos = 0
    n = len(s)
    tokens = []
    while pos < n:
        c = s[pos]
        if c.isspace():
            pos += 1
        elif c == "(" or c == ")":
            tokens.append(c)
            pos += 1
        elif c == '"':
            end = pos + 1
            while end < n:
                if s[end] == "\\":
                    end += 2
                    continue
                if s[end] == '"':
                    break
                end += 1
            tokens.append(s[pos:end + 1])  # keep quotes; unquote later
            pos = end + 1
        else:
            end = pos
            while end < n and not s[end].isspace() and s[end] not in "()":
                end += 1
            tokens.append(s[pos:end])
            pos = end
    return tokens


def parse(tokens, idx=0):
    tok = tokens[idx]
    if tok == "(":
        out = []
        idx += 1
        while tokens[idx] != ")":
            sub, idx = parse(tokens, idx)
            out.append(sub)
        return out, idx + 1
    return tok, idx + 1


def unquote(tok: str) -> str:
    if isinstance(tok, str) and len(tok) >= 2 and tok.startswith('"') and tok.endswith('"'):
        return bytes(tok[1:-1], "utf-8").decode("unicode_escape")
    return tok


def find_all(node, head):
    """Yield every list whose first atom == `head` anywhere in the tree."""
    if isinstance(node, list) and node:
        if node[0] == head:
            yield node
        for child in node[1:]:
            yield from find_all(child, head)


# -----------------------------------------------------------------------------
# Pin extraction
# -----------------------------------------------------------------------------

def extract_pins(symbol_root):
    """Return list of dicts: {number, name, electrical}."""
    pins = []
    for pin in find_all(symbol_root, "pin"):
        # (pin <electrical_type> <shape> (at ...) (length ...) (name "..." ...) (number "..." ...))
        electrical = pin[1] if len(pin) > 1 and isinstance(pin[1], str) else "passive"
        name = None
        number = None
        for child in pin[1:]:
            if isinstance(child, list) and child:
                head = child[0]
                if head == "name" and len(child) > 1:
                    name = unquote(child[1])
                elif head == "number" and len(child) > 1:
                    number = unquote(child[1])
        if number is None:
            continue
        pins.append({
            "number": number,
            "name": name if name is not None else f"PIN_{number}",
            "electrical": electrical,
        })
    # sort by numeric pin number when possible, else lexicographic
    def key(p):
        m = re.match(r"^(\d+)", p["number"])
        return (0, int(m.group(1))) if m else (1, p["number"])
    pins.sort(key=key)
    return pins


# -----------------------------------------------------------------------------
# Classification + identifier sanitization
# -----------------------------------------------------------------------------

GROUND_TOKENS = {"GND", "VSS", "VEE", "AGND", "DGND", "PGND", "V-", "VMINUS"}
POWER_TOKENS = {
    "VCC", "VDD", "VPP", "VBUS", "VBAT", "VS", "VS+", "V+", "VPLUS",
    "AVDD", "DVDD", "VIN", "VOUT", "VREF", "VEXT", "VSYS", "VAUX",
}


def normalize_name(name: str) -> str:
    """Strip KiCad overbar markup `~{NAME}` → `NAME`, surrounding whitespace."""
    s = name.strip()
    s = re.sub(r"~\{([^}]*)\}", r"\1_n", s)
    s = re.sub(r"^~([A-Za-z0-9_]+)", r"\1_n", s)
    return s


def sanitize_id(name: str) -> str:
    """Map any pin name to a valid uppercase Zener identifier.

    Polarity markers (+/-) at the start or end of a pin name become a `_POS`/
    `_NEG` suffix so identifiers read naturally: `+IN_A` -> `IN_A_POS`,
    `V+` -> `V_POS`, `IN-` -> `IN_NEG`. Embedded polarity falls back to
    inline replacement.
    """
    s = normalize_name(name).strip()
    suffix = ""
    if s.startswith("+"):
        s, suffix = s[1:], "_POS"
    elif s.startswith("-"):
        s, suffix = s[1:], "_NEG"
    elif s.endswith("+"):
        s, suffix = s[:-1], "_POS"
    elif s.endswith("-"):
        s, suffix = s[:-1], "_NEG"
    s = (s + suffix).upper()
    s = s.replace("+", "_POS").replace("-", "_NEG").replace("/", "_")
    s = re.sub(r"[^A-Z0-9_]", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    if not s:
        s = "PIN"
    if s[0].isdigit():
        s = "PIN_" + s
    return s


def classify(name: str) -> str:
    n = normalize_name(name).upper()
    # Exact tokens take precedence
    if n in GROUND_TOKENS:
        return "Ground"
    if n in POWER_TOKENS:
        return "Power"
    # Prefix match: VCC_3V3, VDDA, GND_PE etc.
    for tok in GROUND_TOKENS:
        if n == tok or n.startswith(tok + "_") or n.startswith(tok):
            if any(n.startswith(t) for t in GROUND_TOKENS):
                return "Ground"
    for tok in POWER_TOKENS:
        if n == tok or n.startswith(tok + "_") or n.startswith(tok):
            if any(n.startswith(t) for t in POWER_TOKENS):
                return "Power"
    return "Net"


# -----------------------------------------------------------------------------
# Wrapper rendering
# -----------------------------------------------------------------------------

WRAPPER_TEMPLATE = '''"""\
{mpn} — {manufacturer}

Auto-generated wrapper from {kicad_sym_basename}. Replace this docstring
with a short integrator-facing description (what it is, where it's used,
the one electrical constraint that matters). Then read the io() block
below and tighten names / add voltage ranges / promote `Net` to typed
interfaces from @stdlib/interfaces.zen where appropriate.
"""

mpn = config(str, optional=True, default="{mpn}")
manufacturer = config(str, optional=True, default="{manufacturer}")
alternatives = config(list, default=[])

{io_block}

Component(
    name="{mpn}",
    mpn=mpn,
    manufacturer=manufacturer,{datasheet_line}
    symbol=Symbol(library="{kicad_sym_basename}"),
    footprint=File("{footprint}"),
    pins={{
{pins_block}
    }},
    properties={{
        "value": mpn,
        "alternatives": alternatives,
    }},
)
'''


def render(mpn: str,
           manufacturer: str,
           kicad_sym_basename: str,
           footprint: str,
           datasheet: Optional[str],
           pins: List[dict]) -> str:
    # Resolve unique io identifiers (handle pin name collisions like multiple GND).
    used = {}
    rows = []
    for p in pins:
        base_id = sanitize_id(p["name"])
        klass = classify(p["name"])
        # Disambiguate duplicates with pin number suffix
        if base_id in used:
            ident = f"{base_id}_{p['number']}"
        else:
            ident = base_id
        used[base_id] = used.get(base_id, 0) + 1
        rows.append({
            "ident": ident,
            "klass": klass,
            "kicad_name": p["name"],
            "number": p["number"],
        })

    # io() declarations
    io_lines = []
    for r in rows:
        if r["klass"] == "Power":
            io_lines.append(f'{r["ident"]} = io("{r["ident"]}", Power)')
        elif r["klass"] == "Ground":
            io_lines.append(f'{r["ident"]} = io("{r["ident"]}", Ground)')
        else:
            io_lines.append(f'{r["ident"]} = io("{r["ident"]}", Net)')
    io_block = "\n".join(io_lines)

    # pins= dict — preserve the original KiCad pin name as the key
    pin_lines = []
    for r in rows:
        key = r["kicad_name"].replace('"', '\\"')
        pin_lines.append(f'        "{key}": {r["ident"]},')
    pins_block = "\n".join(pin_lines)

    datasheet_line = ""
    if datasheet:
        datasheet_line = f'\n    datasheet=File("{datasheet}"),'

    return WRAPPER_TEMPLATE.format(
        mpn=mpn,
        manufacturer=manufacturer,
        kicad_sym_basename=kicad_sym_basename,
        footprint=footprint,
        datasheet_line=datasheet_line,
        io_block=io_block,
        pins_block=pins_block,
    )


# -----------------------------------------------------------------------------
# Entry point
# -----------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--kicad-sym", required=True, help="Path to <MPN>.kicad_sym")
    ap.add_argument("--mpn", required=True, help="Manufacturer part number")
    ap.add_argument("--manufacturer", required=True, help="Manufacturer name")
    ap.add_argument("--footprint", required=True,
                    help="Footprint .kicad_mod path, relative to the .zen output")
    ap.add_argument("--output", required=True, help="Path to write the .zen wrapper")
    ap.add_argument("--datasheet", default=None,
                    help="Optional datasheet path relative to the .zen output")
    args = ap.parse_args()

    sym_path = Path(args.kicad_sym)
    src = sym_path.read_text()
    tokens = lex(src)
    root, _ = parse(tokens, 0)

    # KiCad libraries wrap symbols in (kicad_symbol_lib ... (symbol "<name>" ...) ...)
    symbols = list(find_all(root, "symbol"))
    if not symbols:
        print(f"error: no (symbol ...) block found in {sym_path}", file=sys.stderr)
        sys.exit(1)
    if len(symbols) > 1:
        # Top-level symbols — sub-units appear as nested symbols. Pick the first
        # top-level by re-scanning only the immediate children of `root`.
        top = [s for s in root[1:] if isinstance(s, list) and s and s[0] == "symbol"]
        symbol = top[0] if top else symbols[0]
    else:
        symbol = symbols[0]

    pins = extract_pins(symbol)
    if not pins:
        print(f"error: no pins extracted from {sym_path}", file=sys.stderr)
        sys.exit(1)

    out_text = render(
        mpn=args.mpn,
        manufacturer=args.manufacturer,
        kicad_sym_basename=Path(args.kicad_sym).name,
        footprint=args.footprint,
        datasheet=args.datasheet,
        pins=pins,
    )

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(out_text)
    print(f"wrote {out_path} ({len(pins)} pins)")


if __name__ == "__main__":
    main()
