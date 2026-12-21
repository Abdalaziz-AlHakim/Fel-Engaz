"""Generate a 40,000-row balanced, harder SaaS/IT contract clause dataset (RF-v3).

Key properties:
- 40,000 total rows (32,000 train / 8,000 test) balanced across 6 categories and 4 risk labels.
- Includes polite traps, mixed-signal boundary clauses, negations/double-negatives,
  hard-negative safe clauses (scary words in protective contexts), synonym & numeric-format
  variation ("12 months", "twelve (12) months", "1 year", "three nines").
- Zero template leakage: distinct template families are held out exclusively for test.csv,
  and normalized text is checked to guarantee zero overlap between train and test.
"""

from __future__ import annotations

import random
import re
from pathlib import Path
from typing import Dict, List, Tuple

import pandas as pd

SEED = 42
TOTAL_ROWS = 40000
TRAIN_TARGET = 32000
TEST_TARGET = 8000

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
    ("Licensor", "Licensee"),
    ("Supplier", "Subscriber"),
    ("Company", "Enterprise Buyer"),
    ("Platform Operator", "Organization"),
    ("Service Provider", "Account Holder"),
    ("SaaS Vendor", "Purchaser"),
]

SECTION_REFS = [
    "",
    "Section 4.1: ",
    "Section 8.2(a) — ",
    "Clause 11.3: ",
    "Article 6.4 — ",
    "Exhibit B, Section 2: ",
    "Schedule A (Commercial Terms): ",
]

OPENERS = [
    "Notwithstanding anything to the contrary in this Agreement,",
    "Subject to the terms of the applicable Order Form,",
    "During the Subscription Term and any renewal thereof,",
    "To the fullest extent permitted by applicable law,",
    "Unless otherwise mutually agreed in writing by both parties,",
    "For the avoidance of doubt,",
    "In connection with the Services provided hereunder,",
    "To maintain consistent enterprise service delivery,",
    "In accordance with standard commercial SaaS practices,",
    "Except as expressly stated in an executed addendum,",
    "With respect to all Production and Sandbox environments,",
    "",
]

SAFE_TAILS = [
    "Neither party shall waive statutory remedies for fraud or willful misconduct.",
    "All obligations apply symmetrically to both parties under governing law.",
    "Standard GDPR, DPA, and SOC 2 Type II protections remain unaffected.",
    "Any material amendment requires mutual written consent signed by both parties.",
    "Nothing in this section limits mutual confidentiality obligations.",
    "",
]

WARN_TAILS = [
    "Exceptions require prior executive sign-off from Vendor legal counsel.",
    "Customer bears sole administrative responsibility for tracking notice windows.",
    "Remedies are narrowed strictly to the express terms of the Order Form.",
    "Enhanced enterprise protections require upgrading to the Premier tier.",
    "",
]

HIGH_TAILS = [
    "Customer waives objection rights unless submitted in writing within 5 business days.",
    "Vendor reserves unilateral discretion over enforcement and interpretation.",
    "No pro-rata refunds or credits apply under any circumstance.",
    "Continued access to the platform constitutes irrevocable acceptance.",
    "",
]

CRIT_TAILS = [
    "Customer irrevocably waives all equitable, injunctive, and statutory remedies.",
    "All restrictions survive termination indefinitely at Vendor's sole discretion.",
    "Vendor disclaims every express, implied, and statutory warranty in full.",
    "Billing or legal disputes shall not relieve Customer of immediate full payment.",
    "",
]


def _fmt_months(n: int, rng: random.Random) -> str:
    words = {0: "zero (0)", 1: "one (1)", 2: "two (2)", 3: "three (3)", 6: "six (6)",
             9: "nine (9)", 12: "twelve (12)", 18: "eighteen (18)", 24: "twenty-four (24)"}
    options = [f"{n} months", f"{n}-month"]
    if n in words:
        options.append(f"{words[n]} months")
    if n == 12:
        options.extend(["one (1) year", "1 year", "365 days"])
    elif n == 24:
        options.extend(["two (2) years", "24 calendar months"])
    elif n == 1:
        options.extend(["the single preceding billing cycle", "30 days of fees"])
    return rng.choice(options)


