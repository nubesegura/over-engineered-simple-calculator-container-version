# ruff: noqa: E501 - page text: each sentence stays on one line so a change shows as one line in a diff
"""Stacks scene and the "Stacks and resources" table.

build.py reads templates/stacks.json and every template (Fn::ForEach expanded): each resource of a template must have
exactly one entry in RESOURCES (its plain purpose and the node where the page shows it), and the imports between stacks
drawn in the Stacks scene are taken from the Fn::ImportValue names of the templates, not from this file.
"""

from typing import Any

from layout import OTH

# Unit -> (column, row) in the Stacks scene (build.py places them below the VPC, 7 columns), and what it is for.
# The deploy order comes from templates/stacks.json.
UNITS: dict[str, dict[str, Any]] = {
    "security": {
        "pos": (0, 0),
        "desc": "The environment key and the alerts topic: every other stack encrypts with this key or alerts to this topic.",
    },
    "network": {
        "pos": (1, 0),
        "desc": "VPC, two public and two private subnets, routes, S3 gateway endpoint, the NAT Elastic IP and the four security groups; flow logs in prod.",
    },
    "scheduler": {
        "pos": (2, 0),
        "desc": "SAM stack: the function and the two schedules that create the NAT gateway at 08:00 and delete it at 22:00 Panama time, with its error alarm.",
    },
    "registry": {
        "pos": (3, 0),
        "desc": "Six ECR repositories (add, sub, mul, div, history, ingest); the migration image lives in history.",
    },
    "storage": {
        "pos": (4, 0),
        "desc": "The ingestion bucket and the load balancer access log bucket.",
    },
    "database": {
        "pos": (5, 0),
        "desc": "PostgreSQL instance (declared twice, one per environment type), its subnet and parameter groups and the rotation of the master secret.",
    },
    "rotation": {
        "pos": (6, 0),
        "desc": "SAM stack: the application secret, the function that rotates it every 3 days, its alarm and the rotation failed rule.",
    },
    "cluster": {
        "pos": (0, 1),
        "desc": "The ECS cluster, the migrate task definition with its roles and log group, and the policy of the master secret.",
    },
    "edge": {
        "pos": (1, 1),
        "desc": "Load balancer, listeners, five target groups, ten listener rules with token validation, the WAF association in prod and the two SSM parameters for DNS.",
    },
    "cache": {
        "pos": (2, 1),
        "desc": "ElastiCache Redis for the calculation cache, with its subnet group and security group. CloudFormation only: Terraform has no cache unit.",
    },
    "services": {
        "pos": (3, 1),
        "desc": "The five HTTP services: per service a log group, execution and task roles, a task definition and an ECS service.",
    },
    "ingestion": {
        "pos": (4, 1),
        "desc": "The ingest task definition with its roles and log group, the rule that runs it for each CSV and the task failed rule.",
    },
    "alarms": {
        "pos": (5, 1),
        "desc": "16 CloudWatch alarms: CPU and healthy hosts per service, load balancer and target 5XX, three database alarms and failed ingest invocations.",
    },
}

# Stacks of other repositories or unmanaged resources shown in the Stacks scene (grey zone). Not part of the table.
OTHER: dict[str, dict[str, Any]] = {
    "z_other": {
        "slot": OTH(560),
        "title": "Other owners",
        "sub": "not in stacks",
        "detail": "Used by the stacks but not created by these templates:\n- aws-sam-cli-managed-default: created by the SAM CLI (resolve_s3 in samconfig.toml); its bucket holds the packaged functions and stays after a teardown.\n- Terraform state bucket bckt-useast2-tf-state-<env>-<account-id> (Terraform path only), created by Terragrunt; the owner guard reads it.\n- Shared API edge (other repository): the certificate in /oecalc/<env>/api-certificate-arn and the weighted DNS record that reads /oecalc/<env>/api-backends/ecs/*. templates/edge.yaml and docs/ name the webpage repository; destroy-dev.yml and README.md name shared-resources.\n- Web page repository: the Cognito user pool (GitHub variables) and, in prod, a shared WAF web ACL from another repository (WAF_ACL_ARN).",
    },
}

