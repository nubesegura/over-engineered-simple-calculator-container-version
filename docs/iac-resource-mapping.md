# IaC resource mapping - Terraform and CloudFormation

The AWS infrastructure of this repository is written twice: CloudFormation, with the SAM transform for the two functions
(`aws/cloudformation/`), and Terraform with Terragrunt (`aws/terraform/`). This page maps each Terraform resource to the
CloudFormation resource or property that creates the same thing, so a change in one tool can be carried to the other.

As [architecture.md](architecture.md) describes, `dev` is deployed with Terraform and Terragrunt, unit by unit (15 units,
11 of them with `DATA_STORE=dynamodb`), and `prod` is defined in CloudFormation and has not been deployed. The CloudFormation
definition of this version has never been deployed.

## Units and stacks

Units are in `aws/terraform/environments/dev/`, components in `aws/terraform/components/`, templates in
`aws/cloudformation/templates/`. The stacks form four roots: `root-history.yaml` (`dev` only, no nested stack),
`root-foundation.yaml`, `root-postgres.yaml` (absent with `dynamodb`) and `root-app.yaml`.

| Terragrunt unit | Terraform component | CloudFormation template (logical id) | Root |
|---|---|---|---|
| `history-store` | `history-store` | `root-history.yaml` | history |
| `network` | `network` | `nested/network.yaml` (`NetworkStack`) | foundation |
| `security` | `security` | `nested/security.yaml` (`SecurityStack`) | foundation |
| `nat-scheduler` | `nat-scheduler` | `nested/scheduler.yaml` (`SchedulerStack`) | foundation |
| `registry` | `registry` | `nested/registry.yaml` (`RegistryStack`) | foundation |
| `storage` | `storage` | `nested/storage.yaml` (`StorageStack`) | foundation |
| `cluster` | `cluster` | `nested/cluster.yaml` (`ClusterStack`) | foundation |
| `database` | `database` | `nested/database.yaml` (`DatabaseStack`) | postgres |
| `db-rotation` | `db-rotation` | `nested/rotation.yaml` (`RotationStack`), `nested/migration.yaml` (`MigrationStack`) | postgres |
| `db-rotation-schedule` | `db-rotation-schedule` | `AppSecretRotation` in `nested/rotation.yaml` | postgres |
| `cache` | `cache` | `nested/cache.yaml` (`CacheStack`) | postgres |
| `edge` | `edge` | `nested/edge.yaml` (`EdgeStack`) | app |
| `services` | `services` | `nested/services.yaml` (`ServicesStack`), `nested/night-stop.yaml` (`NightStopStack`, `dev`) | app |
| `ingestion` | `ingestion` | `nested/ingestion.yaml` (`IngestionStack`) | app |
| `alarms` | `alarms` | `nested/alarms.yaml` (`AlarmsStack`), mute rule in `nested/night-stop.yaml` | app |

## Blocks

Blocks come from `nubesegura-terraform-modules`; the tags and their commits are pinned in `aws/terraform/block-pins.txt`.

