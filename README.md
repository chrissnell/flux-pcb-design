# flux-pcb-design

A [Claude Code](https://claude.com/claude-code) skill for designing PCBs with [Flux.ai](https://www.flux.ai) and ordering them assembled from [JLCPCB](https://jlcpcb.com).

Claude does the research, part selection, datasheet checks and planning in markdown. Flux then gets a complete brief for schematic capture and layout, which helps avoid spending Flux credits (ACUs) on rework.

The process and cost figures come from one real project, an ESP32 temperature sensor board. Treat the numbers as a reference point, not a prediction.

## Requirements

- Claude Code
- A Flux.ai account with credits
- Python 3 (standard library only)
- `pdftotext`, for reading datasheets: `brew install poppler` or `apt install poppler-utils`

## Install

```bash
git clone https://github.com/chrissnell/flux-pcb-design.git ~/.claude/skills/flux-pcb-design
```

To update, run `git -C ~/.claude/skills/flux-pcb-design pull`.

Then, from your hardware project's directory, connect the Flux MCP server:

```bash
claude mcp add --transport http --scope project flux https://app.flux.ai/mcp
```

Start Claude Code and run `/mcp` to sign in to Flux.

## Use

Describe the board you want:

```
/flux-pcb-design I want to build a battery-powered ESP32 temperature sensor
```

Claude starts with a questionnaire, then works through architecture, subsystem design, a datasheet audit, schematic capture, layout and ordering. The skill tells it to stop for your approval before starting paid Flux work.

## Scripts

The scripts also work on their own:

```bash
python3 scripts/parts.py lookup C2913202                      # stock, price, Basic/Extended
python3 scripts/parts.py search "100nF 0603 X7R" --basic      # find candidates
python3 scripts/parts.py bom-check bom.md --boards 5          # check a BOM's stock, values and packages
python3 scripts/parts.py datasheet C2913202 --grep "Pin"      # download a datasheet and search its text
python3 scripts/impedance.py width 90 --stackup JLC04161H-7628 --spacing 6  # trace width for 90 ohm differential
python3 scripts/impedance.py stackups --layers 4 --thickness 1.6            # list JLC stackups
python3 scripts/fab_audit.py gerbers.zip --bom bom.csv --cpl cpl.csv --hand J1  # audit manufacturing files before upload
python3 scripts/flux_msg.py check msg.txt                     # check a message against Flux's length limit
```

`parts.py` uses the web endpoints behind the JLCPCB and LCSC sites. They are not documented public APIs and may change without notice.

`impedance.py` works offline: a 2D field solver plus a snapshot of JLC's rigid-board stackups in `data/`. Its results are checked against JLC's calculator in `tests/` (`python3 -m unittest discover tests`).

`fab_audit.py` works offline and reads the gerber and drill files themselves. It checks solder paste, solder mask and holes against who solders each part, layer alignment, and BOM/CPL agreement. Gerber content it can't interpret is reported as a failure. It does not replace DRC or JLC's placement preview.

## Contents

| Path | Purpose |
|---|---|
| `SKILL.md` | Ground rules and project lifecycle |
| `references/` | Detailed instructions for each stage, plus part-specific gotchas |
| `assets/` | Handoff and validation templates |
| `scripts/` | Part lookup, impedance calculator, manufacturing-file audit and Flux message helpers |
| `data/` | JLC stackup snapshot used by `impedance.py` |
| `tests/` | Impedance calculator and manufacturing-file audit tests |

## Disclaimer

Check pinouts, ratings and the final order yourself before paying for boards. This project is not affiliated with Flux.ai, JLCPCB, LCSC or Anthropic.

## License

[MIT](LICENSE)
