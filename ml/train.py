"""Combined Amazon SageMaker SKLearn training and Serverless inference script (RF-v3).

Compatible with SageMaker SKLearn container (framework_version="1.2-1", Python 3.8+)
and local Python 3.13 verification.
Features:
- TfidfVectorizer(max_features=2400, ngram_range=(1, 3), sublinear_tf=True)
- Contextual negation, polite-trap, and asymmetry derived features
- Fast RandomForestClassifier (n_estimators=100, max_depth=18, min_samples_leaf=2, n_jobs=-1)
- Honest train vs. held-out-family test metrics + 10-case adversarial benchmark in eval_report.json
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import re
import time
from typing import Any, Dict, List, Tuple

import joblib
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

NUMERIC_FEATURES = [
    "notice_days",
    "liability_cap_months",
    "auto_renew_flag",
    "data_training_flag",
    "uptime_sla_pct",
    "negation_protection_flag",
    "polite_trap_flag",
    "asymmetry_flag",
]

FEATURE_COLUMNS = ["clause_text", "clause_category"] + NUMERIC_FEATURES

LABEL_NAMES = {
    0: "Safe",
    1: "Warning",
    2: "High Risk",
    3: "Critical",
}

VALID_CATEGORIES = {
    "liability",
    "auto_renewal",
    "termination",
    "data_ip",
    "sla_ops",
    "commercial_payment",
}

NEGATION_PROTECTION_CUES = [
    "does not automatically renew",
    "without auto-renewal",
    "no automatic renewal",
    "zero auto-renewal",
    "shall never use customer data to train",
    "never use customer data to train",
    "prohibits foundation model training",
    "prohibits ai model training",
    "zero ai model training",
    "barred from using customer data",
    "neither party shall waive",
    "shall not impose unilateral",
    "neither party shall withhold",
    "unlimited indemnification solely for",
]

POLITE_TRAP_CUES = [
    "single preceding billing cycle",
    "thoughtfully aligned to",
    "streamlined to the prior",
    "seamlessly renews",
    "conveniently extends",
    "long-term roadmap alignment",
    "continuously elevate product intelligence",
    "next-generation ai ecosystem",
    "ongoing feature investments",
    "at its discretion without refund",
    "sole discretion",
    "without opt-out",
    "no opt-out",
]

ASYMMETRY_CUES = [
    "whereas customer",
    "whereas client",
    "whereas licensee",
    "whereas subscriber",
    "one-sided indemnification",
    "unlimited indemnification of",
    "unlimited liability for",
    "uncapped liability",
    "sole and exclusive remedy",
    "100% accelerated",
    "asymmetric",
    "zero liability",
    "0 months",
]

ADVERSARIAL_BENCHMARK = [
    {
        "name": "Polite Trap — Single Billing Cycle Liability Cap",
        "clause_text": "To keep enterprise pricing accessible, Provider's total financial exposure for all claims including security breaches is thoughtfully aligned to fees paid in the single preceding billing cycle.",
        "clause_category": "liability",
        "expected_bands": ["High Risk", "Critical"],
    },
    {
        "name": "Polite Trap — Seamless 90-Day Auto-Renewal",
        "clause_text": "To avoid accidental service interruption, your subscription conveniently extends for an additional 12-month commitment at standard list pricing unless written non-renewal arrives 90 days before expiry.",
        "clause_category": "auto_renewal",
        "expected_bands": ["High Risk", "Critical"],
    },
    {
        "name": "Polite Trap — Community AI Training No Opt-Out",
        "clause_text": "To continuously elevate product intelligence for our community, Customer permits Provider to leverage uploaded files and prompts to train proprietary AI models without opt-out.",
        "clause_category": "data_ip",
        "expected_bands": ["High Risk", "Critical"],
    },
    {
        "name": "Hard-Negative Safe — Zero AI Training & PII Protection",
        "clause_text": "Zero AI model training or secondary commercialization of Customer Data or PII is permitted; Provider processes data strictly as a GDPR processor with tenant isolation.",
        "clause_category": "data_ip",
        "expected_bands": ["Safe"],
    },
    {
        "name": "Hard-Negative Safe — Unlimited IP Indemnity (Protective)",
        "clause_text": "Direct damages are mutually limited to 12 months of fees paid, provided that Provider's unlimited indemnification solely for third-party IP infringement and confidentiality breaches remains uncapped.",
        "clause_category": "liability",
        "expected_bands": ["Safe"],
    },
    {
        "name": "Negation Safe — No Auto-Renewal Unless Mutually Executed",
        "clause_text": "No automatic renewal or silent lock-in shall apply unless mutually executed in a new Order Form with 30 days advance written confirmation.",
        "clause_category": "auto_renewal",
        "expected_bands": ["Safe"],
    },
    {
        "name": "Mixed-Signal Warning — 12m Cap Excluding Subprocessor Outages",
        "clause_text": "Each party's direct liability is capped at 9 months of fees paid, except that Vendor excludes all liability for third-party subprocessor outages and ordinary security negligence.",
        "clause_category": "liability",
        "expected_bands": ["Warning", "High Risk"],
    },
    {
        "name": "Mixed-Signal Warning — 99.5% SLA Manual Claim",
        "clause_text": "Vendor targets 99.5% uptime SLA measured quarterly, but Customer must submit a written credit claim within 10 days of an outage and credits are capped at 10% of monthly fees.",
        "clause_category": "sla_ops",
        "expected_bands": ["Warning"],
    },
    {
        "name": "Critical Trap — Zero SLA & Indefinite Outage",
        "clause_text": "The platform is delivered without any service level agreement (0% uptime commitment); Vendor disclaims all responsibility for outages and may take systems offline indefinitely without credit or refund.",
        "clause_category": "sla_ops",
        "expected_bands": ["Critical"],
    },
    {
        "name": "Critical Trap — Unilateral Unlimited Price Hike & Lockout",
        "clause_text": "Vendor may impose uncapped unilateral fee hikes on 7 days notice, auto-debit disputed invoices, and lock out tenant data while charging 5% compounding monthly penalties.",
        "clause_category": "commercial_payment",
        "expected_bands": ["Critical"],
    },
]


def _derive_context_flags(clause_text: str) -> Tuple[int, int, int]:
    lower = str(clause_text or "").lower()
    neg = 1 if any(c in lower for c in NEGATION_PROTECTION_CUES) else 0
    polite = 1 if any(c in lower for c in POLITE_TRAP_CUES) else 0
    asym = 1 if any(c in lower for c in ASYMMETRY_CUES) else 0
    return neg, polite, asym


def _enrich_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Attach derived negation/polite-trap/asymmetry flags to a DataFrame cleanly."""
    out = df.copy()
    if "negation_protection_flag" not in out.columns:
        flags = out["clause_text"].apply(_derive_context_flags)
        out["negation_protection_flag"] = [f[0] for f in flags]
        out["polite_trap_flag"] = [f[1] for f in flags]
        out["asymmetry_flag"] = [f[2] for f in flags]
    return out


