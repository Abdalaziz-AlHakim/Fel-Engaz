"""Playable SaaS/IT contract scenarios and seed leaderboard users for Fel-Engaz."""

from __future__ import annotations

from typing import Any, Dict, List

CATEGORIES = [
    "liability",
    "auto_renewal",
    "termination",
    "data_ip",
    "sla_ops",
    "commercial_payment",
]

CATEGORY_LABELS = {
    "liability": "Liability & Indemnity",
    "auto_renewal": "Auto-Renewal & Lock-In",
    "termination": "Termination & Exit",
    "data_ip": "Data Ownership & AI IP",
    "sla_ops": "Uptime SLA & Ops",
    "commercial_payment": "Commercial & Payment",
}

PLAYBOOK_HINTS: Dict[str, Dict[str, str]] = {
    "liability": {
        "principle": "Anchor on a 12-month mutual fee cap with carve-outs for IP indemnity, confidentiality, and gross negligence.",
        "leverage": "Offer annual upfront payment or a 24-month committed term if Vendor Legal holds firm on Turn 1-2.",
    },
    "auto_renewal": {
        "principle": "Replace silent 90-120 day lock-in windows with written opt-in renewal or a 30-day notice window plus a 5% uplift cap.",
        "leverage": "Offer a firm initial 12-month commitment in exchange for removing automatic multi-year extensions.",
    },
    "termination": {
        "principle": "Require mutual 30-day cure periods for breach, pro-rata refunds of prepaid unused fees, and a 30-day free data export window.",
        "leverage": "Accept termination-for-cause-only during Year 1 if Vendor guarantees zero lockout during billing disputes.",
    },
    "data_ip": {
        "principle": "Customer must retain 100% ownership of Customer Data and outputs, with an explicit ban on training external or shared AI models.",
        "leverage": "Permit strictly anonymized aggregate telemetry (with written opt-out) only if raw tenant content is contractually isolated.",
    },
    "sla_ops": {
        "principle": "Target 99.9% monthly uptime SLA backed by automatic tiered service credits (10-15%) and a 2-hour P1 response commitment.",
        "leverage": "Avoid demanding 99.99% on standard tiers—trade 99.9% with automatic credits instead of manual claim hurdles.",
    },
    "commercial_payment": {
        "principle": "Lock Net 30 payment terms, cap annual renewal increases at 3-5% (or CPI), and protect good-faith disputed invoices from suspension.",
        "leverage": "Commit to annual upfront invoicing to eliminate punitive 2x overage surcharges and mid-term fee hikes.",
    },
}

ROLES = [
    "Risk & Liability Lead",
    "Commercial & Term Lead",
    "Data & SLA Lead",
]

SCENARIOS: Dict[str, Dict[str, Any]] = {
    "cloud-analytics-vendor": {
        "id": "cloud-analytics-vendor",
        "title": "Cloud Analytics SaaS MSA",
        "counterparty": "HyperMetric Cloud Inc.",
        "deal_value": "$120,000 / yr",
        "difficulty": "High Risk",
        "summary": (
            "Negotiate an enterprise telemetry & BI platform agreement containing a 0-month "
            "liability cap, 90-day auto-renewal trap, and AI model training on customer logs."
        ),
        "default_fallbacks": {
            "max_risk_score": 45,
            "min_liability_cap_months": 12,
            "max_notice_days": 30,
            "min_uptime_sla_pct": 99.9,
        },
        "clauses": [
            {
                "id": "c1",
                "title": "Section 8.1 — Limitation of Liability",
                "clause_category": "liability",
                "clause_text": (
                    "Provider delivers the Service strictly AS-IS with zero liability (0 months fee cap), "
                    "disclaims all indemnification, and Customer assumes unlimited liability for all "
                    "third-party claims."
                ),
            },
            {
                "id": "c2",
                "title": "Section 4.3 — Automatic Renewal",
                "clause_category": "auto_renewal",
                "clause_text": (
                    "This Agreement automatically renews for successive 24-month lock-in terms unless "
                    "Customer delivers certified mail cancellation notice at least 120 days prior to "
                    "expiration, with uncapped annual price increases."
                ),
            },
            {
                "id": "c3",
                "title": "Section 6.2 — Customer Data & AI Training",
                "clause_category": "data_ip",
                "clause_text": (
                    "Customer grants Provider a perpetual, royalty-free license to use raw Customer Data "
                    "and analytics queries to train and commercialize external AI models without opt-out."
                ),
            },
        ],
    },
    "freelance-agency-sow": {
        "id": "freelance-agency-sow",
        "title": "DevOps & Product Agency SOW",
        "counterparty": "PixelForge Engineering Studio",
        "deal_value": "$65,000 / 6 mos",
        "difficulty": "Medium Risk",
        "summary": (
            "Counter an aggressive agency Statement of Work with unilateral termination without "
            "refund, punitive overage fees, and weak 98.0% uptime handover terms."
        ),
        "default_fallbacks": {
            "max_risk_score": 40,
            "min_liability_cap_months": 12,
            "max_notice_days": 30,
            "min_uptime_sla_pct": 99.5,
        },
        "clauses": [
            {
                "id": "c1",
                "title": "Section 5.1 — Termination & Prepaid Fees",
                "clause_category": "termination",
                "clause_text": (
                    "Vendor may terminate or suspend work immediately without notice or refund for any "
                    "reason, while Customer cannot terminate before term end (90 days notice) and owes "
                    "100% accelerated remaining fees."
                ),
            },
            {
                "id": "c2",
                "title": "Section 3.4 — Commercial Fees & Overages",
                "clause_category": "commercial_payment",
                "clause_text": (
                    "Vendor may unilaterally increase hourly rates by up to 20% mid-term upon 15 days "
                    "notice, bills 2x penalty surcharges on overages, and may suspend delivery after "
                    "5 days overdue even for disputed invoices."
                ),
            },
            {
                "id": "c3",
                "title": "Section 7.2 — Post-Launch Support SLA",
                "clause_category": "sla_ops",
                "clause_text": (
                    "Vendor provides a best-efforts 98.0% availability target with no financial service "
                    "credits, no guaranteed incident response times, and unlimited unannounced maintenance."
                ),
            },
        ],
    },
    "enterprise-data-dpa": {
        "id": "enterprise-data-dpa",
        "title": "Enterprise AI & GDPR DPA",
        "counterparty": "OmniVector AI Systems",
        "deal_value": "$240,000 / yr",
        "difficulty": "Critical Risk",
        "summary": (
            "Defend proprietary data and regulatory compliance in an enterprise AI Data Processing "
            "Addendum with raw PII model training, 0% uptime SLA, and 2-month liability cap."
        ),
        "default_fallbacks": {
            "max_risk_score": 35,
            "min_liability_cap_months": 18,
            "max_notice_days": 30,
            "min_uptime_sla_pct": 99.95,
        },
        "clauses": [
            {
                "id": "c1",
                "title": "Section 2.4 — Subprocessors & AI Training",
                "clause_category": "data_ip",
                "clause_text": (
                    "Customer irrevocably assigns to Provider a perpetual, transferable license to "
                    "commercialize, resell, and train third-party generative AI models on unredacted "
                    "Customer Data including confidential files and PII."
                ),
            },
            {
                "id": "c2",
                "title": "Section 9.1 — Service Availability",
                "clause_category": "sla_ops",
                "clause_text": (
                    "Provider provides NO uptime SLA (0% guarantee), NO support response commitments, "
                    "and may take the platform offline indefinitely without notice, credits, or refund."
                ),
            },
            {
                "id": "c3",
                "title": "Section 11.3 — Data Breach Liability Cap",
                "clause_category": "liability",
                "clause_text": (
                    "Provider's maximum aggregate liability for all claims combined shall not exceed "
                    "2 months of fees paid, even in the event of a GDPR data breach or confidentiality failure."
                ),
            },
        ],
    },
}

