# ruff: noqa: E501 - page text: each sentence stays on one line so a change shows as one line in a diff
"""Stacks scenes and the "Stacks and resources" table.

build.py reads aws/cloudformation/templates/stacks.json (the roots with their nested stacks in
deploy order) and every template: each resource of a nested template must have exactly one entry in RESOURCES (its
plain purpose and the node where the page shows it). The links drawn between nested stacks are read from the root
templates (a nested stack parameter set from another nested stack output), not from this file. The nested stack
resources of the roots are described from UNITS.
"""

from typing import Any

# Nested stack (unit = logical id without "Stack", lower case) -> scene, (column, row) in its Stacks scene (build.py
# places the nodes below the VPC, 7 columns, 2 rows), and what it is for. The deploy order comes from stacks.json.
UNITS: dict[str, dict[str, Any]] = {
    "security": {
        "pos": (0, 0),
        "desc": "The environment key (KMS) with its alias, the alerts topic with its e-mail subscription, and the dead-letter queue with its alarm: every other stack encrypts with this key or alerts to this topic.",
    },
    "network": {
        "pos": (1, 0),
        "desc": "VPC, two public and two private subnets, routes, the S3 and DynamoDB gateway endpoints, the NAT Elastic IP and the four security groups (load balancer, services, jobs, database); flow logs in prod.",
    },
    "scheduler": {
        "pos": (2, 0),
        "desc": "SAM: the NAT scheduler function and the two schedules that create the NAT gateway at 08:00 and delete it at 22:00 Panama time (disabled in prod), with its error alarm.",
    },
    "registry": {
        "pos": (3, 0),
        "desc": "Seven ECR repositories: add, sub, mul, div, history, ingest and migrate.",
    },
    "storage": {
        "pos": (4, 0),
        "desc": "The ingestion bucket (one logical resource per environment type) and its policy: the only bucket of this repository.",
    },
    "database": {
        "pos": (1, 0),
        "desc": "PostgreSQL instance (one logical resource per environment type), its subnet and parameter groups, the engine log groups in prod, the rotation of the master secret and the three database alarms.",
    },
    "rotation": {
        "pos": (2, 0),
        "desc": "SAM: the application secret, the function that rotates it every 3 days, its alarm and the rotation failed rule.",
    },
    "cluster": {
        "pos": (1, 1),
        "desc": "The ECS cluster.",
    },
    "migration": {
        "pos": (3, 1),
        "desc": "The migrate task definition with its roles and log group, and the policy of the master secret.",
    },
    "cache": {
        "pos": (4, 0),
        "desc": "ElastiCache Redis for the calculation cache, with its subnet group, its security group and the services egress rule to it.",
    },
    "edge": {
        "pos": (1, 0),
        "desc": "Load balancer, HTTPS and HTTP listeners, five target groups, ten listener rules (preflight and token validation), the optional web ACL association and the two SSM parameters read by the shared DNS record.",
    },
    "services": {
        "pos": (2, 0),
        "desc": "The five HTTP services: per service a log group, execution and task roles, a task definition and an ECS service.",
    },
    "ingestion": {
        "pos": (3, 0),
        "desc": "The ingest task definition with its roles and log group, the rule that runs it for each CSV and the task failed rule.",
    },
    "alarms": {
        "pos": (4, 0),
        "desc": "20 CloudWatch alarms: CPU, memory and healthy hosts per service, load balancer and target 5XX, history table throttles (dev) and failed ingest invocations.",
    },
    "nightstop": {
        "pos": (4, 1),
        "desc": "Dev only: the schedules that set the five services to 0 tasks at night and back in the morning, their role and the alarm mute rule.",
    },
}