# Steps of the Stacks scene, in deploy order. Each step lists the units it lights; the text says why.
STEPS: list[dict[str, Any]] = [
    {
        "units": ["security"],
        "title": "security first",
        "text": "The environment key and the alerts topic. Every other stack encrypts with the key or alerts to the topic.",
    },
    {
        "units": ["network"],
        "title": "network",
        "text": "VPC, subnets, routes, the S3 endpoint, the NAT Elastic IP and the security groups. The NAT gateway itself is not in any stack.",
    },
    {
        "units": ["scheduler", "registry", "storage"],
        "title": "scheduler, registry, storage",
        "text": "The NAT scheduler (SAM), the six image repositories and the two buckets. They need only the key and the network.",
    },
    {
        "units": ["database", "rotation"],
        "title": "database, then rotation",
        "text": "The database stack exports the endpoint and the master secret; rotation adds the application secret and its rotation function.",
    },
    {
        "units": ["cluster"],
        "title": "cluster, end of phase 1",
        "text": "The cluster and the migrate task definition, which needs the repositories, the database and both secrets. Then the pipeline turns the NAT on, pushes seven images and runs the migrate task: none of that is a stack.",
    },
    {
        "units": ["edge", "cache"],
        "title": "edge and cache",
        "text": "Phase 2 starts with the load balancer and its rules, then the Redis cache, which the services read through two exports.",
    },
    {
        "units": ["services"],
        "title": "services",
        "text": "The five services import from eight stacks: subnets and groups, repositories, database, secret, key, topic, cluster, target groups and cache.",
    },
    {
        "units": ["ingestion", "alarms"],
        "title": "ingestion, then alarms",
        "text": "ingestion runs the CSV task in the cluster; alarms comes last because it names the services, the target groups and the ingest rule.",
    },
    {
        "units": "all",
        "title": "The whole set",
        "text": "13 stacks per environment, named stk-useast2-oecalc-<unit>-<env>, deleted in reverse order by Destroy DEV. List one with aws cloudformation list-stack-resources --stack-name <name>; the table below lists every resource of the templates. With IAC_TOOL terraform the same resources (no cache) live in 12 Terragrunt states instead.",
    },
]

SVCS = ("add", "sub", "mul", "div", "history")
SVC_NODE = {"add": "q_add", "sub": "q_sub", "mul": "q_mul", "div": "q_div", "history": "q_hist"}


def _services() -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for s in SVCS:
        n = SVC_NODE[s]
        out[f"LogGroup{s}"] = (
            f"Log group of the {s} service: JSON logs, encrypted with the key, 14 days in dev and 90 in prod.",
            n,
        )
        out[f"ExecRole{s}"] = (
            f"Execution role of the {s} task, used by ECS to pull the image and write the logs.",
            n,
        )
        out[f"ExecRolePolicy{s}"] = (
            f"Policy of the {s} execution role: ECR login, pull from its own repository, write its own log group.",
            n,
        )
        out[f"TaskRole{s}"] = (f"Role of the {s} application code at run time.", n)
        out[f"TaskRolePolicy{s}"] = (
            f"Policy of the {s} task role: read the application secret, decrypt through Secrets Manager and SNS, publish alerts.",
            n,
        )
        out[f"TaskDefinition{s}"] = (
            f"Task definition of {s}: arm64, 0.25 vCPU, 0.5 GB, read-only root, image tag of the release, port 8443, database, cache and secret settings as environment variables.",
            n,
        )
        out[f"Service{s}"] = (
            f"ECS service of {s}: one Fargate task in the private subnets behind its target group, circuit breaker with rollback.",
            n,
        )
    return out


def _alarms() -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for s in SVCS:
        out[f"ServiceCpuAlarm{s}"] = (
            f"CPU of the {s} service above 80 percent for 15 minutes.",
            "h_hh",
        )
        out[f"HealthyHostsAlarm{s}"] = (
            f"The {s} target group has no healthy target for 3 minutes.",
            "h_hh",
        )
    return out


