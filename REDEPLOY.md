# Fel-Engaz — Full AWS Re-Deployment Guide

This guide walks through re-deploying the complete **Fel-Engaz** cloud architecture from scratch into any AWS project (account) in **`eu-north-1`** (or your selected Region). All commands are parameterized with placeholders (`<YOUR_AWS_ACCOUNT_ID>`, `<YOUR_PROFILE>`, `<YOUR_GROQ_API_KEY>`, `<YOUR_DUCKDNS_TOKEN>`) — **never commit real credentials, API keys, or private keys to Git**.

---

## Architecture & Guardrails Summary

- **Region:** `eu-north-1` (only the Global CloudFront WAF lives in `us-east-1`).
- **Compute:** Custom VPC (`10.0.0.0/16`, 2 AZs, **1 NAT Gateway**, free S3 & DynamoDB Gateway Endpoints), **1x `t3.small`** Amazon Linux 2023 EC2 instance backing ECS (`fel-engaz-cluster` / `fel-engaz-service`, `desired_count=1`).
- **ML & AI:** **Amazon SageMaker Serverless Inference** (`fel-engaz-risk-endpoint`, `3072 MB`, scales to zero when idle) + AWS Lambda (`fel-engaz-scorer`) calling Groq (`openai/gpt-oss-20b` with `120b` + deterministic Python fallback).
- **Data & Auth:** Amazon DynamoDB On-Demand (`FelEngaz_Duels`, `FelEngaz_Users`), Amazon Cognito User Pool (`fel-engaz-users`), private S3 bucket (`BlockPublicAccess.BLOCK_ALL`) behind CloudFront OAC.
- **Security:** `ALB-SG` (80/443 from `0.0.0.0/0` only), `ECS-EC2-SG` (TCP `8000` from `ALB-SG` only, zero SSH), Regional AWS WAF (`fel-engaz-regional-waf`) attached to ALB + REST API Gateway (`prod`), and Global AWS WAF (`fel-engaz-cloudfront-waf` in `us-east-1`) attached to CloudFront.

---

## 1. Prerequisites

Install and verify the following locally:

- **AWS CLI v2** (`>= 2.32.0` for `aws login`)
- **Node.js 18+** & **AWS CDK v2** (`npx aws-cdk --version`)
- **Docker Desktop** (running locally to build and push the FastAPI image)
- **Python 3.12+**
- **Groq API Key** (free tier works with `openai/gpt-oss-20b`)
- *(Optional for HTTPS)* A free [DuckDNS](https://www.duckdns.org/) subdomain & token

Clone the repository and create the local Python virtual environment:

```powershell
git clone https://github.com/Abdalaziz-AlHakim/Fel-Engaz.git
cd Fel-Engaz
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r ml\requirements.txt -r infra\requirements.txt
```

Authenticate your AWS CLI profile:

```powershell
aws login --profile <YOUR_PROFILE>
aws sts get-caller-identity --profile <YOUR_PROFILE>
```

Set convenience variables for your PowerShell session:

```powershell
$AWS_ACCOUNT_ID = "<YOUR_AWS_ACCOUNT_ID>"
$AWS_REGION     = "eu-north-1"
$AWS_PROFILE    = "<YOUR_PROFILE>"
```

---

## 2. Generate the `RF-v3` Dataset & Deploy SageMaker Serverless (`ml/`)

The ML pipeline generates 40,000 balanced SaaS/IT contract clauses (`32,000` train / `8,000` holdout test), verifies zero-leakage metrics (`ml/eval_report.json`), packages `model.tar.gz`, and deploys **`fel-engaz-risk-endpoint`** on **SageMaker Serverless Inference** (`3072 MB`, `max_concurrency=5`).

```powershell
# 1. Generate 40,000 synthetic clauses (ml/train.csv & ml/test.csv)
.\.venv\Scripts\python.exe ml\generate_dataset.py

# 2. (Optional) Run local evaluation & adversarial check
.\.venv\Scripts\python.exe ml\train.py

# 3. Create private S3 bucket (fel-engaz-ml-<ACCOUNT_ID>), FelEngazSageMakerRole,
#    upload model.tar.gz, deploy fel-engaz-risk-endpoint, and run Safe vs Critical smoke tests
$env:AWS_PROFILE = $AWS_PROFILE
$env:AWS_DEFAULT_REGION = $AWS_REGION
.\.venv\Scripts\python.exe ml\deploy_sagemaker.py
```

Confirm the endpoint is `InService`:

```powershell
aws sagemaker describe-endpoint `
  --endpoint-name fel-engaz-risk-endpoint `
  --region $AWS_REGION --profile $AWS_PROFILE `
  --query "{Name:EndpointName,Status:EndpointStatus}"
```

---

## 3. Bootstrap & Deploy the AWS CDK Stack (`infra/`)

> **Important Note on HTTPS Certificate ARN:** `infra/fel_engaz_stack.py` attaches an ACM certificate ARN (`FEL_ENGAZ_ACM_CERT_ARN`) to the ALB `HTTPS:443` listener.
> - If you want **HTTPS immediately**, complete **Step 5** (issue & import your ACM certificate) first and set `$env:FEL_ENGAZ_ACM_CERT_ARN = "<YOUR_ACM_CERT_ARN>"` before `cdk deploy`.
> - If you want to deploy **HTTP-only first**, temporarily forward `HttpListener` (`:80`) to `[target_group]` and omit `HttpsListener` until your certificate is imported.

Generate a strong random `SESSION_SECRET`, export your `GROQ_API_KEY`, bootstrap CDK (once per account/region), synthesize, and deploy:

```powershell
# Generate a cryptographically strong 64-char hex SESSION_SECRET
$env:SESSION_SECRET = (.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))")
$env:GROQ_API_KEY   = "<YOUR_GROQ_API_KEY>"
# Optional if deploying HTTPS immediately:
# $env:FEL_ENGAZ_ACM_CERT_ARN = "arn:aws:acm:eu-north-1:<YOUR_AWS_ACCOUNT_ID>:certificate/<CERT_ID>"

