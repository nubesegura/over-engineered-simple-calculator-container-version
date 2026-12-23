# Architecture

Diagrams: [layers](architect_layers.png) (logical layers) and [components](architect_components.png) (AWS components); interactive pages: [architecture scenarios](architecture-scenarios.html), [workflows animation](workflows-flow-animation.html), [security groups](security-groups-flow.html) and [HTTP status codes](http-status-codes-flow-animation.html).

Status: the inventory below is the as-built CloudFormation definition, whose `dev` deployment (2026-12-17) was destroyed on 2026-12-21; `dev` now runs these units deployed with Terraform: network, security, nat-scheduler, storage, database, cache and db-rotation. The registry, cluster, edge, services, ingestion and alarms units are written in Terraform too. `prod` was never deployed, so the `prod` columns come from the templates and parameter file, not from a running environment.

## Contracts with the other repositories

| Contract | Value | Owner |
|---|---|---|
| Backend name | `ecs`; API prefixes `/api/v1` (shared) and `/api/ecs/v1` (own) | this repository |
| Load balancer target | SSM `/oecalc/<env>/api-backends/ecs/dns-name` and `/oecalc/<env>/api-backends/ecs/hosted-zone-id` | published here, read by shared-resources |
| API certificate | SSM `/oecalc/<env>/api-certificate-arn` (a certificate in `ISSUED` state is checked before every deploy) | shared-resources, read here |
| API host name and traffic weight | variable `API_WEIGHT_ECS` (and the weights of the other backends) | shared-resources |
| DNS records (weighted aliases) | built from the two SSM names above | DNS repository |
| Cognito user pool and app client | `COGNITO_USER_POOL_ID`, `COGNITO_APP_CLIENT_ID` (environment variables of the deploy workflow) | web page project |
| Artifacts bucket, permissions boundary, deploy role, OIDC provider, regional web ACL | account baseline and add-ons | account owners |

See [ADR 0006](adr/0006-route-53-weights-owned-by-shared-resources.md).

## Resource inventory

Naming convention: `<acronym>-useast2-oecalc-ecs[-<descriptor>]-<env>` (log groups use `lg`; Lambda log groups keep `/aws/lambda/<function>`), where `useast2` is the Region without dashes, `oecalc` the context, `ecs` the backend segment and `<env>` is `dev` or `prod`. The SSM contract names keep their fixed form. Account-dependent values use placeholders (`<account-id>`). Every stack and taggable resource carries the five mandatory tags (`team-owner`, `project-name`, `app-name`, `repo-name`, `env-type`) from `aws/cloudformation/parameters/<env>-us-east-2.json`. Every IAM role carries the baseline permissions boundary `iamp-useast2-baseline-boundary-org` (parameter `PermissionsBoundaryName`).

### Root stacks

| Root stack | Nested stacks (deploy order) | Deployed |
|---|---|---|
| `stk-useast2-oecalc-ecs-foundation-<env>` | `SecurityStack`, `NetworkStack`, `SchedulerStack` (SAM), `RegistryStack`, `StorageStack`, `DatabaseStack`, `RotationStack` (SAM), `ClusterStack`, `CacheStack` | First; changes rarely |
| `stk-useast2-oecalc-ecs-app-<env>` | `EdgeStack`, `ServicesStack`, `IngestionStack`, `AlarmsStack` | After the images are pushed and the migration task succeeded |

Templates: `aws/cloudformation/templates/` (environment-agnostic, no `Fn::ForEach`); values per environment only in `aws/cloudformation/parameters/<env>-us-east-2.json`; stack registry `aws/cloudformation/templates/stacks.json`. Nested templates and Lambda code are packaged by `sam package` to the account artifacts bucket (name read from SSM `/addons/org/sam-artifacts/bucket-name`), prefix `over-engineered-simple-calculator-container-version/<env>/`.

### Foundation root

