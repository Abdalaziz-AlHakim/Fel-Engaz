# Fel-Engaz — AWS Cloud Architecture & Engineering Technical Report

**Project:** Fel-Engaz — B2B SaaS Contract Negotiation & Clause-Risk Simulator MVP  
**AWS Project (Account):** `775981996419` (CLI Profile: `future-startup`)  
**Selected Region:** `eu-north-1` (Stockholm) — Global CloudFront WAF only in `us-east-1`  
**Plan & Budget Constraint:** AWS Free Plan (`$177.23` remaining credits), `<6-hour` sprint delivery  
**Date:** December 20, 2026  

---

## 1. Executive Summary & Project Goal

### Problem & Solution
Early-stage founders, software engineers, and procurement leads frequently sign B2B SaaS and IT vendor contracts containing hidden commercial and legal traps—zero-month vendor liability caps, 120-day multi-year auto-renewal lock-ins, unrestricted AI model training on customer data, and missing uptime SLAs. **Fel-Engaz** is a 6-page interactive contract negotiation and clause-risk simulator that trains users to spot and redline risky clauses under realistic counterparty pushback before real money is on the line.

Every redline submitted in the simulator is evaluated in real time by a dual-engine scoring pipeline:
1. **Supervised ML Risk Classifier (Amazon SageMaker Serverless Inference — `RF-v3`):** A `ColumnTransformer` (`TfidfVectorizer(ngram_range=(1,3), sublinear_tf=True)` + `OneHotEncoder` + numeric features) feeding a `RandomForestClassifier` trained on **40,000 balanced synthetic SaaS clauses** (`32,000` train / `8,000` zero-leakage held-out template family test, including subtle "polite trap" paraphrases, mixed-signal boundary clauses, negations, and hard-negative safe clauses) across 6 categories (`liability`, `auto_renewal`, `termination`, `data_ip`, `sla_ops`, `commercial_payment`), achieving **`94.37%` zero-leakage holdout test accuracy**, **`0.9442` macro F1**, and **`9/10` adversarial benchmark pass rate** (`ml/eval_report.json`). Returns a calibrated `0–100` risk score, risk label (`Safe`, `Warning`, `High Risk`, `Critical`), class probabilities, and triggered risk flags.
2. **Turn-Aware Guarded AI Counterparty (AWS Lambda + Groq `openai/gpt-oss-20b`):** Enforces deterministic Python hard-floor rules across a strict **5-turn duel cap (`1..5`)** (holding firm on Turns 1–2 and scaling concessions on Turns 3–5), an out-of-scope legal abstention guardrail, and prior-turn context awareness (`prior_context`: `previous_risk_score`, `previous_clause_text`, `previous_flags`, `turn_history_summary`). Generates concise vendor counsel replies and counter-redlines via Groq (`openai/gpt-oss-20b` primary, `openai/gpt-oss-120b` secondary, delta-aware deterministic Python fallback if unavailable).

### Non-Legal-Advice Guardrail
Fel-Engaz displays a persistent **Training Simulator Disclaimer** in the header of every page and enforces an automated abstention guardrail inside `lambda/scorer.py` (`check_abstention`) that detects non-SaaS legal domains (criminal defense, family law, immigration, medical malpractice, residential leases, tax evasion, probate) and declines to negotiate them.

### Live Entry Points & Core Resource Table

| Component | Live Endpoint / Identifier | Region |
|---|---|---|
| **Web App (ALB)** | `http://fel-engaz-alb-171198445.eu-north-1.elb.amazonaws.com` | `eu-north-1` |
| **Static CDN (CloudFront OAC)** | `https://d1veu9pf67p60w.cloudfront.net` (Dist ID: `E1HGFPN5B4VY6J`) | Global / Edge |
| **Scoring API (REST API Gateway)** | `https://x8anlnh63g.execute-api.eu-north-1.amazonaws.com/prod/` (`POST /score-clause`) | `eu-north-1` |
| **Container Registry (Private ECR)** | `775981996419.dkr.ecr.eu-north-1.amazonaws.com/fel-engaz-app` | `eu-north-1` |
| **Private Static & Uploads S3 Bucket** | `felengazstack-assetsbucket5cb76180-ajq0zxqxes27` | `eu-north-1` |
| **Private ML Artifacts S3 Bucket** | `fel-engaz-ml-775981996419` | `eu-north-1` |
| **DynamoDB Tables (On-Demand)** | `FelEngaz_Duels` (PK: `duel_id`), `FelEngaz_Users` (PK: `user_id`) | `eu-north-1` |
| **Amazon Cognito User Pool** | Pool: `eu-north-1_YkMbdSoLO` (`fel-engaz-users`), Client: `7bp7abgufjcqsfm2bac4odi058` | `eu-north-1` |
| **SageMaker Serverless Endpoint** | `fel-engaz-risk-endpoint` (`3072 MB`, `max_concurrency=5`, `InService`) | `eu-north-1` |
| **ECS Cluster / Service** | `fel-engaz-cluster` / `fel-engaz-service` (Task Def: `fel-engaz-app`) | `eu-north-1` |
| **Regional WAF Web ACL** | `fel-engaz-regional-waf` (ALB + API Gateway `prod`, Custom JSON `403`) | `eu-north-1` |
| **Global WAF Web ACL** | `fel-engaz-cloudfront-waf` (CloudFront `E1HGFPN5B4VY6J`) | `us-east-1` |
| **CI/CD Pipeline** | `.github/workflows/deploy-aws.yml` (GitHub Actions -> ECR -> ECS -> `/health`) | `eu-north-1` |

---

## 2. End-to-End System Architecture & Request Flow

```mermaid
flowchart LR
    User["Browser User"] -->|"Static CSS & SVG"| GWAF["Global WAF (us-east-1)<br/>fel-engaz-cloudfront-waf"]
    GWAF --> CF["CloudFront CDN (OAC)<br/>E1HGFPN5B4VY6J"]
    CF -->|"Signed OAC Request"| S3["Private S3 Bucket<br/>BlockPublicAccess=ALL"]

    User -->|"HTTP :80 Pages 1-6"| RWAF["Regional WAF (eu-north-1)<br/>fel-engaz-regional-waf"]
    RWAF --> ALB["Public ALB (ALB-SG :80/:443)<br/>fel-engaz-alb"]
    ALB -->|"TCP :8000 ONLY"| ECS["ECS-on-EC2 (t3.small AL2023)<br/>Private Subnet (ECS-EC2-SG)"]

    ECS -->|"Free Gateway Endpoint"| DDB["DynamoDB On-Demand<br/>FelEngaz_Duels & FelEngaz_Users"]
    ECS -->|"Free Gateway Endpoint"| S3
    ECS -->|"HTTPS POST /score-clause (via 1 NAT GW)"| RWAF2["Regional WAF (eu-north-1)<br/>API Gateway prod Stage"]
    RWAF2 --> APIGW["API Gateway REST API<br/>x8anlnh63g / prod"]
    APIGW --> LAM["Lambda (Python 3.12)<br/>fel-engaz-scorer"]
    LAM -->|"InvokeEndpoint"| SM["SageMaker Serverless<br/>fel-engaz-risk-endpoint"]
    LAM -->|"HTTPS REST (20B -> 120B -> Fallback)"| GROQ["Groq API<br/>openai/gpt-oss-20b"]
```