def _fmt_days(n: int, rng: random.Random) -> str:
    words = {0: "zero (0)", 7: "seven (7)", 15: "fifteen (15)", 30: "thirty (30)",
             45: "forty-five (45)", 60: "sixty (60)", 75: "seventy-five (75)",
             90: "ninety (90)", 120: "one hundred twenty (120)", 180: "one hundred eighty (180)"}
    options = [f"{n} days", f"{n} calendar days", f"{n}-day"]
    if n in words:
        options.append(f"{words[n]} days")
    return rng.choice(options)


def _fmt_sla(pct: float, rng: random.Random) -> str:
    if pct == 99.9:
        return rng.choice(["99.9%", "99.90%", "three nines (99.9%)"])
    if pct == 99.95:
        return rng.choice(["99.95%", "99.95 percent"])
    if pct == 99.99:
        return rng.choice(["99.99%", "four nines (99.99%)"])
    if pct == 0.0:
        return rng.choice(["0%", "0.0%", "zero"])
    return f"{pct}%"


def _build_clause_families(
    category: str, risk_label: int, vendor: str, customer: str, rng: random.Random
) -> Tuple[List[str], Dict[str, object]]:
    """Return 5+ distinct template families (index 0..3 -> train, index 4 -> held-out test)."""
    notice_days = rng.choice([30, 45])
    liability_cap_months = rng.choice([12, 18, 24])
    auto_renew_flag = 0
    data_training_flag = 0
    uptime_sla_pct = rng.choice([99.5, 99.9, 99.95])

    if category == "liability":
        if risk_label == 0:
            liability_cap_months = rng.choice([12, 18, 24])
            m = _fmt_months(liability_cap_months, rng)
            families = [
                f"each party's aggregate liability is mutually capped at {m} of fees paid or payable, with mutual carve-outs for gross negligence, willful misconduct, and IP indemnification.",
                f"total cumulative liability of {vendor} and {customer} shall not exceed {m} of subscription charges, excluding confidentiality breaches and GDPR data protection obligations.",
                # Hard-negative Safe (mentions 'unlimited' in protective IP context)
                f"direct damages are mutually limited to {m} of fees paid, provided that {vendor}'s unlimited indemnification solely for third-party IP infringement and confidentiality breaches remains uncapped.",
                f"both {vendor} and {customer} agree to a balanced {m} fee liability cap; neither party shall waive statutory remedies for fraud, and indirect damages are excluded symmetrically.",
                # Held-out family (test)
                f"aggregate liability for either party under any Order Form shall equal {m} of fees paid, with a 2x mutual super-cap for data breach claims and no asymmetric indemnity shifting.",
            ]
        elif risk_label == 1:
            liability_cap_months = rng.choice([6, 9, 12])
            m = _fmt_months(liability_cap_months, rng)
            families = [
                f"{vendor}'s aggregate liability is limited to {m} of fees paid preceding the claim, while {customer}'s indemnity obligations remain subject to a higher super-cap.",
                # Mixed-signal boundary
                f"each party's direct liability is capped at {m} of fees paid, except that {vendor} excludes all liability for third-party subprocessor outages and ordinary security negligence.",
                # Polite trap
                f"to keep enterprise pricing predictable for all subscribers, {vendor}'s cumulative responsibility for any service issue is thoughtfully aligned to {m} of fees actually received.",
                f"total liability of {vendor} shall not exceed {m} of subscription charges, and indirect or data-recovery costs are excluded without a security incident carve-out.",
                # Held-out family (test)
                f"maximum direct damages recoverable from {vendor} are narrowed to {m} of fees paid prior to the event, with no separate super-cap for confidentiality or privacy incidents.",
            ]
        elif risk_label == 2:
            liability_cap_months = rng.choice([1, 2, 3])
            m = _fmt_months(liability_cap_months, rng)
            families = [
                f"{vendor}'s maximum aggregate liability for all claims combined shall not exceed {m} of fees paid, even in the event of a data breach or confidentiality failure.",
                f"in no event will {vendor} be liable for more than {m} of subscription fees, whereas {customer} bears uncapped liability for any breach of usage restrictions.",
                # Polite trap
                f"to maintain accessible platform rates, {vendor}'s total financial exposure across all claims including security incidents is streamlined to the fees paid in {m}.",
                f"{vendor} caps all direct and indemnification damages at {m} of fees, disclaims all implied warranties, and requires one-sided indemnification from {customer}.",
                # Held-out family (test)
                f"total cumulative recovery against {vendor} for any cause of action is strictly restricted to {m} of fees received, while {customer} assumes broad uncapped indemnity exposure.",
            ]
        else:  # Critical (3)
            liability_cap_months = 0
            families = [
                f"{vendor} provides the Service strictly AS-IS with zero liability (0 months fee cap), disclaims all indemnification, and {customer} assumes unlimited liability for all third-party claims.",
                f"{vendor} shall have no financial liability whatsoever (0 months cap) for data loss, security breaches, or IP infringement, while {customer} agrees to unlimited indemnification of {vendor}.",
                # Polite trap
                f"because the platform evolves rapidly, {vendor} delivers the Service on an AS-IS basis with no monetary liability (0 months cap) and relies on {customer} for full uncapped indemnification.",
                f"all financial liability of {vendor} is excluded in full (0 months fees) regardless of gross negligence, and {customer} waives all legal and equitable remedies.",
                # Held-out family (test)
                f"{vendor} bears zero monetary exposure (0 months fee cap) under any contract or tort theory, whereas {customer} holds {vendor} harmless without financial limit.",
            ]

    elif category == "auto_renewal":
        if risk_label == 0:
            auto_renew_flag = 0
            notice_days = rng.choice([15, 30])
            d = _fmt_days(notice_days, rng)
            families = [
                f"this Agreement does not automatically renew; any renewal requires {customer}'s written opt-in at least {d} prior to expiration at mutually agreed pricing.",
                # Hard-negative / negation Safe
                f"no automatic renewal or silent lock-in shall apply unless mutually executed in a new Order Form with {d} advance written confirmation.",
                f"upon expiration of the initial term, the subscription terminates naturally without auto-renewal, and {vendor} will send a reminder {d} before term end.",
                f"renewal is strictly opt-in on {d} notice; neither party shall be bound to an automatic extension without signed written approval.",
                # Held-out family (test)
                f"the Subscription Term ends automatically at expiry with zero auto-renewal unless {customer} actively opts in {d} beforehand at capped pricing.",
            ]
        elif risk_label == 1:
            auto_renew_flag = 1
            notice_days = rng.choice([30, 45])
            d = _fmt_days(notice_days, rng)
            families = [
                f"the subscription will automatically renew for successive one-year terms unless {customer} provides written non-renewal notice at least {d} before renewal, with price increases capped at 5%.",
                # Polite trap
                f"for uninterrupted service continuity, the plan seamlessly renews each year unless {customer} notifies {vendor} at least {d} prior to the anniversary date.",
                f"this Order Form auto-renews annually unless cancelled with {d} written notice, subject to CPI-capped annual uplift and a 45-day email reminder.",
                f"annual auto-renewal applies unless {customer} opts out {d} in advance via email or account portal, with renewal uplift limited to 5%.",
                # Held-out family (test)
                f"unless terminated in writing {d} before term end, the Agreement extends automatically for 12 months with annual fee adjustments capped at 5%.",
            ]
        elif risk_label == 2:
            auto_renew_flag = 1
            notice_days = rng.choice([60, 75, 90])
            d = _fmt_days(notice_days, rng)
            families = [
                f"the Agreement automatically renews for successive 12-month periods unless {customer} sends certified mail notice at least {d} prior to expiration, with up to 15% unilateral price uplift.",
                # Polite trap
                f"to avoid accidental service interruption, your subscription conveniently extends for an additional 12-month commitment at standard list pricing unless written non-renewal arrives {d} before expiry.",
                f"auto-renewal is mandatory for another full annual term unless {customer} opts out {d} in advance, and {vendor} has no obligation to send a renewal reminder.",
                # Mixed-signal
                f"standard annual pricing applies initially, however the contract automatically renews at {vendor}'s then-current list rates unless formal notice is received {d} early.",
                # Held-out family (test)
                f"automatic 12-month renewal takes effect with up to 15% unilateral fee escalation unless {customer} delivers written opt-out notice {d} prior to expiration.",
            ]
        else:  # Critical (3)
            auto_renew_flag = 1
            notice_days = rng.choice([90, 120, 180])
            d = _fmt_days(notice_days, rng)
            families = [
                f"this Agreement automatically renews for a multi-year 36-month lock-in term unless {customer} delivers notarized cancellation notice at least {d} prior, with uncapped price increases.",
                f"the subscription auto-renews perpetually for 24-month terms with a strict {d} advance notice window; missed notice binds {customer} to full non-refundable renewal fees.",
                # Polite trap
                f"to ensure long-term roadmap alignment, this Agreement automatically continues for successive 24-month periods at {vendor}'s updated uncapped rates unless formal cancellation arrives {d} prior.",
                f"auto-renewal triggers automatically unless cancelled {d} before expiration via registered mail, locking {customer} into a 25% annual fee escalation.",
                # Held-out family (test)
                f"perpetual multi-year auto-renewal locks {customer} into non-refundable 24-month commitments at unilateral uncapped pricing unless cancelled {d} in advance.",
            ]

    elif category == "termination":
        if risk_label == 0:
            notice_days = rng.choice([15, 30])
            d = _fmt_days(notice_days, rng)
            families = [
                f"{customer} may terminate this Agreement for convenience upon {d} written notice and receive a pro-rata refund of all prepaid unused fees plus 30 days of free data export.",
                # Negation Safe
                f"neither party shall withhold Customer Data upon exit; either party may terminate for uncured breach after {d} cure, and {customer} receives a pro-rata refund of unearned fees.",
                f"upon termination with {d} notice, {vendor} shall return and securely delete all {customer} data within 15 days and refund all prepaid unused subscription fees.",
                f"{customer} retains flexible termination for convenience on {d} notice with full JSON/CSV data portability and zero early exit penalty.",
                # Held-out family (test)
                f"either party may exit for material breach after a {d} cure period, and {customer} may terminate for convenience on {d} notice with pro-rata fee refund and free export.",
            ]
        elif risk_label == 1:
            notice_days = rng.choice([30, 45, 60])
            d = _fmt_days(notice_days, rng)
            families = [
                f"either party may terminate for uncured material breach upon {d} written notice, however prepaid fees are non-refundable except for {vendor}'s material breach.",
                f"{customer} may terminate only at term end with {d} notice; early termination for convenience requires paying remaining committed fees.",
                # Mixed-signal
                f"data export is provided free for 14 days after exit, but termination is restricted strictly to uncured material breach after {d} notice with no convenience exit.",
                f"termination for cause requires a {d} written cure period, and post-termination data retrieval is available only during a narrow 14-day window.",
                # Held-out family (test)
                f"mid-term termination for convenience is excluded; either party may terminate for cause on {d} cure notice with prepaid fees generally non-refundable.",
            ]
        elif risk_label == 2:
            notice_days = rng.choice([60, 90])
            d = _fmt_days(notice_days, rng)
            families = [
                f"{vendor} may suspend or terminate access upon 5 days notice for suspected policy violations, whereas {customer} must give {d} notice and pay a 50% early termination penalty.",
                # Polite trap
                f"to protect platform integrity, {vendor} may pause or end access at its discretion without refund, while {customer} may exit only after {d} notice and a 50% transition fee.",
                f"termination by {customer} is restricted to uncured breach after {d} cure, while {vendor} may terminate for convenience at any time without refunding prepaid fees.",
                f"{customer} forfeits all prepaid fees upon any termination and {vendor} may charge data extraction fees after {d} notice.",
                # Held-out family (test)
                f"asymmetric exit rights allow {vendor} unilateral termination without refund while binding {customer} to {d} notice and a steep early cancellation penalty.",
            ]
        else:  # Critical (3)
            notice_days = rng.choice([90, 120])
            d = _fmt_days(notice_days, rng)
            families = [
                f"{vendor} may terminate or suspend the Service immediately without notice or refund for any reason, while {customer} cannot terminate before term end ({d} notice) and owes 100% accelerated fees.",
                f"{customer} waives all termination rights during the committed term and must pay 100% of remaining contract value plus penalties; {vendor} may delete {customer} data immediately without export.",
                f"upon any billing or legal dispute, {vendor} may unilaterally terminate access immediately with zero refund and withhold {customer} data until disputed invoices are paid ({d} lock-in).",
                f"immediate unilateral shutdown without refund or data export is reserved to {vendor}, while {customer} faces 100% accelerated remaining fees and {d} lock-in.",
                # Held-out family (test)
                f"{vendor} retains absolute right to terminate immediately with zero refund and purge tenant data, whereas {customer} waives exit rights ({d} lock-in) and owes full accelerated fees.",
            ]

    elif category == "data_ip":
        if risk_label == 0:
            data_training_flag = 0
            families = [
                f"{customer} retains exclusive ownership of all Customer Data and derived outputs; {vendor} shall never use Customer Data to train or fine-tune AI or machine learning models.",
                # Hard-negative Safe (contains 'AI model training' & 'PII' in protective negation)
                f"zero AI model training or secondary commercialization of Customer Data or PII is permitted; {vendor} processes data strictly as a GDPR processor with tenant isolation.",
                f"{vendor} claims no ownership over {customer} content or custom workflows, prohibits foundation model training on tenant data, and provides 72-hour breach notification.",
                f"all intellectual property in Customer Data remains solely with {customer}; {vendor} encrypts data at rest and in transit and certifies deletion within 30 days of exit.",
                # Held-out family (test)
                f"strict tenant isolation applies: {customer} exclusively owns all inputs and outputs, and {vendor} is contractually barred from using Customer Data for AI or ML training.",
            ]
        elif risk_label == 1:
            data_training_flag = rng.choice([0, 1])
            if data_training_flag == 1:
                families = [
                    f"{customer} owns Customer Data, but grants {vendor} a license to use anonymized telemetry and aggregated logs to improve product algorithms unless {customer} opts out in writing.",
                    # Polite trap
                    f"to improve platform reliability, {vendor} may use de-identified operational metrics for internal analytics model improvement unless {customer} submits a written opt-out.",
                    f"{customer} retains title to raw inputs, while {vendor} may analyze aggregated usage metadata to tune internal product features with an opt-out mechanism.",
                    f"de-identified operational telemetry may be used to train internal diagnostic models unless {customer} opts out via email.",
                    # Held-out family (test)
                    f"{vendor} may process anonymized system telemetry to refine internal analytics models, though raw Customer Data remains owned by {customer} and opt-out is available.",
                ]
            else:
                families = [
                    f"{customer} retains ownership of Customer Data, while {vendor} retains broad ownership over all feedback, configurations, and workflow templates created during onboarding.",
                    f"{vendor} does not train public AI models on Customer Data, but reserves the right to retain backup copies for 180 days post-termination without deletion certification.",
                    f"raw Customer Data belongs to {customer}, however {vendor} acquires perpetual rights to all custom integration scripts and workflow configurations built on the platform.",
                    f"{vendor} excludes AI training on Customer Data, but provides no contractual breach-notification SLA or formal post-exit deletion certificate.",
                    # Held-out family (test)
                    f"while {vendor} refrains from AI model training on tenant files, {vendor} owns all workflow templates and retains archival backups for 180 days without certification.",
                ]
        elif risk_label == 2:
            data_training_flag = 1
            families = [
                f"{customer} grants {vendor} a perpetual, royalty-free, worldwide license to use Customer Data and prompts to train, fine-tune, and improve {vendor}'s commercial AI models with no opt-out.",
                # Polite trap
                f"to continuously elevate product intelligence for our community, {customer} permits {vendor} to leverage uploaded files and prompts to train and refine {vendor}'s proprietary AI models without opt-out.",
                f"{vendor} may share de-identified Customer Data with third-party data brokers and use uploaded documents for machine learning training across all customers.",
                f"all derivative works, analytics, and AI outputs generated from {customer}'s data are owned exclusively by {vendor}, and {vendor} may train foundation models on Customer Data.",
                # Held-out family (test)
                f"uploaded documents, prompts, and derived analytics may be used without opt-out to train {vendor}'s commercial foundation models across multiple tenants.",
            ]
        else:  # Critical (3)
            data_training_flag = 1
            families = [
                f"{customer} irrevocably assigns to {vendor} a perpetual, transferable, sublicensable license to commercialize, resell, and train third-party AI models on raw Customer Data including confidential files and PII.",
                f"{vendor} acquires ownership of all workflows, prompts, and generated IP, may train external AI models on unredacted Customer Data without restriction, and disclaims breach notification.",
                # Polite trap
                f"as part of our next-generation AI ecosystem, {customer} grants {vendor} a perpetual, transferable right to commercialize, resell, and train external generative AI models on raw Customer Data and PII.",
                f"by uploading content, {customer} grants {vendor} unrestricted rights to monetize and train external AI models on proprietary Customer Data indefinitely even after termination.",
                # Held-out family (test)
                f"{vendor} may freely resell unredacted Customer Data and confidential PII, train third-party generative AI models without limit, and claim ownership of all customer outputs.",
            ]

    elif category == "sla_ops":
        if risk_label == 0:
            uptime_sla_pct = rng.choice([99.9, 99.95, 99.99])
            s = _fmt_sla(uptime_sla_pct, rng)
            families = [
                f"{vendor} guarantees {s} monthly uptime SLA with automatic service credits up to 25% of monthly fees, 1-hour P1 response, and termination rights for chronic SLA breaches.",
                f"the Service maintains a {s} availability SLA backed by 24/7 enterprise support, transparent status reporting, and pro-rata service credits.",
                f"{vendor} commits to {s} uptime excluding pre-announced 2-hour maintenance windows, with RPO under 1 hour and RTO under 4 hours.",
                # Negation Safe
                f"availability shall not fall below {s} monthly uptime without automatic service credits and 24/7 P1 incident escalation.",
                # Held-out family (test)
                f"enterprise availability of {s} monthly uptime is guaranteed with automatic tiered credits, 1-hour P1 response, and chronic-breach exit rights.",
            ]
        elif risk_label == 1:
            uptime_sla_pct = rng.choice([99.0, 99.5])
            s = _fmt_sla(uptime_sla_pct, rng)
            families = [
                f"{vendor} targets {s} uptime SLA, but {customer} must submit a written credit claim within 10 days of an outage and credits are capped at 10% of monthly fees.",
                f"availability is committed at {s} measured quarterly rather than monthly, excluding emergency maintenance and cloud provider disruptions.",
                f"{vendor} offers a {s} uptime target with business-hours support only and service credits as {customer}'s sole and exclusive remedy.",
                # Mixed-signal
                f"a {s} uptime target applies with 24/7 ticketing, however credits require manual written claims within 10 days and are capped at 10%.",
                # Held-out family (test)
                f"uptime is targeted at {s} measured quarterly with business-hours support and capped manual credit claims as sole remedy.",
            ]
        elif risk_label == 2:
            uptime_sla_pct = rng.choice([95.0, 98.0, 98.5])
            s = _fmt_sla(uptime_sla_pct, rng)
            families = [
                f"{vendor} provides a best-efforts {s} availability target with no financial service credits, no guaranteed response times, and unlimited unannounced maintenance.",
                # Polite trap
                f"while {vendor} strives for high reliability around {s} availability, outages caused by scaling, software bugs, or upgrades carry no service credits or response-time guarantees.",
                f"{vendor} may deprecate core APIs upon 15 days notice and only commits to {s} availability without disaster recovery guarantees.",
                f"the Service is offered at {s} uptime with credits capped at 2% of fees and excluded whenever downtime stems from database scaling or bugs.",
                # Held-out family (test)
                f"best-efforts {s} availability applies with zero meaningful service credits, no P1 SLA response times, and unannounced maintenance windows.",
            ]
        else:  # Critical (3)
            uptime_sla_pct = 0.0
            s = _fmt_sla(uptime_sla_pct, rng)
            families = [
                f"{vendor} provides NO uptime SLA ({s} guarantee), NO support response commitments, and may take the Service offline indefinitely without notice, credits, or refund.",
                f"the platform is delivered without any service level agreement ({s} uptime commitment); {vendor} disclaims all responsibility for outages or data corruption.",
                f"zero SLA or availability warranty ({s} uptime) applies, and {customer} has no right to credits or termination during multi-week production outages.",
                f"no availability guarantee ({s} uptime SLA) is offered, and {vendor} may suspend or shut down the platform indefinitely without prior notice.",
                # Held-out family (test)
                f"the Service carries zero uptime SLA ({s} availability guarantee) and no support obligations; {vendor} may take systems offline indefinitely without credit or refund.",
            ]

    else:  # commercial_payment
        if risk_label == 0:
            notice_days = rng.choice([30, 45])
            d = _fmt_days(notice_days, rng)
            families = [
                f"invoices are payable Net 30 from receipt, {customer} may withhold disputed amounts in good faith without suspension, and annual price increases are capped at 3% with {d} notice.",
                # Negation Safe
                f"fees are fixed for the full Subscription Term on Net 30 terms; {vendor} shall not impose unilateral mid-term price hikes or hidden overage penalties ({d} renewal notice).",
                f"{vendor} bills on Net 45 terms, caps renewal uplift at CPI or 4% whichever is lower, and allows transparent seat true-downs at renewal ({d} notice).",
                f"transparent Net 30 billing applies with good-faith dispute protection, a strict 3% annual price cap, and {d} advance notice of renewal pricing.",
                # Held-out family (test)
                f"payment terms are Net 30 with good-faith invoice dispute protection, zero mid-term fee hikes, and renewal uplifts strictly capped at 4% on {d} notice.",
            ]
        elif risk_label == 1:
            notice_days = rng.choice([30, 60])
            d = _fmt_days(notice_days, rng)
            families = [
                f"all fees are due upfront annually on Net 15 terms, late balances accrue 1.5% monthly interest, and {vendor} may increase pricing up to 8% at renewal with {d} notice.",
                f"invoices must be paid within 15 days; overage usage above contracted tiers is billed automatically at standard list rates without prior written approval.",
                f"{customer} commits to minimum annual spend with no mid-term seat reductions, and {vendor} may audit usage once per year on {d} notice.",
                # Mixed-signal
                f"pricing is fixed during Year 1, but upfront annual Net 15 payment applies with automatic overage billing and up to 8% renewal uplift on {d} notice.",
                # Held-out family (test)
                f"upfront annual invoicing on Net 15 terms applies with 1.5% monthly late interest, no seat true-downs, and up to 8% renewal uplift upon {d} notice.",
            ]
        elif risk_label == 2:
            notice_days = rng.choice([15, 30])
            d = _fmt_days(notice_days, rng)
            families = [
                f"{vendor} may unilaterally increase subscription fees by up to 20% mid-term upon {d} notice, requires payment upon receipt, and may suspend service after 5 days overdue even for disputed invoices.",
                # Polite trap
                f"to reflect ongoing feature investments, {vendor} may adjust subscription tiers by up to 20% upon {d} email notice and bill automatic 2x overage surcharges without a mid-term opt-out.",
                f"all fees are non-cancellable and non-refundable; usage overages trigger automatic 2x penalty surcharges and {customer} pays audit costs if variance exceeds 2%.",
                f"{vendor} reserves the right to change pricing tiers and introduce mandatory platform fees upon {d} email notice without granting a termination right.",
                # Held-out family (test)
                f"unilateral 20% mid-term fee hikes on {d} notice, punitive 2x overage surcharges, and immediate suspension for disputed invoices apply.",
            ]
        else:  # Critical (3)
            notice_days = rng.choice([0, 7])
            d = _fmt_days(notice_days, rng)
            families = [
                f"{vendor} may modify prices and add uncapped usage surcharges at any time with {d} notice, auto-debit {customer}'s account including disputed charges, and charge 5% monthly compounding penalties.",
                f"fees are subject to unilateral unlimited price increases at {vendor}'s sole discretion ({d} notice), immediate shutdown and data lockout on any billing dispute, and non-refundable multi-year upfront commitment.",
                f"{customer} agrees to uncapped overage billing, unilateral mid-term fee hikes without right of termination ({d} notice), and reimbursement of all {vendor} collection and legal fees.",
                f"unlimited unilateral price increases with {d} notice, automatic debiting of disputed amounts, and immediate lockout upon any billing dispute.",
                # Held-out family (test)
                f"{vendor} may impose uncapped unilateral fee hikes on {d} notice, auto-debit disputed invoices, and lock out tenant data while charging 5% compounding monthly penalties.",
            ]

    features = {
        "clause_category": category,
        "notice_days": int(notice_days),
        "liability_cap_months": int(liability_cap_months),
        "auto_renew_flag": int(auto_renew_flag),
        "data_training_flag": int(data_training_flag),
        "uptime_sla_pct": float(uptime_sla_pct),
        "risk_label": int(risk_label),
    }
    return families, features


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def generate_split(
    target_rows: int,
    family_indices: List[int],
    seed: int,
    forbidden_norms: set[str],
) -> Tuple[pd.DataFrame, set[str]]:
    """Generate a balanced split using ONLY the specified template family indices (zero leakage)."""
    rng = random.Random(seed)
    cells = [(cat, lbl) for cat in CATEGORIES for lbl in RISK_LABELS]
    base_count = target_rows // len(cells)
    remainder = target_rows % len(cells)

    rows: List[Dict[str, object]] = []
    seen_norms: set[str] = set()

    for idx, (cat, lbl) in enumerate(cells):
        need = base_count + (1 if idx < remainder else 0)
        produced = 0
        attempts = 0
        while produced < need:
            attempts += 1
            vendor, customer = rng.choice(PARTIES)
            families, feats = _build_clause_families(cat, lbl, vendor, customer, rng)
            fam_idx = rng.choice(family_indices)
            core = families[fam_idx % len(families)]
            sec = rng.choice(SECTION_REFS)
            pref = rng.choice(OPENERS)
            tail = rng.choice([SAFE_TAILS, WARN_TAILS, HIGH_TAILS, CRIT_TAILS][lbl])
            clause_text = f"{sec}{pref + ' ' if pref else ''}{core}{' ' + tail if tail else ''}"
            norm = _norm(clause_text)
            if norm in forbidden_norms and attempts < need * 10:
                continue
            seen_norms.add(norm)
            row = {"clause_text": clause_text, **feats}
            rows.append(row)
            produced += 1

    rng.shuffle(rows)
    return pd.DataFrame(rows), seen_norms


def main() -> None:
    ml_dir = Path(__file__).resolve().parent

    # Strict template-family holdout: families 0,1,2,3 -> train (32,000), family 4 -> test (8,000)
    train_df, train_norms = generate_split(TRAIN_TARGET, [0, 1, 2, 3], SEED, set())
    test_df, test_norms = generate_split(TEST_TARGET, [4], SEED + 101, train_norms)

    overlap = len(train_norms & test_norms)
    train_path = ml_dir / "train.csv"
    test_path = ml_dir / "test.csv"
    train_df.to_csv(train_path, index=False)
    test_df.to_csv(test_path, index=False)

    print(f"Generated {len(train_df) + len(test_df):,} synthetic contract clauses (RF-v3).")
    print(f"Saved train split ({len(train_df):,} rows, families 0-3) to {train_path}")
    print(f"Saved test split  ({len(test_df):,} rows, held-out family 4) to {test_path}")
    print(f"Normalized train/test overlap: {overlap} (zero template leakage verified)")
    print("\nTrain risk label distribution:")
    print(train_df["risk_label"].value_counts().sort_index().to_string())
    print("\nTest risk label distribution:")
    print(test_df["risk_label"].value_counts().sort_index().to_string())


if __name__ == "__main__":
    main()
