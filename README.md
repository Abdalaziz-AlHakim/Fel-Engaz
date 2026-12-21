# Fel-Engaz — Autonomous Contract Risk & Redline Negotiation Simulator

**Fel-Engaz** is an AWS-native, 6-page B2B SaaS contract negotiation and clause-risk training simulator deployed in **`eu-north-1` (Stockholm)**. It trains founders, engineers, and procurement leads to spot hidden commercial traps (zero-month liability caps, stealth auto-renewals, unrestricted AI model training on customer data, weak SLAs) and negotiate balanced enterprise clauses against a guarded AI counterparty before real money is on the line.

> **Training Simulator Notice:** Fel-Engaz provides simulated B2B SaaS clause risk scoring and negotiation practice for educational/training purposes only — **not legal advice**. An automated abstention guardrail declines non-SaaS legal topics.

---

## Core Features & Value Proposition

- **Strict 5-Turn Duel Engine (`MAX_TURNS = 5`):** Server-enforced 5-turn negotiation cap with an auto-pausing `Elapsed` timer, turn-by-turn risk deltas (`prev -> new`), resolved vs. remaining risk flags, `difflib` inline redline diffs, and locked `Undo Last Turn` once a deal is closed.
- **Live Target vs. Live Fallback Guardrails:** Configure thresholds (*Max Risk Score*, *Min Liability Cap*, *Max Notice Window*, *Min Uptime SLA*) on Page 2 and monitor real-time `PASS` / `BREACH` status on Page 3.
- **Solo & 2-Player Duo Co-Op Rooms:** Create a strictly isolated **Solo** room or a **Duo** room with a 6-character invite code (`"Copied!"` toast), **Private Team Huddle** chat (never sent to Groq/SageMaker), alternating `turn_holder` with dynamic `Take Turn` sync, and lightweight 4-second DynamoDB polling (`/duel/{id}/state`, `Cache-Control: no-store`).
- **Dual-Engine ML + Guarded AI Scoring:**
  - **Amazon SageMaker Serverless (`RF-v3`):** Scikit-Learn `RandomForestClassifier` trained on **40,000 balanced SaaS clauses** (`32,000` train / `8,000` zero-leakage held-out template-family test) achieving **`94.37%` holdout accuracy**, **`0.9442` macro F1**, and **`9/10` adversarial benchmark pass rate** (`ml/eval_report.json`).
  - **AWS Lambda + Groq (`openai/gpt-oss-20b`):** Turn-aware counterparty counsel (`prior_context` + Turn 1–2 hard floors + `120b` secondary + deterministic Python fallback) with live latency and model observability.
- **Analytics, Blind-Spot Drills & Draft Scanner:**
  - **Executive Scorecard (`/results/{id}`):** 4-axis KPI sub-scores with progress bars, Grade Tier badge, theme-aware Chart.js Radar & Concession Trajectory charts, Before/After Redline Diff, one-click **Print / Export PDF** memo (`@media print`), and a focused **Train Blind Spot ->** link.
  - **Streaks & Blind-Spot Drills (`/progress`):** Tracks 6-category mastery in DynamoDB and runs live micro-drills scoped to the user's weakest or duel-focused clause category.
  - **Leaderboard & Private S3 Draft Scanner (`/leaderboard`):** Live negotiator rankings plus `.txt`/`.md` contract draft upload archived privately to SSE-S3 (30-day auto-expiry) and scanned live.

---

## System & Cloud Architecture (`eu-north-1`)

