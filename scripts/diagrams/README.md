# Diagram builders

| Output | Builder |
|---|---|
| `docs/architect_layers.drawio` (+ `.png`) | `architect_layers.py` |
| `docs/architect_components.drawio` (+ `.png`) | `architect_components.py` |
| `docs/architecture-scenarios.html` | `architecture/build.py` |
| `docs/workflows-flow-animation.html` | `workflows/build.py` |
| `docs/security-groups-flow.html` | `security-groups/build.py` |
| `docs/http-status-codes-flow-animation.html` | `http-status-codes/build.py` |

Shared files: `drawio_lib.py` (copy of the diagram library), `cfn_inventory.py` (reads
`aws/cloudformation/templates/stacks.json`, the root and nested templates and the dev parameter file, and gives
every resource with its deployed name pattern; `<env>` and `<account-id>` stand for the real values), `icons/`
(official AWS icons used only by the draw.io builders; the others are in `architecture/icons/`). Icons are copied
byte for byte from the AWS Architecture Icons and embedded in the outputs; never edit, recolour or crop them.

Never edit a generated output by hand: change the builder and run it again.

```bash
python scripts/diagrams/architect_components.py                               # writes docs/architect_components.drawio
python scripts/diagrams/architect_components.py docs --png /tmp/components.png  # also exports the PNG (needs Chrome and network)
python scripts/diagrams/architect_components.py --check                       # exit 1 if the committed file is stale
python scripts/diagrams/architect_components.py --detailed <dir> --png        # detailed variant, outside docs/
```

`architect_layers.py` takes the same arguments. The detailed variant puts the deployed name pattern on every box and
icon and, for the components view, lists every resource of every nested stack under the legend; it is a local
working copy and is never written to `docs/`.

Look at the exported PNG, then copy it over the file in `docs/`. Without a browser, open the `.drawio` in draw.io
and use File > Export as > PNG (zoom 150 %, border 0). `scripts/tests/test_diagrams.py` runs every builder with
`--check` in CI (job `docs` of `ci.yml`): `python -m pytest scripts/tests`. A change in the templates or the
workflows without regenerated outputs fails there.
