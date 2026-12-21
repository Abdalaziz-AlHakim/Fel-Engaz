# Fel-Engaz — Contract Risk & Redline Negotiation Simulator

**Fel-Engaz** is a cloud-native contract risk and redline negotiation training platform built on AWS. Negotiators practice spotting high-risk commercial clauses, drafting redlines within a strict **5-turn cap**, holding **Target vs. Live** guardrails, collaborating in **Duo** rooms, and reviewing **Executive Scorecards** backed by machine learning risk scoring and LLM counter-responses.

## Key Features

* **5-Turn Redline Duels (`MAX_TURNS = 5`):** Iteratively redline risky clauses with live risk scores, **Turn Delta** badges, resolved-flag tracking, and `difflib` redline comparisons.
* **Guardrails & Risk Controls:** Track **Hard Floor** thresholds and **Target vs. Live** guardrail compliance turn by turn, with undo support on active turns and pre-close deal locking.
* **Solo & Duo Co-Op Rooms:** Play solo or team up in shared Duo rooms with invite codes, seat claiming, live state polling, and **Team Huddle** notes against a turn-aware AI counterparty.
* **Analytics, Drills & Leaderboard:** Track streaks, blind-spot clause drills, leaderboard rankings, private contract draft scanning, and print/PDF executive scorecards.
* **Interactive War-Room UX:** Supports **Obsidian**, **Daylight**, and **Crimson Neon** themes, a multi-beat splash intro, **Abo Seree3** hopping mascot coaching, interactive counterparty thinking states during turn evaluation, and seasonal/milestone community badges.

## Cloud Architecture (`eu-north-1` & `us-east-1`)

* **Networking & Compute:** Custom VPC across 2 Availability Zones with 1 NAT Gateway, S3 and DynamoDB Gateway VPC Endpoints, a public Application Load Balancer (ALB), and private `t3.small` EC2 capacity hosting Amazon ECS (`fel-engaz-cluster` / `fel-engaz-service`).
* **Edge, Static Assets & WAF:** Private S3 bucket served through Amazon CloudFront with Origin Access Control (OAC), protected by **AWS WAF** (`fel-engaz-regional-waf` on ALB and `fel-engaz-cloudfront-waf` in `us-east-1` on CloudFront) with custom JSON `403` block responses and security headers.
* **Scoring & Counterparty Intelligence:** Amazon API Gateway REST API invoking AWS Lambda (`fel-engaz-scorer`), backed by an **Amazon SageMaker Serverless** endpoint (`fel-engaz-risk-endpoint`, `3072 MB`, Scikit-Learn `RandomForest` `RF-v3` trained on 40k clauses) and **Groq API** (`openai/gpt-oss-20b`).
* **Persistence:** Amazon DynamoDB tables (`FelEngaz_Duels` and `FelEngaz_Users`).

## Security & Validation

* Dual-layer AWS WAF protection (SQLi, OWASP managed rules, and rate limiting) plus HTTP security headers.
* Signed session cookies, safe internal redirect validation, strict input length and allow-list checks, and least-privilege IAM roles.

## Team Ownership (`M1–M6`)

| Module | Owner | Responsibility |
| :--- | :--- | :--- |
| **M1** | Hussien Abdalfattah | VPC, subnets, NAT/Gateway endpoints, EC2/ECS/ALB compute |
| **M2** | Osama Youssry | Private S3 static assets & CloudFront OAC delivery |
| **M3** | Mohammed Ashraf | Regional & CloudFront AWS WAF policies and edge security |
| **M4** | Abdalaziz Atef (C) | API Gateway, Lambda scorer, SageMaker Serverless (`RF-v3`), & LLM integration |
| **M5** | Youssef Kady | FastAPI negotiation engine, guardrails, Duo rooms, & scoring logic |
| **M6** | Mohammed Osama | UI/themes, splash & mascot experience, DynamoDB persistence, & observability |