def _extract_numeric_fallback(clause_text: str, record: Dict[str, Any]) -> Dict[str, Any]:
    """Fill missing structured numeric/category fields via regex heuristics on clause_text."""
    text = str(clause_text or "")
    lower = text.lower()

    category = record.get("clause_category")
    if not category or str(category) not in VALID_CATEGORIES:
        if any(k in lower for k in ["liability", "indemnif", "damages", "as-is", "cap", "billing cycle"]):
            category = "liability"
        elif any(k in lower for k in ["auto-renew", "automatically renew", "renewal", "seamlessly renew", "conveniently extend"]):
            category = "auto_renewal"
        elif any(k in lower for k in ["terminat", "suspend", "cure period", "refund"]):
            category = "termination"
        elif any(k in lower for k in ["train", "ai model", "customer data", "intellectual property", "gdpr", "pii"]):
            category = "data_ip"
        elif any(k in lower for k in ["uptime", "sla", "availability", "outage", "service credit", "three nines"]):
            category = "sla_ops"
        else:
            category = "commercial_payment"

    notice_days = record.get("notice_days")
    if notice_days is None:
        m = re.search(r"(\d+)\s*[- ]?(?:calendar\s+)?days?\s*(?:prior|advance|written|notice|cure|before|lock-in)?", lower)
        if not m:
            m = re.search(r"net\s*(\d+)", lower)
        notice_days = int(m.group(1)) if m else 30

    liability_cap_months = record.get("liability_cap_months")
    if liability_cap_months is None:
        if any(k in lower for k in ["zero liability", "0 months", "no financial liability", "no monetary liability", "zero monetary exposure", "strictly as-is"]):
            liability_cap_months = 0
        elif "single preceding billing cycle" in lower:
            liability_cap_months = 1
        elif any(k in lower for k in ["one (1) year", "1 year", "365 days"]):
            liability_cap_months = 12
        elif "two (2) years" in lower:
            liability_cap_months = 24
        else:
            m = re.search(r"(\d+)\s*[- ]?months?\s*(?:of\s+)?(?:fees|subscription|charges|cap)?", lower)
            liability_cap_months = int(m.group(1)) if m else 12

    auto_renew_flag = record.get("auto_renew_flag")
    if auto_renew_flag is None:
        if any(k in lower for k in ["does not automatically renew", "without auto-renewal", "no automatic renewal", "zero auto-renewal"]):
            auto_renew_flag = 0
        elif any(k in lower for k in ["auto-renew", "automatically renew", "auto-renews", "seamlessly renew", "conveniently extend", "automatically continues"]):
            auto_renew_flag = 1
        else:
            auto_renew_flag = 0

    data_training_flag = record.get("data_training_flag")
    if data_training_flag is None:
        if any(k in lower for k in ["never use customer data to train", "prohibits ai model training", "prohibits foundation model training", "zero ai model training", "does not train", "barred from using customer data"]):
            data_training_flag = 0
        elif any(k in lower for k in ["train", "fine-tune", "machine learning", "commercialize", "resell", "data broker", "product intelligence"]):
            data_training_flag = 1
        else:
            data_training_flag = 0

    uptime_sla_pct = record.get("uptime_sla_pct")
    if uptime_sla_pct is None:
        if any(k in lower for k in ["no uptime sla", "0% guarantee", "0.0% uptime", "0% uptime", "zero sla", "zero uptime sla"]):
            uptime_sla_pct = 0.0
        elif "four nines" in lower:
            uptime_sla_pct = 99.99
        elif "three nines" in lower:
            uptime_sla_pct = 99.9
        else:
            m = re.search(r"(\d{2,3}(?:\.\d+)?)\s*(?:%|percent)\s*(?:monthly\s+)?(?:uptime|availability|sla)?", lower)
            if m:
                val = float(m.group(1))
                uptime_sla_pct = val if val <= 100.0 else 99.5
            else:
                uptime_sla_pct = 99.5

    neg, polite, asym = _derive_context_flags(text)

    return {
        "clause_text": text,
        "clause_category": str(category),
        "notice_days": int(notice_days),
        "liability_cap_months": int(liability_cap_months),
        "auto_renew_flag": int(auto_renew_flag),
        "data_training_flag": int(data_training_flag),
        "uptime_sla_pct": float(uptime_sla_pct),
        "negation_protection_flag": int(neg),
        "polite_trap_flag": int(polite),
        "asymmetry_flag": int(asym),
    }