| Block | Tag | Module names here (component) | CloudFormation resources it replaces |
|---|---|---|---|
| `kms-key` | `v0.2.0` | `kms` (security, history-store) | KMS key and alias |
| `sns-topic` | `v0.2.0` | `alerts` (security) | SNS topic, topic policy, email subscription |
| `sqs-queue` | `v0.2.0` | `dead_letter` (security) | SQS queue, queue policy, queue alarm |
| `vpc` | `v0.2.0` | `vpc` (network) | VPC, subnets, gateway, routes, S3 endpoint, Elastic IP |
| `security-group` | `v0.2.0` | `sg_alb`, `sg_svc`, `sg_job`, `sg_db` (network) | Security groups and their rules |
| `security-group` | `v0.3.0` | `sg_cache` (cache) | Cache security group and its rule |
| `nat-scheduler` | `v0.2.0` | `schedules` (nat-scheduler) | Scheduler role and schedules |
| `lambda-function` | `v0.2.0` | `function` (nat-scheduler) | Function, role, log group, errors alarm |
| `lambda-function` | `v0.3.0` | `function` (db-rotation) | Function, role, log group, errors alarm |
| `ecr-repository` | `v0.4.0` | `repository` (registry) | ECR repositories with lifecycle policy |
| `s3-bucket` | `v0.3.0` | `ingest_bucket` (storage) | S3 bucket and bucket policy |
| `rds-postgres` | `v0.4.0` | `database` (database) | DB subnet and parameter groups, instance, log groups, master rotation |
| `secretsmanager-secret` | `v0.3.0` | `secret` (db-rotation) | Secret, resource policy, rotation schedule |
| `eventbridge-rule` | `v0.3.0` | `rotation_failed` (db-rotation) | Events rule with its target |
| `eventbridge-rule` | `v0.4.0` | `ingest_rule`, `task_failed_rule` (ingestion) | Events rules with their targets |
| `elasticache-redis` | `v0.3.0` | `cache` (cache) | Cache subnet group and replication group |
| `ecs-cluster` | `v0.4.0` | `cluster` (cluster) | ECS cluster |
| `ecs-task` | `v0.4.0` | `migrate` (db-rotation), `task` (services, ingestion) | Task definition, log group, execution and task roles |
| `ecs-service` | `v0.4.0` | `service` (services) | ECS service |
| `alb` | `v0.4.0` | `alb` (edge) | Load balancer, listeners, target groups, rules, web ACL association |
| `cloudwatch-alarm` | `v0.5.0` | `alarms` (alarms, database) | Metric alarms |
| `dynamodb-table` | `v0.7.0` | `table` (history-store) | DynamoDB table |

## Resource types

**Kind** column:

- **1:1** - one resource in each tool.
- **Property** - a separate resource in one tool, a property or argument of another resource in the other.
- **SAM** - declared with `AWS::Serverless::*`.
- **Reference** - not a managed resource in either tool: a lookup.
- **Terraform only** / **CloudFormation only** - no counterpart.

In logical ids, `<Svc>` is `Add`, `Sub`, `Mul`, `Div` or `History`; `<Img>` is one of those, `Ingest` or `Migrate`.

### history-store

| Terraform | Block | CloudFormation | Kind |
|---|---|---|---|
| `module.kms` -> `aws_kms_key.this`, `aws_kms_alias.this` | `kms-key` | `HistoryKey`, `HistoryKeyAlias` | 1:1 |
| `module.table` -> `aws_dynamodb_table` | `dynamodb-table` | `HistoryTable` (`AWS::DynamoDB::Table`) | 1:1 |
| `prevent_destroy` of the unit | - | `DeletionPolicy: RetainExceptOnCreate`, `UpdateReplacePolicy: Retain`, and no delete path | Property |

### security

| Terraform | Block | CloudFormation | Kind |
|---|---|---|---|
| `module.kms` -> `aws_kms_key.this` | `kms-key` | `KeyDev`, `KeyProd` (`AWS::KMS::Key`) | 1:1 |
| `module.kms` -> `aws_kms_alias.this` | `kms-key` | `KeyAliasDev`, `KeyAliasProd` (`AWS::KMS::Alias`) | 1:1 |
| `module.alerts` -> `aws_sns_topic.this` | `sns-topic` | `AlertsTopic` (`AWS::SNS::Topic`) | 1:1 |
| `module.alerts` -> `aws_sns_topic_policy.this` | `sns-topic` | `AlertsTopicPolicy` (`AWS::SNS::TopicPolicy`) | 1:1 |
| `module.alerts` -> `aws_sns_topic_subscription.email` | `sns-topic` | `AlertsEmailSubscription` (`AWS::SNS::Subscription`) | 1:1 |
| `module.dead_letter` -> `aws_sqs_queue.this` | `sqs-queue` | `DeadLetterQueue` (`AWS::SQS::Queue`) | 1:1 |
| `module.dead_letter` -> `aws_sqs_queue_policy.this` | `sqs-queue` | `DeadLetterQueuePolicy` (`AWS::SQS::QueuePolicy`) | 1:1 |
| `module.dead_letter` -> `aws_cloudwatch_metric_alarm.not_empty` | `sqs-queue` | `DeadLetterQueueAlarm` (`AWS::CloudWatch::Alarm`) | 1:1 |