| Nested stack | Resource (logical id) | CloudFormation type | Name (pattern) | Purpose | dev vs prod |
|---|---|---|---|---|---|
| security | `Key`, `KeyAlias` | `AWS::KMS::Key`, `AWS::KMS::Alias` | `alias/kms-useast2-oecalc-ecs-data-<env>` | Customer managed key for RDS, secrets, ingestion bucket, ECR, SNS and SQS; annual rotation; key policy allows CloudWatch alarms and EventBridge to use it for the topic and the queue | deletion window 7 d dev, 30 d prod; retained on stack deletion in prod |
| security | `AlertsTopic`, `AlertsTopicPolicy`, `AlertsEmailSubscription` | `AWS::SNS::Topic`, `AWS::SNS::TopicPolicy`, `AWS::SNS::Subscription` | `sns-useast2-oecalc-ecs-alerts-<env>` | Alarm and error notifications by e-mail (address from a deploy-time secret); TLS required | dev, prod |
| security | `DeadLetterQueue`, `DeadLetterQueuePolicy`, `DeadLetterQueueAlarm` | `AWS::SQS::Queue`, `AWS::SQS::QueuePolicy`, `AWS::CloudWatch::Alarm` | `sqs-useast2-oecalc-ecs-dlq-<env>`, `alrm-useast2-oecalc-ecs-dlq-not-empty-<env>` | Undeliverable events of the ingest rule and the NAT schedules | dev, prod |
| network | `Vpc` | `AWS::EC2::VPC` | `vpc-useast2-oecalc-ecs-<env>` | `10.20.0.0/16` dev, `10.21.0.0/16` prod; DNS support and hostnames on | dev, prod |
| network | `PublicSubnetA`, `PublicSubnetB`, `PrivateSubnetA`, `PrivateSubnetB` | `AWS::EC2::Subnet` | `snet-useast2-oecalc-ecs-{public,private}-{a,b}-<env>` | Load balancer nodes and NAT (public); tasks, database, cache, rotation function (private); no public IP on launch | dev, prod |
| network | `InternetGateway`, `InternetGatewayAttachment` | `AWS::EC2::InternetGateway`, `AWS::EC2::VPCGatewayAttachment` | `igw-useast2-oecalc-ecs-<env>` | Internet access of the public subnets | dev, prod |
| network | `PublicRouteTable`, `PrivateRouteTable` (+ routes and 4 associations) | `AWS::EC2::RouteTable`, `AWS::EC2::Route`, `AWS::EC2::SubnetRouteTableAssociation` | `rtb-useast2-oecalc-ecs-{public,private}-<env>` | Routing; the private default route is managed by the NAT scheduler | dev, prod |
| network | `S3Endpoint` | `AWS::EC2::VPCEndpoint` (gateway) | `vpce-useast2-oecalc-ecs-s3-<env>` | S3 traffic and ECR image layers without the NAT | dev, prod |
| network | `NatEip` | `AWS::EC2::EIP` | `eip-useast2-oecalc-ecs-nat-<env>` | Stable address of the scheduled NAT gateway | dev, prod |
| network | `AlbSecurityGroup`, `SvcSecurityGroup`, `JobSecurityGroup`, `DbSecurityGroup` (+ ingress and egress rules by reference) | `AWS::EC2::SecurityGroup`, `SecurityGroupIngress`, `SecurityGroupEgress` | `sgp-useast2-oecalc-ecs-{alb,svc,job,db}-<env>` | Load balancer 443/80 in, task port and JWKS 443 out; services and jobs 443 and 5432 out (services also 6379 to the cache group, rule `SvcToCacheEgress` in the cache stack); database 5432 from services and jobs only | dev, prod |
| network | `FlowLog`, `FlowLogGroup`, `FlowLogRole` | `AWS::EC2::FlowLog`, `AWS::Logs::LogGroup`, `AWS::IAM::Role` | `flog-useast2-oecalc-ecs-prod`, `lg-useast2-oecalc-ecs-vpc-flow-prod`, `iamr-useast2-oecalc-ecs-flowlog-prod` | VPC flow logs | prod only |
| scheduler | `NatSchedulerFunction`, `FunctionRole`, `FunctionLogGroup` | `AWS::Serverless::Function` (python3.14, arm64), `AWS::IAM::Role`, `AWS::Logs::LogGroup` | `fnc-useast2-oecalc-ecs-nat-scheduler-<env>`, `iamr-useast2-oecalc-ecs-nat-scheduler-fnc-<env>`, `/aws/lambda/fnc-useast2-oecalc-ecs-nat-scheduler-<env>` | Creates (with the five mandatory tags) and deletes the NAT gateway `nat-useast2-oecalc-ecs-<env>`, created outside CloudFormation, and the private default route; failed asynchronous invocations go to the DLQ | dev, prod |
| scheduler | `OffSchedule`, `OnSchedule`, `SchedulerRole`, `ErrorsAlarm` | `AWS::Scheduler::Schedule`, `AWS::IAM::Role`, `AWS::CloudWatch::Alarm` | `evs-useast2-oecalc-ecs-nat-{off,on}-<env>`, `iamr-useast2-oecalc-ecs-nat-schedules-<env>`, `alrm-useast2-oecalc-ecs-nat-scheduler-errors-<env>` | NAT off 22:00 and on 08:00 (America/Panama), retry and DLQ; parameter `NatScheduleEnabled` | enabled in dev; disabled in prod, where the NAT stays on |
| registry | 7 repositories | `AWS::ECR::Repository` | `ecr-useast2-oecalc-ecs-{add,sub,mul,div,history,ingest,migrate}-<env>` | Images; immutable tags, scan on push, customer managed key, lifecycle (5 images, migrate 3) | emptied on delete in dev only |
| storage | `IngestBucket`, `IngestBucketPolicy` | `AWS::S3::Bucket`, `AWS::S3::BucketPolicy` | `bckt-useast2-oecalc-ecs-ingest-<account-id>-<env>` | CSV input (`incoming/`, `processed/`, `rejected/`, `reports/`); the only bucket of this repository; SSE-KMS with Bucket Key, versioning, Block Public Access, TLS only, Macie service-linked role allowed, EventBridge notifications | lifecycle 30 d dev, 90-180 d prod; retained on stack deletion in prod |
| database | `SubnetGroup`, `ParameterGroup` | `AWS::RDS::DBSubnetGroup`, `AWS::RDS::DBParameterGroup` | `dbsg-useast2-oecalc-ecs-<env>`, `dbpg-useast2-oecalc-ecs-<env>` | Private subnets; `rds.force_ssl=1` (family postgres17) | dev, prod |
| database | `DbInstanceDev` / `DbInstanceProd` (one per environment by condition) | `AWS::RDS::DBInstance` | `rds-useast2-oecalc-ecs-<env>` | PostgreSQL 17, `db.t4g.micro`, Single-AZ, gp3 20 GB, encrypted, master password managed by RDS in Secrets Manager | backups 1 d dev / 15 d prod; deletion protection, final snapshot and log exports in prod |
| database | `PostgresqlLogGroup`, `UpgradeLogGroup`, `MasterSecretRotation` | `AWS::Logs::LogGroup`, `AWS::SecretsManager::RotationSchedule` | `/aws/rds/instance/rds-useast2-oecalc-ecs-prod/{postgresql,upgrade}` | Engine logs (prod); master secret rotation every 3 days | log groups prod only |
| rotation | `AppSecret`, `AppSecretPolicy`, `AppSecretRotation` | `AWS::SecretsManager::Secret`, `ResourcePolicy`, `RotationSchedule` | `sm-useast2-oecalc-ecs-app-<env>` | Limited application user credentials (first password set by the migration task), alternating users, every 3 days, no immediate rotation on create | dev, prod; retained on stack deletion in prod |
| rotation | `RotationFunction`, `FunctionRole`, `FunctionLogGroup`, `SecretsManagerPermission`, `ErrorsAlarm`, `RotationFailedRule` | `AWS::Serverless::Function` (python3.14, arm64, private subnets), `AWS::IAM::Role`, `AWS::Logs::LogGroup`, `AWS::Lambda::Permission`, `AWS::CloudWatch::Alarm`, `AWS::Events::Rule` | `fnc-useast2-oecalc-ecs-db-rotation-<env>`, `iamr-useast2-oecalc-ecs-db-rotation-fnc-<env>`, `alrm-useast2-oecalc-ecs-db-rotation-errors-<env>`, `evr-useast2-oecalc-ecs-db-rotation-failed-<env>` | Rotation of the application secret; runs in the private subnets with the jobs security group | dev, prod |
| cluster | `Cluster` | `AWS::ECS::Cluster` | `ecsc-useast2-oecalc-ecs-<env>` | Fargate cluster | Container Insights prod only |
| cluster | `MigrateTaskDefinition`, `MigrateExecRole`, `MigrateTaskRole`, `MigrateLogGroup`, `MasterSecretPolicy` | `AWS::ECS::TaskDefinition`, `AWS::IAM::Role` (2), `AWS::Logs::LogGroup`, `AWS::SecretsManager::ResourcePolicy` | `ecst-useast2-oecalc-ecs-migrate-<env>`, `iamr-useast2-oecalc-ecs-migrate-{exec,task}-<env>`, `lg-useast2-oecalc-ecs-migrate-<env>` | One-off schema migration run by the deploy flow before the app stack (reads the master and application secrets); image tag `migrate-<content hash>` | dev, prod |
| cache | `SubnetGroup`, `CacheSecurityGroup`, `SvcToCacheEgress`, `ReplicationGroup` | `AWS::ElastiCache::SubnetGroup`, `AWS::EC2::SecurityGroup`, `SecurityGroupEgress`, `AWS::ElastiCache::ReplicationGroup` | `csng-useast2-oecalc-ecs-<env>`, `sgp-useast2-oecalc-ecs-cache-<env>`, `ecc-useast2-oecalc-ecs-<env>` | Read cache of calculation results (derived data only); Redis OSS, one `cache.t4g.micro` node, no automatic failover, encryption at rest and in transit; 6379 from the services group only | dev, prod |

