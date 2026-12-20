# Fel-Engaz AWS Guardrails (HARD RULES)

These rules MUST be obeyed in every step of designing, coding, synthesizing, and deploying **Fel-Engaz**.

## Project & Environment Context
- **Application**: Fel-Engaz (6-page contract negotiation & clause-risk simulator MVP)
- **AWS Project (Account)**: `775981996419`
- **AWS CLI Profile**: `future-startup`
- **Target Region**: `eu-north-1` (strictly — ONLY CloudFront WAF uses `us-east-1` via AWS Console)
- **Budget**: Free Plan (`$177` remaining)

## Strict Budget & Free Plan Rules
- **NEVER** provision Amazon Bedrock AgentCore (Paid Plan only).
- **NEVER** invoke third-party AWS Marketplace models such as Anthropic Claude (use first-party Amazon Nova/Titan models or Groq API inside Lambda instead).
- Use **EXACTLY 1** NAT Gateway (`nat_gateways=1`) and **EXACTLY 1** EC2 instance (`t3.small`) for ECS cluster capacity.
- Use **Amazon SageMaker Serverless Inference ONLY** (**NEVER** Real-Time endpoints).
- Use **Amazon DynamoDB On-Demand** (`PAY_PER_REQUEST`).
- Set `removal_policy=DESTROY` and `auto_delete_objects=True` on dev S3, DynamoDB, and ECR resources so `cdk destroy` works cleanly.

## Strict Security Rules
- Keep all S3 buckets **100% private** (`BlockPublicAccess.BLOCK_ALL`).
- Use modern CDK CloudFront OAC: `origins.S3BucketOrigin.with_origin_access_control(bucket)` (**NEVER** deprecated `S3Origin` or OAI).
- `ALB-SG`: inbound ports `80` and `443` from `0.0.0.0/0` **ONLY**.
- `ECS-EC2-SG`: inbound port `8000` **ONLY** from `ALB-SG` (**NO** port `22`, **NO** `0.0.0.0/0`).

## ECS & WAF Rules
- Use `ecs.EcsOptimizedImage.amazon_linux2023()` (**NEVER** Amazon Linux 2) and `desired_count=1` on `t3.small`.
- API Gateway **MUST** be a REST API (`apigateway.RestApi`) so Regional WAF attaches to the stage ARN format:
  `arn:aws:apigateway:eu-north-1::/restapis/{rest_api_id}/stages/prod` (double colon, **NO** account ID).

## Deployment Workflow Rules
- **ALWAYS** run `cdk synth` before `cdk deploy`.
- **ALWAYS** get explicit user approval before running `cdk deploy`.