```mermaid
flowchart LR
    User["Browser User"] -->|"Static CSS, PNG, JPEG"| GWAF["Global WAF (us-east-1)<br/>fel-engaz-cloudfront-waf"]
    GWAF --> CF["CloudFront CDN (OAC)<br/>E1HGFPN5B4VY6J"]
    CF -->|"Signed OAC Request"| S3["Private S3 Bucket<br/>BlockPublicAccess=ALL"]

    User -->|"HTTP :80 Pages 1-6"| RWAF["Regional WAF (eu-north-1)<br/>fel-engaz-regional-waf"]
    RWAF --> ALB["Public ALB (ALB-SG :80/:443)<br/>fel-engaz-alb"]
    ALB -->|"TCP :8000 ONLY"| ECS["ECS-on-EC2 (t3.small AL2023)<br/>Private Subnet (ECS-EC2-SG)"]

    ECS -->|"Cognito Auth"| COG["Amazon Cognito<br/>fel-engaz-users"]
    ECS -->|"Free Gateway Endpoint"| DDB["DynamoDB On-Demand<br/>FelEngaz_Duels & FelEngaz_Users"]
    ECS -->|"Free Gateway Endpoint"| S3
    ECS -->|"HTTPS POST /score-clause (1 NAT GW)"| RWAF2["Regional WAF (eu-north-1)<br/>API Gateway prod Stage"]
    RWAF2 --> APIGW["API Gateway REST API<br/>x8anlnh63g / prod"]
    APIGW --> LAM["Lambda (Python 3.12)<br/>fel-engaz-scorer"]
    LAM -->|"InvokeEndpoint"| SM["SageMaker Serverless (3072 MB)<br/>fel-engaz-risk-endpoint (RF-v3)"]
    LAM -->|"HTTPS REST"| GROQ["Groq API<br/>openai/gpt-oss-20b"]
```

### Live AWS Resource Inventory

| Layer | Resource / Identifier | Configuration Highlights |
| :--- | :--- | :--- |
| **VPC & Networking** | `fel-engaz-vpc` (`10.0.0.0/16`, 2 AZs) | 2 Public + 2 Private Subnets, **1 NAT Gateway**, **FREE S3 & DynamoDB Gateway Endpoints** |
| **Compute & Containers** | `fel-engaz-cluster` / `fel-engaz-service` | 1x `t3.small` EC2 (Amazon Linux 2023 `LaunchTemplate`, IMDSv2), Private ECR `fel-engaz-app`, `min_healthy_percent=0` |
| **Edge & Static CDN** | CloudFront `E1HGFPN5B4VY6J` + Private S3 | Modern **CloudFront OAC** (`S3BucketOrigin.with_origin_access_control`), `BlockPublicAccess.BLOCK_ALL`, SSE-S3, 30-day `uploads/` lifecycle |
| **WAF Protection** | `fel-engaz-regional-waf` (`eu-north-1`) + `fel-engaz-cloudfront-waf` (`us-east-1`) | OWASP Common + SQLi Managed Rule Sets + Rate Limit (`100 req / 5 min`), **Custom JSON `403`** response body on ALB & API Gateway `prod` |
| **Authentication** | Amazon Cognito `fel-engaz-users` (`eu-north-1_YkMbdSoLO`) | `USER_PASSWORD_AUTH` + auto-confirm via least-privilege IAM, paired with HMAC-SHA256 signed cookies & One-Click Demo Login fallback |
| **API & Serverless ML** | REST API `x8anlnh63g` + `fel-engaz-scorer` + `fel-engaz-risk-endpoint` | Python 3.12 Lambda (`25s` timeout, stdlib + `boto3`), SageMaker Serverless (`3072 MB`, `max_concurrency=5`, scales to zero), Groq `openai/gpt-oss-20b` |
| **Database & Observability** | `FelEngaz_Duels`, `FelEngaz_Users` + CloudWatch | DynamoDB On-Demand (`PAY_PER_REQUEST`, `Decimal`-safe), 7-day log retention, CDK-managed `fel-engaz-lambda-errors` alarm |

---

## UI & Experience Highlights