### App root

| Nested stack | Resource (logical id) | CloudFormation type | Name (pattern) | Purpose | dev vs prod |
|---|---|---|---|---|---|
| edge | `LoadBalancer` | `AWS::ElasticLoadBalancingV2::LoadBalancer` | `alb-useast2-oecalc-ecs-api-<env>` | Internet-facing, IPv4, invalid headers dropped; access logs to the account log bucket when the parameter `AlbAccessLogsBucketSsmName` names its SSM parameter (prefix `<repository>/<env>`) | deletion protection prod only |
| edge | `HttpsListener`, `HttpListener` | `AWS::ElasticLoadBalancingV2::Listener` | - | 443 with `ELBSecurityPolicy-TLS13-1-2-2021-06` and the certificate from `/oecalc/<env>/api-certificate-arn`, default 404; 80 redirects with 301 | dev, prod |
| edge | 5 target groups | `AWS::ElasticLoadBalancingV2::TargetGroup` | `tg-useast2-oecalc-ecs-{add,sub,mul,div,hist}-<env>` | HTTPS to the tasks, HTTPS health checks | dev, prod |
| edge | 10 listener rules (`PreflightRule<Svc>`, `TokenRule<Svc>`) | `AWS::ElasticLoadBalancingV2::ListenerRule` | - | OPTIONS forwarded without a token; every other method passes `jwt-validation` of the Cognito ID token (`aud`, `token_use`) before forward | dev, prod |
| edge | `DnsNameParameter`, `HostedZoneIdParameter` | `AWS::SSM::Parameter` | `/oecalc/<env>/api-backends/ecs/dns-name`, `/oecalc/<env>/api-backends/ecs/hosted-zone-id` | Alias contract read by shared-resources (`API_WEIGHT_ECS`) | dev, prod |
| edge | `WebAclAssociation` | `AWS::WAFv2::WebACLAssociation` | - | Regional web ACL of the account add-ons when `WebAclArn` is set | prod, optional |
| services | per service (5: add, sub, mul, div, history): `LogGroup<Svc>`, `ExecRole<Svc>`, `TaskRole<Svc>`, `TaskDefinition<Svc>`, `Service<Svc>` | `AWS::Logs::LogGroup`, `AWS::IAM::Role` (2), `AWS::ECS::TaskDefinition`, `AWS::ECS::Service` | `lg-useast2-oecalc-ecs-<svc>-<env>`, `iamr-useast2-oecalc-ecs-<svc>-{exec,task}-<env>`, `ecst-useast2-oecalc-ecs-<svc>-<env>`, `ecss-useast2-oecalc-ecs-<svc>-<env>` | Fargate ARM64, 0.25 vCPU / 0.5 GB, desired 1, private subnets without public IP, read-only root filesystem, non-root, `awslogs` in non-blocking mode, circuit breaker with rollback; image tag = commit SHA | logs 14 d dev, 90 d prod |
| ingestion | `LogGroup`, `ExecRole`, `TaskRole`, `TaskDefinition`, `EventsRole` | `AWS::Logs::LogGroup`, `AWS::IAM::Role` (3), `AWS::ECS::TaskDefinition` | `lg-useast2-oecalc-ecs-ingest-<env>`, `iamr-useast2-oecalc-ecs-ingest-{exec,task,events}-<env>`, `ecst-useast2-oecalc-ecs-ingest-<env>` | CSV ingest task | dev, prod |
| ingestion | `IngestRule`, `TaskFailedRule` | `AWS::Events::Rule` | `evr-useast2-oecalc-ecs-ingest-<env>`, `evr-useast2-oecalc-ecs-task-failed-<env>` | `incoming/*.csv` to RunTask (retry, DLQ, propagated tags); stopped tasks with a non-zero exit to the alerts topic | dev, prod |
| alarms | 21 alarms | `AWS::CloudWatch::Alarm` | `alrm-useast2-oecalc-ecs-<svc>-{cpu,memory,healthy-hosts}-<env>`, `alrm-useast2-oecalc-ecs-{alb-5xx,target-5xx,db-free-storage,db-connections,db-cpu,ingest-failed-invocations}-<env>` | Alarms to the alerts topic | dev, prod |