# Every root (history has no nested stack: its own resources are the nodes of its scene): position of the root node in its scene, tab, scene text and the steps (units in deploy order).
ROOTS: dict[str, dict[str, Any]] = {
    "history": {
        "pos": (0, 0),
        "tab": "10. History stack",
        "desc": "The first root stack of dev, absent in prod: the history table of the DynamoDB store, its key and alias. No nested stack; the resources stay when everything else is destroyed.",
        "root": "The first root stack of dev: table, key and alias, deployed in both data stores. No workflow deletes it, and its resources are retained if the stack is deleted. Its outputs (table name and ARN, key ARN) are passed to the app root.",
        "resources": {
            "HistoryKey": ((1, 0), "key"),
            "HistoryKeyAlias": ((2, 0), "alias"),
            "HistoryTable": ((3, 0), "table"),
        },
        "steps": [
            {
                "units": ["HistoryKey"],
                "title": "key first",
                "text": "The customer managed key of the table only, with yearly rotation.",
            },
            {"units": ["HistoryKeyAlias"], "title": "alias", "text": "The alias names the key."},
            {
                "units": ["HistoryTable"],
                "title": "table last",
                "text": "The table is created last: its deletion protection would block the rollback of a creation that failed after it.",
            },
            {
                "units": "all",
                "title": "The whole history root",
                "text": "stk-useast2-oecalc-ecs-history-<env>, dev only. The deploy stops if the Terraform path owns the table; moving it between tools is a manual procedure.",
            },
        ],
    },
    "foundation": {
        "pos": (0, 1),
        "tab": "11. Foundation stacks",
        "desc": "The foundation root stack (second in dev, first in prod) and its six nested stacks, in deploy order. The dashed lines are the nested stack outputs that the root passes as parameters to a later nested stack; the table below lists every resource.",
        "root": "The foundation root stack: six nested stacks in deploy order. Its outputs (network, key, topic, queue, repositories, bucket, cluster) are read by the deploy script, masked and passed to the app root as typed parameters. Stack policy and termination protection in prod.",
        "steps": [
            {
                "units": ["security"],
                "title": "security first",
                "text": "The environment key, the alerts topic and the dead-letter queue. Every other stack encrypts with the key or alerts to the topic.",
            },
            {
                "units": ["network"],
                "title": "network",
                "text": "VPC, subnets, routes, the S3 and DynamoDB endpoints, the NAT Elastic IP and the security groups. The NAT gateway itself is in no stack.",
            },
            {
                "units": ["scheduler", "registry", "storage"],
                "title": "scheduler, registry, storage",
                "text": "The NAT scheduler (SAM), the seven image repositories and the ingestion bucket. They need only the key and the network.",
            },
            {
                "units": ["cluster"],
                "title": "cluster",
                "text": "The ECS cluster that the services and the one-off tasks run in.",
            },
            {
                "units": "all",
                "title": "The whole foundation",
                "text": "One root stack, stk-useast2-oecalc-ecs-foundation-<env>, with six nested stacks named by CloudFormation after the root. Then the deploy script locks the default security group, turns the NAT on and pushes the images: none of that is a stack.",
            },
        ],
    },
    "postgres": {
        "pos": (1, 1),
        "tab": "12. Postgres stacks",
        "desc": "The root stack of PostgreSQL and Redis, absent with DATA_STORE=dynamodb, deployed after the foundation, and its four nested stacks. Its parameters are the masked outputs of the foundation root; the dashed lines are the nested stack outputs passed inside the root.",
        "root": "The root stack of the postgres data store: database, rotation, migration and cache. Its outputs (database, secret, cache, migrate task definition) are read by the deploy script. Stack policy and termination protection in prod.",
        "input": "The masked outputs of the foundation root, read by aws/scripts/cfn_deploy.py and passed as typed parameters (no exports, no ImportValue).",
        "steps": [
            {
                "units": ["database"],
                "title": "database first",
                "text": "The database stack gives the endpoint and the master secret, and holds the three database alarms.",
            },
            {
                "units": ["rotation"],
                "title": "rotation",
                "text": "The application secret and its rotation function.",
            },
            {
                "units": ["migration", "cache"],
                "title": "migration and cache",
                "text": "The migrate task definition, which needs the repository, the database and both secrets; then the Redis cache.",
            },
            {
                "units": "all",
                "title": "The whole postgres root",
                "text": "One root stack, stk-useast2-oecalc-ecs-postgres-<env>, with four nested stacks. Then the deploy script runs the migrate task.",
            },
        ],
    },
    "app": {
        "pos": (1, 1),
        "tab": "13. App stacks",
        "desc": "The last root stack, deployed after the migration, and its five nested stacks (night stop in dev only). Its parameters are the masked outputs of the other roots; the dashed lines are the nested stack outputs passed inside the root.",
        "root": "The last root stack: edge, services, ingestion, alarms and, in dev, night stop. Its parameters are the foundation outputs, those of the chosen store (postgres or history), the image tag of the release and the Cognito values of the GitHub environment. Output: the load balancer DNS name, read by the smoke test.",
        "input_sub": "other roots",
        "input": "The masked outputs of the foundation, postgres and history roots, read by aws/scripts/cfn_deploy.py and passed as typed parameters (no exports, no ImportValue).",
        "steps": [
            {
                "units": ["edge"],
                "title": "edge first",
                "text": "The load balancer, its listeners and rules, the five target groups and the two SSM parameters of the shared DNS record.",
            },
            {
                "units": ["services"],
                "title": "services",
                "text": "The five services: subnets and groups, repositories, key, topic and cluster come from the foundation; database, secret and cache from the postgres root (or the table from the history root with dynamodb); the target groups from edge.",
            },
            {
                "units": ["ingestion"],
                "title": "ingestion",
                "text": "The ingest task definition and the two EventBridge rules; it needs only values of the other roots.",
            },
            {
                "units": ["alarms"],
                "title": "alarms",
                "text": "The alarms name the services, the target groups, the load balancer and the ingest rule, so they come last.",
            },
            {
                "units": ["nightstop"],
                "title": "night stop last (dev)",
                "text": "The schedules name the services and the mute rule names the alarms, so this stack comes after both.",
            },
            {
                "units": "all",
                "title": "The whole app",
                "text": "One root stack, stk-useast2-oecalc-ecs-app-<env>, with five nested stacks in dev and four in prod. Destroy DEV deletes this root first, then the postgres root, then the foundation root. List one with aws cloudformation list-stack-resources --stack-name <name>; the table below lists every resource.",
            },
        ],
    },
}