- **3 Persisted Themes (`localStorage.fel_engaz_theme`):** Flash-free `<head>` init across **Obsidian** (dark war-room), **Daylight** (high-contrast legal brief), and **Crimson Red Light-Line Neon** (`data-theme="crimson-neon"`), with live theme-aware Chart.js re-rendering.
- **Custom Brand Assets & 4-Beat Splash Screen (`~4.6s`):** Dedicated square `[F/E]` tab favicon (`FE-Favicon.png` + `/favicon.ico`), navbar & hero emblem (`Fel-Engaz-Icon.png`), layered HUD backdrop (`Fel-Engaz-Background_Splash.jpeg`), once-per-session `sessionStorage` playback, instant `Esc`/click skip, and footer **Replay Intro**.
- **Hopping Training Buddy — Abo Seree3 (`Abo-Seree3-Face-Icon.png`):** Crisp pixel-art hopping companion with squash-and-stretch hop physics, celebratory/alert/listening reaction poses, context-aware coaching tips, interactive Tactical Checklist, Jump-to-Action shortcuts, edge clamping, `< 640px` mobile hiding, and `@media print` hiding.
- **Interactive Counterparty Thinking Stage:** Animated radar scan bar, evaluation nodes, rotating `"Reading your defense..."` status copy, and clickable **Inspect Counterparty Stance** / **View Guardrail Target** drawers while SageMaker + Groq evaluate.
- **Seasonal Events & Milestone Toasts:** Automatic seasonal/demo-override event badges (`?event=zero_trap_week` / `duo_cup` / `spring_summit`) and non-blocking milestone toasts (*Major Risk Drop*, *Duo Teammate Joined*, *Streak Milestone*).
- **WCAG 2.1 AA Accessibility:** Semantic landmarks, skip-to-content link, crisp `:focus-visible` rings across all 3 themes, full `label[for]` form associations, and `prefers-reduced-motion` support.

---

## Security & Input Validation