### Values between the two root stacks

The foundation root publishes outputs; the deploy script reads them after the foundation is complete, masks them in the workflow log and passes them to the app root as typed parameters. There are no exports between stacks of this repository. The change-set guard never allows replacement or removal of the VPC, subnets or security groups, and the destroy flow deletes the app root before the foundation root.

| Foundation output | App parameter type | Used by |
|---|---|---|
| `VpcId` | `AWS::EC2::VPC::Id` | edge (target groups) |
| `PublicSubnetIds`, `PrivateSubnetIds` | `List<AWS::EC2::Subnet::Id>` | edge, services, ingestion |
| `AlbSecurityGroupId`, `SvcSecurityGroupId`, `JobSecurityGroupId` | `AWS::EC2::SecurityGroup::Id` | edge, services, ingestion |
| `KmsKeyArn`, `AlertTopicArn`, `DeadLetterQueueArn` | `String` | all app nested stacks |
| `ClusterArn`, `RepositoryUri<Svc>` (add, sub, mul, div, history, ingest) | `String` | services, ingestion |
| `DbEndpointAddress`, `DbPort`, `DbName`, `DbInstanceIdentifier`, `AppSecretArn` | `String` / `Number` | services, ingestion, alarms |
| `RedisEndpointAddress`, `RedisPort` | `String` / `Number` | services |
| `IngestBucketName`, `IngestBucketArn` | `String` | ingestion |
| `MigrateTaskDefinitionArn`, `NatSchedulerFunctionName`, `DefaultSecurityGroupId` | - | deploy script only |