### network

| Terraform | Block | CloudFormation | Kind |
|---|---|---|---|
| `module.vpc` -> `aws_vpc.this` | `vpc` | `Vpc` (`AWS::EC2::VPC`) | 1:1 |
| `module.vpc` -> `aws_subnet.public`, `aws_subnet.private` | `vpc` | `PublicSubnetA`/`B`, `PrivateSubnetA`/`B` (`AWS::EC2::Subnet`) | 1:1 |
| `module.vpc` -> `aws_internet_gateway.this` | `vpc` | `InternetGateway` (`AWS::EC2::InternetGateway`) | 1:1 |
| `vpc_id` of `aws_internet_gateway.this` | `vpc` | `InternetGatewayAttachment` (`AWS::EC2::VPCGatewayAttachment`) | Property |
| `module.vpc` -> `aws_route_table.public`, `aws_route_table.private` | `vpc` | `PublicRouteTable`, `PrivateRouteTable` (`AWS::EC2::RouteTable`) | 1:1 |
| `module.vpc` -> `aws_route.public_default` | `vpc` | `PublicInternetRoute` (`AWS::EC2::Route`) | 1:1 |
| `module.vpc` -> `aws_route_table_association.public` | `vpc` | `PublicSubnetARouteTableAssociation`, `PublicSubnetBRouteTableAssociation` | 1:1 |
| `module.vpc` -> `aws_route_table_association.private` | `vpc` | `PrivateSubnetARouteTableAssociation`, `PrivateSubnetBRouteTableAssociation` | 1:1 |
| `module.vpc` -> `aws_vpc_endpoint.s3` | `vpc` | `S3Endpoint` (`AWS::EC2::VPCEndpoint`) | 1:1 |
| `aws_vpc_endpoint.dynamodb` | component | `DynamoDbEndpoint` (`AWS::EC2::VPCEndpoint`) | 1:1 |
| `module.vpc` -> `aws_eip.nat` | `vpc` | `NatEip` (`AWS::EC2::EIP`) | 1:1 |
| `module.vpc` -> `aws_default_security_group.this` | `vpc` | No resource; the deploy script locks the default group | Terraform only |
| `module.sg_*` -> `aws_security_group.this` | `security-group` | `AlbSecurityGroup`, `SvcSecurityGroup`, `JobSecurityGroup`, `DbSecurityGroup` (`AWS::EC2::SecurityGroup`) | 1:1 |
| `module.sg_*` -> `aws_vpc_security_group_ingress_rule.this` | `security-group` | `SvcFromAlbIngress`, `DbFromSvcIngress`, `DbFromJobIngress` (`AWS::EC2::SecurityGroupIngress`) | 1:1 |
| `module.sg_*` -> `aws_vpc_security_group_egress_rule.this` | `security-group` | `AlbToSvcEgress`, `SvcToDbEgress`, `JobToDbEgress` (`AWS::EC2::SecurityGroupEgress`) | 1:1 |
| Internet and HTTPS rules of the same two rule resources | `security-group` | `SecurityGroupIngress` / `SecurityGroupEgress` of the group | Property |

### nat-scheduler