cd infra
npx aws-cdk bootstrap "aws://$AWS_ACCOUNT_ID/$AWS_REGION" --profile $AWS_PROFILE
npx aws-cdk synth --profile $AWS_PROFILE
npx aws-cdk deploy --require-approval never --profile $AWS_PROFILE
cd ..
```

Record the stack outputs (`AlbUrl`, `CloudFrontUrl`, `ApiGatewayUrl`, `EcrRepoUri`, `AssetsBucketName`, `CognitoUserPoolId`, `CognitoUserPoolClientId`).

---

## 4. Build, Push & Deploy the FastAPI App to ECR & ECS

Log into Amazon ECR, build the Docker image from the repository root, push `latest`, and force a new ECS deployment on `fel-engaz-service`:

```powershell
$ECR_URI = "$AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/fel-engaz-app"

# 1. Authenticate Docker to ECR
aws ecr get-login-password --region $AWS_REGION --profile $AWS_PROFILE |
  docker login --username AWS --password-stdin "$AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com"

# 2. Build & push container image
docker build -t fel-engaz-app:latest .
docker tag fel-engaz-app:latest "${ECR_URI}:latest"
docker push "${ECR_URI}:latest"

# 3. Roll out onto ECS-on-EC2 and wait for healthy service
aws ecs update-service `
  --cluster fel-engaz-cluster `
  --service fel-engaz-service `
  --force-new-deployment `
  --region $AWS_REGION --profile $AWS_PROFILE

aws ecs wait services-stable `
  --cluster fel-engaz-cluster `
  --services fel-engaz-service `
  --region $AWS_REGION --profile $AWS_PROFILE
```

*(Optional CI/CD)* If using `.github/workflows/deploy-aws.yml`, add `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` to your GitHub repository Secrets (**Settings -> Secrets and variables -> Actions**).

---

## 5. Optional: HTTPS (`:443`) via DuckDNS + Let's Encrypt + ACM

To serve Fel-Engaz over HTTPS with a browser-trusted padlock:

1. **Point DuckDNS to your ALB IPv4:**
   ```powershell
   $ALB_DNS = "<YOUR_ALB_DNS_NAME>"  # from CDK output AlbUrl (without http://)
   $ALB_IP  = (Resolve-DnsName $ALB_DNS -Type A | Select-Object -First 1 -ExpandProperty IPAddress)
   Invoke-RestMethod "https://www.duckdns.org/update?domains=<YOUR_SUBDOMAIN>&token=<YOUR_DUCKDNS_TOKEN>&ip=$ALB_IP"
   ```

2. **Issue a free Let's Encrypt TLS Certificate (DNS-01 via DuckDNS TXT API):**
   Use `certbot` (with `certbot-dns-duckdns`) or Python `acme` + `cryptography` against `https://acme-v02.api.letsencrypt.org/directory` using `_acme-challenge.<YOUR_SUBDOMAIN>.duckdns.org` TXT records. Keep `privkey.pem`, `cert.pem`, and `chain.pem` **outside the Git repository**.