### Terraform reference

`aws/terraform/` holds components and Terragrunt units for the same infrastructure. It started as an offline reference ([ADR 0009](adr/0009-terraform-offline-reference.md)); for `dev` it is being replaced by the units described below, which are applied. Every component is checked by format, validate and lint.

### Delta 2026-12-22: Terraform + Terragrunt units for dev (planned)

The `network`, `security`, `nat-scheduler`, `storage`, `database`, `db-rotation` and `cache` units are built; `registry`, `cluster`, `edge`, `services`, `ingestion` and `alarms` are written in Terraform. The earlier offline tree is replaced by 13 Terragrunt units for `dev` only (prod stays on CloudFormation). Each unit calls a component of this repository; each component calls blocks of the shared modules repository `nubesegura/nubesegura-terraform-modules` pinned with `?ref=vX.Y.Z`. Names, sizes, tags and policy statements are the dev values of the table above (built from `context`, region code and environment); only the tool mechanics differ (list below). State: account state bucket (SSM `/addons/org/tfstate/bucket-name`), prefix `over-engineered-simple-calculator-container-version/dev/<unit>/`. "v0.1.0" = first shared release (the nine sls blocks); "G1-G4" = the container block groups; "+m" = a backward-compatible minor of a v0.1.0 block. The minors of kms-key, sns-topic, sqs-queue and lambda-function (VPC and dead-letter inputs included) are requested with G1, because units 2, 3 and 7 need them in Stages 1 and 2 (owner decision pending); the eventbridge-rule minor comes with G3.