| Terraform | Block | CloudFormation | Kind |
|---|---|---|---|
| `module.function` -> `aws_lambda_function.this` | `lambda-function` | `NatSchedulerFunction` (`AWS::Serverless::Function`) | SAM |
| `module.function` -> `aws_iam_role.this`, `aws_iam_role_policy.this` | `lambda-function` | `FunctionRole` (`AWS::IAM::Role`, with `Policies`) | 1:1, Property |
| `module.function` -> `aws_cloudwatch_log_group.this` | `lambda-function` | `FunctionLogGroup` (`AWS::Logs::LogGroup`) | 1:1 |
| `module.function` -> `aws_cloudwatch_metric_alarm.this` | `lambda-function` | `ErrorsAlarm` (`AWS::CloudWatch::Alarm`) | 1:1 |
| `module.schedules` -> `aws_iam_role.schedules`, `aws_iam_role_policy.schedules` | `nat-scheduler` | `SchedulerRole` (`AWS::IAM::Role`, with `Policies`) | 1:1, Property |
| `module.schedules` -> `aws_scheduler_schedule.this` | `nat-scheduler` | `OffSchedule`, `OnSchedule` (`AWS::Scheduler::Schedule`) | 1:1 |

### registry and storage

| Terraform | Block | CloudFormation | Kind |
|---|---|---|---|
| `module.repository` -> `aws_ecr_repository.this` | `ecr-repository` | `Repository<Img>` (`AWS::ECR::Repository`) | 1:1 |
| `module.repository` -> `aws_ecr_lifecycle_policy.this` | `ecr-repository` | `LifecyclePolicy` of the repository | Property |
| `module.ingest_bucket` -> `aws_s3_bucket.this` | `s3-bucket` | `IngestBucketDev`, `IngestBucketProd` (`AWS::S3::Bucket`) | 1:1 |
| `aws_s3_bucket_public_access_block.this`, `aws_s3_bucket_ownership_controls.this` | `s3-bucket` | `PublicAccessBlockConfiguration`, `OwnershipControls` | Property |
| `aws_s3_bucket_versioning.this`, `aws_s3_bucket_server_side_encryption_configuration.this` | `s3-bucket` | `VersioningConfiguration`, `BucketEncryption` | Property |
| `aws_s3_bucket_lifecycle_configuration.this`, `aws_s3_bucket_notification.this` | `s3-bucket` | `LifecycleConfiguration`, `NotificationConfiguration` | Property |
| `module.ingest_bucket` -> `aws_s3_bucket_policy.this` | `s3-bucket` | `IngestBucketPolicy` (`AWS::S3::BucketPolicy`) | 1:1 |

### database and db-rotation