# Every resource of every template: (plain purpose, node id where the page shows it or "" when it is not drawn).
# A row may say "zone:<zone id>" instead of a node.
RESOURCES: dict[str, dict[str, tuple[str, str]]] = {
    "security": {
        "Key": (
            "Customer managed key of the environment, yearly rotation: S3, SNS, ECR, Secrets Manager, RDS and the log groups.",
            "",
        ),
        "KeyAlias": ("Alias kms-useast2-oecalc-data-<env> of the key.", ""),
        "AlertsTopic": (
            "Alerts topic: alarms, rule events and the error reports of the tasks.",
            "i_sns",
        ),
        "AlertsTopicPolicy": (
            "Topic policy: CloudWatch alarms and EventBridge rules of the account may publish; no access without TLS.",
            "i_sns",
        ),
        "AlertsEmailSubscription": (
            "Email subscription of the support mailbox; the owner confirms it once.",
            "i_mail",
        ),
    },
    "network": {
        "Vpc": (
            "The VPC, DNS support and host names on (10.20.0.0/16 in dev, 10.21.0.0/16 in prod).",
            "zone:vpc",
        ),
        "PublicSubnetA": (
            "Public subnet in zone a: load balancer and the NAT gateway.",
            "zone:pub",
        ),
        "PublicSubnetB": ("Public subnet in zone b: load balancer.", "zone:pub"),
        "PrivateSubnetA": (
            "Private subnet in zone a: tasks, database, cache, rotation function.",
            "zone:priv",
        ),
        "PrivateSubnetB": (
            "Private subnet in zone b: tasks, database, cache, rotation function.",
            "zone:priv",
        ),
        "InternetGateway": ("Internet gateway of the public subnets.", "zone:pub"),
        "InternetGatewayAttachment": ("Attaches the internet gateway to the VPC.", "zone:pub"),
        "PublicRouteTable": ("Route table of the public subnets.", "zone:pub"),
        "PublicInternetRoute": (
            "Default route of the public subnets to the internet gateway.",
            "zone:pub",
        ),
        "PublicSubnetARouteTableAssociation": (
            "Puts public subnet a on the public route table.",
            "zone:pub",
        ),
        "PublicSubnetBRouteTableAssociation": (
            "Puts public subnet b on the public route table.",
            "zone:pub",
        ),
        "PrivateRouteTable": (
            "Route table of the private subnets; its default route is added and removed by the scheduler function.",
            "o_rt",
        ),
        "PrivateSubnetARouteTableAssociation": (
            "Puts private subnet a on the private route table.",
            "o_rt",
        ),
        "PrivateSubnetBRouteTableAssociation": (
            "Puts private subnet b on the private route table.",
            "o_rt",
        ),
        "S3Endpoint": (
            "S3 gateway endpoint: ingestion files and image layers without NAT traffic.",
            "i_vpce",
        ),
        "NatEip": (
            "Fixed Elastic IP that the scheduler function gives the NAT gateway every morning.",
            "o_nat",
        ),
        "AlbSecurityGroup": (
            "Load balancer group: 443 and 80 from the internet, 443 out for the token keys.",
            "q_alb",
        ),
        "SvcSecurityGroup": (
            "Services group: task port from the load balancer, 443 out, database (and cache) port.",
            "q_add",
        ),
        "JobSecurityGroup": (
            "Jobs group (ingest, migrate, rotation): no ingress, 443 out and the database port.",
            "i_task",
        ),
        "DbSecurityGroup": (
            "Database group: 5432 only from the services and jobs groups; one loopback egress rule that allows nothing.",
            "q_db",
        ),
        "AlbToSvcEgress": ("Load balancer to the services on the task port.", "q_alb"),
        "SvcFromAlbIngress": (
            "Services accept the task port from the load balancer only.",
            "q_add",
        ),
        "SvcToDbEgress": ("Services to the database port.", "q_db"),
        "JobToDbEgress": ("Jobs to the database port.", "i_task"),
        "DbFromSvcIngress": ("Database accepts 5432 from the services.", "q_db"),
        "DbFromJobIngress": ("Database accepts 5432 from the jobs.", "q_db"),
        "FlowLogGroup": ("prod only: log group of the VPC flow log.", "zone:vpc"),
        "FlowLogRole": (
            "prod only: role that lets VPC Flow Logs write to its log group.",
            "zone:vpc",
        ),
        "FlowLogRolePolicy": (
            "prod only: policy of the flow log role (its log group only).",
            "zone:vpc",
        ),
        "FlowLog": ("prod only: flow log of all VPC traffic.", "zone:vpc"),
    },
    "scheduler": {
        "FunctionLogGroup": (
            "Log group of the scheduler function, with retention and the key.",
            "o_fn",
        ),
        "FunctionRole": ("Role of the scheduler function.", "o_fn"),
        "FunctionRolePolicy": (
            "Policy of the function: create the NAT gateway in its subnet, delete only the tagged one, manage the private default route, write its logs.",
            "o_fn",
        ),
        "NatSchedulerFunction": (
            "The scheduler function (Python 3.14, outside the VPC): NAT gateway and private default route on or off.",
            "o_fn",
        ),
        "SchedulerRole": ("Role that EventBridge Scheduler assumes to call the function.", "o_sch"),
        "SchedulerRolePolicy": (
            "Policy of the schedules role: invoke only the scheduler function.",
            "o_sch",
        ),
        "OffSchedule": ("22:00 America/Panama: action off, 2 retries.", "o_sch"),
        "OnSchedule": ("08:00 America/Panama: action on, 2 retries.", "o_sch"),
        "ErrorsAlarm": (
            "Any error of the scheduler function: NAT and route may be inconsistent.",
            "o_alarm",
        ),
    },
    "registry": {
        f"Repository{s}": (
            f"Image repository of {s}: immutable tags, scan on push, keep the last 5, emptied on delete in dev."
            + (" Also holds the migration image." if s == "history" else ""),
            "g_ecr",
        )
        for s in ("add", "sub", "mul", "div", "history", "ingest")
    },
    "storage": {
        "IngestBucket": (
            "Ingestion bucket: incoming/, processed/, rejected/, reports/; KMS, versioning, EventBridge notifications, lifecycle per prefix.",
            "i_s3",
        ),
        "IngestBucketPolicy": ("Policy of the ingestion bucket: no access without TLS.", "i_s3"),
        "AlbLogBucket": (
            "Access log bucket of the load balancer (SSE-S3; 30 days in dev, 90 in prod).",
            "q_alb",
        ),
        "AlbLogBucketPolicy": (
            "Lets the load balancer log delivery write its prefix; no access without TLS.",
            "q_alb",
        ),
    },
    "database": {
        "SubnetGroup": ("Database subnet group over the two private subnets.", "q_db"),
        "ParameterGroup": ("PostgreSQL 17 parameters: rds.force_ssl=1.", "q_db"),
        "PostgresqlLogGroup": (
            "prod only: exported PostgreSQL log, with the key and retention.",
            "q_db",
        ),
        "UpgradeLogGroup": ("prod only: exported upgrade log, with the key and retention.", "q_db"),
        "DbInstanceProd": ("The database in prod: final snapshot on delete.", "q_db"),
        "DbInstanceDev": ("The database in dev: deleted without snapshot.", "q_db"),
        "MasterSecretRotation": (
            "Managed rotation of the master secret created by RDS, every 3 days.",
            "o_sm",
        ),
    },
    "rotation": {
        "AppSecret": (
            "Application secret: credential of the limited user, first password generated by Secrets Manager.",
            "q_sec",
        ),
        "AppSecretPolicy": ("Policy of the application secret: no access without TLS.", "q_sec"),
        "FunctionLogGroup": ("Log group of the rotation function.", "o_rot"),
        "FunctionRole": ("Role of the rotation function.", "o_rot"),
        "FunctionRolePolicy": (
            "Policy of the function: rotate the application secret, read the master secret, random password, network interfaces, its logs.",
            "o_rot",
        ),
        "RotationFunction": (
            "Rotation function (Python 3.14) in the private subnets with the jobs group: alternating users.",
            "o_rot",
        ),
        "SecretsManagerPermission": (
            "Lets Secrets Manager invoke the function for this secret only.",
            "o_rot",
        ),
        "AppSecretRotation": (
            "Rotation schedule of the application secret: every 3 days, window 09:00-17:00 Panama.",
            "o_sm",
        ),
        "ErrorsAlarm": ("Any error of the rotation function.", "o_alarm"),
        "RotationFailedRule": (
            "Failed rotation of the application or master secret to the alerts topic.",
            "o_rule",
        ),
    },
    "cluster": {
        "Cluster": ("The ECS cluster (Fargate only); Container Insights in prod.", "zone:ecs"),
        "MigrateLogGroup": ("Log group of the migrate task.", "g_mig"),
        "MigrateExecRole": (
            "Execution role of the migrate task: pull the image, write the logs.",
            "g_mig",
        ),
        "MigrateExecRolePolicy": ("Policy of the migrate execution role.", "g_mig"),
        "MigrateTaskRole": (
            "Role of the migration code: reads the master and the application secrets.",
            "g_mig",
        ),
        "MigrateTaskRolePolicy": (
            "Policy of the migrate task role, with the key through Secrets Manager.",
            "g_mig",
        ),
        "MigrateTaskDefinition": (
            "Migrate task definition: image migrate-<commit>, run once per release by the pipeline.",
            "g_mig",
        ),
        "MasterSecretPolicy": (
            "Policy of the RDS master secret: TLS only, reads only by the migrate task, the rotation function and administrators.",
            "g_sec",
        ),
    },
    "edge": {
        "LoadBalancer": (
            "The internet-facing load balancer, access logs on, invalid headers dropped.",
            "q_alb",
        ),
        "HttpsListener": (
            "HTTPS 443 listener: TLS 1.3 policy, certificate from SSM, JSON 404 by default.",
            "q_alb",
        ),
        "HttpListener": ("HTTP 80 listener: 301 to HTTPS.", "q_alb"),
        **{
            f"TargetGroup{s}": (
                f"Target group of {s}: HTTPS to the task IPs on 8443, health check /health.",
                "q_alb",
            )
            for s in SVCS
        },
        **{
            f"PreflightRule{s}": (
                f"OPTIONS on /api/v1/{s} and /api/ecs/v1/{s}: forward without a token.",
                "q_alb",
            )
            for s in SVCS
        },
        **{
            f"TokenRule{s}": (
                f"Any method on the {s} paths: jwt-validation of the Cognito ID token, then forward.",
                "q_alb",
            )
            for s in SVCS
        },
        "WafAssociation": ("prod only: associates the shared regional WAF web ACL.", "j_waf"),
        "DnsNameParameter": (
            "Publishes the load balancer DNS name for the weighted record.",
            "g_ssm",
        ),
        "HostedZoneIdParameter": (
            "Publishes the load balancer hosted zone id for the weighted record.",
            "g_ssm",
        ),
    },
    "cache": {
        "SubnetGroup": ("Cache subnet group over the private subnets.", "q_redis"),
        "CacheSecurityGroup": ("Cache group: 6379 only from the services group.", "q_redis"),
        "SvcToCacheEgress": (
            "Adds 6379 egress to the cache on the services group of the network stack.",
            "q_redis",
        ),
        "RedisCluster": (
            "Redis OSS 7.1, one cache.t4g.micro node, TLS in transit, encrypted at rest.",
            "q_redis",
        ),
    },
    "services": _services(),
    "ingestion": {
        "LogGroup": ("Log group of the ingest task.", "i_task"),
        "ExecRole": (
            "Execution role of the ingest task: pull the image, write the logs.",
            "i_task",
        ),
        "ExecRolePolicy": ("Policy of the ingest execution role.", "i_task"),
        "TaskRole": ("Role of the ingestion code.", "i_task"),
        "TaskRolePolicy": (
            "Policy of the ingest task role: read and delete incoming/, write results, application secret, key, alerts; no ListBucket.",
            "i_task",
        ),
        "TaskDefinition": (
            "Ingest task definition; the rule sets the bucket and key of each run.",
            "i_task",
        ),
        "EventsRole": (
            "Role of the ingest rule: run only the ingest task, pass its two roles.",
            "i_evb",
        ),
        "EventsRolePolicy": ("Policy of the ingest rule role.", "i_evb"),
        "IngestRule": ("Runs one ingest task for every CSV created under incoming/.", "i_evb"),
        "TaskFailedRule": (
            "Any task of the cluster that exits non-zero or never starts: message to the alerts topic.",
            "i_fail",
        ),
    },
    "alarms": {
        **_alarms(),
        "Alb5xxAlarm": (
            "The load balancer itself returned at least 5 responses 5XX in 5 minutes.",
            "f_a5",
        ),
        "Target5xxAlarm": ("The services returned more than 5 responses 5XX in 5 minutes.", "f_t5"),
        "DbFreeStorageAlarm": ("Database free storage under 2 GiB.", "f_dba"),
        "DbConnectionsAlarm": ("More than 60 database connections.", "f_dba"),
        "DbCpuAlarm": ("Database CPU above 80 percent for 15 minutes.", "f_dba"),
        "IngestFailedInvocationsAlarm": ("EventBridge could not start the ingest task.", "i_alarm"),
    },
}