| Unit (apply order) | Replaces nested stack | Terraform resources (dev) | Block used |
|---|---|---|---|
| network (1) | network | `aws_vpc`, `aws_subnet` x4, `aws_internet_gateway`, `aws_route_table` x2 (no inline routes), `aws_route` x1 (public default), `aws_route_table_association` x4, `aws_vpc_endpoint` (S3 gateway), `aws_eip` (NAT), `aws_default_security_group` (no rules); `aws_security_group` x4 (alb, svc, job, db) with one `aws_vpc_security_group_{ingress,egress}_rule` per rule | vpc (G1); security-group (G1) x4 |
| security (2) | security | `aws_kms_key`, `aws_kms_alias`, `aws_sns_topic`, `aws_sns_topic_policy`, `aws_sns_topic_subscription` (when the e-mail is set), `aws_sqs_queue`, `aws_sqs_queue_policy`, `aws_cloudwatch_metric_alarm` (DLQ not empty) | kms-key, sns-topic, sqs-queue (v0.1.0+m) |
| nat-scheduler (3) | scheduler | `aws_lambda_function`, `aws_iam_role` + `aws_iam_role_policy`, `aws_cloudwatch_log_group`, `aws_cloudwatch_metric_alarm` (errors); `aws_scheduler_schedule` x2, `aws_iam_role` + policy (schedules). NAT gateway and private default route: created at run time by the function, outside the state | lambda-function (v0.1.0+m); nat-scheduler (G1: schedules, schedule role, NAT statements) |
| registry (4) | registry | `aws_ecr_repository` x7, `aws_ecr_lifecycle_policy` x7 | ecr-repository (G3) x7 |
| storage (5) | storage | `aws_s3_bucket` + `_versioning`, `_server_side_encryption_configuration`, `_public_access_block`, `_ownership_controls`, `_lifecycle_configuration`, `_notification` (EventBridge), `_policy` | s3-bucket (G2) |
| database (6) | database | `aws_db_subnet_group`, `aws_db_parameter_group`, `aws_db_instance` (managed master secret), `aws_secretsmanager_secret_rotation` (master, managed, no function) | rds-postgres (G2) |
| db-rotation (7) | rotation | `aws_secretsmanager_secret`, `aws_secretsmanager_secret_version` (write-only initial value), `aws_secretsmanager_secret_policy`, `aws_secretsmanager_secret_rotation`; `aws_lambda_function` (private subnets) + role, policy, log group, errors alarm; `aws_lambda_permission` (Secrets Manager); `aws_cloudwatch_event_rule` + `_target` (rotation failed) | secretsmanager-secret (G2); lambda-function (v0.1.0+m, VPC); eventbridge-rule (v0.1.0+m); the permission is a plain resource |
| cluster (8) | cluster | `aws_ecs_cluster`, migrate `aws_ecs_task_definition` + exec and task roles, policies, log group; `aws_secretsmanager_secret_policy` (master secret) | ecs-cluster, ecs-task (G3); master secret policy plain resource |
| cache (9) | cache | `aws_elasticache_subnet_group`, `aws_elasticache_replication_group`, `aws_security_group` (cache) + ingress rule, egress rule 6379 on the services group | elasticache-redis (G2); security-group (G1); the services-group rule is a plain resource |
| edge (10) | edge | `aws_lb`, `aws_lb_listener` x2, `aws_lb_target_group` x5, `aws_lb_listener_rule` x10 (5 preflight, 5 `jwt_validation`), `aws_ssm_parameter` x2 (contract) | alb (G3); the two contract parameters are plain resources |
| services (11) | services | per service x5: `aws_cloudwatch_log_group`, 2 `aws_iam_role` + inline policies, `aws_ecs_task_definition`, `aws_ecs_service` | ecs-task, ecs-service (G3) x5 |
| ingestion (12) | ingestion | ingest `aws_ecs_task_definition` + exec and task roles, policies, log group; rule role + policy; `aws_cloudwatch_event_rule` + `_target` x2 (ingest to ECS RunTask; task failed to SNS) | ecs-task (G3); eventbridge-rule (v0.1.0+m) x2; the rule role is a plain resource |
| alarms (13) | alarms | `aws_cloudwatch_metric_alarm` x21 | cloudwatch-alarm (G4) |