| Terraform | Block | CloudFormation | Kind |
|---|---|---|---|
| `module.database` -> `aws_db_subnet_group.this` | `rds-postgres` | `SubnetGroup` (`AWS::RDS::DBSubnetGroup`) | 1:1 |
| `module.database` -> `aws_db_parameter_group.this` | `rds-postgres` | `ParameterGroup` (`AWS::RDS::DBParameterGroup`) | 1:1 |
| `module.database` -> `aws_db_instance.this` | `rds-postgres` | `DbInstanceDev`, `DbInstanceProd` (`AWS::RDS::DBInstance`) | 1:1 |
| `module.database` -> `aws_cloudwatch_log_group.engine` (when exported) | `rds-postgres` | `PostgresqlLogGroup`, `UpgradeLogGroup` (`AWS::Logs::LogGroup`) | 1:1 |
| `module.database` -> `aws_secretsmanager_secret_rotation.master` | `rds-postgres` | `MasterSecretRotation` (`AWS::SecretsManager::RotationSchedule`) | 1:1 |
| `module.alarms` -> `aws_cloudwatch_metric_alarm` x3 | `cloudwatch-alarm` | `DbFreeStorageAlarm`, `DbConnectionsAlarm`, `DbCpuAlarm` (in `nested/database.yaml`) | 1:1 |
| `module.secret` -> `aws_secretsmanager_secret.this` | `secretsmanager-secret` | `AppSecretDev`, `AppSecretProd` (`AWS::SecretsManager::Secret`) | 1:1 |
| `module.secret` -> `aws_secretsmanager_secret_policy.this` | `secretsmanager-secret` | `AppSecretPolicy` (`AWS::SecretsManager::ResourcePolicy`) | 1:1 |
| `aws_secretsmanager_secret_rotation.app` (unit `db-rotation-schedule`) | component | `AppSecretRotation` (`AWS::SecretsManager::RotationSchedule`) | 1:1 |
| `module.function` -> `aws_lambda_function.this` | `lambda-function` | `RotationFunction` (`AWS::Serverless::Function`) | SAM |
| `module.function` -> `aws_iam_role.this`, `aws_iam_role_policy.this` | `lambda-function` | `FunctionRole` (`AWS::IAM::Role`, with `Policies`) | 1:1, Property |
| `module.function` -> `aws_cloudwatch_log_group.this` | `lambda-function` | `FunctionLogGroup` (`AWS::Logs::LogGroup`) | 1:1 |
| `module.function` -> `aws_cloudwatch_metric_alarm.this` | `lambda-function` | `ErrorsAlarm` (`AWS::CloudWatch::Alarm`) | 1:1 |
| `aws_lambda_permission.secrets_manager` | component | `SecretsManagerPermission` (`AWS::Lambda::Permission`) | 1:1 |
| `terraform_data.rotation_function` | component | `DependsOn: SecretsManagerPermission` of `AppSecretRotation` | Property |
| `module.rotation_failed` -> `aws_cloudwatch_event_rule.this`, `aws_cloudwatch_event_target.this` | `eventbridge-rule` | `RotationFailedRule` (`AWS::Events::Rule`, with `Targets`) | 1:1, Property |
| `module.migrate` -> `aws_ecs_task_definition.this` | `ecs-task` | `MigrateTaskDefinition` in `MigrationStack` (`AWS::ECS::TaskDefinition`) | 1:1 |
| `module.migrate` -> `aws_cloudwatch_log_group.this` | `ecs-task` | `MigrateLogGroup` (`AWS::Logs::LogGroup`) | 1:1 |
| `module.migrate` -> `aws_iam_role.execution`, `aws_iam_role_policy.execution` | `ecs-task` | `MigrateExecRole` (`AWS::IAM::Role`, with `Policies`) | 1:1, Property |
| `module.migrate` -> `aws_iam_role.task`, `aws_iam_role_policy.task` | `ecs-task` | `MigrateTaskRole` (`AWS::IAM::Role`, with `Policies`) | 1:1, Property |
| `aws_secretsmanager_secret_policy.master` | component | `MasterSecretPolicy` (`AWS::SecretsManager::ResourcePolicy`) | 1:1 |

### cluster and cache

| Terraform | Block | CloudFormation | Kind |
|---|---|---|---|
| `module.cluster` -> `aws_ecs_cluster.this` | `ecs-cluster` | `Cluster` (`AWS::ECS::Cluster`) | 1:1 |
| `module.sg_cache` -> `aws_security_group.this` | `security-group` | `CacheSecurityGroup` (`AWS::EC2::SecurityGroup`) | 1:1 |
| `module.sg_cache` -> `aws_vpc_security_group_ingress_rule.this` | `security-group` | `SecurityGroupIngress` of `CacheSecurityGroup` | Property |
| `aws_vpc_security_group_egress_rule.services_to_cache` | component | `SvcToCacheEgress` (`AWS::EC2::SecurityGroupEgress`) | 1:1 |
| `module.cache` -> `aws_elasticache_subnet_group.this` | `elasticache-redis` | `SubnetGroup` (`AWS::ElastiCache::SubnetGroup`) | 1:1 |
| `module.cache` -> `aws_elasticache_replication_group.this` | `elasticache-redis` | `ReplicationGroup` (`AWS::ElastiCache::ReplicationGroup`) | 1:1 |