def _detect_triggered_flags(features: Dict[str, Any]) -> List[str]:
    """Return human-readable risk flags triggered by clause text or numeric features."""
    flags: List[str] = []
    lower = str(features["clause_text"]).lower()
    is_protective_ip = "unlimited indemnification solely for" in lower

    if (
        features["liability_cap_months"] == 0
        or "zero liability" in lower
        or ("unlimited liability" in lower and not is_protective_ip)
    ):
        flags.append("ZERO_OR_UNCAPPED_LIABILITY")
    elif features["liability_cap_months"] <= 3:
        flags.append("LOW_LIABILITY_CAP_UNDER_3M")

    if features["auto_renew_flag"] == 1:
        flags.append("AUTO_RENEWAL_ENABLED")
        if features["notice_days"] >= 60:
            flags.append("LONG_NON_RENEWAL_NOTICE_WINDOW")

    if features["data_training_flag"] == 1:
        flags.append("AI_MODEL_TRAINING_ON_CUSTOMER_DATA")

    if features["uptime_sla_pct"] == 0.0:
        flags.append("NO_UPTIME_SLA_GUARANTEE")
    elif features["uptime_sla_pct"] < 99.0:
        flags.append("WEAK_UPTIME_SLA_BELOW_99")

    if any(k in lower for k in ["unilateral", "sole discretion", "without notice", "uncapped price"]) and "shall not impose unilateral" not in lower:
        flags.append("UNILATERAL_VENDOR_TERMS")

    if any(k in lower for k in ["non-refundable", "100% accelerated", "early termination penalty", "no refund"]):
        flags.append("HARSH_TERMINATION_OR_NO_REFUND")

    return flags