Units 1-9 are the foundation (NAT on, image push and migration follow), 10-13 the app, as the two roots. Values pass only through Terragrunt `dependency` blocks. Not created on this path (prod only): flow logs, engine log groups, web ACL association, X-Ray. Every taggable resource gets the five tags from the provider `default_tags`; ECS services propagate them to their tasks; listener rules and schedules take no tags.

Accepted tool differences:
1. Root and nested stacks, logical ids and stack outputs become units, resource addresses, Terragrunt outputs and `dependency` blocks; no `aws:cloudformation:*` tags; the five mandatory tags come from the provider `default_tags`.
2. Sub-properties that Terraform models as separate resources: inline IAM policies, ECR lifecycle policies, S3 bucket settings, security group rules, internet gateway attachment.
3. The loopback egress placeholder of the database and cache groups is not created: Terraform removes the default allow-all egress itself; the effective rules are the same (no egress).
4. The default security group is emptied by `aws_default_security_group` in the network unit, not by a pipeline step (deviation VPC-DEFAULT-SG-PIPELINE does not apply to this path).
5. Dev/prod logical pairs by condition (key, alias, bucket, secret, instance) become one resource with dev values; `DeletionPolicy` becomes attribute values (no final snapshot, `force_destroy`, `force_delete`, secret recovery window 0, key deletion window 7 days); no `prevent_destroy`.
6. SAM packaging becomes a zip of the same `sam build` output uploaded to the artifacts bucket prefix; no SAM-generated resource exists in either path.
7. The application secret's first value comes from an ephemeral random password and a write-only argument instead of `GenerateSecretString`; no value in state.
8. Task definitions: a new revision is a replacement (`skip_destroy`, old revisions stay ACTIVE) instead of an in-place update.
9. The change-set guard and its master secret policy entry (GUARD-POLICY-REPLACE) are replaced by the plan check: the secret ARN is known at plan time, so no spurious replacement exists.
10. EventBridge has its own statement in the key policy, because it cannot publish to an encrypted topic through the shared one. The usage statement is named `KeyUsageByAccountPrincipals` by the shared block (`KeyUsageViaServices` in CloudFormation), with the same actions and conditions.

### Not created by this repository

Certificate and API host name (shared-resources), DNS records (DNS repository), Cognito user pool and app client (webpage), web ACL, load balancer access-logs bucket and artifacts bucket (account add-ons), deploy roles, OIDC provider and permissions boundary (account baseline).

### Prod protections

Stack policies deny replacement and deletion of the security, storage, database and rotation nested stacks, the key and its alias, the database instance, the ingestion bucket and the application secret, and replacement of the load balancer; termination protection on both root stacks. The key, its alias, the ingestion bucket and the application secret are retained if their stack is deleted, and the database instance keeps a final snapshot.