### edge

| Terraform | Block | CloudFormation | Kind |
|---|---|---|---|
| `module.alb` -> `aws_lb.this` | `alb` | `LoadBalancer` (`AWS::ElasticLoadBalancingV2::LoadBalancer`) | 1:1 |
| `module.alb` -> `aws_lb_listener.https`, `aws_lb_listener.http` | `alb` | `HttpsListener`, `HttpListener` (`AWS::ElasticLoadBalancingV2::Listener`) | 1:1 |
| `module.alb` -> `aws_lb_target_group.this` | `alb` | `TargetGroup<Svc>` (`AWS::ElasticLoadBalancingV2::TargetGroup`) | 1:1 |
| `module.alb` -> `aws_lb_listener_rule.this` | `alb` | `PreflightRule<Svc>`, `TokenRule<Svc>` (`AWS::ElasticLoadBalancingV2::ListenerRule`) | 1:1 |
| `module.alb` -> `aws_wafv2_web_acl_association.this` (with a web ACL) | `alb` | `WebAclAssociation` (`AWS::WAFv2::WebACLAssociation`) | 1:1 |
| `aws_ssm_parameter.dns_name`, `aws_ssm_parameter.hosted_zone_id` | component | `DnsNameParameter`, `HostedZoneIdParameter` (`AWS::SSM::Parameter`) | 1:1 |
| `data.aws_ssm_parameter.certificate` | component | Parameter `ApiCertificateArn` of type `AWS::SSM::Parameter::Value<String>` | Reference |
| `data.aws_ssm_parameter.access_logs_bucket` | component | Dynamic reference `{{resolve:ssm:...}}` to the name in `AlbAccessLogsBucketSsmName` | Reference |

### services and ingestion

| Terraform | Block | CloudFormation | Kind |
|---|---|---|---|
| `module.task` -> `aws_ecs_task_definition.this` (services) | `ecs-task` | `TaskDefinition<Svc>` (`AWS::ECS::TaskDefinition`) | 1:1 |
| `module.task` -> `aws_cloudwatch_log_group.this` (services) | `ecs-task` | `LogGroup<Svc>` (`AWS::Logs::LogGroup`) | 1:1 |
| `module.task` -> `aws_iam_role.execution`, `aws_iam_role_policy.execution` | `ecs-task` | `ExecRole<Svc>` (`AWS::IAM::Role`, with `Policies`) | 1:1, Property |
| `module.task` -> `aws_iam_role.task`, `aws_iam_role_policy.task` | `ecs-task` | `TaskRole<Svc>` (`AWS::IAM::Role`, with `Policies`) | 1:1, Property |
| `module.service` -> `aws_ecs_service.this` | `ecs-service` | `Service<Svc>` (`AWS::ECS::Service`) | 1:1 |
| `aws_scheduler_schedule.night` x10 | component | `StopSchedule<Svc>`, `StartSchedule<Svc>` (`AWS::Scheduler::Schedule`) | 1:1 |
| `aws_iam_role.schedules`, `aws_iam_role_policy.schedules` | component | `ScheduleRole` (`AWS::IAM::Role`, with `Policies`) | 1:1, Property |
| `module.task` -> `aws_ecs_task_definition.this` (ingestion) | `ecs-task` | `TaskDefinition` (`AWS::ECS::TaskDefinition`) | 1:1 |
| `module.task` -> `aws_cloudwatch_log_group.this` (ingestion) | `ecs-task` | `LogGroup` (`AWS::Logs::LogGroup`) | 1:1 |
| `module.task` -> execution and task roles with their policies (ingestion) | `ecs-task` | `ExecRole`, `TaskRole` (`AWS::IAM::Role`) | 1:1, Property |
| `aws_iam_role.events`, `aws_iam_role_policy.events` | component | `EventsRole` (`AWS::IAM::Role`, with `Policies`) | 1:1, Property |
| `module.ingest_rule`, `module.task_failed_rule` -> `aws_cloudwatch_event_rule.this` | `eventbridge-rule` | `IngestRule`, `TaskFailedRule` (`AWS::Events::Rule`) | 1:1 |
| `module.ingest_rule`, `module.task_failed_rule` -> `aws_cloudwatch_event_target.this` | `eventbridge-rule` | `Targets` of each rule | Property |

