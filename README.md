# pcb-skills

Agent skills for designing PCBs in Zener / [`pcb`](https://github.com/diodeinc/pcb)
**without** depending on a private component registry. Use these when you have
the open-source `pcb` toolchain, KiCad, and ngspice, but no access to
`github.com/diodeinc/registry`.

The component-import path goes through **LCSC + [easyeda2kicad](https://github.com/uPesy/easyeda2kicad.py)**
instead of a registry search:

```
MPN ──► LCSC C-number ──► easyeda2kicad ──► .kicad_sym + .kicad_mod + .step
                                                              │
                                                              ▼
                                                  zener-wrap.py (this repo)
                                                              │
                                                              ▼
                                                       <MPN>.zen wrapper
```

Forked and adapted from `github.com/diodeinc/pcb/skills`. Differences:

- `component-search` rewritten for the LCSC + easyeda2kicad pipeline, ships a
  `.kicad_sym` → `.zen` wrapper generator (`scripts/zener-wrap.py`).
- `reference-design` drops "search the registry first" — workspace packages
  and easyeda2kicad imports are the canonical sources.
- `zener-language`, `idiomatic-zener`, `datasheet-reader`, `spice-sim` —
  unchanged from upstream (no registry dependency).

Skills excluded from this fork: `agent-kicad`, `kicad-symbol`,
`registry-sandbox`, `spec-builder` — Diode-internal or registry-only.

## Install

```bash
# All skills, project-local (./.claude/skills/, ./.codex/skills/, etc.)
npx skills add nasheed-x/pcb-skills

# Single skill
npx skills add nasheed-x/pcb-skills --skill component-search

# Globally (~/.claude/skills/)
npx skills add nasheed-x/pcb-skills -g
```

See the [`skills` CLI README](https://github.com/vercel-labs/skills) for more.

## Prerequisites

- `pcb` from <https://github.com/diodeinc/pcb> (≥ 0.3.x)
- KiCad 10.x for layout
- Python 3.9+ with `easyeda2kicad`:
  ```bash
  pip install --user easyeda2kicad
  ```
- `pandoc` + a TeX engine if you want to render simulation reports to PDF
  (optional, used by `spice-sim`).
- `ngspice` (bundled with `pcb sim` in newer releases — verify with `pcb sim --help`).

## Skills

| Skill | Purpose |
|---|---|
| `component-search` | MPN → LCSC → easyeda2kicad → Zener wrapper. Includes `scripts/zener-wrap.py`. |
| `datasheet-reader` | `pcb scan` for PDFs and datasheet URLs. |
| `idiomatic-zener` | Style rules for `.zen` modules, reference designs, boards. |
| `reference-design` | Grow a component package into a reusable design. |
| `spice-sim` | Add an ngspice testbench to a `.zen` design. |
| `zener-language` | Canonical Zener semantics, manifests, stdlib pointers. |

## Component-search workflow at a glance

```bash
# 1. Find the LCSC C-number for an MPN (web search, e.g. lcsc.com/product-detail/...)
#    e.g. TPS54331 → C9865

# 2. Import via easyeda2kicad
mkdir -p components/Texas_Instruments/TPS54331D
cd components/Texas_Instruments/TPS54331D
easyeda2kicad --full --lcsc_id=C9865 --output TPS54331D --overwrite

# 3. Flatten the footprint folder (Zener references kicad_mod as a single file)
mv TPS54331D.pretty/*.kicad_mod ./TPS54331D.kicad_mod
rmdir TPS54331D.pretty

# 4. Generate Zener wrapper
python3 ~/.claude/skills/component-search/scripts/zener-wrap.py \
  --kicad-sym TPS54331D.kicad_sym \
  --footprint TPS54331D.kicad_mod \
  --mpn TPS54331D \
  --manufacturer "Texas Instruments" \
  --output TPS54331D.zen

# 5. Add a one-line pcb.toml so the workspace can resolve the package
cat > pcb.toml <<EOF
[package]
name = "TPS54331D"
description = "TPS54331D buck converter"
EOF

# 6. Validate and instantiate
cd ../../..
pcb build components/Texas_Instruments/TPS54331D
```

The generator produces a starting wrapper. The agent (or you) should clean
it up: tighten io names, add `voltage="..."` ranges, promote raw `Net` ios
to typed interfaces from `@stdlib/interfaces.zen`, etc. — see
`idiomatic-zener` for the rules.

## License

MIT, same as upstream `diodeinc/pcb/skills`.