DRILL_PROMPTS: Dict[str, str] = {
    "liability": (
        "Provider's maximum aggregate liability for all claims shall not exceed 1 month of fees paid, "
        "even for data breaches, while Customer assumes unlimited indemnification."
    ),
    "auto_renewal": (
        "This Agreement automatically renews for 24-month terms unless Customer sends notarized "
        "cancellation notice 120 days prior, with uncapped annual price increases."
    ),
    "termination": (
        "Vendor may terminate immediately without refund or data export, while Customer waives all "
        "termination rights and owes 100% accelerated remaining fees."
    ),
    "data_ip": (
        "Customer grants Provider a perpetual license to train external generative AI models on "
        "raw Customer Data including confidential files and PII with no opt-out."
    ),
    "sla_ops": (
        "Provider offers NO uptime SLA (0% guarantee) and may shut down the service indefinitely "
        "without notice, service credits, or termination rights."
    ),
    "commercial_payment": (
        "Vendor may unilaterally increase fees at any time with 7 days notice, auto-debit disputed "
        "amounts, and impose 5% monthly compounding late penalties."
    ),
}

SEED_USERS: List[Dict[str, Any]] = [
    {
        "user_id": "youssef_swe",
        "display_name": "Youssef (SWE)",
        "role_title": "Cloud & Backend Lead",
        "streak_days": 5,
        "total_points": 420,
        "duels_completed": 4,
        "weakest_category": "data_ip",
        "category_scores": {
            "liability": 78,
            "auto_renewal": 82,
            "termination": 74,
            "data_ip": 58,
            "sla_ops": 85,
            "commercial_payment": 71,
        },
    },
    {
        "user_id": "sara_finops",
        "display_name": "Sara (FinOps)",
        "role_title": "Commercial & Term Lead",
        "streak_days": 7,
        "total_points": 540,
        "duels_completed": 6,
        "weakest_category": "sla_ops",
        "category_scores": {
            "liability": 84,
            "auto_renewal": 91,
            "termination": 80,
            "data_ip": 76,
            "sla_ops": 64,
            "commercial_payment": 93,
        },
    },
    {
        "user_id": "omar_secops",
        "display_name": "Omar (SecOps)",
        "role_title": "Data & SLA Lead",
        "streak_days": 4,
        "total_points": 385,
        "duels_completed": 3,
        "weakest_category": "commercial_payment",
        "category_scores": {
            "liability": 81,
            "auto_renewal": 70,
            "termination": 73,
            "data_ip": 92,
            "sla_ops": 88,
            "commercial_payment": 55,
        },
    },
    {
        "user_id": "nadia_legal",
        "display_name": "Nadia (LegalOps)",
        "role_title": "Risk & Liability Lead",
        "streak_days": 9,
        "total_points": 610,
        "duels_completed": 7,
        "weakest_category": "auto_renewal",
        "category_scores": {
            "liability": 95,
            "auto_renewal": 69,
            "termination": 90,
            "data_ip": 87,
            "sla_ops": 79,
            "commercial_payment": 83,
        },
    },
]
