"""Fel-Engaz AWS CDK Stack (eu-north-1).

Strictly obeys .agent/rules/aws-guardrails.md:
- Region: eu-north-1 (explicitly set in app.py)
- 1 NAT Gateway, 1x t3.small EC2 ECS instance (Amazon Linux 2023), desired_count=1
- Private S3 bucket (BlockPublicAccess.BLOCK_ALL) + modern CloudFront OAC
- ALB-SG: inbound 80/443 from 0.0.0.0/0 ONLY
- ECS-EC2-SG: inbound TCP 8000 ONLY from ALB-SG (no port 22, no 0.0.0.0/0)
- DynamoDB PAY_PER_REQUEST + DESTROY removal policy on dev S3/DynamoDB/ECR
- REST API Gateway (stage 'prod') + Regional WAF attached to ALB and API Gateway
"""

from __future__ import annotations

import os
from pathlib import Path

from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
    aws_apigateway as apigateway,
    aws_autoscaling as autoscaling,
    aws_certificatemanager as acm,
    aws_cloudfront as cloudfront,
    aws_cloudfront_origins as origins,
    aws_cloudwatch as cloudwatch,
    aws_cognito as cognito,
    aws_dynamodb as dynamodb,
    aws_ec2 as ec2,
    aws_ecr as ecr,
    aws_ecs as ecs,
    aws_elasticloadbalancingv2 as elbv2,
    aws_iam as iam,
    aws_lambda as lambda_,
    aws_logs as logs,
    aws_s3 as s3,
    aws_s3_deployment as s3deploy,
    aws_wafv2 as wafv2,
)
from constructs import Construct

SAGEMAKER_ENDPOINT_NAME = "fel-engaz-risk-endpoint"
CUSTOM_DOMAIN = "fel-engaz.duckdns.org"
TLS_CERTIFICATE_ARN = os.environ.get(
    "FEL_ENGAZ_ACM_CERT_ARN",
    "arn:aws:acm:eu-north-1:775981996419:certificate/149680fc-b126-4e16-84fc-1cf65e8cf7fd",
)


class FelEngazStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        infra_dir = Path(__file__).resolve().parent
        repo_root = infra_dir.parent

        # ------------------------------------------------------------------
        # 1. Custom VPC (10.0.0.0/16, 2 AZs, EXACTLY 1 NAT Gateway + FREE Gateways)
        # ------------------------------------------------------------------
        vpc = ec2.Vpc(
            self,
            "FelEngazVpc",
            vpc_name="fel-engaz-vpc",
            ip_addresses=ec2.IpAddresses.cidr("10.0.0.0/16"),
            max_azs=2,
            nat_gateways=1,
            subnet_configuration=[
                ec2.SubnetConfiguration(
                    name="Public",
                    subnet_type=ec2.SubnetType.PUBLIC,
                    cidr_mask=24,
                ),
                ec2.SubnetConfiguration(
                    name="Private",
                    subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS,
                    cidr_mask=24,
                ),
            ],
        )

        vpc.add_gateway_endpoint(
            "S3GatewayEndpoint",
            service=ec2.GatewayVpcEndpointAwsService.S3,
        )
        vpc.add_gateway_endpoint(
            "DynamoDbGatewayEndpoint",
            service=ec2.GatewayVpcEndpointAwsService.DYNAMODB,
        )

        # ------------------------------------------------------------------
        # 2. Strict Security Groups (ALB-SG & ECS-EC2-SG)
        # ------------------------------------------------------------------
        alb_sg = ec2.SecurityGroup(
            self,
            "AlbSecurityGroup",
            vpc=vpc,
            security_group_name="ALB-SG",
            description="Inbound 80/443 from 0.0.0.0/0 ONLY for Fel-Engaz ALB",
            allow_all_outbound=True,
        )
        alb_sg.add_ingress_rule(
            ec2.Peer.any_ipv4(),
            ec2.Port.tcp(80),
            "Allow HTTP from internet",
        )
        alb_sg.add_ingress_rule(
            ec2.Peer.any_ipv4(),
            ec2.Port.tcp(443),
            "Allow HTTPS from internet",
        )

        ecs_sg = ec2.SecurityGroup(
            self,
            "EcsEc2SecurityGroup",
            vpc=vpc,
            security_group_name="ECS-EC2-SG",
            description="Inbound TCP 8000 ONLY from ALB-SG (no SSH, no 0.0.0.0/0)",
            allow_all_outbound=True,
        )
        ecs_sg.add_ingress_rule(
            alb_sg,
            ec2.Port.tcp(8000),
            "Allow app traffic on TCP 8000 strictly from ALB-SG",
        )

        # ------------------------------------------------------------------
        # 3. Private S3 Static Assets Bucket + Modern CloudFront OAC
        # ------------------------------------------------------------------
        assets_bucket = s3.Bucket(
            self,
            "AssetsBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
            lifecycle_rules=[
                s3.LifecycleRule(
                    id="ExpireUploadedDrafts30Days",
                    prefix="uploads/",
                    expiration=Duration.days(30),
                )
            ],
        )

        s3deploy.BucketDeployment(
            self,
            "DeployStaticAssets",
            sources=[s3deploy.Source.asset(str(infra_dir / "static"))],
            destination_bucket=assets_bucket,
            destination_key_prefix="static",
        )

        distribution = cloudfront.Distribution(
            self,
            "AssetsDistribution",
            comment="Fel-Engaz static assets CDN with modern OAC",
            default_behavior=cloudfront.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(assets_bucket),
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                cache_policy=cloudfront.CachePolicy.CACHING_OPTIMIZED,
            ),
        )

        # ------------------------------------------------------------------
        # 4. DynamoDB On-Demand Tables (PAY_PER_REQUEST, DESTROY)
        # ------------------------------------------------------------------
        duels_table = dynamodb.Table(
            self,
            "DuelsTable",
            table_name="FelEngaz_Duels",
            partition_key=dynamodb.Attribute(
                name="duel_id",
                type=dynamodb.AttributeType.STRING,
            ),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.DESTROY,
        )

        users_table = dynamodb.Table(
            self,
            "UsersTable",
            table_name="FelEngaz_Users",
            partition_key=dynamodb.Attribute(
                name="user_id",
                type=dynamodb.AttributeType.STRING,
            ),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.DESTROY,
        )

        # ------------------------------------------------------------------
        # 5. Private ECR Repository
        # ------------------------------------------------------------------
        ecr_repo = ecr.Repository(
            self,
            "AppEcrRepo",
            repository_name="fel-engaz-app",
            removal_policy=RemovalPolicy.DESTROY,
            empty_on_delete=True,
        )

        # ------------------------------------------------------------------
        # 5b. Amazon Cognito User Pool & Client (eu-north-1)
        # ------------------------------------------------------------------
        user_pool = cognito.UserPool(
            self,
            "FelEngazUserPool",
            user_pool_name="fel-engaz-users",
            self_sign_up_enabled=True,
            sign_in_aliases=cognito.SignInAliases(username=True, email=True),
            auto_verify=cognito.AutoVerifiedAttrs(email=True),
            password_policy=cognito.PasswordPolicy(
                min_length=8,
                require_lowercase=True,
                require_uppercase=True,
                require_digits=True,
                require_symbols=False,
            ),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY,
            removal_policy=RemovalPolicy.DESTROY,
        )

        user_pool_client = user_pool.add_client(
            "FelEngazWebClient",
            user_pool_client_name="fel-engaz-web-client",
            generate_secret=False,
            auth_flows=cognito.AuthFlow(
                user_password=True,
                admin_user_password=True,
            ),
        )

        # ------------------------------------------------------------------
        # 6. Lambda Scorer + API Gateway REST API (stage 'prod')
        # ------------------------------------------------------------------
        sagemaker_endpoint_arn = (
            f"arn:aws:sagemaker:{self.region}:{self.account}:endpoint/{SAGEMAKER_ENDPOINT_NAME}"
        )

        scorer_fn = lambda_.Function(
            self,
            "ScorerFunction",
            function_name="fel-engaz-scorer",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="scorer.lambda_handler",
            code=lambda_.Code.from_asset(str(repo_root / "lambda")),
            timeout=Duration.seconds(25),
            memory_size=256,
            log_retention=logs.RetentionDays.ONE_WEEK,
            environment={
                "SAGEMAKER_ENDPOINT_NAME": SAGEMAKER_ENDPOINT_NAME,
                "GROQ_API_KEY": os.environ.get("GROQ_API_KEY", ""),
            },
        )
        scorer_fn.add_to_role_policy(
            iam.PolicyStatement(
                actions=["sagemaker:InvokeEndpoint"],
                resources=[sagemaker_endpoint_arn],
            )
        )

        cloudwatch.Alarm(
            self,
            "ScorerLambdaErrorsAlarm",
            alarm_name="fel-engaz-lambda-errors",
            alarm_description="Alert when fel-engaz-scorer Lambda records >= 1 error in 5 minutes",
            metric=scorer_fn.metric_errors(period=Duration.minutes(5)),
            threshold=1,
            evaluation_periods=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )

        api = apigateway.RestApi(
            self,
            "FelEngazApi",
            rest_api_name="fel-engaz-api",
            description="Fel-Engaz REST API for clause risk scoring and negotiation simulation",
            deploy_options=apigateway.StageOptions(
                stage_name="prod",
                throttling_rate_limit=50,
                throttling_burst_limit=100,
            ),
            default_cors_preflight_options=apigateway.CorsOptions(
                allow_origins=apigateway.Cors.ALL_ORIGINS,
                allow_methods=["POST", "OPTIONS"],
                allow_headers=["Content-Type", "Authorization", "X-Requested-With"],
            ),
        )

        score_resource = api.root.add_resource("score-clause")
        score_resource.add_method(
            "POST",
            apigateway.LambdaIntegration(scorer_fn, proxy=True),
        )

        # ------------------------------------------------------------------
        # 7. ECS Cluster (1x t3.small AL2023 in Private Subnets) + ALB + Placeholder Task
        # ------------------------------------------------------------------
        cluster = ecs.Cluster(
            self,
            "FelEngazCluster",
            cluster_name="fel-engaz-cluster",
            vpc=vpc,
        )

        asg_role = iam.Role(
            self,
            "EcsInstanceRole",
            assumed_by=iam.ServicePrincipal("ec2.amazonaws.com"),
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name(
                    "AmazonSSMManagedInstanceCore"
                ),
                iam.ManagedPolicy.from_aws_managed_policy_name(
                    "service-role/AmazonEC2ContainerServiceforEC2Role"
                ),
            ],
        )

        ecs_user_data = ec2.UserData.for_linux()
        ecs_user_data.add_commands(
            f"echo ECS_CLUSTER={cluster.cluster_name} >> /etc/ecs/ecs.config"
        )

        launch_template = ec2.LaunchTemplate(
            self,
            "EcsLaunchTemplate",
            instance_type=ec2.InstanceType("t3.small"),
            machine_image=ecs.EcsOptimizedImage.amazon_linux2023(),
            security_group=ecs_sg,
            role=asg_role,
            user_data=ecs_user_data,
            require_imdsv2=True,
        )

        asg = autoscaling.AutoScalingGroup(
            self,
            "EcsAsg",
            vpc=vpc,
            vpc_subnets=ec2.SubnetSelection(
                subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS
            ),
            launch_template=launch_template,
            min_capacity=1,
            max_capacity=1,
            desired_capacity=1,
        )

        capacity_provider = ecs.AsgCapacityProvider(
            self,
            "EcsCapacityProvider",
            auto_scaling_group=asg,
            enable_managed_termination_protection=False,
        )
        cluster.add_asg_capacity_provider(capacity_provider)

        task_role = iam.Role(
            self,
            "EcsTaskRole",
            assumed_by=iam.ServicePrincipal("ecs-tasks.amazonaws.com"),
        )
        duels_table.grant_read_write_data(task_role)
        users_table.grant_read_write_data(task_role)
        assets_bucket.grant_read_write(task_role)
        task_role.add_to_policy(
            iam.PolicyStatement(
                actions=[
                    "cognito-idp:AdminConfirmSignUp",
                    "cognito-idp:AdminGetUser",
                ],
                resources=[user_pool.user_pool_arn],
            )
        )

        task_log_group = logs.LogGroup(
            self,
            "AppLogGroup",
            log_group_name="/ecs/fel-engaz-app",
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=RemovalPolicy.DESTROY,
        )

        task_def = ecs.Ec2TaskDefinition(
            self,
            "AppTaskDef",
            family="fel-engaz-app",
            network_mode=ecs.NetworkMode.BRIDGE,
            task_role=task_role,
        )

        container = task_def.add_container(
            "FelEngazWeb",
            image=ecs.ContainerImage.from_ecr_repository(ecr_repo, "latest"),
            cpu=512,
            memory_limit_mib=768,
            environment={
                "AWS_REGION": self.region,
                "DUELS_TABLE": duels_table.table_name,
                "USERS_TABLE": users_table.table_name,
                "ASSETS_BUCKET": assets_bucket.bucket_name,
                "API_GATEWAY_URL": api.url,
                "CLOUDFRONT_URL": f"https://{distribution.distribution_domain_name}",
                "COGNITO_USER_POOL_ID": user_pool.user_pool_id,
                "COGNITO_CLIENT_ID": user_pool_client.user_pool_client_id,
                "SESSION_SECRET": os.environ.get(
                    "SESSION_SECRET", "fel-engaz-mvp-hmac-signing-key-eu-north-1"
                ),
            },
            logging=ecs.LogDrivers.aws_logs(
                stream_prefix="fel-engaz",
                log_group=task_log_group,
            ),
        )
        container.add_port_mappings(
            ecs.PortMapping(
                container_port=8000,
                host_port=8000,
                protocol=ecs.Protocol.TCP,
            )
        )

        ecs_service = ecs.Ec2Service(
            self,
            "FelEngazService",
            service_name="fel-engaz-service",
            cluster=cluster,
            task_definition=task_def,
            desired_count=1,
            min_healthy_percent=0,
            max_healthy_percent=100,
            circuit_breaker=ecs.DeploymentCircuitBreaker(rollback=True),
            capacity_provider_strategies=[
                ecs.CapacityProviderStrategy(
                    capacity_provider=capacity_provider.capacity_provider_name,
                    weight=1,
                )
            ],
        )

        alb = elbv2.ApplicationLoadBalancer(
            self,
            "FelEngazAlb",
            load_balancer_name="fel-engaz-alb",
            vpc=vpc,
            internet_facing=True,
            security_group=alb_sg,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC),
        )

        target_group = elbv2.ApplicationTargetGroup(
            self,
            "FelEngazTargetGroup",
            vpc=vpc,
            port=8000,
            protocol=elbv2.ApplicationProtocol.HTTP,
            target_type=elbv2.TargetType.INSTANCE,
            health_check=elbv2.HealthCheck(
                path="/health",
                port="8000",
                healthy_http_codes="200",
                interval=Duration.seconds(30),
                timeout=Duration.seconds(5),
                healthy_threshold_count=2,
                unhealthy_threshold_count=3,
            ),
        )
        ecs_service.attach_to_application_target_group(target_group)

        tls_cert = acm.Certificate.from_certificate_arn(
            self,
            "FelEngazTlsCert",
            TLS_CERTIFICATE_ARN,
        )

        alb.add_listener(
            "HttpsListener",
            port=443,
            open=False,
            certificates=[tls_cert],
            default_target_groups=[target_group],
        )

        alb.add_listener(
            "HttpListener",
            port=80,
            open=False,
            default_action=elbv2.ListenerAction.redirect(
                protocol="HTTPS",
                port="443",
                permanent=True,
            ),
        )

        # ------------------------------------------------------------------
        # 8. Regional AWS WAF (eu-north-1) attached to ALB + API Gateway 'prod'
        #    with Custom JSON 403 Response Body
        # ------------------------------------------------------------------
        custom_403_json = wafv2.CfnWebACL.CustomResponseProperty(
            response_code=403,
            custom_response_body_key="fel-engaz-blocked-json",
        )

        regional_waf = wafv2.CfnWebACL(
            self,
            "RegionalWebAcl",
            name="fel-engaz-regional-waf",
            scope="REGIONAL",
            default_action=wafv2.CfnWebACL.DefaultActionProperty(allow={}),
            custom_response_bodies={
                "fel-engaz-blocked-json": wafv2.CfnWebACL.CustomResponseBodyProperty(
                    content='{"error":"Blocked by Fel-Engaz AWS WAF","status":403,"protection":"SQLi / OWASP / Rate-Limit"}',
                    content_type="APPLICATION_JSON",
                )
            },
            visibility_config=wafv2.CfnWebACL.VisibilityConfigProperty(
                cloud_watch_metrics_enabled=True,
                metric_name="FelEngazRegionalWaf",
                sampled_requests_enabled=True,
            ),
            rules=[
                wafv2.CfnWebACL.RuleProperty(
                    name="AWSManagedRulesCommonRuleSet",
                    priority=1,
                    override_action=wafv2.CfnWebACL.OverrideActionProperty(count={}),
                    statement=wafv2.CfnWebACL.StatementProperty(
                        managed_rule_group_statement=wafv2.CfnWebACL.ManagedRuleGroupStatementProperty(
                            vendor_name="AWS",
                            name="AWSManagedRulesCommonRuleSet",
                            rule_action_overrides=[
                                wafv2.CfnWebACL.RuleActionOverrideProperty(
                                    name="SizeRestrictions_BODY",
                                    action_to_use=wafv2.CfnWebACL.RuleActionProperty(allow={}),
                                )
                            ],
                        )
                    ),
                    visibility_config=wafv2.CfnWebACL.VisibilityConfigProperty(
                        cloud_watch_metrics_enabled=True,
                        metric_name="CommonRuleSet",
                        sampled_requests_enabled=True,
                    ),
                ),
                wafv2.CfnWebACL.RuleProperty(
                    name="AWSManagedRulesSQLiRuleSet",
                    priority=2,
                    override_action=wafv2.CfnWebACL.OverrideActionProperty(count={}),
                    statement=wafv2.CfnWebACL.StatementProperty(
                        managed_rule_group_statement=wafv2.CfnWebACL.ManagedRuleGroupStatementProperty(
                            vendor_name="AWS",
                            name="AWSManagedRulesSQLiRuleSet",
                        )
                    ),
                    visibility_config=wafv2.CfnWebACL.VisibilityConfigProperty(
                        cloud_watch_metrics_enabled=True,
                        metric_name="SQLiRuleSet",
                        sampled_requests_enabled=True,
                    ),
                ),
                wafv2.CfnWebACL.RuleProperty(
                    name="BlockManagedMatchesWithJson",
                    priority=3,
                    action=wafv2.CfnWebACL.RuleActionProperty(
                        block=wafv2.CfnWebACL.BlockActionProperty(
                            custom_response=custom_403_json
                        )
                    ),
                    statement=wafv2.CfnWebACL.StatementProperty(
                        or_statement=wafv2.CfnWebACL.OrStatementProperty(
                            statements=[
                                wafv2.CfnWebACL.StatementProperty(
                                    label_match_statement=wafv2.CfnWebACL.LabelMatchStatementProperty(
                                        scope="NAMESPACE",
                                        key="awswaf:managed:aws:sql-database:",
                                    )
                                ),
                                wafv2.CfnWebACL.StatementProperty(
                                    label_match_statement=wafv2.CfnWebACL.LabelMatchStatementProperty(
                                        scope="NAMESPACE",
                                        key="awswaf:managed:aws:core-rule-set:",
                                    )
                                ),
                            ]
                        )
                    ),
                    visibility_config=wafv2.CfnWebACL.VisibilityConfigProperty(
                        cloud_watch_metrics_enabled=True,
                        metric_name="BlockManagedMatchesWithJson",
                        sampled_requests_enabled=True,
                    ),
                ),
                wafv2.CfnWebACL.RuleProperty(
                    name="RateLimit100Per5Min",
                    priority=4,
                    action=wafv2.CfnWebACL.RuleActionProperty(
                        block=wafv2.CfnWebACL.BlockActionProperty(
                            custom_response=custom_403_json
                        )
                    ),
                    statement=wafv2.CfnWebACL.StatementProperty(
                        rate_based_statement=wafv2.CfnWebACL.RateBasedStatementProperty(
                            limit=1500,
                            aggregate_key_type="IP",
                            scope_down_statement=wafv2.CfnWebACL.StatementProperty(
                                not_statement=wafv2.CfnWebACL.NotStatementProperty(
                                    statement=wafv2.CfnWebACL.StatementProperty(
                                        or_statement=wafv2.CfnWebACL.OrStatementProperty(
                                            statements=[
                                                wafv2.CfnWebACL.StatementProperty(
                                                    byte_match_statement=wafv2.CfnWebACL.ByteMatchStatementProperty(
                                                        search_string="/health",
                                                        positional_constraint="EXACTLY",
                                                        field_to_match=wafv2.CfnWebACL.FieldToMatchProperty(
                                                            uri_path={}
                                                        ),
                                                        text_transformations=[
                                                            wafv2.CfnWebACL.TextTransformationProperty(
                                                                priority=0, type="NONE"
                                                            )
                                                        ],
                                                    )
                                                ),
                                                wafv2.CfnWebACL.StatementProperty(
                                                    byte_match_statement=wafv2.CfnWebACL.ByteMatchStatementProperty(
                                                        search_string="/static/",
                                                        positional_constraint="STARTS_WITH",
                                                        field_to_match=wafv2.CfnWebACL.FieldToMatchProperty(
                                                            uri_path={}
                                                        ),
                                                        text_transformations=[
                                                            wafv2.CfnWebACL.TextTransformationProperty(
                                                                priority=0, type="NONE"
                                                            )
                                                        ],
                                                    )
                                                ),
                                            ]
                                        )
                                    )
                                )
                            ),
                        )
                    ),
                    visibility_config=wafv2.CfnWebACL.VisibilityConfigProperty(
                        cloud_watch_metrics_enabled=True,
                        metric_name="RateLimit100",
                        sampled_requests_enabled=True,
                    ),
                ),
            ],
        )

        wafv2.CfnWebACLAssociation(
            self,
            "WafAlbAssociation",
            web_acl_arn=regional_waf.attr_arn,
            resource_arn=alb.load_balancer_arn,
        )

        api_stage_arn = (
            f"arn:aws:apigateway:{self.region}::/restapis/{api.rest_api_id}/stages/prod"
        )
        waf_api_assoc = wafv2.CfnWebACLAssociation(
            self,
            "WafApiGatewayAssociation",
            web_acl_arn=regional_waf.attr_arn,
            resource_arn=api_stage_arn,
        )
        waf_api_assoc.node.add_dependency(api.deployment_stage)

        # ------------------------------------------------------------------
        # 9. Stack Outputs
        # ------------------------------------------------------------------
        CfnOutput(
            self,
            "AlbUrl",
            value=f"http://{alb.load_balancer_dns_name}",
        )
        CfnOutput(
            self,
            "HttpsUrl",
            value=f"https://{CUSTOM_DOMAIN}",
        )
        CfnOutput(
            self,
            "AcmCertificateArn",
            value=TLS_CERTIFICATE_ARN,
        )
        CfnOutput(
            self,
            "CloudFrontUrl",
            value=f"https://{distribution.distribution_domain_name}",
        )
        CfnOutput(
            self,
            "ApiGatewayUrl",
            value=api.url,
        )
        CfnOutput(
            self,
            "EcrRepoUri",
            value=ecr_repo.repository_uri,
        )
        CfnOutput(
            self,
            "AssetsBucketName",
            value=assets_bucket.bucket_name,
        )
        CfnOutput(
            self,
            "EcsClusterName",
            value=cluster.cluster_name,
        )
        CfnOutput(
            self,
            "EcsServiceName",
            value=ecs_service.service_name,
        )
        CfnOutput(
            self,
            "TaskDefFamily",
            value=task_def.family,
        )
        CfnOutput(
            self,
            "CognitoUserPoolId",
            value=user_pool.user_pool_id,
        )
        CfnOutput(
            self,
            "CognitoUserPoolClientId",
            value=user_pool_client.user_pool_client_id,
        )