### 6-Page User Journey Trace
1. **Page 1 — Deal Lobby (`GET /`)**: Browser loads HTML from ALB -> ECS (`app/main.py`) and fetches `style.css?v=6` and `logo.svg?v=3` from CloudFront OAC (`E1HGFPN5B4VY6J`). On first visit per browser session, a non-blocking animated entry splash screen (`sessionStorage.fel_engaz_splash_seen`, ~1.2s fade-out, instant `Skip` / `Esc`) introduces the brand. Users can toggle **Obsidian / Daylight** themes (`localStorage.fel_engaz_theme`, `data-theme="light"`, no-flash `<head>` script), expand the **"How This Works"** onboarding guide, inspect live DynamoDB aggregate stats in the **Platform Telemetry** strip, launch 1 of 3 scenarios, or manage **Active & Completed Negotiation Rooms** (`In Progress (X/5)` -> **Resume Duel ->** vs. `Completed / Scored` -> **Inspect Scorecard ->**).
2. **Page 2 — Role & Strategy Setup (`GET/POST /setup/{scenario_id}`)**: Includes a **"How This Works"** guide clarifying **Solo Duel** vs. **Squad Room** (shareable room link with safe seat override), seat selection (*Risk & Liability Lead*, *Commercial & Term Lead*, *Data & SLA Lead*), fallback thresholds (`max_risk_score`, `min_liability_cap_months`, `max_notice_days`, `min_uptime_sla_pct`), and starting clause preview. `POST` writes a fresh duel item (`current_turn=0`) to `FelEngaz_Duels` and issues a `303 See Other` PRG redirect to `/duel/{duel_id}`.
3. **Page 3 — Live Negotiation Room (`GET /duel/{duel_id}`, `POST /duel/{duel_id}/submit`, `POST /duel/{duel_id}/undo`, `POST /duel/{duel_id}/claim-seat`)**: Enforces a strict **5-turn cap (`MAX_TURNS = 5`)** with contextual `Active Duel` / `Scorecard` top-bar links, labeled **`Elapsed 00:00`** timer (auto-pauses at 5/5), and `eu-north-1 · SageMaker Serverless + Groq` sub-header. Users can toggle the collapsible **Playbook Hint**, expand the **ML Model Card (`RF-v2`)**, use category-aware **Quick Fill** chips (*Balanced Compromise* / *Aggressive Demand*), or click **Undo Last Turn** (`POST /undo -> 303`) to revert and re-score. Co-negotiators opening a shared room see **Shared Room Override Active** and can click **Claim Seat** (`POST /claim-seat -> 303`) without lockouts. Each `POST /submit` sends `prior_context` to `POST <API_GATEWAY_URL>score-clause` (`timeout=30.0s`), persists `extracted_features`, computes `risk_delta`, `resolved_flags`, live **Target vs Live** fallback guardrail badges (`_evaluate_guardrails()` `PASS`/`BREACH`), and an HTML-escaped `difflib` **Live Redline Diff** (`.diff-del` / `.diff-ins`). After Turn 5, the UI locks into **Round Complete (5/5 Turns) — Submission Locked** and server-side validation rejects Turn 6+ via `303` redirect.
4. **Page 4 — Executive Scorecard (`GET /results/{duel_id}`)**: Includes a **"How This Works"** guide, computes 4 sub-scores (*Risk Shield*, *Deal Value*, *Trade-Off Efficiency*, *Speed*), overall clause risk delta (`Start -> Final`), resolved vs. remaining flags, `RF-v2 · 8k Clauses` badge, and average pipeline latency. Renders obsidian-themed Chart.js **4-Axis Radar** and **Concession Trajectory (Turns 1–5)** charts plus a print-friendly **Before vs. After Clause Comparison (Redline Diff)** block and one-click **Print / Export PDF** executive memo (`@media print`).
5. **Page 5 — Streaks & Blind-Spot Drills (`GET /progress`, `POST /progress/drill`)**: Includes a **"How This Works"** guide, displays the user's streak, category mastery bar chart, and `#1` weakest clause category. Submitting a redline calls `/score-clause`, updates `FelEngaz_Users` (including `last_drill`), and redirects `303` to `/progress?drill=ok`.
6. **Page 6 — Leaderboard & Draft Scanner (`GET /leaderboard`, `POST /leaderboard/upload`)**: Includes a **"How This Works"** guide, seeds 4 realistic demo negotiators in `FelEngaz_Users` if empty, and displays live rankings. Uploading a `.txt`/`.md` draft or pasting clauses saves the document privately to `s3://felengazstack-assetsbucket5cb76180-ajq0zxqxes27/uploads/{user_id}/{uuid}.txt` (SSE-S3 encrypted, 30-day lifecycle expiry) and scores up to 3 clauses live via API Gateway -> Lambda -> SageMaker.

---

## 3. Service-by-Service Configuration & Implementation Inventory