SVCS = ("Add", "Sub", "Mul", "Div", "History")
SVC_NODE = {"Add": "q_add", "Sub": "q_sub", "Mul": "q_mul", "Div": "q_div", "History": "q_hist"}


def _low(s: str) -> str:
    return s.lower()


def _services() -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for s in SVCS:
        n, low = SVC_NODE[s], _low(s)
        out[f"LogGroup{s}"] = (
            f"Log group of the {low} service: JSON logs, 14 days in dev and 90 in prod.",
            n,
        )
        out[f"ExecRole{s}"] = (
            f"Execution role of the {low} task (inline policy): pull from its own repository, write its own log group.",
            n,
        )
        out[f"TaskRole{s}"] = (
            f"Role of the {low} code at run time (inline policy): read the application secret (postgres) or one history table action (dynamodb), publish alerts, keys only through their services.",
            n,
        )
        out[f"TaskDefinition{s}"] = (
            f"Task definition of {low}: arm64, 0.25 vCPU, 0.5 GB, read-only root, image tag of the release, port 8443; topic and the settings of the data store (database, cache and secret ARN, or the table name) as environment variables.",
            n,
        )
        out[f"Service{s}"] = (
            f"ECS service of {low}: one Fargate task in the private subnets behind its target group, circuit breaker with rollback.",
            n,
        )
    return out


def _alarms() -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for s in SVCS:
        low = _low(s)
        out[f"ServiceCpuAlarm{s}"] = (
            f"CPU of the {low} service above 80 percent for 15 minutes.",
            "h_hh",
        )
        out[f"ServiceMemoryAlarm{s}"] = (
            f"Memory of the {low} service above 80 percent for 15 minutes.",
            "h_hh",
        )
        out[f"HealthyHostsAlarm{s}"] = (
            f"The {low} target group has no healthy target for 3 minutes (missing data counts as breaching).",
            "h_hh",
        )
    return out


