# Architecture

Diagrams: [layers](architect_layers.png) (logical layers) and [components](architect_components.png) (AWS components); interactive pages: [architecture scenarios](architecture-scenarios.html), [workflows animation](workflows-flow-animation.html), [security groups](security-groups-flow.html) and [HTTP status codes](http-status-codes-flow-animation.html).

Status: `dev` runs on Terraform (`aws/terraform/environments/dev/`) with `DATA_STORE=dynamodb`: 11 of the 15 units, deployed by the Deploy DEV workflow. The CloudFormation definition with its four root stacks is built and tested offline and was **never deployed**; an earlier two-root version ran in `dev` from 2026-12-17 to 2026-12-21. `prod` was never deployed, so the `prod` columns come from the templates and parameter file, not from a running environment. Not proven yet: the first night stop, calls with a real user and the return to PostgreSQL with this version (see [deployment status](technical.md#deployment-status)).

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

The tables list the resources by CloudFormation stack and logical id. Which of them exist in `dev` depends on `DATA_STORE` ([data stores](technical.md#data-stores)). The Terraform units create the same resources with the same names in `dev`; the [resource mapping](iac-resource-mapping.md) relates them one by one and [Terraform and Terragrunt units](#terraform-and-terragrunt-units-dev) lists what differs.

Naming convention: `<acronym>-useast2-oecalc-ecs[-<descriptor>]-<env>` (log groups use `lg`; Lambda log groups keep `/aws/lambda/<function>`), where `useast2` is the Region without dashes, `oecalc` the context, `ecs` the backend segment and `<env>` is `dev` or `prod`. The SSM contract names keep their fixed form. Account-dependent values use placeholders (`<account-id>`). Every stack and taggable resource carries the five mandatory tags (`team-owner`, `project-name`, `app-name`, `repo-name`, `env-type`) from `aws/cloudformation/parameters/<env>-us-east-2.json`. Every IAM role carries the baseline permissions boundary `iamp-useast2-baseline-boundary-org` (parameter `PermissionsBoundaryName`).

### Root stacks

`stk-useast2-oecalc-ecs-<root>-<env>`, in deploy order:

| Root | Nested stacks (deploy order) | `dev` `dynamodb` | `dev` `postgres` | `prod` |
|---|---|---|---|---|
| history | none | yes, kept | yes, kept | no |
| foundation | `SecurityStack`, `NetworkStack`, `SchedulerStack` (SAM), `RegistryStack`, `StorageStack`, `ClusterStack` | yes | yes | yes |
| postgres | `DatabaseStack`, `RotationStack` (SAM), `MigrationStack`, `CacheStack` | no | yes | yes |
| app | `EdgeStack`, `ServicesStack`, `IngestionStack`, `AlarmsStack`, `NightStopStack` (`dev` only) | yes | yes | yes, without `NightStopStack` |

Templates: `aws/cloudformation/templates/` (environment-agnostic, no `Fn::ForEach`); values per environment only in `aws/cloudformation/parameters/<env>-us-east-2.json`; stack registry `aws/cloudformation/templates/stacks.json`. Nested templates and Lambda code are packaged by `sam package` to the account artifacts bucket (name read from SSM `/addons/org/sam-artifacts/bucket-name`), prefix `over-engineered-simple-calculator-container-version/<env>/`.

### History root (`dev` only)

| Resource (logical id) | CloudFormation type | Name | Purpose and protections |
|---|---|---|---|
| `HistoryKey`, `HistoryKeyAlias` | `AWS::KMS::Key`, `AWS::KMS::Alias` | `alias/kms-useast2-oecalc-ecs-history-dev` | Key of the table only, usable through DynamoDB; yearly rotation; 30-day deletion window |
| `HistoryTable` | `AWS::DynamoDB::Table` | `tb-useast2-oecalc-ecs-history-dev` | Calculation history of the `dynamodb` store; on demand, `pk`/`sk`, 35-day point-in-time recovery, deletion protection |

The three resources are retained when the stack is deleted (`RetainExceptOnCreate`; `UpdateReplacePolicy: Retain`), and no workflow deletes the stack.

### Foundation root

| Nested stack | Resource (logical id) | CloudFormation type | Name (pattern) | Purpose | dev vs prod |
|---|---|---|---|---|---|
| security | `Key`, `KeyAlias` | `AWS::KMS::Key`, `AWS::KMS::Alias` | `alias/kms-useast2-oecalc-ecs-data-<env>` | Customer managed key for RDS, secrets, ingestion bucket, ECR, SNS and SQS; annual rotation; key policy allows CloudWatch alarms and EventBridge to use it for the topic and the queue (in `dev` EventBridge has its own statement, [ADR 0012](adr/0012-four-cloudformation-roots.md)) | deletion window 7 d dev, 30 d prod; retained on stack deletion in prod |
| security | `AlertsTopic`, `AlertsTopicPolicy`, `AlertsEmailSubscription` | `AWS::SNS::Topic`, `AWS::SNS::TopicPolicy`, `AWS::SNS::Subscription` | `sns-useast2-oecalc-ecs-alerts-<env>` | Alarm and error notifications by e-mail (address from a deploy-time secret); TLS required | dev, prod |
| security | `DeadLetterQueue`, `DeadLetterQueuePolicy`, `DeadLetterQueueAlarm` | `AWS::SQS::Queue`, `AWS::SQS::QueuePolicy`, `AWS::CloudWatch::Alarm` | `sqs-useast2-oecalc-ecs-dlq-<env>`, `alrm-useast2-oecalc-ecs-dlq-not-empty-<env>` | Undeliverable events of the ingest rule and the NAT schedules | dev, prod |
| network | `Vpc` | `AWS::EC2::VPC` | `vpc-useast2-oecalc-ecs-<env>` | `10.20.0.0/16` dev, `10.21.0.0/16` prod; DNS support and hostnames on | dev, prod |
| network | `PublicSubnetA`, `PublicSubnetB`, `PrivateSubnetA`, `PrivateSubnetB` | `AWS::EC2::Subnet` | `snet-useast2-oecalc-ecs-{public,private}-{a,b}-<env>` | Load balancer nodes and NAT (public); tasks, database, cache, rotation function (private); no public IP on launch | dev, prod |
| network | `InternetGateway`, `InternetGatewayAttachment` | `AWS::EC2::InternetGateway`, `AWS::EC2::VPCGatewayAttachment` | `igw-useast2-oecalc-ecs-<env>` | Internet access of the public subnets | dev, prod |
| network | `PublicRouteTable`, `PrivateRouteTable` (+ routes and 4 associations) | `AWS::EC2::RouteTable`, `AWS::EC2::Route`, `AWS::EC2::SubnetRouteTableAssociation` | `rtb-useast2-oecalc-ecs-{public,private}-<env>` | Routing; the private default route is managed by the NAT scheduler | dev, prod |
| network | `S3Endpoint` | `AWS::EC2::VPCEndpoint` (gateway) | `vpce-useast2-oecalc-ecs-s3-<env>` | S3 traffic and ECR image layers without the NAT | dev, prod |
| network | `DynamoDbEndpoint` | `AWS::EC2::VPCEndpoint` (gateway) | `vpce-useast2-oecalc-ecs-dynamodb-<env>` | Table traffic without the NAT | dev, prod (unused in prod) |
| network | `NatEip` | `AWS::EC2::EIP` | `eip-useast2-oecalc-ecs-nat-<env>` | Stable address of the scheduled NAT gateway | dev, prod |
| network | `AlbSecurityGroup`, `SvcSecurityGroup`, `JobSecurityGroup`, `DbSecurityGroup` (+ ingress and egress rules by reference) | `AWS::EC2::SecurityGroup`, `SecurityGroupIngress`, `SecurityGroupEgress` | `sgp-useast2-oecalc-ecs-{alb,svc,job,db}-<env>` | Load balancer 443/80 in, task port and JWKS 443 out; services and jobs 443 and 5432 out (services also 6379 to the cache group, rule `SvcToCacheEgress` in the cache stack of the postgres root); database 5432 from services and jobs only | dev, prod |
| network | `FlowLog`, `FlowLogGroup`, `FlowLogRole` | `AWS::EC2::FlowLog`, `AWS::Logs::LogGroup`, `AWS::IAM::Role` | `flog-useast2-oecalc-ecs-prod`, `lg-useast2-oecalc-ecs-vpc-flow-prod`, `iamr-useast2-oecalc-ecs-flowlog-prod` | VPC flow logs | prod only |
| scheduler | `NatSchedulerFunction`, `FunctionRole`, `FunctionLogGroup` | `AWS::Serverless::Function` (python3.14, arm64), `AWS::IAM::Role`, `AWS::Logs::LogGroup` | `fnc-useast2-oecalc-ecs-nat-scheduler-<env>`, `iamr-useast2-oecalc-ecs-nat-scheduler-fnc-<env>`, `/aws/lambda/fnc-useast2-oecalc-ecs-nat-scheduler-<env>` | Creates (with the five mandatory tags) and deletes the NAT gateway `nat-useast2-oecalc-ecs-<env>`, created outside CloudFormation, and the private default route; failed asynchronous invocations go to the DLQ | dev, prod |
| scheduler | `OffSchedule`, `OnSchedule`, `SchedulerRole`, `ErrorsAlarm` | `AWS::Scheduler::Schedule`, `AWS::IAM::Role`, `AWS::CloudWatch::Alarm` | `evs-useast2-oecalc-ecs-nat-{off,on}-<env>`, `iamr-useast2-oecalc-ecs-nat-schedules-<env>`, `alrm-useast2-oecalc-ecs-nat-scheduler-errors-<env>` | NAT off 22:00 and on 08:00 (America/Panama), retry and DLQ; parameter `NatScheduleEnabled` | enabled in dev; disabled in prod, where the NAT stays on |
| registry | 7 repositories | `AWS::ECR::Repository` | `ecr-useast2-oecalc-ecs-{add,sub,mul,div,history,ingest,migrate}-<env>` | Images; immutable tags, scan on push, customer managed key, lifecycle (5 images, migrate 3) | emptied on delete in dev only |
| storage | `IngestBucket`, `IngestBucketPolicy` | `AWS::S3::Bucket`, `AWS::S3::BucketPolicy` | `bckt-useast2-oecalc-ecs-ingest-<account-id>-<env>` | CSV input (`incoming/`, `processed/`, `rejected/`, `reports/`); the only bucket of this repository; SSE-KMS with Bucket Key, versioning, Block Public Access, TLS only, Macie service-linked role allowed, EventBridge notifications | lifecycle 30 d dev, 90-180 d prod; retained on stack deletion in prod |
| cluster | `Cluster` | `AWS::ECS::Cluster` | `ecsc-useast2-oecalc-ecs-<env>` | Fargate cluster | Container Insights prod only |

### PostgreSQL root

Absent in `dev` with `DATA_STORE=dynamodb`.

| Nested stack | Resource (logical id) | CloudFormation type | Name (pattern) | Purpose | dev vs prod |
|---|---|---|---|---|---|
| database | `SubnetGroup`, `ParameterGroup` | `AWS::RDS::DBSubnetGroup`, `AWS::RDS::DBParameterGroup` | `dbsg-useast2-oecalc-ecs-<env>`, `dbpg-useast2-oecalc-ecs-<env>` | Private subnets; `rds.force_ssl=1` (family postgres17) | dev, prod |
| database | `DbInstanceDev` / `DbInstanceProd` (one per environment by condition) | `AWS::RDS::DBInstance` | `rds-useast2-oecalc-ecs-<env>` | PostgreSQL 17, `db.t4g.micro`, Single-AZ, gp3 20 GB, encrypted, master password managed by RDS in Secrets Manager | backups 1 d dev / 15 d prod; deletion protection, final snapshot and log exports in prod |
| database | `PostgresqlLogGroup`, `UpgradeLogGroup`, `MasterSecretRotation` | `AWS::Logs::LogGroup`, `AWS::SecretsManager::RotationSchedule` | `/aws/rds/instance/rds-useast2-oecalc-ecs-prod/{postgresql,upgrade}` | Engine logs (prod); master secret rotation every 3 days | log groups prod only |
| database | `DbFreeStorageAlarm`, `DbConnectionsAlarm`, `DbCpuAlarm` | `AWS::CloudWatch::Alarm` | `alrm-useast2-oecalc-ecs-db-{free-storage,connections,cpu}-<env>` | Database alarms to the alerts topic | dev, prod |
| rotation | `AppSecret`, `AppSecretPolicy`, `AppSecretRotation` | `AWS::SecretsManager::Secret`, `ResourcePolicy`, `RotationSchedule` | `sm-useast2-oecalc-ecs-app-<env>` | Limited application user credentials (first password set by the migration task), alternating users, every 3 days, no immediate rotation on create | dev, prod; retained on stack deletion in prod. Terraform `dev` creates the schedule in the unit `db-rotation-schedule` |
| rotation | `RotationFunction`, `FunctionRole`, `FunctionLogGroup`, `SecretsManagerPermission`, `ErrorsAlarm`, `RotationFailedRule` | `AWS::Serverless::Function` (python3.14, arm64, private subnets), `AWS::IAM::Role`, `AWS::Logs::LogGroup`, `AWS::Lambda::Permission`, `AWS::CloudWatch::Alarm`, `AWS::Events::Rule` | `fnc-useast2-oecalc-ecs-db-rotation-<env>`, `iamr-useast2-oecalc-ecs-db-rotation-fnc-<env>`, `alrm-useast2-oecalc-ecs-db-rotation-errors-<env>`, `evr-useast2-oecalc-ecs-db-rotation-failed-<env>` | Rotation of the application secret; runs in the private subnets with the jobs security group | dev, prod |
| migration | `MigrateTaskDefinition`, `MigrateExecRole`, `MigrateTaskRole`, `MigrateLogGroup`, `MasterSecretPolicy` | `AWS::ECS::TaskDefinition`, `AWS::IAM::Role` (2), `AWS::Logs::LogGroup`, `AWS::SecretsManager::ResourcePolicy` | `ecst-useast2-oecalc-ecs-migrate-<env>`, `iamr-useast2-oecalc-ecs-migrate-{exec,task}-<env>`, `lg-useast2-oecalc-ecs-migrate-<env>` | One-off schema migration run by the deploy flow before the app stack (reads the master and application secrets); image tag `migrate-<content hash>` | dev, prod |
| cache | `SubnetGroup`, `CacheSecurityGroup`, `SvcToCacheEgress`, `ReplicationGroup` | `AWS::ElastiCache::SubnetGroup`, `AWS::EC2::SecurityGroup`, `SecurityGroupEgress`, `AWS::ElastiCache::ReplicationGroup` | `csng-useast2-oecalc-ecs-<env>`, `sgp-useast2-oecalc-ecs-cache-<env>`, `ecc-useast2-oecalc-ecs-<env>` | Read cache of calculation results (derived data only); Redis OSS, one `cache.t4g.micro` node, no automatic failover, encryption at rest and in transit; 6379 from the services group only | dev, prod |

### App root

| Nested stack | Resource (logical id) | CloudFormation type | Name (pattern) | Purpose | dev vs prod |
|---|---|---|---|---|---|
| edge | `LoadBalancer` | `AWS::ElasticLoadBalancingV2::LoadBalancer` | `alb-useast2-oecalc-ecs-api-<env>` | Internet-facing, IPv4, invalid headers dropped; access logs to the account log bucket, whose name is read from SSM `/addons/org/elb-logs/bucket-name` (prefix `<repository>/<env>`); on in both definitions | deletion protection prod only |
| edge | `HttpsListener`, `HttpListener` | `AWS::ElasticLoadBalancingV2::Listener` | - | 443 with `ELBSecurityPolicy-TLS13-1-2-2021-06` and the certificate from `/oecalc/<env>/api-certificate-arn`, default 404; 80 redirects with 301 | dev, prod |
| edge | 5 target groups | `AWS::ElasticLoadBalancingV2::TargetGroup` | `tg-useast2-oecalc-ecs-{add,sub,mul,div,hist}-<env>` | HTTPS to the tasks, HTTPS health checks | dev, prod |
| edge | 10 listener rules (`PreflightRule<Svc>`, `TokenRule<Svc>`) | `AWS::ElasticLoadBalancingV2::ListenerRule` | - | OPTIONS forwarded without a token; every other method passes `jwt-validation` of the Cognito ID token (`aud`, `token_use`) before forward | dev, prod |
| edge | `DnsNameParameter`, `HostedZoneIdParameter` | `AWS::SSM::Parameter` | `/oecalc/<env>/api-backends/ecs/dns-name`, `/oecalc/<env>/api-backends/ecs/hosted-zone-id` | Alias contract read by shared-resources (`API_WEIGHT_ECS`) | dev, prod |
| edge | `WebAclAssociation` | `AWS::WAFv2::WebACLAssociation` | - | Regional web ACL of the account add-ons when `WebAclArn` is set | prod, optional |
| services | per service (5: add, sub, mul, div, history): `LogGroup<Svc>`, `ExecRole<Svc>`, `TaskRole<Svc>`, `TaskDefinition<Svc>`, `Service<Svc>` | `AWS::Logs::LogGroup`, `AWS::IAM::Role` (2), `AWS::ECS::TaskDefinition`, `AWS::ECS::Service` | `lg-useast2-oecalc-ecs-<svc>-<env>`, `iamr-useast2-oecalc-ecs-<svc>-{exec,task}-<env>`, `ecst-useast2-oecalc-ecs-<svc>-<env>`, `ecss-useast2-oecalc-ecs-<svc>-<env>` | Fargate ARM64, 0.25 vCPU / 0.5 GB, desired 1, private subnets without public IP, read-only root filesystem, non-root, `awslogs` in non-blocking mode, circuit breaker with rollback; image tag = commit SHA. Settings and task role statements follow `DataStore` | logs 14 d dev, 90 d prod |
| ingestion | `LogGroup`, `ExecRole`, `TaskRole`, `TaskDefinition`, `EventsRole` | `AWS::Logs::LogGroup`, `AWS::IAM::Role` (3), `AWS::ECS::TaskDefinition` | `lg-useast2-oecalc-ecs-ingest-<env>`, `iamr-useast2-oecalc-ecs-ingest-{exec,task,events}-<env>`, `ecst-useast2-oecalc-ecs-ingest-<env>` | CSV ingest task | dev, prod |
| ingestion | `IngestRule`, `TaskFailedRule` | `AWS::Events::Rule` | `evr-useast2-oecalc-ecs-ingest-<env>`, `evr-useast2-oecalc-ecs-task-failed-<env>` | `incoming/*.csv` to RunTask (retry, DLQ, propagated tags); tasks that exit with a non-zero code or fail to start to the alerts topic | dev, prod |
| alarms | 20 alarms in `dev`, 18 in `prod` | `AWS::CloudWatch::Alarm` | `alrm-useast2-oecalc-ecs-<svc>-{cpu,memory,healthy-hosts}-<env>`, `alrm-useast2-oecalc-ecs-{alb-5xx,target-5xx,ingest-failed-invocations}-<env>`, `alrm-useast2-oecalc-ecs-history-{read,write}-throttles-dev` | Alarms to the alerts topic | the 2 table throttle alarms are dev only |
| night stop | `StopSchedule<Svc>`, `StartSchedule<Svc>`, `ScheduleRole`, `NightMuteRule` | `AWS::Scheduler::Schedule` (10), `AWS::IAM::Role`, `AWS::CloudWatch::AlarmMuteRule` | `evs-useast2-oecalc-ecs-<svc>-{stop,start}-dev`, `iamr-useast2-oecalc-ecs-service-schedules-dev`, `amr-useast2-oecalc-ecs-night-dev` | Services to 0 at 21:50 and back at 08:15; 5 healthy-host alarms and load balancer 5XX muted 21:45-08:45 | dev only |

### Values between the root stacks

Each root publishes outputs; the deploy script reads them, masks them in the workflow log and passes them on as typed parameters. There are no exports between stacks of this repository. The change-set guard never allows replacement or removal of the VPC, subnets or security groups, and the destroy flow deletes the app root, then the postgres root, then the foundation root.

| Output of | Parameter type | Used by |
|---|---|---|
| history: `HistoryTableName`, `HistoryTableArn`, `HistoryKmsKeyArn` | `String` | app |
| foundation: `VpcId` | `AWS::EC2::VPC::Id` | postgres, app |
| foundation: `PublicSubnetIds`, `PrivateSubnetIds` | `List<AWS::EC2::Subnet::Id>` | postgres, app |
| foundation: `AlbSecurityGroupId`, `SvcSecurityGroupId`, `JobSecurityGroupId`, `DbSecurityGroupId` | `AWS::EC2::SecurityGroup::Id` | postgres, app (not `DbSecurityGroupId`) |
| foundation: `KmsKeyArn`, `AlertTopicArn`, `DeadLetterQueueArn` | `String` | postgres, app |
| foundation: `ClusterArn`, `RepositoryUri<Svc>`, `RepositoryUriIngest`, `IngestBucketName`, `IngestBucketArn` | `String` | app |
| foundation: `RepositoryUriMigrate`, `RepositoryArnMigrate` | `String` | postgres |
| postgres: `DbEndpointAddress`, `DbPort`, `DbName`, `AppSecretArn`, `RedisEndpointAddress`, `RedisPort` | `String`, empty by default | app |
| `MigrateTaskDefinitionArn`, `NatSchedulerFunctionName`, `DefaultSecurityGroupId` | - | deploy script only |

### Terraform and Terragrunt units (dev)

`aws/terraform/` is the deployment path of `dev` ([ADR 0009](adr/0009-terraform-offline-reference.md), [ADR 0010](adr/0010-blocks-components-and-units.md)); `prod` stays on CloudFormation. Each of the 15 units calls a component of this repository, and each component calls blocks of `nubesegura/nubesegura-terraform-modules` pinned with `?ref=vX.Y.Z` (tags and commits in `aws/terraform/block-pins.txt`). Names, sizes, tags and policy statements are the `dev` values of the tables above. State: account state bucket (SSM `/addons/org/tfstate/bucket-name`), one state per unit under `over-engineered-simple-calculator-container-version/dev/<unit>/`, with S3 locking.

| Unit (apply order) | Replaces nested stack | Terraform resources (dev) | Blocks used |
|---|---|---|---|
| network (1) | network | `aws_vpc`, `aws_subnet` x4, `aws_internet_gateway`, `aws_route_table` x2, `aws_route` (public default), `aws_route_table_association` x4, `aws_vpc_endpoint` x2 (S3 and DynamoDB gateways), `aws_eip` (NAT), `aws_default_security_group` (no rules); `aws_security_group` x4 (alb, svc, job, db) with one rule resource per rule | vpc, security-group x4 |
| security (2) | security | `aws_kms_key`, `aws_kms_alias`, `aws_sns_topic`, `aws_sns_topic_policy`, `aws_sns_topic_subscription`, `aws_sqs_queue`, `aws_sqs_queue_policy`, `aws_cloudwatch_metric_alarm` (dead-letter queue not empty) | kms-key, sns-topic, sqs-queue |
| nat-scheduler (3) | scheduler | `aws_lambda_function`, its role, policy, log group and errors alarm; `aws_scheduler_schedule` x2 with their role. The NAT gateway and the private default route are created at run time by the function, outside the state | lambda-function, nat-scheduler |
| registry (4) | registry | `aws_ecr_repository` x7, `aws_ecr_lifecycle_policy` x7 | ecr-repository x7 |
| storage (5) | storage | `aws_s3_bucket` with versioning, encryption, public access block, ownership, lifecycle, notification and policy | s3-bucket |
| history-store (6) | history | `aws_kms_key`, `aws_kms_alias`, `aws_dynamodb_table`; `prevent_destroy` | kms-key, dynamodb-table |
| cluster (7) | cluster | `aws_ecs_cluster` | ecs-cluster |
| database (8, `postgres`) | database | `aws_db_subnet_group`, `aws_db_parameter_group`, `aws_db_instance` (managed master secret), `aws_secretsmanager_secret_rotation` (master), `aws_cloudwatch_metric_alarm` x3 | rds-postgres, cloudwatch-alarm |
| db-rotation (9, `postgres`) | rotation, migration | `aws_secretsmanager_secret` and its policy (no secret version); `aws_lambda_function` (private subnets) with role, policy, log group and errors alarm; `aws_lambda_permission`; rotation failed rule and target; migrate task definition with its roles, policies and log group; `aws_secretsmanager_secret_policy` (master secret) | secretsmanager-secret, lambda-function, eventbridge-rule, ecs-task |
| cache (10, `postgres`) | cache | `aws_elasticache_subnet_group`, `aws_elasticache_replication_group`, cache security group and ingress rule, egress rule 6379 on the services group | elasticache-redis, security-group |
| db-rotation-schedule (11, `postgres`) | rotation | `aws_secretsmanager_secret_rotation` (application secret) | none |
| edge (12) | edge | `aws_lb`, listeners x2, target groups x5, listener rules x10, `aws_ssm_parameter` x2 (contract) | alb |
| services (13) | services | per service x5: log group, 2 roles with inline policies, task definition, ECS service; 10 `aws_scheduler_schedule` with their role | ecs-task, ecs-service x5 |
| ingestion (14) | ingestion | ingest task definition with its roles, policies and log group; rule role; two rules with targets (ingest to ECS RunTask; task failed to SNS) | ecs-task, eventbridge-rule x2 |
| alarms (15) | alarms, night stop | `aws_cloudwatch_metric_alarm` x20, `aws_cloudwatch_alarm_mute_rule` | cloudwatch-alarm |

Units 1 to 11 are applied before the app units 12 to 15. After unit 10 the workflow writes the first value of the application secret, switches the NAT on, pushes the images and runs the migration task; unit 11 follows. With `dynamodb` the units 8 to 11 and those steps, the NAT and the images excepted, are skipped. Values pass between units only through Terragrunt `dependency` blocks. Not created on this path (prod only): flow logs, engine log groups, web ACL association, X-Ray. Every taggable resource gets the five tags from the provider `default_tags`; ECS services propagate them to their tasks; listener rules and schedules take no tags.

Differences between the two definitions:

1. Root and nested stacks, logical ids and stack outputs become units, resource addresses, Terragrunt outputs and `dependency` blocks; there are no `aws:cloudformation:*` tags.
2. Some sub-properties are separate resources in Terraform: inline IAM policies, ECR lifecycle policies, S3 bucket settings, security group rules, internet gateway attachment.
3. The loopback egress rule of the database and cache groups is not created; the effective rules are the same (no egress).
4. The default security group is emptied by `aws_default_security_group` in the network unit, not by a pipeline step.
5. The dev and prod resource pairs by condition (key, alias, bucket, secret, instance) are one resource with the dev values; deletion policies become attributes (no final snapshot, `force_destroy`, `force_delete`, secret recovery window 0, key deletion window 7 days).
6. SAM packaging becomes a zip of the same `sam build` output uploaded to the artifacts bucket; neither path creates a SAM-generated resource.
7. Terraform manages no value of the application secret: `aws/scripts/secret_seed.py` writes the first one, only when the secret has no current value, so a rotated password is never overwritten.
8. The application secret gets its rotation schedule from a separate unit after the migration; CloudFormation declares it in the rotation stack of the postgres root.
9. A new task definition revision is a replacement (`skip_destroy`, old revisions stay ACTIVE).
10. The change-set guard is replaced by a check of each saved plan: a delete, a replacement (task definitions excepted) or a removal from the state stops the run before that unit is applied.
11. The key usage statement is named `KeyUsageByAccountPrincipals` (`KeyUsageViaServices` in CloudFormation), with the same actions and conditions. EventBridge has its own statement, `EventBridgeToEncryptedTopics`, in both definitions of `dev`.

### Not created by this repository

Certificate and API host name (shared-resources), DNS records (DNS repository), Cognito user pool and app client (webpage), web ACL, load balancer access-logs bucket and artifacts bucket (account add-ons), deploy roles, OIDC provider and permissions boundary (account baseline).

### Prod protections

Stack policies of the foundation and postgres roots deny replacement and deletion of the security, storage, database and rotation nested stacks, the key and its alias, the database instance, the ingestion bucket and the application secret, and replacement of the load balancer; termination protection on the root stacks. The key, its alias, the ingestion bucket and the application secret are retained if their stack is deleted, and the database instance keeps a final snapshot.