| AWS Service | Live Name / ID / ARN | Key Configuration | Code Location |
|---|---|---|---|
| **VPC** | `fel-engaz-vpc` (`vpc-00a963555031c497b`) | CIDR `10.0.0.0/16`, `max_azs=2`, 1 IGW | `infra/fel_engaz_stack.py` (`FelEngazVpc`) |
| **Subnets** | Public: `subnet-0e24f6f90d5510b35` (`10.0.0.0/24`, `1a`), `subnet-0381059e3bf646343` (`10.0.1.0/24`, `1b`)<br/>Private: `subnet-085e5319bf5c26178` (`10.0.2.0/24`, `1a`), `subnet-0ceeb0327c0f5bce8` (`10.0.3.0/24`, `1b`) | 2 Public + 2 Private (`/24` each) across 2 AZs | `infra/fel_engaz_stack.py` (`subnet_configuration`) |
| **NAT Gateway** | `nat-02298e52273c676e0` (`available`) | Exactly **1** NAT Gateway (`nat_gateways=1`) in Public Subnet `1a` (`subnet-0e24f6f90d5510b35`) | `infra/fel_engaz_stack.py` (`nat_gateways=1`) |
| **VPC Gateway Endpoints** | S3: `vpce-00d09a5858bb31bbb`<br/>DynamoDB: `vpce-07bfb7977132068d0` | **FREE** Gateway endpoints keeping S3 & DynamoDB traffic off NAT Gateway | `infra/fel_engaz_stack.py` (`add_gateway_endpoint`) |
| **Security Groups** | `ALB-SG` (`sg-077820c669fd118c6`)<br/>`ECS-EC2-SG` (`sg-0b05dba9f6a671784`) | `ALB-SG`: inbound TCP `80`/`443` from `0.0.0.0/0` ONLY.<br/>`ECS-EC2-SG`: inbound TCP `8000` strictly from `ALB-SG` ONLY (zero port `22`, zero `0.0.0.0/0`). | `infra/fel_engaz_stack.py` (`AlbSecurityGroup`, `EcsEc2SecurityGroup`) |
| **ECS-on-EC2** | Cluster: `fel-engaz-cluster`<br/>Service: `fel-engaz-service`<br/>Task Def: `fel-engaz-app:3` | 1x `t3.small` EC2 via `LaunchTemplate` (`require_imdsv2=True`), `EcsOptimizedImage.amazon_linux2023()`, `min/max/desired=1`, `AmazonSSMManagedInstanceCore`, `desired_count=1`, `min_healthy_percent=0`, `cpu=512`, `memory=768 MiB`, `circuit_breaker=True`, `enable_managed_termination_protection=False` | `infra/fel_engaz_stack.py`, `Dockerfile`, `app/` |
| **ALB & Target Group** | ALB: `arn:aws:elasticloadbalancing:eu-north-1:775981996419:loadbalancer/app/fel-engaz-alb/9c3df7a12dd44449`<br/>TG: `.../FelEng-FelEn-JDNS8GWRNC7K/10f7a7c196b90a5495` | Internet-facing HTTP `:80` in Public Subnets, Instance target on TCP `8000`, `/health` (`200 OK`), `deregistration_delay=15s` | `infra/fel_engaz_stack.py` (`FelEngazAlb`, `FelEngazTargetGroup`) |
| **Private ECR** | `arn:aws:ecr:eu-north-1:775981996419:repository/fel-engaz-app` | Private repo, `removal_policy=DESTROY`, `empty_on_delete=True`, base image `public.ecr.aws/docker/library/python:3.12-slim`, latest digest `sha256:b75abf168f22831e0638e15c4ff2ebc5c077d55a37255718303be71126db235b` | `infra/fel_engaz_stack.py`, `Dockerfile` |
| **Private S3 (Assets & Uploads)** | `felengazstack-assetsbucket5cb76180-ajq0zxqxes27` | `BlockPublicAccess.BLOCK_ALL`, `SSE-S3 (AES256)`, `enforce_ssl=True`, `DESTROY` + `auto_delete_objects=True`, Lifecycle rule `ExpireUploadedDrafts30Days` (`uploads/` -> 30 days), serves `style.css` (`v=13`), `Fel-Engaz-Icon.png`, `Fel-Engaz-Background_Splash.jpeg`, `Abo-Seree3-Face-Icon.png` | `infra/fel_engaz_stack.py`, `infra/static/`, `app/static/` |
| **Private S3 (ML)** | `fel-engaz-ml-775981996419` | `BlockPublicAccess` all `True`, `AES256`, stores 40,000-row `train.csv`/`test.csv` and `model.tar.gz` | `ml/deploy_sagemaker.py` |
| **CloudFront OAC** | Dist ID: `E1HGFPN5B4VY6J` (`d1veu9pf67p60w.cloudfront.net`)<br/>OAC ID: `E1TW8950M1YTB2` | Modern `S3BucketOrigin.with_origin_access_control(bucket)`, `REDIRECT_TO_HTTPS`, `CACHING_OPTIMIZED`, latest `/static/*` invalidation `I8L63AEMB9RVJ8SCMVDU13X8IC` | `infra/fel_engaz_stack.py` (`AssetsDistribution`) |
| **Regional WAF (`eu-north-1`)** | `fel-engaz-regional-waf` (`arn:aws:wafv2:eu-north-1:775981996419:regional/webacl/fel-engaz-regional-waf/d6e30862-817a-49b0-bec9-88c4495ba61f`) | `AWSManagedRulesCommonRuleSet` (P1, Count), `AWSManagedRulesSQLiRuleSet` (P2, Count), `BlockManagedMatchesWithJson` (P3, Block w/ `fel-engaz-blocked-json`), Rate Limit `100 req / 5 min` (P4, Block w/ `fel-engaz-blocked-json`); attached to ALB + `arn:aws:apigateway:eu-north-1::/restapis/x8anlnh63g/stages/prod` | `infra/fel_engaz_stack.py` (`RegionalWebAcl`, `WafAlbAssociation`, `WafApiGatewayAssociation`) |
| **Global WAF (`us-east-1`)** | `fel-engaz-cloudfront-waf` (`arn:aws:wafv2:us-east-1:775981996419:global/webacl/fel-engaz-cloudfront-waf/062fddd9-4f7f-4f45-aa70-f23507143ddc`) | Scope `CLOUDFRONT` in `us-east-1`, SQLi + managed rules blocking edge attacks (`403 Forbidden`), attached to `E1HGFPN5B4VY6J` | AWS Console (`us-east-1`) |
| **Amazon Cognito** | Pool: `eu-north-1_YkMbdSoLO` (`fel-engaz-users`)<br/>Client: `7bp7abgufjcqsfm2bac4odi058` (`fel-engaz-web-client`) | `USER_PASSWORD_AUTH` + auto-confirm via least-privilege `cognito-idp:AdminConfirmSignUp` & `AdminGetUser` on `EcsTaskRole`, `removal_policy=DESTROY`, paired with HMAC-SHA256 `fel_engaz_session` cookies (`HttpOnly`, `SameSite=lax`, random `SESSION_SECRET`) and One-Click Demo Login fallback | `infra/fel_engaz_stack.py`, `app/auth.py`, `app/templates/login.html`, `app/templates/register.html` |
| **API Gateway REST API** | `fel-engaz-api` (`x8anlnh63g`, stage `prod`) | REST API (`apigateway.RestApi`) with CORS preflight, throttling `50 req/s` (burst `100`), proxy integration `POST /score-clause` | `infra/fel_engaz_stack.py` (`FelEngazApi`) |
| **AWS Lambda** | `fel-engaz-scorer` (`arn:aws:lambda:eu-north-1:775981996419:function:fel-engaz-scorer`) | Python 3.12, stdlib + `boto3` only (zero pip deps), `timeout=25s`, `memory=256 MB`, least-privilege `sagemaker:InvokeEndpoint` on `fel-engaz-risk-endpoint` only, 7-day log retention | `lambda/scorer.py`, `infra/fel_engaz_stack.py` |
| **SageMaker Serverless** | `fel-engaz-risk-endpoint` (`arn:aws:sagemaker:eu-north-1:775981996419:endpoint/fel-engaz-risk-endpoint`) | SKLearn `1.2-1` (`py3`), `ServerlessInferenceConfig(memory_size_in_mb=3072, max_concurrency=5)`, `SAGEMAKER_MODEL_SERVER_WORKERS=1`, `RF-v3` on 40,000 clauses (`94.37%` zero-leakage holdout accuracy, `0.9442` macro F1, `9/10` adversarial suite, `4.5s` cold-start fit), scales to zero when idle | `ml/train.py`, `ml/generate_dataset.py`, `ml/deploy_sagemaker.py`, `ml/eval_report.json` |
| **DynamoDB** | `FelEngaz_Duels` (`duel_id`), `FelEngaz_Users` (`user_id`) | `PAY_PER_REQUEST` On-Demand, `removal_policy=DESTROY`, `Decimal`-safe serialization + Duo fields (`owner_id`, `mode`, `invite_code`, `participants`, `team_messages`, `turn_holder`) | `infra/fel_engaz_stack.py`, `app/aws_clients.py` |
| **CloudWatch Logs & Alarms** | Log Groups: `/ecs/fel-engaz-app`, `/aws/lambda/fel-engaz-scorer`<br/>Alarm: `arn:aws:cloudwatch:eu-north-1:775981996419:alarm:fel-engaz-lambda-errors` | Both log groups set to **7-day** retention; CDK-managed alarm triggers on `Errors >= 1` in 5 min (`NOT_BREACHING`) | `infra/fel_engaz_stack.py` |
| **GitHub Actions CI/CD** | `.github/workflows/deploy-aws.yml` | Triggered on `push` to `main` + `workflow_dispatch`: authenticates via `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` secrets, builds & pushes `latest` + `github.sha` to ECR, forces ECS deployment, waits for stability, and polls `/health` for `HTTP 200` | `.github/workflows/deploy-aws.yml` |