def _night_stop() -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {
        "ScheduleRole": (
            "Role of the night schedules (inline policy): set the desired count of the five services, send failures to the dead-letter queue.",
            "",
        ),
        "NightMuteRule": (
            "Silences the alarm actions of the healthy hosts and load balancer 5XX alarms while the services are stopped.",
            "",
        ),
    }
    for s in SVCS:
        low = _low(s)
        out[f"StopSchedule{s}"] = (f"Sets the {low} service to 0 tasks at night.", "")
        out[f"StartSchedule{s}"] = (f"Starts the {low} service again in the morning.", "")
    return out


def _edge() -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for s in SVCS:
        low = _low(s)
        out[f"TargetGroup{s}"] = (
            f"Target group of {low}: HTTPS to the task IPs on 8443, health check /health every 15 s.",
            "q_alb",
        )
        out[f"PreflightRule{s}"] = (
            f"OPTIONS on /api/v1/{low} and /api/ecs/v1/{low}: forward without a token.",
            "q_alb",
        )
        out[f"TokenRule{s}"] = (
            f"Any method on the {low} paths: jwt-validation of the Cognito ID token (issuer, aud, token_use id), then forward.",
            "q_alb",
        )
    return out


# Every resource of every nested template: (plain purpose, node id where the page shows it, or "" when it is not
# drawn). A row may say "zone:<zone id>" instead of a node. build.py adds "dev only" or "prod only" from the
# Condition of the resource.
RESOURCES: dict[str, dict[str, tuple[str, str]]] = {
    "security": {
        "KeyDev": (
            "Customer managed key of the environment, yearly rotation, 7-day deletion window: RDS, both secrets, the bucket, ECR, SNS and SQS.",
            "",
        ),
        "KeyAliasDev": ("Alias alias/kms-useast2-oecalc-ecs-data-<env> of the key.", ""),
        "KeyProd": (
            "The same key in prod, kept on stack deletion (Retain), 30-day deletion window.",
            "",
        ),
        "KeyAliasProd": ("The alias of the prod key, kept on stack deletion.", ""),
        "AlertsTopic": (
            "Alerts topic, encrypted with the key: alarms, rule events and the error reports of the tasks.",
            "i_sns",
        ),
        "AlertsTopicPolicy": (
            "Topic policy: CloudWatch alarms and EventBridge rules of the account may publish; no access without TLS.",
            "i_sns",
        ),
        "AlertsEmailSubscription": (
            "E-mail subscription of the support mailbox (NoEcho parameter, only when the secret is set); the owner confirms it once.",
            "i_mail",
        ),
        "DeadLetterQueue": (
            "Dead-letter queue (KMS, 14 days): events the ingest and task failed rules could not deliver, failed NAT schedules and failed asynchronous scheduler invocations.",
            "i_dlq",
        ),
        "DeadLetterQueuePolicy": (
            "Queue policy: the rules and schedules of the account may send; no access without TLS.",
            "i_dlq",
        ),
        "DeadLetterQueueAlarm": (
            "A message reached the dead-letter queue: notifies the alerts topic.",
            "i_dlq",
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
        "DynamoDbEndpoint": (
            "DynamoDB gateway endpoint on the private route table: history table traffic without the NAT gateway.",
            "",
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
            "Services group: task port from the load balancer, 443 out, database and cache ports.",
            "q_add",
        ),
        "JobSecurityGroup": (
            "Jobs group (ingest, migrate, rotation function): no ingress, 443 out and the database port.",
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
        "FlowLogGroup": ("Log group of the VPC flow log.", "zone:vpc"),
        "FlowLogRole": (
            "Role that lets VPC Flow Logs write to its log group (inline policy).",
            "zone:vpc",
        ),
        "FlowLog": ("Flow log of all VPC traffic.", "zone:vpc"),
    },
    "scheduler": {
        "FunctionLogGroup": ("Log group of the scheduler function.", "o_fn"),
        "FunctionRole": (
            "Role of the scheduler function (inline policy): create the NAT gateway in its subnet with its Elastic IP and tags, delete only the tagged one, manage the private default route, the dead-letter queue, its logs.",
            "o_fn",
        ),
        "NatSchedulerFunction": (
            "The scheduler function (Python 3.14, arm64, outside the VPC): NAT gateway and private default route on or off; failed asynchronous invocations go to the dead-letter queue.",
            "o_fn",
        ),
        "SchedulerRole": (
            "Role that EventBridge Scheduler assumes: invoke only the scheduler function, send failures to the dead-letter queue.",
            "o_sch",
        ),
        "OffSchedule": (
            "22:00 America/Panama: action off, 2 retries, then the dead-letter queue. Disabled in prod.",
            "o_sch",
        ),
        "OnSchedule": (
            "08:00 America/Panama: action on, 2 retries, then the dead-letter queue. Disabled in prod.",
            "o_sch",
        ),
        "ErrorsAlarm": (
            "Any error of the scheduler function: NAT and route may be inconsistent.",
            "o_alarm",
        ),
    },
    "registry": {
        f"Repository{s}": (
            f"Image repository of {s.lower()}: KMS, immutable tags, scan on push, keep the newest images, emptied on delete in dev.",
            "g_ecr",
        )
        for s in ("Add", "Sub", "Mul", "Div", "History", "Ingest", "Migrate")
    },
    "storage": {
        "IngestBucketDev": (
            "Ingestion bucket: incoming/, processed/, rejected/, reports/; KMS with bucket key, versioning, EventBridge notifications, lifecycle per prefix. Deleted with the stack (Destroy DEV empties it first).",
            "i_s3",
        ),
        "IngestBucketProd": (
            "The same bucket in prod, kept on stack deletion (Retain).",
            "i_s3",
        ),
        "IngestBucketPolicy": (
            "Policy of the ingestion bucket: no access without TLS.",
            "i_s3",
        ),
    },
    "database": {
        "SubnetGroup": ("Database subnet group over the two private subnets.", "q_db"),
        "ParameterGroup": ("PostgreSQL 17 parameters: rds.force_ssl=1.", "q_db"),
        "PostgresqlLogGroup": ("Exported PostgreSQL log.", "q_db"),
        "UpgradeLogGroup": ("Exported upgrade log.", "q_db"),
        "DbInstanceDev": ("The database in dev: deleted without snapshot.", "q_db"),
        "DbInstanceProd": (
            "The database in prod: deletion protection, snapshot on delete or replacement.",
            "q_db",
        ),
        "MasterSecretRotation": (
            "Managed rotation of the master secret created by RDS, every 3 days.",
            "o_sm",
        ),
        "DbFreeStorageAlarm": ("Database free storage under 2 GiB.", "f_dba"),
        "DbConnectionsAlarm": ("More than 60 database connections.", "f_dba"),
        "DbCpuAlarm": ("Database CPU above 80 percent for 15 minutes.", "f_dba"),
    },
    "rotation": {
        "AppSecretDev": (
            "Application secret (KMS): credential of the limited database user, first password generated by Secrets Manager.",
            "q_sec",
        ),
        "AppSecretProd": (
            "The same secret in prod, kept on stack deletion (Retain).",
            "q_sec",
        ),
        "AppSecretPolicy": (
            "Policy of the application secret: no access without TLS.",
            "q_sec",
        ),
        "FunctionLogGroup": ("Log group of the rotation function.", "o_rot"),
        "FunctionRole": (
            "Role of the rotation function (inline policy): rotate the application secret, read the master secret, random password, network interfaces, its logs.",
            "o_rot",
        ),
        "RotationFunction": (
            "Rotation function (Python 3.14, arm64) in the private subnets with the jobs group: alternating users.",
            "o_rot",
        ),
        "SecretsManagerPermission": (
            "Lets Secrets Manager invoke the function.",
            "o_rot",
        ),
        "AppSecretRotation": (
            "Rotation schedule of the application secret: days 1, 4, 7 ... of the month, window 14:00 UTC for 8 hours.",
            "o_sm",
        ),
        "ErrorsAlarm": ("Any error of the rotation function.", "o_alarm"),
        "RotationFailedRule": (
            "Failed rotation of the application or master secret to the alerts topic.",
            "o_rule",
        ),
    },
    "cluster": {
        "Cluster": ("The ECS cluster (Fargate); Container Insights in prod.", "zone:ecs"),
    },
    "migration": {
        "MigrateLogGroup": ("Log group of the migrate task.", "g_mig"),
        "MigrateExecRole": (
            "Execution role of the migrate task (inline policy): pull the migration image, write the logs.",
            "g_mig",
        ),
        "MigrateTaskRole": (
            "Role of the migration code (inline policy): read the master and the application secrets, the key through Secrets Manager.",
            "g_mig",
        ),
        "MigrateTaskDefinition": (
            "Migrate task definition: image migrate-<content hash> from the migrate repository, run once per release by the deploy script.",
            "g_mig",
        ),
        "MasterSecretPolicy": (
            "Policy of the RDS master secret: TLS only; reads denied except to the migrate task, the rotation function and AWS services.",
            "g_sec",
        ),
    },
    "cache": {
        "SubnetGroup": ("Cache subnet group over the private subnets.", "q_redis"),
        "CacheSecurityGroup": ("Cache group: 6379 only from the services group.", "q_redis"),
        "SvcToCacheEgress": (
            "Adds 6379 egress to the cache on the services group of the network stack.",
            "q_redis",
        ),
        "ReplicationGroup": (
            "Redis OSS 7.1, one cache.t4g.micro node, TLS in transit, encrypted at rest.",
            "q_redis",
        ),
    },
    "edge": {
        "LoadBalancer": (
            "The internet-facing load balancer in the public subnets, invalid headers dropped, strictest desync mitigation; access logs to the log bucket of the account add-ons.",
            "q_alb",
        ),
        "HttpsListener": (
            "HTTPS 443 listener: TLS 1.3 policy, certificate named by SSM, JSON 404 by default.",
            "q_alb",
        ),
        "HttpListener": ("HTTP 80 listener: 301 to HTTPS.", "q_alb"),
        **_edge(),
        "WebAclAssociation": (
            "Associates a regional web ACL of the account add-ons when its ARN is given (none exists today).",
            "j_waf",
        ),
        "DnsNameParameter": (
            "Publishes the load balancer DNS name for the shared weighted record.",
            "g_ssm",
        ),
        "HostedZoneIdParameter": (
            "Publishes the load balancer hosted zone id for the shared weighted record.",
            "g_ssm",
        ),
    },
    "services": _services(),
    "ingestion": {
        "LogGroup": ("Log group of the ingest task.", "i_task"),
        "ExecRole": (
            "Execution role of the ingest task (inline policy): pull the image, write the logs.",
            "i_task",
        ),
        "TaskRole": (
            "Role of the ingestion code (inline policy): read and delete incoming/, write the result prefixes, application secret, key, alerts.",
            "i_task",
        ),
        "TaskDefinition": (
            "Ingest task definition; the rule sets the bucket and key of each run.",
            "i_task",
        ),
        "EventsRole": (
            "Role of the ingest rule: run only the ingest task in this cluster, pass its two roles, tag the task, send to the dead-letter queue.",
            "i_evb",
        ),
        "IngestRule": (
            "Runs one ingest task for every CSV created under incoming/ (3 retries within 1 hour, then the dead-letter queue).",
            "i_evb",
        ),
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
        "HistoryReadThrottlesAlarm": ("Read requests of the history table were throttled.", ""),
        "HistoryWriteThrottlesAlarm": ("Write requests of the history table were throttled.", ""),
        "IngestFailedInvocationsAlarm": ("EventBridge could not start the ingest task.", "i_alarm"),
    },
    "history": {
        "HistoryKey": (
            "Customer managed key of the history table, usable through DynamoDB only; retained.",
            "",
        ),
        "HistoryKeyAlias": ("Alias of the history key; retained.", ""),
        "HistoryTable": (
            "History table of the DynamoDB store: on demand, point-in-time recovery, deletion protection; retained.",
            "",
        ),
    },
    "nightstop": _night_stop(),
}