### alarms

| Terraform | Block | CloudFormation | Kind |
|---|---|---|---|
| `module.alarms` -> `aws_cloudwatch_metric_alarm.this["<svc>-cpu"]` | `cloudwatch-alarm` | `ServiceCpuAlarm<Svc>` (`AWS::CloudWatch::Alarm`) | 1:1 |
| `this["<svc>-memory"]` | `cloudwatch-alarm` | `ServiceMemoryAlarm<Svc>` | 1:1 |
| `this["<svc>-healthy-hosts"]` | `cloudwatch-alarm` | `HealthyHostsAlarm<Svc>` | 1:1 |
| `this["alb-5xx"]`, `this["target-5xx"]` | `cloudwatch-alarm` | `Alb5xxAlarm`, `Target5xxAlarm` | 1:1 |
| `this["history-read-throttles"]`, `this["history-write-throttles"]` | `cloudwatch-alarm` | `HistoryReadThrottlesAlarm`, `HistoryWriteThrottlesAlarm` (`dev`) | 1:1 |
| `aws_cloudwatch_alarm_mute_rule.night` | component | `NightMuteRule` (`AWS::CloudWatch::AlarmMuteRule`) | 1:1 |
| `this["ingest-failed-invocations"]` | `cloudwatch-alarm` | `IngestFailedInvocationsAlarm` | 1:1 |

`<svc>` is `add`, `sub`, `mul`, `div` or `history`. The metric dimensions that CloudFormation receives as parameters
(load balancer and target group names, cluster name, ingest rule name) are derived in the component from ARNs.

## Inputs and outputs

Names that differ only in case style (`kms_key_arn` / `KmsKeyArn`) are not listed. The table holds the main pairs whose names
differ in more than that; it is not exhaustive.

| Terraform input or output | CloudFormation parameter or output |
|---|---|
| `env_type`, `region_code` | `EnvironmentType`, `StrippedRegion` |
| `instance_class`, `export_engine_logs` (database) | `InstanceClass`, `EnableDbLogExports` |
| `memory_mb` (task definitions) | `TaskMemory` |
| `cpu` (services, ingestion), `task_cpu` (db-rotation) | `TaskCpu` |
| `task_port` (network, edge) | `ContainerPort`, `TaskPort` |
| `db_host` | `DbEndpointAddress` |
| `data_store` (`DATA_STORE`) | `DataStore` |
| `history_table_name`, `history_table_arn`, `history_kms_key_arn` | `HistoryTableName`, `HistoryTableArn`, `HistoryKmsKeyArn` |
| `stop_schedule`, `start_schedule`, `mute_schedule`, `mute_duration` | `ServicesStopSchedule`, `ServicesStartSchedule`, `AlarmMuteSchedule`, `AlarmMuteDuration` |
| `desired_count` | `ServiceDesiredCount` |
| `allocated_storage`, `backup_retention_days` (database) | `AllocatedStorageGb`, `DbBackupRetentionDays` |
| `deletion_protection` (database, edge) | `DbDeletionProtection`, `AlbDeletionProtection` |
| `node_type` (cache) | `CacheNodeType` |
| `force_destroy` (storage), `force_delete` (registry) | `ForceDestroyData` |
| `processed_retention_days`, `rejected_retention_days`, `reports_retention_days` (storage) | `IngestProcessedRetentionDays`, `IngestRejectedRetentionDays`, `IngestReportsRetentionDays` |
| `off_schedule`, `on_schedule` (nat-scheduler) | `NatOffSchedule`, `NatOnSchedule` |
| `alert_email` (`SUPPORT_EMAIL`) | `AlertEmail` |
| `image_tag` of `migrate` in `db-rotation` (`MIGRATION_IMAGE_TAG`) | `MigrationImageTag` |
| `artifact` (`TG_ARTIFACT_BUCKET` and the zip path) | `CodeUri`, packaged by `sam package` |
| `access_logs_bucket_parameter`, `access_logs_prefix` | `AlbAccessLogsBucketSsmName` (set by the deploy script from `albAccessLogsBucketParameter` in `stacks.json`); prefix from `TagRepoName` and `EnvironmentType` |
| `address`, `identifier`, `master_secret_name` (database) | `EndpointAddress`, `InstanceIdentifier`, `MasterSecretNamePrefix` |
| `repository_urls`, `repository_arns` | `RepositoryUri<Img>`, `RepositoryArnMigrate` |
| `target_group_arns`, `dns_name` (edge) | `TargetGroupArn<Svc>`, `LoadBalancerDnsName` |
| `service_names` | `ServiceName<Svc>` |
| `ingest_rule_arn` | `IngestRuleName` |
| `service_cpu_percent`, `db_connections` and the other thresholds (`alarm_*` in `env.hcl`) | `AlarmServiceCpuPercent`, `AlarmDbConnections` and the other `Alarm*` parameters |
| `function_name` (nat-scheduler), `function_role_arn` (db-rotation) | `NatSchedulerFunctionName`, `RotationFunctionRoleArn` |