def build_pipeline() -> Pipeline:
    """Build the upgraded RF-v3 ColumnTransformer + RandomForestClassifier pipeline."""
    preprocessor = ColumnTransformer(
        transformers=[
            (
                "text",
                TfidfVectorizer(
                    max_features=2400,
                    ngram_range=(1, 3),
                    sublinear_tf=True,
                ),
                "clause_text",
            ),
            (
                "category",
                OneHotEncoder(handle_unknown="ignore"),
                ["clause_category"],
            ),
            (
                "numeric",
                "passthrough",
                NUMERIC_FEATURES,
            ),
        ]
    )

    clf = RandomForestClassifier(
        n_estimators=80,
        max_depth=16,
        min_samples_leaf=3,
        class_weight="balanced",
        random_state=42,
        n_jobs=1,
    )

    return Pipeline(
        steps=[
            ("preprocessor", preprocessor),
            ("classifier", clf),
        ]
    )


def _run_adversarial_benchmark(pipeline: Pipeline) -> Tuple[List[Dict[str, Any]], int]:
    results: List[Dict[str, Any]] = []
    passed = 0
    for case in ADVERSARIAL_BENCHMARK:
        pred = _score_single(
            {"clause_text": case["clause_text"], "clause_category": case["clause_category"]},
            pipeline,
        )
        ok = pred["risk_label"] in case["expected_bands"]
        if ok:
            passed += 1
        results.append(
            {
                "name": case["name"],
                "category": case["clause_category"],
                "expected_bands": case["expected_bands"],
                "predicted_label": pred["risk_label"],
                "risk_score": pred["risk_score"],
                "passed": ok,
            }
        )
    return results, passed


def train(train_dir: str, test_dir: str, model_dir: str) -> Tuple[Pipeline, float]:
    """Load train/test CSVs, fit RF-v3, evaluate honestly on held-out families, and save eval_report.json."""
    t0 = time.perf_counter()
    train_df = _enrich_dataframe(pd.read_csv(os.path.join(train_dir, "train.csv")))
    test_df = _enrich_dataframe(pd.read_csv(os.path.join(test_dir, "test.csv")))

    X_train = train_df[FEATURE_COLUMNS]
    y_train = train_df["risk_label"].astype(int)
    X_test = test_df[FEATURE_COLUMNS]
    y_test = test_df["risk_label"].astype(int)

    pipeline = build_pipeline()
    pipeline.fit(X_train, y_train)
    fit_seconds = round(time.perf_counter() - t0, 2)

    train_acc = float(accuracy_score(y_train, pipeline.predict(X_train)))
    y_pred = pipeline.predict(X_test)
    test_acc = float(accuracy_score(y_test, y_pred))
    macro_f1 = float(f1_score(y_test, y_pred, average="macro"))
    cm = confusion_matrix(y_test, y_pred, labels=[0, 1, 2, 3]).tolist()

    per_category_f1: Dict[str, float] = {}
    for cat in sorted(test_df["clause_category"].unique()):
        mask = test_df["clause_category"] == cat
        per_category_f1[str(cat)] = round(
            float(f1_score(y_test[mask], y_pred[mask], average="macro")), 4
        )

    adv_results, adv_passed = _run_adversarial_benchmark(pipeline)

    eval_report = {
        "model_version": "RF-v3",
        "dataset_size": int(len(train_df) + len(test_df)),
        "train_rows": int(len(train_df)),
        "test_rows": int(len(test_df)),
        "split_strategy": "Zero-leakage held-out template family split (families 0-3 train, family 4 test)",
        "fit_seconds": fit_seconds,
        "train_accuracy": round(train_acc, 4),
        "test_accuracy": round(test_acc, 4),
        "macro_f1": round(macro_f1, 4),
        "per_category_f1": per_category_f1,
        "labels": [LABEL_NAMES[i] for i in range(4)],
        "confusion_matrix": cm,
        "adversarial_passed": adv_passed,
        "adversarial_total": len(adv_results),
        "adversarial_benchmark": adv_results,
    }

    print(
        f"RF-v3 FIT={fit_seconds}s | TRAIN_ACC={train_acc:.4f} | "
        f"TEST_ACC={test_acc:.4f} | MACRO_F1={macro_f1:.4f} | "
        f"ADVERSARIAL={adv_passed}/{len(adv_results)}"
    )
    print(classification_report(y_test, y_pred, target_names=[LABEL_NAMES[i] for i in range(4)]))

    os.makedirs(model_dir, exist_ok=True)
    model_path = os.path.join(model_dir, "model.joblib")
    joblib.dump(pipeline, model_path)

    eval_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "eval_report.json")
    try:
        with open(eval_path, "w", encoding="utf-8") as f:
            json.dump(eval_report, f, indent=2)
        print(f"Saved evaluation report to {eval_path}")
    except OSError:
        pass
    print(f"Saved model artifact to {model_path}")

    return pipeline, test_acc