---

## 4. Engineering Decisions: "Why This and Not That" & Trade-Offs

| Decision | Chosen Option | Alternative(s) Rejected | Rationale & Trade-Off |
|---|---|---|---|
| **App Compute** | **ECS-on-EC2 (`t3.small`, AL2023)** | AWS Fargate, Standalone EC2 | Satisfies container orchestration + IaC requirements while staying inside Free Plan budget (~`$0.022/hr`). Standalone EC2 lacks declarative task definitions/rolling deploys; Fargate per-vCPU/RAM pricing is slightly higher for 24/7 steady MVP tasks. Trade-off: we manage the 1-node ASG Launch Template and `min_healthy_percent=0`. |
| **ML Inference** | **SageMaker Serverless Inference** (`2048 MB`, `max_concurrency=5`) | Real-Time Endpoint (`ml.t2`/`ml.m5`) | Real-Time endpoints bill 24/7 (~`$50–$90+/mo`) even with zero traffic. Serverless scales to zero when idle and bills only per invocation/compute-second. Trade-off: ~5–9s cold start after ~10+ min idle (handled by `httpx` `timeout=30.0s` and loading spinners). |
| **LLM Counterparty** | **Groq REST API (`openai/gpt-oss-20b` -> `120b` -> deterministic fallback)** | Amazon Bedrock AgentCore / Claude, Self-hosted LLM | Bedrock AgentCore requires Paid Plan and Anthropic Claude is a 3rd-party AWS Marketplace model forbidden by project guardrails. Self-hosted LLMs need expensive GPU instances. Groq `20b` with `reasoning_effort: "low"` delivers sub-2s JSON replies at near-zero cost, with a guaranteed zero-error Python fallback. |
| **API Layer** | **API Gateway REST API** (`apigateway.RestApi`) | HTTP API (`apigatewayv2`) | AWS WAFv2 Regional Web ACLs **cannot** attach to HTTP APIs—only REST APIs (`arn:aws:apigateway:eu-north-1::/restapis/{id}/stages/prod`). Choosing REST API gave us full managed OWASP + SQLi + Rate Limiting at the API layer. |
| **Static Assets CDN** | **CloudFront Modern OAC** (`S3BucketOrigin.with_origin_access_control`) | Legacy OAI, Public S3 Website | OAI is deprecated by AWS; Public S3 buckets violate `BlockPublicAccess.BLOCK_ALL`. OAC signs CloudFront->S3 requests with SigV4 while keeping the bucket 100% private (`403 AccessDenied` on direct S3 URLs). |
| **Database** | **DynamoDB On-Demand (`PAY_PER_REQUEST`)** | Amazon RDS (MySQL/PostgreSQL) | Zero idle hourly cost (vs. RDS `db.t3.micro` + storage), sub-10ms key-value access for `duel_id` and `user_id`, native free VPC Gateway Endpoint, and instant `cdk destroy`. Trade-off: no ad-hoc SQL joins; requires `Decimal` conversion instead of Python `float`. |
| **IaC Tooling** | **AWS CDK (Python)** | Terraform, Manual Console | Same language (Python) across ML, Lambda, FastAPI, and IaC; L2 constructs auto-generate least-privilege IAM (`grant_read_write_data`, OAC bucket policy) and synthesize auditable CloudFormation (`cdk synth`). |
| **NAT Egress** | **1 NAT Gateway (`nat_gateways=1`)** | 2 NAT Gateways (1 per AZ) | Cuts NAT Gateway cost by 50% (~`$32/mo` vs. `$64/mo`). Trade-off: single-AZ egress dependency—acceptable for a `<6-hour` course MVP, documented as a multi-AZ upgrade for production. |
| **VPC Endpoints** | **S3 & DynamoDB Gateway Endpoints (FREE)** | Interface Endpoints (PrivateLink) | Gateway Endpoints cost `$0.00/hr` and `$0.00/GB` while keeping S3/DynamoDB traffic off the NAT Gateway. Interface Endpoints cost ~`$7.20/mo` per AZ per service and are unnecessary for this MVP. |
| **WAF Split** | **Regional WAF (`eu-north-1`) + Global WAF (`us-east-1`)** | Regional WAF only | AWS requires CloudFront Web ACLs to be created in `us-east-1` (`scope="CLOUDFRONT"`), while ALB and API Gateway Web ACLs must live in the workload Region (`eu-north-1`, `scope="REGIONAL"`). |

---

## 5. Implementation Walkthrough & Chronological Steps

1. **Workspace & Guardrails Setup**: Created `.agent/rules/aws-guardrails.md` codifying strict `eu-north-1` region, Free Plan budget, private S3/OAC, Security Group isolation, and `cdk synth`-before-`cdk deploy` rules.
2. **Phase 2 — Synthetic Dataset & SageMaker Serverless (`ml/`)**:
   - Built `ml/generate_dataset.py` producing 2,000 balanced synthetic clauses (6 categories x 4 risk labels, stratified 80/20 split into `ml/train.csv` and `ml/test.csv`).
   - Built `ml/train.py` (Python 3.8 + `scikit-learn 1.2.1` compatible) with `ColumnTransformer` + `RandomForestClassifier` (`98.75%` test accuracy), regex feature fallback, and weighted `0–100` risk scoring.
   - Diagnosed Free Plan `ResourceLimitExceeded` (`0` quota for SageMaker training instances vs. `5` Serverless endpoints quota), packaged `train.csv`/`test.csv` into `model.tar.gz`, updated `model_fn` to fit cleanly inside the SKLearn `1.2-1` container on cold start (<1s), and deployed `fel-engaz-risk-endpoint` (`InService`).
3. **Phase 3 — Lambda Scorer & AWS CDK Stack (`lambda/`, `infra/`)**:
   - Implemented `lambda/scorer.py` (zero external dependencies) with regex feature extraction, SageMaker invocation, deterministic Turn 1–2 hard-floor rules, out-of-scope legal abstention, Groq REST integration, and `latency_ms` observability.
   - Authored `infra/fel_engaz_stack.py`, bootstrapped `aws://775981996419/eu-north-1`, resolved the new-account `LaunchConfiguration` deprecation by switching to `ec2.LaunchTemplate` (`require_imdsv2=True`), and deployed all 87 CloudFormation resources.
