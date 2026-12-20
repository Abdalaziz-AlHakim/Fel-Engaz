"""Generate a balanced synthetic SaaS/IT vendor contract clause dataset for Fel-Engaz.

Produces 2,000 rows evenly balanced across 6 clause categories and 4 risk labels
(0=Safe, 1=Warning, 2=High Risk, 3=Critical) using compositional clause templates
so the TF-IDF + RandomForest model generalizes well to unseen contract language.
Writes a stratified 80/20 split to ml/train.csv and ml/test.csv.
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Dict, List, Tuple

import pandas as pd
from sklearn.model_selection import train_test_split

SEED = 42
TOTAL_ROWS = 2000

CATEGORIES = [
    "liability",
    "auto_renewal",
    "termination",
    "data_ip",
    "sla_ops",
    "commercial_payment",
]

RISK_LABELS = [0, 1, 2, 3]  # 0=Safe, 1=Warning, 2=High Risk, 3=Critical

PARTIES = [
    ("Provider", "Customer"),
    ("Vendor", "Client"),
    ("Supplier", "Subscriber"),
    ("Company", "Licensee"),
    ("SaaS Vendor", "Enterprise Buyer"),
]

OPENERS = [
    "Notwithstanding anything to the contrary in this Agreement,",
    "Subject to the terms of the applicable Order Form,",
    "During the Subscription Term and any renewal thereof,",
    "To the fullest extent permitted by applicable law,",
    "Unless otherwise mutually agreed in writing by both parties,",
    "For the avoidance of doubt,",
    "In connection with the Services provided hereunder,",
    "",
]

SAFE_TAILS = [
    "Both parties retain standard legal remedies and mutual confidentiality protections.",
    "All terms apply symmetrically to both parties under governing law.",
    "Standard GDPR and SOC 2 compliance commitments remain unaffected.",
    "Neither party waives statutory remedies for fraud or willful misconduct.",
    "",
]

WARN_TAILS = [
    "Exceptions require prior executive sign-off from Vendor.",
    "Customer bears responsibility for tracking all notice deadlines.",
    "Standard remedies are narrowed to the express terms of the Order Form.",
    "",
]

HIGH_TAILS = [
    "Customer waives objection rights unless raised within 5 business days.",
    "Vendor reserves unilateral discretion over enforcement.",
    "No pro-rata refunds or credits apply under any circumstance.",
    "",
]

CRIT_TAILS = [
    "Customer irrevocably waives all equitable and statutory remedies.",
    "All obligations survive termination indefinitely at Vendor's sole discretion.",
    "Vendor disclaims every express and implied warranty in full.",
    "",
]


def _pick_party(rng: random.Random) -> Tuple[str, str]:
    return rng.choice(PARTIES)


def _prefix(rng: random.Random) -> str:
    p = rng.choice(OPENERS)
    return f"{p} " if p else ""


def _tail(risk_label: int, rng: random.Random) -> str:
    pool = [SAFE_TAILS, WARN_TAILS, HIGH_TAILS, CRIT_TAILS][risk_label]
    t = rng.choice(pool)
    return f" {t}" if t else ""


def _generate_clause(
    category: str, risk_label: int, rng: random.Random
) -> Dict[str, object]:
    """Generate one synthetic contract clause and its structured numeric features."""
    vendor, customer = _pick_party(rng)
    pref = _prefix(rng)
    tail = _tail(risk_label, rng)

    # Neutral defaults for features not directly governing this clause category
    notice_days = rng.choice([30, 45])
    liability_cap_months = rng.choice([12, 18, 24])
    auto_renew_flag = 0
    data_training_flag = 0
    uptime_sla_pct = rng.choice([99.5, 99.9, 99.95])

    if category == "liability":
        if risk_label == 0:
            liability_cap_months = rng.choice([12, 18, 24])
            cores = [
                f"each party's aggregate liability is mutually capped at {liability_cap_months} months of fees paid or payable, with carve-outs for gross negligence, willful misconduct, and IP indemnification.",
                f"total cumulative liability of {vendor} and {customer} shall not exceed {liability_cap_months} months of subscription fees, excluding confidentiality breaches and data protection obligations.",
                f"direct damages are mutually limited to {liability_cap_months} months of fees paid under the Order Form, and indirect damages are excluded symmetrically.",
                f"aggregate liability for either party is capped at {liability_cap_months} months of fees, with super-caps for data breach and IP indemnity claims.",
                f"both {vendor} and {customer} agree to a balanced {liability_cap_months}-month fee liability cap with standard mutual indemnification.",
            ]
        elif risk_label == 1:
            liability_cap_months = rng.choice([6, 9, 12])
            cores = [
                f"{vendor}'s aggregate liability is limited to {liability_cap_months} months of fees paid preceding the claim, while {customer}'s indemnity obligations carry a higher cap.",
                f"liability of {vendor} for any claim shall not exceed {liability_cap_months} months of subscription charges, excluding third-party subprocessor outages.",
                f"total liability of {vendor} is capped at {liability_cap_months} months of fees actually paid, with no explicit carve-out for security incidents.",
                f"{vendor} restricts direct damages to {liability_cap_months} months of fees and excludes liability for loss of data caused by ordinary negligence.",
            ]
        elif risk_label == 2:
            liability_cap_months = rng.choice([1, 2, 3])
            cores = [
                f"{vendor}'s maximum aggregate liability for all claims combined shall not exceed {liability_cap_months} months of fees paid, even for a data breach or confidentiality failure.",
                f"in no event will {vendor} be liable for more than {liability_cap_months} months of subscription fees, whereas {customer} bears uncapped liability for usage breaches.",
                f"{vendor} caps all direct and indemnification damages at {liability_cap_months} months of fees and disclaims fitness warranties.",
                f"aggregate liability of {vendor} is strictly limited to {liability_cap_months} months of fees with one-sided indemnification in favor of {vendor}.",
            ]
        else:  # Critical (3)
            liability_cap_months = 0
            cores = [
                f"{vendor} provides the Service strictly AS-IS with zero liability (0 months fee cap), disclaims all indemnification, and {customer} assumes unlimited liability for third-party claims.",
                f"{vendor} shall have no financial liability whatsoever (0 months cap) for data loss, security breaches, or IP infringement, while {customer} agrees to unlimited indemnification.",
                f"all liability of {vendor} is excluded in full (0 months fees) regardless of gross negligence, and {customer} assumes uncapped liability.",
                f"zero liability applies to {vendor} (0 months cap) under any legal theory, while {customer} holds {vendor} harmless without cap.",
            ]

    elif category == "auto_renewal":
        if risk_label == 0:
            auto_renew_flag = 0
            notice_days = rng.choice([15, 30])
            cores = [
                f"this Agreement does not automatically renew; any renewal requires {customer}'s written opt-in at least {notice_days} days prior to expiration at mutually agreed pricing.",
                f"upon expiration of the initial term, the subscription ends without auto-renewal unless {customer} executes a new Order Form with {notice_days} days notice.",
                f"no automatic renewal applies to this contract; {vendor} will send a reminder {notice_days} days before term end so {customer} may choose to renew.",
                f"renewal is strictly opt-in with {notice_days} days advance notice and zero automatic renewal lock-in.",
            ]
        elif risk_label == 1:
            auto_renew_flag = 1
            notice_days = rng.choice([30, 45])
            cores = [
                f"the subscription will automatically renew for successive one-year terms unless {customer} provides written non-renewal notice at least {notice_days} days before renewal, with price increases capped at 5%.",
                f"this Agreement auto-renews annually unless cancelled with {notice_days} days advance written notice; {vendor} will send a reminder before the window closes.",
                f"the Order Form automatically renews for 12 months unless terminated {notice_days} days prior to expiration, subject to CPI-capped uplift.",
                f"annual auto-renewal applies unless {customer} opts out {notice_days} days in advance via email or portal.",
            ]
        elif risk_label == 2:
            auto_renew_flag = 1
            notice_days = rng.choice([60, 75, 90])
            cores = [
                f"the Agreement automatically renews for successive 12-month periods unless {customer} sends certified mail notice at least {notice_days} days prior to expiration, with up to 15% unilateral price uplift.",
                f"auto-renewal is mandatory for another full annual term unless {customer} opts out {notice_days} days in advance, and {vendor} has no duty to send a renewal reminder.",
                f"unless {customer} submits written non-renewal notice {notice_days} days before the term ends, the subscription auto-renews at {vendor}'s then-current list pricing.",
                f"automatic renewal locks in another year unless cancelled {notice_days} days early, with unilateral annual fee escalation.",
            ]
        else:  # Critical (3)
            auto_renew_flag = 1
            notice_days = rng.choice([90, 120, 180])
            cores = [
                f"this Agreement automatically renews for a multi-year 36-month lock-in term unless {customer} delivers notarized cancellation notice at least {notice_days} days prior, with uncapped price increases.",
                f"the subscription auto-renews perpetually for 24-month terms with a strict {notice_days} days advance notice window; missed notice binds {customer} to full non-refundable renewal fees.",
                f"auto-renewal triggers automatically unless cancelled {notice_days} days before expiration via registered mail, locking {customer} in with a 25% annual fee escalation.",
                f"perpetual multi-year auto-renewal applies with a {notice_days}-day opt-out window and unilateral uncapped pricing.",
            ]

    elif category == "termination":
        if risk_label == 0:
            notice_days = rng.choice([15, 30])
            cores = [
                f"{customer} may terminate this Agreement for convenience upon {notice_days} days written notice and receive a pro-rata refund of all prepaid unused fees plus free data export.",
                f"either party may terminate for material breach after a 30-day cure period, and {customer} may terminate for convenience with {notice_days} days notice and pro-rata refund.",
                f"upon termination with {notice_days} days notice, {vendor} shall return and securely delete all {customer} data within 15 days and refund unearned prepaid fees.",
                f"{customer} retains flexible termination for convenience on {notice_days} days notice with full data portability and unused fee refund.",
            ]
        elif risk_label == 1:
            notice_days = rng.choice([30, 45, 60])
            cores = [
                f"either party may terminate for uncured material breach upon {notice_days} days written notice, however prepaid fees are non-refundable except for {vendor}'s material breach.",
                f"{customer} may terminate only at term end with {notice_days} days notice; early termination for convenience requires paying remaining committed fees.",
                f"termination for cause requires a {notice_days}-day written cure period, and post-termination data export is available for 14 days.",
                f"termination is limited to material breach with {notice_days} days cure notice and no convenience exit mid-term.",
            ]
        elif risk_label == 2:
            notice_days = rng.choice([60, 90])
            cores = [
                f"{vendor} may suspend or terminate access upon 5 days notice for suspected policy violations, whereas {customer} must give {notice_days} days notice and pay a 50% early termination penalty.",
                f"termination by {customer} is restricted to uncured breach after {notice_days} days cure, while {vendor} may terminate for convenience at any time without refund.",
                f"{customer} has no right to terminate for convenience and forfeits all prepaid fees upon termination; {vendor} charges data extraction fees after {notice_days} days.",
                f"asymmetric termination allows {vendor} immediate suspension while locking {customer} into a {notice_days}-day notice and early exit penalty.",
            ]
        else:  # Critical (3)
            notice_days = rng.choice([90, 120])
            cores = [
                f"{vendor} may terminate or suspend the Service immediately without notice or refund for any reason, while {customer} cannot terminate before term end ({notice_days} days notice) and owes 100% accelerated fees.",
                f"{customer} waives all termination rights during the committed term and must pay 100% of remaining contract value plus penalties; {vendor} may delete {customer} data immediately without export.",
                f"upon any dispute, {vendor} may unilaterally terminate access immediately with zero refund and withhold {customer} data until disputed invoices are paid ({notice_days} days lock-in).",
                f"immediate termination without refund or data export is reserved to {vendor}, while {customer} faces 100% accelerated fee penalties and {notice_days}-day lock-in.",
            ]

    elif category == "data_ip":
        if risk_label == 0:
            data_training_flag = 0
            cores = [
                f"{customer} retains exclusive ownership of all Customer Data and derived outputs; {vendor} shall never use Customer Data to train or fine-tune AI or machine learning models.",
                f"all intellectual property in Customer Data remains solely with {customer}; {vendor} prohibits AI model training on tenant data and encrypts all data at rest and in transit.",
                f"{vendor} claims no ownership over {customer} content or custom workflows, commits to zero secondary data usage or AI training, and provides 72-hour breach notification.",
                f"strict tenant isolation applies: {customer} owns all inputs and outputs, and {vendor} is barred from using Customer Data for model training.",
            ]
        elif risk_label == 1:
            data_training_flag = rng.choice([0, 1])
            if data_training_flag == 1:
                cores = [
                    f"{customer} owns Customer Data, but grants {vendor} a license to use anonymized telemetry and aggregated logs to improve product algorithms unless {customer} opts out in writing.",
                    f"{vendor} may use de-identified operational metrics to train internal analytics models, though {customer} retains ownership of raw inputs and may opt out.",
                ]
            else:
                cores = [
                    f"{customer} retains ownership of Customer Data, while {vendor} retains broad ownership over all feedback, configurations, and workflow templates created during onboarding.",
                    f"{vendor} does not train public AI models on Customer Data, but reserves the right to retain backup copies for 180 days post-termination without deletion certification.",
                ]
        elif risk_label == 2:
            data_training_flag = 1
            cores = [
                f"{customer} grants {vendor} a perpetual, royalty-free, worldwide license to use Customer Data and prompts to train, fine-tune, and improve {vendor}'s commercial AI models with no opt-out.",
                f"{vendor} may share de-identified Customer Data with third-party data brokers and use uploaded documents for machine learning training across all customers.",
                f"all derivative works, analytics, and AI outputs generated from {customer}'s data are owned exclusively by {vendor}, and {vendor} may train foundation models on Customer Data.",
                f"uploaded documents and prompts may be used without opt-out to train {vendor}'s commercial machine learning models.",
            ]
        else:  # Critical (3)
            data_training_flag = 1
            cores = [
                f"{customer} irrevocably assigns to {vendor} a perpetual, transferable, sublicensable license to commercialize, resell, and train third-party AI models on raw Customer Data including confidential files and PII.",
                f"{vendor} acquires ownership of all workflows, prompts, and generated IP, may train external AI models on unredacted Customer Data without restriction, and disclaims breach notification.",
                f"by uploading content, {customer} grants {vendor} unrestricted rights to monetize and train generative AI models on proprietary Customer Data indefinitely even after termination.",
                f"{vendor} may freely resell raw Customer Data, train external AI models on confidential PII, and claim ownership of all customer-generated outputs.",
            ]

    elif category == "sla_ops":
        if risk_label == 0:
            uptime_sla_pct = rng.choice([99.9, 99.95, 99.99])
            cores = [
                f"{vendor} guarantees {uptime_sla_pct}% monthly uptime SLA with automatic service credits up to 25% of monthly fees, 1-hour P1 response, and termination rights for chronic SLA breaches.",
                f"the Service maintains a {uptime_sla_pct}% availability SLA backed by 24/7 enterprise support, transparent status reporting, and pro-rata service credits.",
                f"{vendor} commits to {uptime_sla_pct}% uptime excluding pre-announced 2-hour maintenance windows, with RPO under 1 hour and RTO under 4 hours.",
                f"enterprise availability of {uptime_sla_pct}% monthly uptime is guaranteed with automatic credits and 24/7 incident escalation.",
            ]
        elif risk_label == 1:
            uptime_sla_pct = rng.choice([99.0, 99.5])
            cores = [
                f"{vendor} targets {uptime_sla_pct}% uptime SLA, but {customer} must submit a written credit claim within 10 days of an outage and credits are capped at 10% of monthly fees.",
                f"availability is committed at {uptime_sla_pct}% measured quarterly rather than monthly, excluding emergency maintenance and cloud provider disruptions.",
                f"{vendor} offers a {uptime_sla_pct}% uptime target with business-hours support only and service credits as {customer}'s sole remedy.",
                f"uptime target is {uptime_sla_pct}% with manual credit claims and limited business-hours technical support.",
            ]
        elif risk_label == 2:
            uptime_sla_pct = rng.choice([95.0, 98.0, 98.5])
            cores = [
                f"{vendor} provides a best-efforts {uptime_sla_pct}% availability target with no financial service credits, no guaranteed response times, and unlimited unannounced maintenance.",
                f"the Service is offered at {uptime_sla_pct}% uptime with credits capped at 2% of fees and excluded whenever downtime stems from software bugs.",
                f"{vendor} may deprecate core APIs upon 15 days notice and only commits to {uptime_sla_pct}% availability without disaster recovery guarantees.",
                f"best-efforts {uptime_sla_pct}% uptime applies with no meaningful credits or P1 incident response commitments.",
            ]
        else:  # Critical (3)
            uptime_sla_pct = 0.0
            cores = [
                f"{vendor} provides NO uptime SLA (0% guarantee), NO support response commitments, and may take the Service offline indefinitely without notice, credits, or refund.",
                f"the platform is delivered without any service level agreement (0.0% uptime commitment); {vendor} disclaims all responsibility for outages or data corruption.",
                f"zero SLA or availability warranty (0% uptime) applies, and {customer} has no right to credits or termination during multi-week outages.",
                f"no availability guarantee (0% uptime SLA) is offered, and {vendor} may suspend or shut down the platform without prior notice.",
            ]

    else:  # commercial_payment
        if risk_label == 0:
            notice_days = rng.choice([30, 45])
            cores = [
                f"invoices are payable Net 30 from receipt, {customer} may withhold disputed amounts in good faith without suspension, and annual price increases are capped at 3% with {notice_days} days notice.",
                f"fees are fixed for the full Subscription Term on Net 30 payment terms, with no hidden overage penalties and seat true-downs at renewal ({notice_days} days notice).",
                f"{vendor} bills on Net 45 terms, caps renewal uplift at CPI or 4% whichever is lower, and prohibits unilateral fee changes during the term.",
                f"transparent Net 30 billing applies with a strict 3% annual price cap and {notice_days} days advance notice of renewal pricing.",
            ]
        elif risk_label == 1:
            notice_days = rng.choice([30, 60])
            cores = [
                f"all fees are due upfront annually on Net 15 terms, late balances accrue 1.5% monthly interest, and {vendor} may increase pricing up to 8% at renewal with {notice_days} days notice.",
                f"invoices must be paid within 15 days; overage usage above contracted tiers is billed automatically at standard list rates without prior approval.",
                f"{customer} commits to minimum annual spend with no mid-term seat reductions, and {vendor} may audit usage once per year on {notice_days} days notice.",
                f"upfront annual payment on Net 15 terms applies with up to 8% renewal uplift upon {notice_days} days notice.",
            ]
        elif risk_label == 2:
            notice_days = rng.choice([15, 30])
            cores = [
                f"{vendor} may unilaterally increase subscription fees by up to 20% mid-term upon {notice_days} days notice, requires payment upon receipt, and may suspend service after 5 days overdue even for disputed invoices.",
                f"all fees are non-cancellable and non-refundable; usage overages trigger automatic 2x penalty surcharges and {customer} pays audit costs if variance exceeds 2%.",
                f"{vendor} reserves the right to change pricing tiers and add mandatory platform fees upon {notice_days} days email notice without a termination right.",
                f"unilateral 20% fee hikes on {notice_days} days notice and punitive 2x overage surcharges apply with immediate suspension for late payment.",
            ]
        else:  # Critical (3)
            notice_days = rng.choice([0, 7])
            cores = [
                f"{vendor} may modify prices and add uncapped usage surcharges at any time with {notice_days} days notice, auto-debit {customer}'s account including disputed charges, and charge 5% monthly compounding penalties.",
                f"fees are subject to unilateral unlimited price increases at {vendor}'s sole discretion ({notice_days} days notice), immediate shutdown and data lockout on any billing dispute, and non-refundable multi-year upfront commitment.",
                f"{customer} agrees to uncapped overage billing, unilateral mid-term fee hikes without right of termination ({notice_days} days notice), and reimbursement of all {vendor} legal fees regardless of dispute validity.",
                f"unlimited unilateral price increases with {notice_days} days notice, automatic debiting of disputed amounts, and immediate lockout upon dispute.",
            ]

    clause_text = f"{pref}{rng.choice(cores)}{tail}"

    return {
        "clause_text": clause_text,
        "clause_category": category,
        "notice_days": int(notice_days),
        "liability_cap_months": int(liability_cap_months),
        "auto_renew_flag": int(auto_renew_flag),
        "data_training_flag": int(data_training_flag),
        "uptime_sla_pct": float(uptime_sla_pct),
        "risk_label": int(risk_label),
    }


def generate_dataset(total_rows: int = TOTAL_ROWS, seed: int = SEED) -> pd.DataFrame:
    """Create a balanced synthetic dataset across all 6 categories and 4 risk labels."""
    rng = random.Random(seed)
    rows: List[Dict[str, object]] = []

    # 24 (category, risk_label) cells -> 2000 // 24 = 83 each, remainder 8
    cells = [(cat, lbl) for cat in CATEGORIES for lbl in RISK_LABELS]
    base_count = total_rows // len(cells)
    remainder = total_rows % len(cells)

    extra_indices = set(range(remainder))
    for idx, (cat, lbl) in enumerate(cells):
        count = base_count + (1 if idx in extra_indices else 0)
        for _ in range(count):
            rows.append(_generate_clause(cat, lbl, rng))

    rng.shuffle(rows)
    return pd.DataFrame(rows)


def main() -> None:
    ml_dir = Path(__file__).resolve().parent
    df = generate_dataset(TOTAL_ROWS, SEED)

    stratify_key = df["clause_category"].astype(str) + "_" + df["risk_label"].astype(str)
    train_df, test_df = train_test_split(
        df,
        test_size=0.20,
        random_state=SEED,
        stratify=stratify_key,
    )

    train_path = ml_dir / "train.csv"
    test_path = ml_dir / "test.csv"
    train_df.to_csv(train_path, index=False)
    test_df.to_csv(test_path, index=False)

    print(f"Generated {len(df)} synthetic contract clauses.")
    print(f"Saved train split ({len(train_df)} rows) to {train_path}")
    print(f"Saved test split  ({len(test_df)} rows) to {test_path}")
    print("\nCategory distribution (full):")
    print(df["clause_category"].value_counts().sort_index().to_string())
    print("\nRisk label distribution (full):")
    print(df["risk_label"].value_counts().sort_index().to_string())


if __name__ == "__main__":
    main()
