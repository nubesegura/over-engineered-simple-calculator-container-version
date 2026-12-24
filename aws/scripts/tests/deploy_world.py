"""An in-memory account for the deploy tests: two root stacks, EC2, Lambda, ECS, ECR and a command runner.

Every state-changing call appends a short label to `World.events`, so a test can assert the order of the run.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import cfn_package
from fakes import FakeFactory, client_error, completed
from support import OUTPUT_ROOTS, fake_outputs, root_outputs

FOUNDATION = "stk-useast2-oecalc-ecs-foundation-dev"
APP = "stk-useast2-oecalc-ecs-app-dev"
BUCKET = "fake-artifacts-bucket-0001"
STACK_TYPE = "AWS::CloudFormation::Stack"


class FakeStackCfn:
    """One stack per root with change sets, executions, outputs, nested stacks and stack policies."""

    def __init__(self, events: list[str], foundation: str, app: str) -> None:
        self.events = events
        self.foundation, self.app = foundation, app
        self.history = foundation.replace("-foundation-", "-history-")
        self.postgres = foundation.replace("-foundation-", "-postgres-")
        self.kinds = {self.history: "history", foundation: "foundation", self.postgres: "postgres", app: "app"}
        self.status: dict[str, str | None] = dict.fromkeys(self.kinds)
        self.by_root = {root: fake_outputs(root_outputs(root)) for root in OUTPUT_ROOTS}
        self.outputs: dict[str, str] = self.by_root["foundation"]
        self.app_outputs = {"LoadBalancerDnsName": "alb-fake-0001.us-east-2.elb.amazonaws.com"}
        # kind -> list of (action, logical id, type, replacement) of the root change set; None = no changes
        self.changes: dict[str, list[tuple[str, str, str, str]] | None] = {
            "history": [("Add", "HistoryTable", "AWS::DynamoDB::Table", "False")],
            "postgres": [("Add", "DatabaseStack", "AWS::CloudFormation::Stack", "False")],
            "foundation": [("Add", "NetworkStack", "AWS::EC2::Subnet", "False")],
            "app": [("Modify", "TaskDefinitionAdd", "AWS::ECS::TaskDefinition", "True")],
        }
        self.failed_reason = ""
        self.created: dict[str, dict[str, Any]] = {}
        self.pending: dict[str, str] = {}  # change set name -> stack
        self.termination: dict[str, bool] = {}
        self.policies: dict[str, str] = {}
        self.policy_error: dict[str, str] = {}
        self.nested: dict[str, list[str]] = {
            foundation: ["SecurityStack", "StorageStack", "NetworkStack"],
            self.postgres: ["DatabaseStack", "RotationStack"],
            app: ["EdgeStack", "ServicesStack"],
        }
        self.in_progress_polls = 1
        self._polls: dict[str, int] = {}
        self.final: dict[str, str] = {}
        self.exec_final: str | None = None

    def _kind(self, name: str) -> str:
        return self.kinds[name]

    def describe_stacks(self, **kwargs: Any) -> dict[str, Any]:
        name = kwargs["StackName"]
        if name not in self.status or self.status[name] is None:
            raise client_error("ValidationError", f"Stack with id {name} does not exist", "DescribeStacks")
        status = self.status[name]
        if status is not None and status.endswith("_IN_PROGRESS") and status != "REVIEW_IN_PROGRESS":
            if self._polls.get(name, 0) >= self.in_progress_polls:
                self.status[name] = status = self.final[name]
            else:
                self._polls[name] = self._polls.get(name, 0) + 1
        if status == "DELETE_COMPLETE":
            self.status[name] = None
            raise client_error("ValidationError", f"Stack with id {name} does not exist", "DescribeStacks")
        kind = self.kinds[name]
        values = {**self.by_root, "foundation": self.outputs, "app": self.app_outputs}[kind]
        stack = {
            "StackName": name,
            "StackStatus": status,
            "EnableTerminationProtection": self.termination.get(name, False),
            "Outputs": [{"OutputKey": k, "OutputValue": v} for k, v in values.items()],
        }
        return {"Stacks": [stack]}

    def create_change_set(self, **kwargs: Any) -> dict[str, Any]:
        name, stack = kwargs["ChangeSetName"], kwargs["StackName"]
        self.events.append(f"create_change_set:{self._kind(stack)}")
        self.created[stack] = kwargs
        self.pending[name] = stack
        if kwargs["ChangeSetType"] == "CREATE" and self.status[stack] is None:
            self.status[stack] = "REVIEW_IN_PROGRESS"
        return {}

    def describe_change_set(self, **kwargs: Any) -> dict[str, Any]:
        stack = self.pending[kwargs["ChangeSetName"]]
        changes = self.changes[self._kind(stack)]
        if changes is None:
            return {
                "Status": "FAILED",
                "StatusReason": self.failed_reason or "The submitted information didn't contain changes.",
            }
        return {
            "Status": "CREATE_COMPLETE",
            "Changes": [
                {
                    "Type": "Resource",
                    "ResourceChange": {"Action": a, "LogicalResourceId": logical, "ResourceType": t, "Replacement": r},
                }
                for a, logical, t, r in changes
            ],
        }

    def delete_change_set(self, **kwargs: Any) -> dict[str, Any]:
        self.events.append(f"delete_change_set:{self._kind(kwargs['StackName'])}")
        return {}

    def execute_change_set(self, **kwargs: Any) -> dict[str, Any]:
        stack = kwargs["StackName"]
        self.events.append(f"execute:{self._kind(stack)}")
        created = self.status[stack] == "REVIEW_IN_PROGRESS"
        self.status[stack] = "CREATE_IN_PROGRESS" if created else "UPDATE_IN_PROGRESS"
        self.final[stack] = self.exec_final or ("CREATE_COMPLETE" if created else "UPDATE_COMPLETE")
        self._polls[stack] = 0
        return {}

    def delete_stack(self, **kwargs: Any) -> dict[str, Any]:
        stack = kwargs["StackName"]
        self.events.append(f"delete_stack:{self._kind(stack)}")
        self.status[stack] = "DELETE_IN_PROGRESS"
        self.final[stack] = "DELETE_COMPLETE"
        self._polls[stack] = 0
        return {}

    def list_stack_resources(self, **kwargs: Any) -> dict[str, Any]:
        stack = kwargs["StackName"]
        return {
            "StackResourceSummaries": [
                {
                    "ResourceType": STACK_TYPE,
                    "LogicalResourceId": logical,
                    "PhysicalResourceId": f"nested-{self._kind(stack)}-{logical}",
                }
                for logical in self.nested[stack]
            ]
        }

    def update_termination_protection(self, **kwargs: Any) -> dict[str, Any]:
        self.events.append(f"termination_protection:{self._kind(kwargs['StackName'])}")
        self.termination[kwargs["StackName"]] = bool(kwargs["EnableTerminationProtection"])
        return {}

    def set_stack_policy(self, **kwargs: Any) -> dict[str, Any]:
        name = kwargs["StackName"]
        if name in self.policy_error:
            raise client_error(self.policy_error[name], operation="SetStackPolicy")
        self.events.append(f"policy:{name.removeprefix('nested-')}")
        self.policies[name] = kwargs["StackPolicyBody"]
        return {}

    def get_stack_policy(self, **kwargs: Any) -> dict[str, Any]:
        body = self.policies.get(kwargs["StackName"])
        return {"StackPolicyBody": body} if body else {}


class FakeEc2:
    """Default security group rules, NAT gateways and the private route tables."""

    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.rules = [
            {"SecurityGroupRuleId": "sgr-0fake1", "IsEgress": False},
            {"SecurityGroupRuleId": "sgr-0fake2", "IsEgress": True},
        ]
        self.nat_ready_after = 0
        self.describes = 0
        self.tagged: list[dict[str, Any]] = []

    def describe_security_group_rules(self, **kwargs: Any) -> dict[str, Any]:
        return {"SecurityGroupRules": self.rules}

    def revoke_security_group_ingress(self, **kwargs: Any) -> dict[str, Any]:
        self.events.append("lock_sg:ingress")
        return {}

    def revoke_security_group_egress(self, **kwargs: Any) -> dict[str, Any]:
        self.events.append("lock_sg:egress")
        return {}

    def create_tags(self, **kwargs: Any) -> dict[str, Any]:
        self.events.append("lock_sg:tags")
        self.tagged.append(kwargs)
        return {}

    def describe_nat_gateways(self, **kwargs: Any) -> dict[str, Any]:
        self.describes += 1
        ready = self.describes > self.nat_ready_after
        return {"NatGateways": [{"NatGatewayId": "nat-0fake1"}] if ready else []}

    def describe_route_tables(self, **kwargs: Any) -> dict[str, Any]:
        subnets = kwargs["Filters"][0]["Values"]
        return {
            "RouteTables": [
                {
                    "Routes": [{"DestinationCidrBlock": "0.0.0.0/0", "NatGatewayId": "nat-0fake1"}],
                    "Associations": [{"SubnetId": subnet} for subnet in subnets],
                }
            ]
        }


class FakeLambdaClient:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.error: str | None = None
        self.calls: list[dict[str, Any]] = []

    def invoke(self, **kwargs: Any) -> dict[str, Any]:
        self.events.append("nat_on")
        self.calls.append(kwargs)
        return {"FunctionError": self.error} if self.error else {"StatusCode": 200}


class FakeEcs:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.exit_code: int | None = 0
        self.stop_reason = "Essential container in task exited"
        self.failures: list[dict[str, str]] = []
        self.polls_before_stop = 1
        self.calls: list[dict[str, Any]] = []
        self._described = 0
        names = ("add", "sub", "mul", "div", "history")
        self.desired = {f"arn:aws:ecs:us-east-2:123456789012:service/fake/{name}": 1 for name in names}
        self.running = dict(self.desired)
        self.starts_tasks = True

    def list_services(self, **kwargs: Any) -> dict[str, Any]:
        return {"serviceArns": list(self.desired)}

    def describe_services(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "services": [
                {
                    "serviceArn": arn,
                    "desiredCount": self.desired[arn],
                    "runningCount": self.running[arn],
                    "deployments": [{}],
                }
                for arn in kwargs["services"]
            ]
        }

    def update_service(self, **kwargs: Any) -> dict[str, Any]:
        arn = kwargs["service"]
        self.events.append(f"wake:{arn.rsplit('/', 1)[1]}")
        self.desired[arn] = kwargs["desiredCount"]
        if self.starts_tasks:
            self.running[arn] = kwargs["desiredCount"]
        return {}

    def run_task(self, **kwargs: Any) -> dict[str, Any]:
        self.events.append("migration:run")
        self.calls.append(kwargs)
        if self.failures:
            return {"tasks": [], "failures": self.failures}
        return {"tasks": [{"taskArn": "arn:aws:ecs:us-east-2:123456789012:task/fake/0001"}], "failures": []}

    def describe_tasks(self, **kwargs: Any) -> dict[str, Any]:
        self._described += 1
        if self._described <= self.polls_before_stop:
            return {"tasks": [{"lastStatus": "RUNNING"}]}
        return {
            "tasks": [
                {
                    "lastStatus": "STOPPED",
                    "stoppedReason": self.stop_reason,
                    "containers": [{"exitCode": self.exit_code}],
                }
            ]
        }


class FakeEcrClient:
    """describe_images: every tag is missing unless listed in `present`."""

    def __init__(self) -> None:
        self.present: set[tuple[str, str]] = set()

    def describe_images(self, **kwargs: Any) -> dict[str, Any]:
        if (kwargs["repositoryName"], kwargs["imageIds"][0]["imageTag"]) in self.present:
            return {"imageDetails": [{}]}
        raise client_error("ImageNotFoundException", operation="DescribeImages")


class World:
    """All the fakes of one deploy, the ordered event log and the injected collaborators."""

    def __init__(self, tmp_path: Path, env: str = "dev") -> None:
        self.events: list[str] = []
        self.foundation = f"stk-useast2-oecalc-ecs-foundation-{env}"
        self.app = f"stk-useast2-oecalc-ecs-app-{env}"
        self.cfn = FakeStackCfn(self.events, self.foundation, self.app)
        self.ec2 = FakeEc2(self.events)
        self.lam = FakeLambdaClient(self.events)
        self.ecs = FakeEcs(self.events)
        self.ecr = FakeEcrClient()
        self.guard_refusal: str | None = None
        self.tmp_path = tmp_path
        self.sleeps: list[float] = []
        self.commands: list[list[str]] = []
        self.factory = FakeFactory(
            cloudformation=self.cfn, ec2=self.ec2, **{"lambda": self.lam}, ecs=self.ecs, ecr=self.ecr, s3=object()
        )

    # collaborators injected into deploy() ------------------------------------------------------
    def runner(self, command: list[str], *, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        if command[:3] == ["aws", "ecr", "get-login-password"]:
            self.events.append("ecr_login")
            return completed(0, stdout="fake-ecr-password-token\n")
        if command[:2] == ["docker", "push"]:
            self.events.append(f"push:{command[-1].split('/')[-1].split(':')[0]}")
        return completed(0)

    def packager(self, env: str, root: str, **kwargs: Any) -> cfn_package.PackageResult:
        self.events.append(f"package:{root}")
        path = self.tmp_path / f"packaged-{root}.yaml"
        path.write_text("Resources: {}\n", encoding="utf-8")
        kwargs["masker"].mask(BUCKET, always=True)
        return cfn_package.PackageResult(path, BUCKET)

    def verifier(self, cfn: Any, s3: Any, **kwargs: Any) -> None:
        self.events.append(f"verify:{self.cfn.kinds[kwargs['stack_name']]}")

    def guard(self, cfn: Any, *, stack_name: str, change_set_name: str) -> None:
        self.events.append(f"guard:{self.cfn.kinds[stack_name]}")
        if self.guard_refusal:
            from cfn_deploy import GuardRefusalError

            raise GuardRefusalError(self.guard_refusal)

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