- **Dual-Layer AWS WAF:** Regional WAF (`eu-north-1`) on ALB + API Gateway REST API `prod` stage returning custom JSON `403` bodies, plus Global WAF (`us-east-1`) on CloudFront.
- **Hardened HTTP Headers Middleware:** Attaches `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Permissions-Policy: camera=(), microphone=(), geolocation=()` to every response.
- **Session & Redirect Security:** HMAC-SHA256 `fel_engaz_session` cookies (`HttpOnly`, `SameSite=lax`, configurable `COOKIE_SECURE`, random 64-char hex `SESSION_SECRET` injected on deploy), strict relative-path `_sanitize_next_url()` blocking open redirects (`https://`, `//`, `\`), and per-IP sliding-window app rate limiting (`429`).
- **Strict Validation & Room Isolation:** Server-enforced `403` isolation on Solo/Duo rooms, closed-deal locks (`scored_user_update`), explicit length/category/6-char invite-code allow-lists, `.txt`/`.md` + MIME + `25 KB` upload validation, Jinja2 auto-escaping, and zero raw exception leakage.
- **Least-Privilege IAM & Security Groups:** `ALB-SG` allows `80`/`443` only; `ECS-EC2-SG` allows TCP `8000` strictly from `ALB-SG` (zero port `22`, zero `0.0.0.0/0`).

---

## Team Ownership (`M1–M6`)

| Member | Track | Core Scope |
| :--- | :--- | :--- |
| **M1 — Hussien Abdalfattah** | Network, VPC & Edge Security | Custom VPC (`10.0.0.0/16`), Public/Private Subnets, 1 NAT Gateway, S3/DynamoDB Gateway Endpoints, `ALB-SG` / `ECS-EC2-SG` isolation, Regional & Global WAF (`403` JSON), Security Headers middleware |
| **M2 — Osama Youssry** | CloudFront OAC, Private S3 & Brand UI | Private S3 `AssetsBucket` (`BLOCK_ALL`, SSE-S3, 30d lifecycle), CloudFront OAC, 3-theme CSS (`Obsidian` / `Daylight` / `Crimson Neon`), custom brand assets, 4-beat splash, hopping **Abo Seree3**, WCAG 2.1 AA |
| **M3 — Mohammed Ashraf** | ML Dataset & SageMaker Serverless | `ml/generate_dataset.py` (40k clauses), `ml/train.py`, `ml/deploy_sagemaker.py`, Private ML S3 bucket, `fel-engaz-risk-endpoint` (`RF-v3`, `3072 MB`, `94.37%` holdout, `0.9442` macro F1, `9/10` adversarial) |
| **M4 — Abdalaziz Atef** | Serverless API, Lambda & Guarded AI | API Gateway REST API (`x8anlnh63g`), `lambda/scorer.py` (`fel-engaz-scorer`), Groq `openai/gpt-oss-20b`/`120b` + fallback, Turn 1–2 hard floors, abstention guardrail, negation regexes, latency telemetry |
| **M5 — Youssef Kady** | FastAPI App, Auth, Duo Mode & DynamoDB | 6-page FastAPI + Jinja2 app (`app/`), Amazon Cognito + signed sessions, `FelEngaz_Duels` & `FelEngaz_Users`, strict `403` room isolation, Duo Mode + Team Huddle + 4s polling, `MAX_TURNS = 5`, presets, Counterparty Thinking Stage |
| **M6 — Mohammed Osama** | IaC (CDK), CI/CD, Containers & QA | `infra/fel_engaz_stack.py`, `Dockerfile`, Private ECR & ECS-on-EC2 (`t3.small` AL2023), CloudWatch logs/alarms, `.github/workflows/deploy-aws.yml`, Playwright UI Agent (`tests/ui_agent.py`), `demo-video/record_demo.js`, technical report |

---

## Local Development, Testing & Deployment

### Repository Structure
```text
Fel-Engaz/
├── app/                     # FastAPI web app, Cognito/HMAC auth, templates & static mirror
├── lambda/scorer.py         # Python 3.12 scoring & Groq negotiation Lambda (zero pip deps)
├── ml/                      # 40k synthetic dataset generator, RF-v3 trainer, SageMaker deployer
├── infra/                   # AWS CDK (Python) stack + static assets synced to Private S3
├── tests/ui_agent.py        # Automated Playwright headless Chrome UI & WCAG verification agent
├── demo-video/              # Playwright 1920x1080 commercial walkthrough recorder
├── .github/workflows/       # GitHub Actions CI/CD (deploy-aws.yml -> ECR -> ECS -> /health)
└── FEL_ENGAZ_FINAL_REPORT.md # Full architecture, trade-offs, demo playbook & teardown runbook
```

### Run Locally
```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r app\requirements.txt
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000 --reload
```

### Automated Playwright UI & Accessibility Verification
```powershell
.\.venv\Scripts\python.exe tests\ui_agent.py
```
*(Verified **13/13 PASS** against the live ALB: splash + `Esc`, WCAG landmarks/skip-link/labels, 3-theme persistence, hopping **Abo Seree3**, Login -> Setup -> Turn 1 -> Scorecard -> Progress -> Leaderboard, `0px` mobile overflow, and `0` JS errors.)*

### CI/CD Deployment (GitHub Actions)
`.github/workflows/deploy-aws.yml` triggers on push to `main` (or `workflow_dispatch`): builds & pushes `latest` + commit SHA to Amazon ECR (`eu-north-1`), forces a new ECS deployment on `fel-engaz-service`, waits for stability, and polls `/health` for `HTTP 200`. Configure these repository secrets in GitHub Settings (never commit keys):
- `AWS_ACCESS_KEY_ID`
- `AWS_SECRET_ACCESS_KEY`

For full AWS resource ARNs, engineering trade-off comparisons, professor demo playbook, and ordered teardown commands, see [FEL_ENGAZ_FINAL_REPORT.md](./FEL_ENGAZ_FINAL_REPORT.md).