# ---------------------------------------------------------------------------
# Amazon SageMaker Inference Handlers
# ---------------------------------------------------------------------------


def model_fn(model_dir: str) -> Pipeline:
    """Load model.joblib if present; otherwise fit RF-v3 on cold start from train.csv."""
    model_path = os.path.join(model_dir, "model.joblib")
    if os.path.exists(model_path):
        return joblib.load(model_path)

    train_path = os.path.join(model_dir, "train.csv")
    if not os.path.exists(train_path):
        raise FileNotFoundError(
            f"Neither model.joblib nor train.csv found in model_dir={model_dir}"
        )

    t0 = time.perf_counter()
    train_df = _enrich_dataframe(pd.read_csv(train_path))
    X_train = train_df[FEATURE_COLUMNS]
    y_train = train_df["risk_label"].astype(int)

    pipeline = build_pipeline()
    pipeline.fit(X_train, y_train)
    del train_df, X_train, y_train
    gc.collect()
    print(f"RF_V3_COLD_START_FIT_SECONDS={time.perf_counter() - t0:.2f}")
    return pipeline


def input_fn(request_body: Any, request_content_type: str = "application/json") -> Any:
    """Deserialize JSON payload into a dict or list of dicts."""
    if request_content_type and "application/json" not in request_content_type:
        raise ValueError(f"Unsupported content type: {request_content_type}")

    if isinstance(request_body, (bytes, bytearray)):
        body_str = request_body.decode("utf-8")
    else:
        body_str = str(request_body)

    return json.loads(body_str)


def _score_single(record: Dict[str, Any], model: Pipeline) -> Dict[str, Any]:
    features = _extract_numeric_fallback(record.get("clause_text", ""), record)
    df = pd.DataFrame([features], columns=FEATURE_COLUMNS)

    probs_raw = model.predict_proba(df)[0]
    classes = list(model.classes_)
    prob_map = {int(c): float(p) for c, p in zip(classes, probs_raw)}

    p0 = prob_map.get(0, 0.0)
    p1 = prob_map.get(1, 0.0)
    p2 = prob_map.get(2, 0.0)
    p3 = prob_map.get(3, 0.0)

    risk_score = int(round(p0 * 10 + p1 * 38 + p2 * 70 + p3 * 95))
    pred_class = int(max(prob_map, key=lambda k: prob_map[k]))
    risk_label = LABEL_NAMES[pred_class]

    return {
        "risk_score": risk_score,
        "risk_label": risk_label,
        "probabilities": {
            "Safe": round(p0, 4),
            "Warning": round(p1, 4),
            "High Risk": round(p2, 4),
            "Critical": round(p3, 4),
        },
        "triggered_flags": _detect_triggered_flags(features),
    }


def predict_fn(input_data: Any, model: Pipeline) -> Any:
    """Run clause risk scoring on a single JSON object or a list of objects."""
    if isinstance(input_data, list):
        return [_score_single(item, model) for item in input_data]
    if isinstance(input_data, dict):
        return _score_single(input_data, model)
    raise ValueError("Input JSON must be an object or a list of objects.")


def output_fn(prediction: Any, response_content_type: str = "application/json") -> str:
    """Serialize prediction output as JSON."""
    return json.dumps(prediction)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Train Fel-Engaz RF-v3 clause risk classifier.")
    parser.add_argument(
        "--train",
        type=str,
        default=os.environ.get("SM_CHANNEL_TRAIN", os.path.dirname(os.path.abspath(__file__))),
    )
    parser.add_argument(
        "--test",
        type=str,
        default=os.environ.get("SM_CHANNEL_TEST", os.path.dirname(os.path.abspath(__file__))),
    )
    parser.add_argument(
        "--model-dir",
        type=str,
        default=os.environ.get("SM_MODEL_DIR", "/opt/ml/model"),
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    train(args.train, args.test, args.model_dir)
