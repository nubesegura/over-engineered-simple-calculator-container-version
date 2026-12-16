"""Smoke test: 401 without a token, preflight origin, retries; the load balancer name is masked."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

import smoke_test
from deploy_world import APP
from fakes import FakeFactory, Output, client_error
from iac_common import ScriptError
from mask import Masker

HOST = "api.over-engineered-simple-calculator.dev.nube-segura.com"
ORIGIN = "https://over-engineered-simple-calculator.dev.nube-segura.com"
ALB = "alb-fake-0001.us-east-2.elb.amazonaws.com"


def response(status: int, **headers: str) -> smoke_test.CurlResult:
    lines = [f"HTTP/2 {status}", *(f"{name}: {value}" for name, value in headers.items())]
    return smoke_test.CurlResult(0, "\r\n".join(lines) + "\r\n", "")


class ScriptedCurl:
    """Answers the curl calls in order from a list of results; the last result repeats."""

    def __init__(self, *results: smoke_test.CurlResult) -> None:
        self.results = list(results)
        self.commands: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> smoke_test.CurlResult:
        self.commands.append(list(args))
        return self.results[min(len(self.commands), len(self.results)) - 1]


GOOD_POST = response(401)
GOOD_OPTIONS = response(204, **{"Access-Control-Allow-Origin": ORIGIN})


def run(curl: ScriptedCurl, tries: int = 3, sleeps: list[float] | None = None) -> None:
    smoke_test.run_smoke_test(
        HOST, ALB, ORIGIN, curl=curl, sleep=(sleeps if sleeps is not None else []).append, tries=tries
    )


def test_a_401_and_an_allowed_origin_pass_on_the_first_try(capsys: pytest.CaptureFixture[str]) -> None:
    curl = ScriptedCurl(GOOD_POST, GOOD_OPTIONS)
    run(curl)
    assert "attempt 1/3 passed" in capsys.readouterr().out
    post, options = curl.commands
    assert post[post.index("--connect-to") + 1] == f"{HOST}:443:{ALB}:443"
    assert post[-1] == f"https://{HOST}/api/v1/add"
    assert "Origin: " + ORIGIN in options
    assert post[post.index("--request") + 1] == "POST"
    assert options[options.index("--request") + 1] == "OPTIONS"


@pytest.mark.parametrize("status", [200, 403, 404, 500])
def test_a_post_that_does_not_answer_401_fails(status: int) -> None:
    with pytest.raises(smoke_test.SmokeTestError, match=f"POST answered {status}, expected exactly 401"):
        run(ScriptedCurl(response(status)), tries=1)


@pytest.mark.parametrize("status", [200, 204])
def test_a_200_or_204_preflight_passes(status: int) -> None:
    run(ScriptedCurl(GOOD_POST, response(status, **{"access-control-allow-origin": ORIGIN})), tries=1)


def test_a_preflight_with_another_status_or_origin_fails() -> None:
    with pytest.raises(smoke_test.SmokeTestError, match="OPTIONS answered 403, expected 200 or 204"):
        run(ScriptedCurl(GOOD_POST, response(403)), tries=1)
    wrong = response(204, **{"access-control-allow-origin": "https://other.example"})
    with pytest.raises(smoke_test.SmokeTestError, match="without the allowed origin"):
        run(ScriptedCurl(GOOD_POST, wrong), tries=1)
    with pytest.raises(smoke_test.SmokeTestError, match="without the allowed origin"):
        run(ScriptedCurl(GOOD_POST, response(204)), tries=1)


def test_a_slow_first_use_is_retried_until_it_passes(capsys: pytest.CaptureFixture[str]) -> None:
    tls = smoke_test.CurlResult(60, "", "certificate problem")
    sleeps: list[float] = []
    curl = ScriptedCurl(tls, response(503), GOOD_POST, GOOD_OPTIONS)
    run(curl, tries=5, sleeps=sleeps)
    assert sleeps == [smoke_test.DEFAULT_INTERVAL_SECONDS] * 2
    assert "attempt 3/5 passed" in capsys.readouterr().out


def test_it_gives_up_after_the_tries_with_the_last_failure() -> None:
    sleeps: list[float] = []
    with pytest.raises(smoke_test.SmokeTestError, match=r"failed after 3 tries: POST answered 503"):
        run(ScriptedCurl(response(503)), tries=3, sleeps=sleeps)
    assert len(sleeps) == 2


@pytest.mark.parametrize(
    ("code", "message"),
    [(60, "TLS error"), (6, "does not resolve"), (7, "connection refused"), (28, "timed out"), (99, "curl failed")],
)
def test_curl_failures_have_a_meaning(code: int, message: str) -> None:
    with pytest.raises(smoke_test.SmokeTestError, match=message):
        smoke_test.parse_response(smoke_test.CurlResult(code, "", ""))


def test_a_response_without_a_status_is_an_error() -> None:
    with pytest.raises(smoke_test.SmokeTestError, match="no HTTP status"):
        smoke_test.parse_response(smoke_test.CurlResult(0, "x-header: y\n", ""))


def test_the_last_status_of_a_redirect_chain_counts() -> None:
    status, headers = smoke_test.parse_response(
        smoke_test.CurlResult(0, "HTTP/1.1 100 Continue\r\nx: 1\r\n\r\nHTTP/2 401\r\nWWW-Authenticate: Bearer\r\n", "")
    )
    assert status == 401
    assert headers == {"www-authenticate": "Bearer"}


@pytest.mark.parametrize("value", ["", "  ", "None", "a/b", "https://x", "a b"])
def test_a_bad_host_name_is_refused(value: str) -> None:
    with pytest.raises(smoke_test.SmokeTestError):
        smoke_test.validate_name("load balancer DNS name", value)


def test_run_curl_wraps_a_timeout_and_a_missing_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    def timeout(*args: Any, **kwargs: Any) -> None:
        raise subprocess.TimeoutExpired("curl", 1)

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(smoke_test.SmokeTestError, match="did not finish"):
        smoke_test.run_curl(["curl"])

    def missing(*args: Any, **kwargs: Any) -> None:
        raise FileNotFoundError("curl")

    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(smoke_test.SmokeTestError, match="could not be run"):
        smoke_test.run_curl(["curl"])


def test_run_curl_returns_the_process_result(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="HTTP/2 401\n", stderr="")
    )
    assert smoke_test.run_curl(["curl"]) == smoke_test.CurlResult(0, "HTTP/2 401\n", "")


# -- reading the environment -----------------------------------------------------------------------


def test_the_api_host_is_api_plus_the_host_of_the_web_origin(aws_tree: Path) -> None:
    assert smoke_test.api_host_and_origin("dev", aws_tree) == (HOST, ORIGIN)


def test_a_web_origin_that_is_not_https_is_refused(aws_tree: Path) -> None:
    path = aws_tree / "cloudformation" / "parameters" / "dev-us-east-2.json"
    data = json.loads(path.read_text())
    data["Parameters"]["WebOrigin"] = "http://plain.example"
    path.write_text(json.dumps(data))
    with pytest.raises(ScriptError, match="https origin"):
        smoke_test.api_host_and_origin("dev", aws_tree)


class OutputsCfn:
    def __init__(self, outputs: list[dict[str, str]] | None = None, error: str | None = None) -> None:
        self.outputs = outputs if outputs is not None else [{"OutputKey": "LoadBalancerDnsName", "OutputValue": ALB}]
        self.error = error
        self.names: list[str] = []

    def describe_stacks(self, **kwargs: Any) -> dict[str, Any]:
        self.names.append(kwargs["StackName"])
        if self.error:
            raise client_error(self.error, operation="DescribeStacks")
        return {"Stacks": [{"Outputs": self.outputs}]}


def test_the_load_balancer_name_is_read_from_the_app_stack_and_masked(aws_tree: Path) -> None:
    cfn = OutputsCfn()
    out = Output()
    value = smoke_test.load_balancer_target("dev", FakeFactory(cloudformation=cfn), Masker(out), aws_tree)
    assert value == ALB
    assert cfn.names == [APP]
    assert out.lines == [f"::add-mask::{ALB}"]


def test_a_missing_output_or_a_read_error_is_a_named_failure(aws_tree: Path) -> None:
    with pytest.raises(ScriptError, match="no output LoadBalancerDnsName"):
        smoke_test.load_balancer_target("dev", FakeFactory(cloudformation=OutputsCfn([])), Masker(Output()), aws_tree)
    with pytest.raises(ScriptError, match="AccessDenied"):
        smoke_test.load_balancer_target(
            "dev", FakeFactory(cloudformation=OutputsCfn(error="AccessDenied")), Masker(Output()), aws_tree
        )


def test_main_passes_and_never_prints_the_load_balancer_name(
    aws_tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = smoke_test.main(
        ["--env", "dev"],
        factory=FakeFactory(cloudformation=OutputsCfn()),
        curl=ScriptedCurl(GOOD_POST, GOOD_OPTIONS),
        aws_root=aws_tree,
    )
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.splitlines()[0] == f"::add-mask::{ALB}"
    assert ALB not in "\n".join(captured.out.splitlines()[1:]) + captured.err


def test_main_fails_with_one_and_masks_the_name_in_the_message(
    aws_tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = smoke_test.main(
        ["--env", "dev", "--tries", "1"],
        factory=FakeFactory(cloudformation=OutputsCfn()),
        curl=ScriptedCurl(response(200)),
        sleep=lambda _: None,
        aws_root=aws_tree,
    )
    captured = capsys.readouterr()
    assert code == 1
    assert "FAIL: smoke test failed after 1 tries" in captured.err
    assert ALB not in captured.err


def test_main_input_errors_return_two_and_an_unexpected_error_is_hidden(
    aws_tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert smoke_test.main(["--env", "dev", "--tries", "0"], aws_root=aws_tree) == 2
    assert smoke_test.main(["--env", "staging"], aws_root=aws_tree) == 2
    assert smoke_test.main(["--help"], aws_root=aws_tree) == 0

    class Boom:
        def describe_stacks(self, **kwargs: Any) -> None:
            raise RuntimeError("detail 123456789012")

    code = smoke_test.main(["--env", "dev"], factory=FakeFactory(cloudformation=Boom()), aws_root=aws_tree)
    err = capsys.readouterr().err
    assert code == 1
    assert "RuntimeError" in err
    assert "123456789012" not in err