3. **Import into AWS Certificate Manager (`eu-north-1`):**
   ```powershell
   aws acm import-certificate `
     --certificate fileb://cert.pem `
     --private-key fileb://privkey.pem `
     --certificate-chain fileb://chain.pem `
     --region $AWS_REGION --profile $AWS_PROFILE
   ```
   Copy the returned `CertificateArn`, set `$env:FEL_ENGAZ_ACM_CERT_ARN`, update `CUSTOM_DOMAIN` in `infra/fel_engaz_stack.py`, and re-run `cdk deploy` (remembering to keep `$env:GROQ_API_KEY` and `$env:SESSION_SECRET` exported).

> **ALB IPv4 Rotation Tip:** AWS ALBs occasionally rotate IPv4 addresses. Re-run the 2-line DuckDNS `Resolve-DnsName` + `Invoke-RestMethod` update above if your domain ever times out.

---

## 6. Attach Global CloudFront WAF (`us-east-1`) & Verify End-to-End

1. **Global CloudFront WAF (`us-east-1`, Scope `CLOUDFRONT`):**
   - In the AWS Console (**WAF & Shield -> Switch region to `Global (CloudFront)` / `us-east-1`**), create a Web ACL named `fel-engaz-cloudfront-waf`.
   - Add `AWSManagedRulesCommonRuleSet`, `AWSManagedRulesSQLiRuleSet`, and a rate-based rule (`1500 req / 5 min`).
   - Associate it with your CloudFront distribution from the CDK output.

2. **Run Live Verification Checks:**
   ```powershell
   $APP_URL = "https://<YOUR_SUBDOMAIN>.duckdns.org"  # or http://<YOUR_ALB_DNS_NAME>
   $CF_URL  = "<YOUR_CLOUDFRONT_URL>"
   $API_URL = "<YOUR_API_GATEWAY_URL>"

   # App health (expect 200 OK)
   curl.exe -s -w "`nHTTP=%{http_code}`n" "$APP_URL/health"

   # CloudFront static asset via OAC (expect 200 OK)
   curl.exe -s -o NUL -w "CF_STATIC=%{http_code}`n" "$CF_URL/static/style.css"

   # Regional WAF SQLi test (expect 403 Forbidden with custom JSON body)
   curl.exe -s -w "`nHTTP=%{http_code}`n" "$APP_URL/?q=1%27%20OR%20%271%27%3D%271"

   # Global WAF SQLi test on CloudFront (expect 403 Forbidden)
   curl.exe -s -o NUL -w "CF_WAF_SQLI=%{http_code}`n" "$CF_URL/static/style.css?q=1%27%20OR%20%271%27%3D%271"

   # API Gateway -> Lambda -> SageMaker Serverless + Groq (expect 200 OK)
   curl.exe -s -X POST "${API_URL}score-clause" `
     -H "Content-Type: application/json" `
     -d '{"clause_text":"Provider shall have unlimited liability cap of 12 months fees and 60 days termination notice.","clause_category":"liability","turn_number":1}'
   ```

---

## 7. Optional: Restore DynamoDB Backup Items

If you previously exported local backups (`backups/dynamodb_duels_backup.json` and `backups/dynamodb_users_backup.json` — ignored by `.gitignore`), you can restore them into the newly created tables:

```powershell
.\.venv\Scripts\python.exe -c "import json, boto3
client = boto3.Session(profile_name='<YOUR_PROFILE>', region_name='eu-north-1').client('dynamodb')
for table, path in [('FelEngaz_Users', 'backups/dynamodb_users_backup.json'), ('FelEngaz_Duels', 'backups/dynamodb_duels_backup.json')]:
    items = json.load(open(path, encoding='utf-8')).get('Items', [])
    for item in items:
        client.put_item(TableName=table, Item=item)
    print(f'Restored {len(items)} items into {table}')"
```

---

## 8. Clean Teardown to \$0/day

To cleanly remove all billable AWS resources when finished:

1. Disassociate and delete `fel-engaz-cloudfront-waf` in `us-east-1` (`--scope CLOUDFRONT`).
2. Run `cd infra; npx aws-cdk destroy --force --profile <YOUR_PROFILE>; cd ..`.
3. Delete SageMaker endpoint `fel-engaz-risk-endpoint`, endpoint config, model, `s3://fel-engaz-ml-<YOUR_AWS_ACCOUNT_ID>`, `FelEngazSageMakerRole`, and CloudWatch alarm `fel-engaz-lambda-errors`.
4. Confirm all 5 checks return `[]`:
   - `aws ec2 describe-nat-gateways --region eu-north-1 --filter Name=state,Values=available --query "NatGateways" --profile <YOUR_PROFILE>`
   - `aws elbv2 describe-load-balancers --region eu-north-1 --query "LoadBalancers" --profile <YOUR_PROFILE>`
   - `aws sagemaker list-endpoints --region eu-north-1 --query "Endpoints" --profile <YOUR_PROFILE>`
   - `aws wafv2 list-web-acls --scope REGIONAL --region eu-north-1 --query "WebACLs" --profile <YOUR_PROFILE>`
   - `aws wafv2 list-web-acls --scope CLOUDFRONT --region us-east-1 --query "WebACLs" --profile <YOUR_PROFILE>`