4. **Phase 4 — 6-Page FastAPI App & ECR/ECS Deployment (`app/`, `Dockerfile`)**:
   - Built all 6 pages + `/health` with FastAPI, Jinja2, Tailwind CDN, Chart.js, `boto3`, and `httpx`, wired to live CloudFront OAC assets, DynamoDB (`Decimal`-safe), Private S3 (`uploads/{user_id}/{uuid}.txt`), and API Gateway.
   - Built `fel-engaz-app:latest` (`python:3.12-slim` from AWS Public ECR), pushed to private ECR, updated `fel-engaz-service`, lowered ALB `deregistration_delay` to `15s` for ~2-minute rollouts, and verified all 6 pages `HTTP 200`.
5. **Phase 5 — Global WAF & Security Verification**:
   - Attached Global WAF `fel-engaz-cloudfront-waf` (`us-east-1`) to CloudFront `E1HGFPN5B4VY6J` and verified `HTTP 403 Forbidden` on SQLi payloads across ALB, API Gateway, and CloudFront plus `HTTP 403 AccessDenied` on direct S3 URLs.
6. **Phase 6 — Edge-Case Audit, Obsidian War-Room Redesign & Well-Architected Hygiene**:
   - Fixed `405 Method Not Allowed` on Active User switching (`POST` + `GET` `/switch-user`, `_sanitize_next_url`, PRG `303 See Other` on `/duel/{id}/submit` and `/progress/drill`, styled HTML `404`/`405`/`500` pages, double-submit prevention, input length/file-type guards).
   - Redesigned `infra/static/style.css` (`#09090b` obsidian surfaces, `Plus Jakarta Sans` + `JetBrains Mono`, platinum primary CTAs, `@media print` Executive Memo) and `infra/static/logo.svg`, uploaded to S3, and invalidated CloudFront `/static/*`.
   - Added Turn Risk Delta, Resolved vs. Remaining Flags, Quick-Fill demo chips, `latency_ms` + `Live Groq 20B` badge, 7-day log retention, 30-day S3 `uploads/` lifecycle rule, and CloudWatch alarm `fel-engaz-lambda-errors`.
7. **Phase 7 — Strict 5-Turn Cap, Live Guardrails & `RF-v2` (8,000 Clauses) Upgrade**:
   - Enforced `MAX_TURNS = 5` server-side in `app/main.py` and clamped `turn_number` (`1..5`) + `"max_turns": 5` in `lambda/scorer.py`, locking completed rounds into **Round Complete (5/5 Turns) — Submission Locked** with an auto-pausing `Elapsed 00:00` timer.
   - Persisted `extracted_features` per turn and added `_evaluate_guardrails()` (`PASS` / `BREACH` live badges vs. user thresholds) plus contextual `Active Duel` / `Scorecard` nav links.
   - Scaled synthetic training data to **8,000 clauses** with polite-trap paraphrases (`ml/eval_report.json`: `99.25%` test accuracy, `0.9925` macro F1), redeployed `fel-engaz-risk-endpoint`, and added HTML-escaped `difflib` **Live Redline Diff**, collapsible **Playbook Hint**, **ML Model Card (`RF-v2`)**, Page 1 **Platform Telemetry** strip, and Page 4 **Concession Trajectory** + **Before vs. After Diff**.
8. **Phase 8 — Brand Identity, Themes, Onboarding Guides, Shared Room Override, Undo & Turn-Aware Counterparty**:
   - Added non-blocking session splash screen (`sessionStorage.fel_engaz_splash_seen`), **Obsidian / Daylight** theme switcher (`localStorage.fel_engaz_theme`, radial glow + architectural dot-grid in `style.css?v=6`, CloudFront invalidation `IEFZQMH6OL5K29JM0DVF6V5GNA`), and collapsible **"How This Works"** guides on all 6 pages.
   - Added Lobby **Active & Completed Negotiation Rooms** (`Resume Duel ->` vs. `Inspect Scorecard ->`), Page 3 **Shared Room Override Active** + **Claim Seat** (`POST /claim-seat -> 303`), **Undo Last Turn** (`POST /undo -> 303`), and `prior_context` turn-aware counterparty reactions in `lambda/scorer.py`.

---

## 6. Live Demo Playbook — Where to Open & Show the Professor

### Part A: Live Application Walkthrough (Browser)
Open **`http://fel-engaz-alb-171198445.eu-north-1.elb.amazonaws.com`**:
1. **Page 1 (Deal Lobby `/`)**: Observe the ~1.2s non-blocking session splash screen (or click **Skip** / `Esc`). Toggle **Daylight / Obsidian** in the top bar, expand **How This Works**, point out the **Platform Telemetry** strip (`RF-v2 · 8,000 clauses (99.2% acc)`), CloudFront-hosted `style.css?v=6` & `logo.svg?v=3`, **Active & Completed Negotiation Rooms** (`In Progress` vs. `Completed / Scored`), and Active User switcher (`youssef_swe` <-> `omar_secops`).
2. **Page 2 (Setup `/setup/cloud-analytics-vendor`)**: Click **Enter Deal Brief** on *Cloud Analytics SaaS MSA*. Show Solo Duel vs. Squad Room mode, Role assignment, Fallback Guardrails, and Starting Clause Brief, then click **Launch Live Negotiation Room**.
3. **Page 3 (Negotiation Room `/duel/{id}`)**:
   - Note **`Turn 0/5 · Elapsed 00:00`**, contextual `Active Duel` / `Scorecard` nav links, collapsible **Playbook Hint**, and **ML Model Card (`RF-v2`)**.
   - **Turn 1 (Critical Risk + Hard Floor + Guardrail Breach)**: Click **Aggressive Demand** and submit **Turn 1 of 5**. Show live `SageMaker Serverless + Groq` + `Live Groq 20B` latency pill, Critical risk score, **Hard Floor Active**, crimson **Target vs Live** guardrail breaches, and **Live Redline Diff**.
   - **Turn 2 (Turn-Aware AI + Risk Reduction + Undo)**: Click **Balanced Compromise** and submit **Turn 2 of 5**. Show **Turn Delta**, crossed-out **Resolved Flags**, emerald **Target vs Live** passes, and Groq's turn-aware reply reacting to your edit. Optionally click **Undo Last Turn** to demonstrate clean score correction, or switch to `omar_secops` to demonstrate **Shared Room Override Active** + **Claim Seat**.
   - *(Optional)* Advance through Turn 5 to show **Round Complete (5/5 Turns) — Submission Locked** and the auto-paused `Elapsed` timer.
4. **Page 4 (Executive Scorecard `/results/{id}`)**: Click **Close Deal & Scorecard**. Show the 4 sub-scores, **Clause Risk Delta (Start -> Final)**, Chart.js **4-Axis Radar** & **Concession Trajectory (Turns 1–5)** charts, **Before vs. After Clause Comparison (Redline Diff)**, and click **Print / Export PDF** to preview the clean light-background executive memo.
5. **Page 5 (Blind-Spot Drills `/progress`)**: Expand **How This Works**, show category mastery bar chart, `#1` weakest category, and live micro-drill scoring.
6. **Page 6 (Leaderboard & Scanner `/leaderboard`)**: Show seeded DynamoDB leaderboard (`ACTIVE` user badge), paste a risky clause, and submit to show private S3 key (`s3://.../uploads/{user_id}/{uuid}.txt`) + live SageMaker risk badges.

