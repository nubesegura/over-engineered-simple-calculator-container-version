#!/usr/bin/env python3
"""Smoke test of the API through the load balancer, without depending on public DNS.

    python aws/scripts/smoke_test.py --env dev|prod [--tries 10] [--interval 15]

The script reads the app root output `LoadBalancerDnsName` itself and masks it before use; nothing is handed
over through `GITHUB_OUTPUT`. The API host is `api.` plus the host of `WebOrigin` (parameter file). curl connects
to the load balancer (`--connect-to`) while SNI and Host stay the API host, so the certificate is checked too:

1. A POST without a token must answer exactly 401 (the JWT rule of the listener).
2. An OPTIONS preflight without a token must answer 200 or 204 with `access-control-allow-origin` equal to
   the web origin.

Both checks repeat up to `--tries` times (the first TLS use of a new name and the registration of the targets
need a moment). Only status codes are printed. Exit code 0 when both pass, 1 when they do not, 2 on bad input.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from botocore.exceptions import BotoCoreError, ClientError

import cfn_deploy
from iac_common import (
    AWS_ROOT,
    ENVIRONMENTS,
    ClientFactory,
    ScriptError,
    aws_error,
    environment_entry,
    make_client_factory,
    print_line,
    read_json_object,
    read_registry,
    redact,
    require_environment,
    root_stack_name,
)
from mask import Masker

POST_PATH = "/api/v1/add"
OUTPUT_KEY = "LoadBalancerDnsName"
DEFAULT_TRIES = 10
DEFAULT_INTERVAL_SECONDS = 15
CURL_TIMEOUT_SECONDS = 10
CORS_HEADER = "access-control-allow-origin"
PREFLIGHT_STATUSES = (200, 204)

TLS_EXIT_CODES = {35, 51, 53, 54, 58, 59, 60, 64, 66, 77, 80, 82, 83, 90, 91}
CURL_MEANINGS = {6: "domain does not resolve", 7: "connection refused", 28: "request timed out"}


@dataclass(frozen=True)
class CurlResult:
    """Outcome of one curl run."""

    returncode: int
    stdout: str
    stderr: str


Curl = Callable[[Sequence[str]], CurlResult]
Sleeper = Callable[[float], None]


class SmokeTestError(Exception):
    """Raised when the smoke test cannot pass; the message states the meaning of the failure."""


def run_curl(args: Sequence[str]) -> CurlResult:
    """Run curl without a shell and capture its output."""
    try:
        completed = subprocess.run(  # noqa: S603
            list(args), capture_output=True, text=True, check=False, timeout=CURL_TIMEOUT_SECONDS + 5
        )
    except subprocess.TimeoutExpired as exc:
        raise SmokeTestError("curl did not finish in time") from exc
    except OSError as exc:
        raise SmokeTestError(f"curl could not be run ({type(exc).__name__})") from exc
    return CurlResult(completed.returncode, completed.stdout, completed.stderr)


def validate_name(label: str, value: str | None) -> str:
    """Return a usable host name or fail at once for an empty or ``None`` value."""
    cleaned = (value or "").strip()
    if not cleaned or cleaned.lower() == "none" or any(c in cleaned for c in "/: \t"):
        raise SmokeTestError(f"{label} is empty, 'None' or not a bare host name")
    return cleaned


def build_command(host: str, target: str, method: str, extra: Sequence[str] = ()) -> list[str]:
    """The curl command: connect to the load balancer, SNI and Host = the API host."""
    return [
        "curl",
        "--silent",
        "--show-error",
        "--max-time",
        str(CURL_TIMEOUT_SECONDS),
        "--connect-to",
        f"{host}:443:{target}:443",
        "--request",
        method,
        "--dump-header",
        "-",
        "--output",
        "/dev/null",
        *extra,
        f"https://{host}{POST_PATH}",
    ]


def parse_response(result: CurlResult) -> tuple[int, dict[str, str]]:
    """The status code and lower-cased headers, or an error with the meaning of a curl failure."""
    if result.returncode != 0:
        if result.returncode in TLS_EXIT_CODES:
            raise SmokeTestError(f"TLS error (curl exit {result.returncode}): wrong or untrusted certificate")
        meaning = CURL_MEANINGS.get(result.returncode, "curl failed")
        raise SmokeTestError(f"{meaning} (curl exit {result.returncode})")
    status = 0
    headers: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if line.startswith("HTTP/"):
            parts = line.split()
            status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
            headers = {}
        elif ":" in line:
            name, _, value = line.partition(":")
            headers[name.strip().lower()] = value.strip()
    if status == 0:
        raise SmokeTestError("no HTTP status in the response")
    return status, headers


def check_unauthenticated_post(host: str, target: str, curl: Curl) -> None:
    """The POST without a token must answer exactly 401."""
    extra = ["--header", "Content-Type: application/json", "--data", '{"a":1,"b":2}']
    status, _ = parse_response(curl(build_command(host, target, "POST", extra)))
    if status != 401:
        raise SmokeTestError(f"POST answered {status}, expected exactly 401")


def check_cors_preflight(host: str, target: str, origin: str, curl: Curl) -> None:
    """The preflight without a token must answer 200 or 204 with the allowed origin."""
    extra = [
        "--header",
        f"Origin: {origin}",
        "--header",
        "Access-Control-Request-Method: POST",
        "--header",
        "Access-Control-Request-Headers: authorization,content-type",
    ]
    status, headers = parse_response(curl(build_command(host, target, "OPTIONS", extra)))
    if status not in PREFLIGHT_STATUSES:
        raise SmokeTestError(f"OPTIONS answered {status}, expected 200 or 204")
    if headers.get(CORS_HEADER) != origin:
        raise SmokeTestError("OPTIONS answered without the allowed origin in the CORS header")


def run_smoke_test(
    host: str,
    target: str,
    origin: str,
    *,
    curl: Curl = run_curl,
    sleep: Sleeper = time.sleep,
    tries: int = DEFAULT_TRIES,
    interval: float = DEFAULT_INTERVAL_SECONDS,
) -> None:
    """Run both checks up to `tries` times; raise with the last failure when none succeeds."""
    last_error = "no attempt made"
    for attempt in range(1, tries + 1):
        try:
            check_unauthenticated_post(host, target, curl)
            check_cors_preflight(host, target, origin, curl)
        except SmokeTestError as error:
            last_error = str(error)
            print(f"attempt {attempt}/{tries} failed: {last_error}")
            if attempt < tries:
                sleep(interval)
        else:
            print(f"attempt {attempt}/{tries} passed: POST without a token 401, preflight 2xx with the allowed origin")
            return
    raise SmokeTestError(f"smoke test failed after {tries} tries: {last_error}")


def api_host_and_origin(env: str, aws_root: Path) -> tuple[str, str]:
    """The API host (`api.` + host of WebOrigin) and the web origin of the parameter file."""
    entry = environment_entry(read_registry(aws_root), env)
    parameters = read_json_object(aws_root / "cloudformation" / str(entry["parameters"]), "parameter file")
    origin = str((parameters.get("Parameters") or {}).get("WebOrigin", ""))
    host = urlsplit(origin).hostname
    if urlsplit(origin).scheme != "https" or not host:
        raise ScriptError("WebOrigin of the parameter file is not an https origin")
    return f"api.{host}", origin


def load_balancer_target(env: str, factory: ClientFactory, masker: Masker, aws_root: Path) -> str:
    """The DNS name of the load balancer from the app root outputs, masked before use."""
    registry = read_registry(aws_root)
    entry = environment_entry(registry, env)
    stack = root_stack_name(entry, "app")
    try:
        outputs = factory("cloudformation", str(entry["region"])).describe_stacks(StackName=stack)["Stacks"][0][
            "Outputs"
        ]
        value = next(str(item["OutputValue"]) for item in outputs if item["OutputKey"] == OUTPUT_KEY)
    except (ClientError, BotoCoreError) as exc:
        raise ScriptError(f"cannot read the app stack outputs: {aws_error(exc)}") from exc
    except (KeyError, IndexError, StopIteration) as exc:
        raise ScriptError(f"the app stack has no output {OUTPUT_KEY}") from exc
    masker.mask(value, always=True)
    return value


def main(
    argv: Sequence[str] | None = None,
    *,
    factory: ClientFactory | None = None,
    curl: Curl = run_curl,
    sleep: Sleeper = time.sleep,
    aws_root: Path = AWS_ROOT,
) -> int:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--env", required=True, choices=ENVIRONMENTS)
    parser.add_argument("--tries", type=int, default=DEFAULT_TRIES)
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_SECONDS)
    parser.add_argument("--tf-outputs", type=Path, help="Terraform path: folder of the unit output files")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    if args.tries < 1:
        print("--tries must be at least 1", file=sys.stderr)
        return 2
    masker = Masker(print_line)
    try:
        require_environment(args.env)
        host, origin = api_host_and_origin(args.env, aws_root)
        if args.tf_outputs:
            sources = {OUTPUT_KEY: ("edge", "dns_name")}
            target = cfn_deploy.terraform_outputs(args.tf_outputs, sources, masker)[OUTPUT_KEY]
        else:
            target = load_balancer_target(args.env, factory or make_client_factory(), masker, aws_root)
        run_smoke_test(
            host,
            validate_name("load balancer DNS name", target),
            origin,
            curl=curl,
            sleep=sleep,
            tries=args.tries,
            interval=args.interval,
        )
    except (ScriptError, SmokeTestError) as error:
        print(f"FAIL: {redact(masker.scrub(str(error)))}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: unexpected {type(exc).__name__} in the smoke test", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
