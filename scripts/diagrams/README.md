# Diagram builders

| Output | Builder |
|---|---|
| `docs/architect_layers.drawio` (+ `.png`) | `architect_layers.py` (uses `drawio_lib.py`, a copy of the diagram library kept next to it) |
| `docs/architect_components.drawio` (+ `.png`) | none: edit it in draw.io |
| `docs/architecture-scenarios.html` | `architecture/build.py` |
| `docs/workflows-flow-animation.html` | `workflows/build.py` |

Never edit a generated output by hand: change the builder and run it again.

```bash
python scripts/diagrams/architect_layers.py                              # writes docs/architect_layers.drawio
python scripts/diagrams/architect_layers.py docs --png /tmp/layers.png   # also exports the PNG (needs Chrome and network)
python scripts/diagrams/architect_layers.py --check                      # exit 1 if the committed file is stale
```

Look at the exported PNG, then copy it over `docs/architect_layers.png`. Without a browser, open the `.drawio` in
draw.io and use File > Export as > PNG (zoom 150 %, border 0). `scripts/tests/test_diagrams.py` runs every builder
with `--check` in CI (job `iac-cloudformation`): `python -m pytest scripts/tests`.