### Part B: AWS Console Verification Checklist (Exact Regions & Paths)

| What to Prove | AWS Console Path | Exact Region |
|---|---|---|
| **Global Edge WAF** | `WAF & Shield` -> `Web ACLs` -> Switch dropdown to **Global (CloudFront)** -> `fel-engaz-cloudfront-waf` -> **Sampled requests** & **Associated AWS resources** (`E1HGFPN5B4VY6J`) | **`us-east-1` (Global)** |
| **Regional WAF** | `WAF & Shield` -> `Web ACLs` -> **EU (Stockholm)** -> `fel-engaz-regional-waf` -> **Associated AWS resources** (ALB + API Gateway `prod`) & **Sampled requests** | **`eu-north-1`** |
| **SageMaker Serverless** | `Amazon SageMaker` -> `Inference` -> `Endpoints` -> `fel-engaz-risk-endpoint` (`InService`, `Serverless`, `2048 MB`, `MaxConcurrency: 5`) | **`eu-north-1`** |
| **ECS-on-EC2 Cluster** | `Elastic Container Service` -> `Clusters` -> `fel-engaz-cluster` -> `fel-engaz-service` (`1/1 Running`) -> `Infrastructure` (`1x t3.small`, AL2023) | **`eu-north-1`** |
| **Security Group Isolation** | `EC2` -> `Security Groups` -> Open `ALB-SG` (`sg-077820c669fd118c6`: `80`/`443` only) and `ECS-EC2-SG` (`sg-0b05dba9f6a671784`: TCP `8000` strictly from `ALB-SG`, **zero port 22**, **zero `0.0.0.0/0`**) | **`eu-north-1`** |
| **VPC & Free Gateways** | `VPC` -> `Your VPCs` (`vpc-00a963555031c497b`) -> `NAT Gateways` (1x `nat-02298e52273c676e0`) & `Endpoints` (`vpce-00d09a5858bb31bbb` S3, `vpce-07bfb7977132068d0` DynamoDB) | **`eu-north-1`** |
| **Private S3 + Lifecycle** | `S3` -> `felengazstack-assetsbucket5cb76180-ajq0zxqxes27` -> **Permissions** (`Block all public access: On` + CloudFront OAC bucket policy) -> **Management** (`ExpireUploadedDrafts30Days`) | **`eu-north-1`** |
| **CloudFront OAC** | `CloudFront` -> `Distributions` -> `E1HGFPN5B4VY6J` -> **Origins** (OAC `E1TW8950M1YTB2`) & **Security** (`fel-engaz-cloudfront-waf`) | **Global** |
| **DynamoDB Live Data** | `DynamoDB` -> `Tables` -> `Explore items` on `FelEngaz_Users` and `FelEngaz_Duels` | **`eu-north-1`** |
| **CloudWatch Hygiene** | `CloudWatch` -> `Alarms` -> `fel-engaz-lambda-errors` (`OK`) and `Log groups` (`/aws/lambda/fel-engaz-scorer`, `/ecs/fel-engaz-app` — both `7 days` retention) | **`eu-north-1`** |

### Part C: Live `curl.exe` Security Verification Commands (PowerShell)
```powershell
# 1. ALB Regional WAF SQLi Block -> Expect HTTP/1.1 403 Forbidden
curl.exe -i "http://fel-engaz-alb-171198445.eu-north-1.elb.amazonaws.com/?q=1'%20OR%20'1'='1"

# 2. API Gateway Regional WAF SQLi Block -> Expect HTTP/1.1 403 Forbidden
curl.exe -i -X POST "https://x8anlnh63g.execute-api.eu-north-1.amazonaws.com/prod/score-clause?q=1'%20OR%20'1'='1" -H "Content-Type: application/json" -d "{}"

# 3. CloudFront Global WAF SQLi Block -> Expect HTTP/2 403
curl.exe -i "https://d1veu9pf67p60w.cloudfront.net/static/style.css?q=1'%20OR%20'1'='1"

# 4. Direct Public S3 Access Blocked -> Expect HTTP/1.1 403 Forbidden (AccessDenied)
curl.exe -i "https://felengazstack-assetsbucket5cb76180-ajq0zxqxes27.s3.eu-north-1.amazonaws.com/static/style.css"

# 5. Legitimate CloudFront OAC Asset -> Expect HTTP/2 200
curl.exe -I "https://d1veu9pf67p60w.cloudfront.net/static/style.css"
```

---

## 7. Tricky Gaps, Bugs Hit & How We Solved Them (Q&A Reference)

1. **`ResourceLimitExceeded` on SageMaker Training (`ml.m5.large` quota = `0`)**: Checked Service Quotas in `eu-north-1` and discovered all training-instance quotas are `0` on the Free Plan while Serverless Inference allows `5` endpoints. Solved by packaging `train.csv`/`test.csv` into `model.tar.gz` and updating `model_fn` in `ml/train.py` to fit the `scikit-learn 1.2.1` pipeline in `<1s` on container cold start—zero training quota needed and zero pickle version mismatch between local Python 3.13 (`sklearn 1.10`) and container Python 3.8 (`sklearn 1.2.1`).
2. **Legacy `AWS::AutoScaling::LaunchConfiguration` Disabled on New Projects**: First `cdk deploy` failed with HTTP 400 from Auto Scaling. Replaced inline ASG instance props with `ec2.LaunchTemplate` (`require_imdsv2=True`, AL2023 ECS-optimized AMI, explicit `ECS_CLUSTER` user data).
3. **`405 Method Not Allowed` on Active User Switching**: Switching users right after submitting a form (`POST /duel/{id}/submit`) redirected `GET` back to the `POST`-only URL. Solved by supporting both `POST` and `GET` on `/switch-user`, adding `_sanitize_next_url()`, converting `/duel/{id}/submit` and `/progress/drill` to true **Post/Redirect/Get (`303 See Other`)**, and adding styled HTML `404`/`405`/`500` error pages.
4. **`openai/gpt-oss-20b` Reasoning-Token Truncation at `max_tokens: 500`**: After tightening the counsel prompt, Groq's reasoning model spent tokens on internal reasoning and truncated JSON output, silently dropping to `deterministic-fallback`. Solved by setting `max_tokens: 1200` and `"reasoning_effort": "low"`, restoring fast live `openai/gpt-oss-20b` responses.
5. **Single-Instance ECS Port 8000 Collisions & 5-Minute Drain Delay**: With `desired_count=1` on 1x `t3.small` using static `host_port=8000`, rolling updates would deadlock without `min_healthy_percent=0`. Also reduced ALB target group `deregistration_delay.timeout_seconds` from `300s` to `15s`, cutting deploy time from ~9 minutes to `<2 minutes`.
6. **API Gateway WAF Association ARN Quirk**: API Gateway Regional WAF requires `arn:aws:apigateway:eu-north-1::/restapis/{rest_api_id}/stages/prod` (**double colon, NO account ID**). Verified in synthesized CloudFormation and live `403` tests.
7. **SCP `Amplify:ListApps` Warning in Global WAF Console Wizard**: Managed SCPs on the new AWS experience restrict unused services like Amplify in the WAF resource-picker UI; selecting the CloudFront resource tab directly (`E1HGFPN5B4VY6J`) in `us-east-1` attached `fel-engaz-cloudfront-waf` cleanly.
8. **DynamoDB `Decimal` vs. Python `float` & Missing Attributes**: Added recursive `to_decimal`/`from_decimal` with `math.isnan`/`math.isinf` guards and `_normalize_user`/`_normalize_duel` read defaults in `app/aws_clients.py`.
9. **WAF False-Positive Verification on Legal Clauses**: Tested realistic legal clauses containing single/double quotes, apostrophes, and commas (`'Provider'`, `"Gross Negligence"`, `30 days'`) through `POST /duel/{id}/submit` -> confirmed `303` -> `HTTP 200` with zero false-positive blocks.
10. **CloudFront Edge Caching After CSS Updates**: Paired S3 uploads with cache-busting query params (`style.css?v=6`) AND CloudFront invalidations (`/static/*` on `E1HGFPN5B4VY6J`, latest `IEFZQMH6OL5K29JM0DVF6V5GNA`) so browser refreshes immediately serve the latest stylesheet.
11. **Unbounded Turn Counter (`Turn 7 / Submit Turn 8`)**: Early test duels could exceed 5 turns because `submit_duel_turn` had no upper bound. Fixed with server-side `MAX_TURNS = 5` rejection (`303` redirect), UI lock (**Round Complete (5/5 Turns) — Submission Locked**), auto-pausing `Elapsed` timer, and `turn_number` clamping (`1..5`) in `lambda/scorer.py`.