Both paths publish the same SSM parameters for the API target: `/<context>/<env>/api-backends/ecs/dns-name` and `hosted-zone-id`.
Terragrunt passes values through `dependency` blocks; CloudFormation through the root templates and, between the roots,
through parameters that the deploy script reads from the stack outputs.

## Only in one tool

CloudFormation only:

- `FlowLogGroup`, `FlowLogRole`, `FlowLog` (`AWS::Logs::LogGroup`, `AWS::IAM::Role`, `AWS::EC2::FlowLog`): prod only.
- `GenerateSecretString` of the application secret: with Terraform, `aws/scripts/secret_seed.py` writes the first value.
- Loopback egress rule of the database and cache groups: Terraform leaves those groups with no egress rule.
- Protections of `prod`: retain and snapshot deletion policies, stack policies and termination protection. The Terraform tree
  holds `dev` only.

Terraform only:

- `aws_default_security_group.this` and `terraform_data.rotation_function`: see the tables above.

Different in `dev`:

- Creation of the application rotation schedule: CloudFormation declares it in the rotation stack of the postgres root,
  which is deployed after the NAT is on; Terraform applies it in its own unit after the migration.
- Sid of the key usage statement: `KeyUsageViaServices` (CloudFormation) and `KeyUsageByAccountPrincipals` (the `kms-key`
  block).

The `dev` environment key of both definitions gives EventBridge its own statement, `EventBridgeToEncryptedTopics`, without a
source account condition. The `prod` key, defined only in CloudFormation, keeps it inside `AwsServiceProducers`
([ADR 0012](adr/0012-four-cloudformation-roots.md)).

Declared by a block and not created by this repository:

- `aws_secretsmanager_secret_version.this` (`secretsmanager-secret`): no secret value is passed.
- `aws_lambda_alias.live` and `aws_lambda_event_source_mapping.queue` (`lambda-function`): no alias and no queue source.

In neither tool: the NAT gateway and the private default route, which the NAT scheduler function creates at run time. The
certificate, the web ACL, the access log bucket, the Cognito user pool and the permissions boundary belong to the account
baseline or to the shared resources.

## Keeping both in step

- A new resource is added in both tools in the same change, and this page gets its row.
- A **Property** row means the change goes to a different place in each tool.
- A change inside a block is made in `nubesegura-terraform-modules`, released as a new tag, then pinned here.
