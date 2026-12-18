# HTTP status codes page generator

Sources of `docs/http-status-codes-flow-animation.html`, the offline page that lists every HTTP status a client of
the API can receive, which component decides it (load balancer listener, rule or target group, or the task), the
exact body and messages, the headers, the log lines and where an operator sees it, with one animated scenario per
code path and a table whose rows play their scenario.

| File | What it holds |
|---|---|
| `data.py` | Canvas, zones, nodes (with the template resources each one stands for), edges, scenes, the catalog rows and the plain-language texts. |
| `icons/` | Official AWS Architecture Icons, copied byte for byte from the icon registry; file name = registry key. Never edit, recolour or crop them. |
| `engine.html` | The page engine (layout, playback, themes, answer card, code table, stacks table). The data is injected. |
| `build.py` | Reads the application code and the templates, checks them against `data.py` and writes the page. |

## Regenerate

From the repository root, with PyYAML installed (`python -m pip install -r scripts/requirements-dev.txt`):

```bash
python scripts/diagrams/http-status-codes/build.py          # writes docs/http-status-codes-flow-animation.html
python scripts/diagrams/http-status-codes/build.py --check  # exit 1 if the committed page differs from what the sources give
```

## What the build reads and checks

- Every `raise` of an error class of `calculator_core` that can run in a request: its error code, its status (400 for
  `InvalidInputError` and its subclasses, 500 otherwise) and its exact message, with file and line. A new error code
  without an entry in `APP_ERRORS`, an entry without a `raise`, or a module with raises that is in neither
  `REQUEST_PATH` nor `NOT_REQUEST_PATH` fails the build.
- The log lines, the JSON keys of the answers, the CORS defaults, the body limit, the history limits, the cache and
  database timeouts, the keep-alive and the backend name.
- From `edge.yaml`: the listener default (status, body, content type), the redirect, the rule priorities and claims,
  that the rules forward exactly the paths each service mounts, the target group protocol, health check and
  deregistration delay, the desync mode, and that no idle timeout is set. From `services.yaml`, `alarms.yaml`,
  `cache.yaml`, `database.yaml`, `rotation.yaml`, `security.yaml`, `root-app.yaml`, `stacks.json` and the parameter
  files: names, desired count, grace period, alarm thresholds, access logs and web ACL state.
- Every quoted source text of a catalog row (`src`) must still exist; every node resource must be in its template.
- Load balancer behaviors that the repository does not write down are marked `aws=True` with the AWS documentation
  page in `docs`; the page labels them "AWS load balancer behavior".

## When to update

- A change in `aws/src/backend/calculator_core` or `aws/cloudformation`: run the build; it fails where the data must
  follow. Prose (`when`, `cause`, step texts) cannot be checked: read the changed code and update it.
- Set `AS_OF` in `build.py` to the date of the change, run the build, look at the changed scenes in a browser (light
  and dark, phone width), then commit the sources and the page together.