### Latest Live Verification & Smoke Test Evidence
- **Latest ECS Image**: `775981996419.dkr.ecr.eu-north-1.amazonaws.com/fel-engaz-app:latest` (`sha256:741241a8d00f6f5d410160eff86cc653e7d9bedebf843862ece95fc84cd488e1`, ALB target `healthy`).
- **Latest CloudFront Asset & Invalidation**: `https://d1veu9pf67p60w.cloudfront.net/static/style.css?v=6` (`10.2 KiB`, invalidation `IEFZQMH6OL5K29JM0DVF6V5GNA`, verified `HTTP 200` with Daylight theme, splash overlay, diff tokens, and print rules).
- **5-Turn Cap & Turn-6 Rejection Test (`duel-c268cd461b`)**: Fresh duel started at `0/5`, submitted Turns 1–5 via `303` PRG, locked at **Round Complete (5/5 Turns)**, and blocked a direct Turn 6 `POST` cleanly (remained `5 turns recorded`).
- **`RF-v2` 8k ML + Redline Diff Test (`duel-703b996ea3`)**: Verified `fel-engaz-risk-endpoint` (`RF-v2`, `99.25%` test acc, Safe=`26` / Critical=`69`), Page 3 **Playbook Hint** + **ML Model Card** + **Live Redline Diff** (`.diff-del`/`.diff-ins`), and Page 4 **Concession Trajectory** + **Before vs. After Diff**.
- **Squad, Turn-Aware AI, Undo & Claim Seat Test (`duel-eb5181ecb6`)**: Verified Squad duel Turns 1–2 with `prior_context` (`HTTP 200`), `POST /undo` cleanly reverting to `1 turns recorded`, switching active user to `omar_secops` with **Shared Room Override Active**, and `POST /claim-seat` succeeding (`Seat claimed by omar_secops`).

### Known Production Gaps Intentionally Deferred (Free Plan MVP Scope)
- **HTTPS on ALB**: Currently HTTP `:80` (no custom domain/ACM cert). Production: attach ACM TLS cert on `:443` with `80 -> 443` redirect.
- **Secret Storage**: `GROQ_API_KEY` is stored in Lambda environment variables. Production: migrate to **AWS Secrets Manager** with rotation and least-privilege `secretsmanager:GetSecretValue`.
- **Multi-AZ High Availability**: Currently 1 NAT Gateway and 1x `t3.small` ECS task (`min_healthy_percent=0`). Production: 2 NAT Gateways, `desired_count=2` across 2 AZs (`min_healthy_percent=100`), Graviton `t4g.small` (ARM64), and DynamoDB PITR.
- **Authentication & Tracing**: Cookie-based demo user switcher. Production: **Amazon Cognito** OIDC/JWT auth + **AWS X-Ray** distributed tracing.

---

## 8. Cost Breakdown & Teardown Runbook

### Estimated Burn Rate (Free Plan — `$177.23` Remaining Credits)

| Resource | Pricing Driver | Est. Hourly | Est. Daily (24h) |
|---|---|---|---|
| **1x NAT Gateway** (`eu-north-1`) | `$0.045/hr` + negligible data | `$0.045` | `$1.08` |
| **Application Load Balancer** | `$0.0252/hr` + minimal LCU | `$0.026` | `$0.62` |
| **1x EC2 `t3.small`** (ECS host) | `$0.022/hr` On-Demand | `$0.022` | `$0.53` |
| **Regional WAF + Global WAF** | `$5/mo` per ACL + `$1/mo` per rule (prorated hourly) | `~$0.022` | `~$0.53` |
| **SageMaker Serverless, Lambda, API GW, DynamoDB, S3, CloudFront** | Pay-per-request / scales to zero | `~$0.001` | `~$0.02` |
| **Total Estimated Burn** | | **`~$0.116 / hr`** | **`~$2.78 / day`** |

### Ordered Post-Demo Teardown Runbook (Zero Leftover Billable Resources)

Run these commands in PowerShell **only after your demo/grading is finished**:

```powershell
# 1. Destroy the entire CDK stack (VPC, NAT GW, ALB, ECS/EC2, ECR, DynamoDB, Lambda, API GW, Regional WAF, S3 Assets, CloudFront)
Set-Location infra
npx --yes aws-cdk destroy --force --profile future-startup
Set-Location ..

# 2. Delete the SageMaker Serverless Endpoint, Endpoint Config, and Model
aws sagemaker delete-endpoint --endpoint-name fel-engaz-risk-endpoint --region eu-north-1 --profile future-startup
aws sagemaker delete-endpoint-config --endpoint-config-name fel-engaz-risk-endpoint --region eu-north-1 --profile future-startup
aws sagemaker delete-model --model-name fel-engaz-risk-model --region eu-north-1 --profile future-startup

# 3. Empty and delete the ML artifacts S3 bucket and SageMaker IAM role
aws s3 rm s3://fel-engaz-ml-775981996419 --recursive --region eu-north-1 --profile future-startup
aws s3api delete-bucket --bucket fel-engaz-ml-775981996419 --region eu-north-1 --profile future-startup
aws iam delete-role-policy --role-name FelEngazSageMakerRole --policy-name FelEngazMLBucketAccess --profile future-startup
aws iam detach-role-policy --role-name FelEngazSageMakerRole --policy-arn arn:aws:iam::aws:policy/AmazonSageMakerFullAccess --profile future-startup
aws iam delete-role --role-name FelEngazSageMakerRole --profile future-startup

# 4. Delete the CloudWatch Alarm (if created outside CDK)
aws cloudwatch delete-alarms --alarm-names fel-engaz-lambda-errors --region eu-north-1 --profile future-startup

# 5. Delete the Global CloudFront WAF (us-east-1) and any unattached Regional WAF (WAF-alb)
$cfLock = aws wafv2 get-web-acl --name fel-engaz-cloudfront-waf --scope CLOUDFRONT --id 062fddd9-4f7f-4f45-aa70-f23507143ddc --region us-east-1 --profile future-startup --query "LockToken" --output text
aws wafv2 delete-web-acl --name fel-engaz-cloudfront-waf --scope CLOUDFRONT --id 062fddd9-4f7f-4f45-aa70-f23507143ddc --lock-token $cfLock --region us-east-1 --profile future-startup

$albLock = aws wafv2 get-web-acl --name WAF-alb --scope REGIONAL --id 16b156ba-9446-42ae-bbdf-6667a19c46f1 --region eu-north-1 --profile future-startup --query "LockToken" --output text
aws wafv2 delete-web-acl --name WAF-alb --scope REGIONAL --id 16b156ba-9446-42ae-bbdf-6667a19c46f1 --lock-token $albLock --region eu-north-1 --profile future-startup
```

### Post-Teardown Verification Commands
```powershell
aws ec2 describe-nat-gateways --region eu-north-1 --profile future-startup --query "NatGateways[?State!='deleted'].NatGatewayId"
aws elbv2 describe-load-balancers --region eu-north-1 --profile future-startup --query "LoadBalancers[*].LoadBalancerName"
aws sagemaker list-endpoints --region eu-north-1 --profile future-startup --query "Endpoints[*].EndpointName"
aws wafv2 list-web-acls --scope REGIONAL --region eu-north-1 --profile future-startup --query "WebACLs[*].Name"
aws wafv2 list-web-acls --scope CLOUDFRONT --region us-east-1 --profile future-startup --query "WebACLs[*].Name"
```
All five commands should return `[]`.

---

## 9. Six-Member Technical Ownership Matrix

| Team Member Track | Core AWS & Codebase Scope | Recent Enhancements Mapped |
|---|---|---|
| **Member 1 — Network, VPC & Edge Security** | Custom VPC (`10.0.0.0/16`), Public/Private Subnets, 1 NAT Gateway, Free S3/DynamoDB Gateway Endpoints, `ALB-SG` & `ECS-EC2-SG` isolation, Regional WAF (`eu-north-1`) + Global CloudFront WAF (`us-east-1`) | Custom WAF JSON `403` (`BlockManagedMatchesWithJson` P3 + `RateLimit100Per5Min` P4), FastAPI security response headers middleware (`X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`), and SQLi `403` verification |
| **Member 2 — CloudFront OAC, Private S3 & Brand UI** | Private S3 `AssetsBucket` (`BlockPublicAccess.BLOCK_ALL`, SSE-S3, 30-day `uploads/` lifecycle), CloudFront OAC (`E1HGFPN5B4VY6J` / `E1TW8950M1YTB2`), `infra/static/style.css`, custom PNG/JPEG brand assets | 4-beat `~4.6s` War-Room splash (`Fel-Engaz-Background_Splash.jpeg` + `Fel-Engaz-Icon.png`, `Skip`/`Esc` + **Replay Intro**), hopping pixel-art **Abo Seree3** (`Abo-Seree3-Face-Icon.png`, celebrate/alert/listening reactions, `<640px` & `@media print` hidden), 3-theme switcher (**Obsidian / Daylight / Crimson Neon** `style.css?v=13`), WCAG 2.1 AA skip-link/focus-visible/labels, CloudFront invalidation (`IDZRJEL16XYQL9N3Z3NVTU6Z2X`) |
| **Member 3 — ML Dataset & SageMaker Serverless** | `ml/generate_dataset.py`, `ml/train.py`, `ml/deploy_sagemaker.py`, Private S3 ML bucket `fel-engaz-ml-775981996419`, `FelEngazSageMakerRole`, `fel-engaz-risk-endpoint` (`3072 MB`, `max_concurrency=5`) | Scaled dataset to **40,000 balanced clauses** (`RF-v3`, zero-leakage template-family split, `94.37%` holdout accuracy, `0.9442` macro F1, `9/10` adversarial benchmark in `ml/eval_report.json`), `SAGEMAKER_MODEL_SERVER_WORKERS=1`, `4.5s` cold-start fit |
| **Member 4 — Serverless API, Lambda & Guarded AI** | API Gateway REST API (`x8anlnh63g`, `prod`), `fel-engaz-scorer` Lambda (`lambda/scorer.py`), Groq `openai/gpt-oss-20b` / `120b` + deterministic fallback, hard-floor & abstention guardrails | `turn_number` clamped `1..5` + `"max_turns": 5`, turn-aware `prior_context` (`risk_delta`, `resolved_flags`, `turn_history_summary`), `latency_ms` / `model_used` / `fallback_used` observability, `max_tokens: 1200` + `reasoning_effort: "low"` |
| **Member 5 — FastAPI Application, Auth, Duo Mode & DynamoDB** | 6-page FastAPI + Jinja2 app (`app/main.py`, `app/auth.py`, `app/aws_clients.py`, `app/scenarios.py`, `app/templates/*`), Amazon Cognito (`eu-north-1_YkMbdSoLO`), `FelEngaz_Duels` & `FelEngaz_Users` (`Decimal`-safe), PRG `303` flows | Live **Amazon Cognito** Register/Login/Logout + One-Click Demo Login, HMAC-SHA256 `fel_engaz_session` cookies (`SESSION_SECRET`), strict Solo/Duo `403` isolation + `no-store` headers, **Duo Mode** (6-char `invite_code` + `"Copied!"` toast, **Private Team Huddle**, 4s polling with live `Take Turn` toggle), Quick-Fill clause presets, live risk-keyword warning pill, interactive **Counterparty Thinking Stage** + rotating status copy, `MAX_TURNS = 5` + `Undo` locked after close, Scorecard -> Focused Blind-Spot Drill, and theme-aware Chart.js |
| **Member 6 — IaC (CDK), CI/CD, Containers & QA** | `infra/fel_engaz_stack.py`, `.github/workflows/deploy-aws.yml`, `Dockerfile`, `tests/ui_agent.py`, Private ECR `fel-engaz-app`, ECS-on-EC2 (`t3.small`, AL2023, `LaunchTemplate`, `min_healthy_percent=0`), CloudWatch 7-day logs & CDK-managed `fel-engaz-lambda-errors` alarm | GitHub Actions CI/CD (`deploy-aws.yml`), automated Playwright Chrome UI agent (`tests/ui_agent.py` — 13/13 PASS), 2-context Duo sync + Scorecard-to-Drill + Cognito E2E suites, `demo-video/record_demo.js` (1080p capture), and `FEL_ENGAZ_FINAL_REPORT.md` sync |
