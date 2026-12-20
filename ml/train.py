"""Combined Amazon SageMaker SKLearn training and Serverless inference script.

Compatible with SageMaker SKLearn container (framework_version="1.2-1", Python 3.8+)
and local Python 3.13 verification.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from typing import Any, Dict, List, Tuple

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import accuracy_score, classification_report
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

NUMERIC_FEATURES = [
    "notice_days",
    "liability_cap_months",
    "auto_renew_flag",
    "data_training_flag",
    "uptime_sla_pct",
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


def _extract_numeric_fallback(clause_text: str, record: Dict[str, Any]) -> Dict[str, Any]:
    """Fill missing structured numeric/category fields via regex heuristics on clause_text."""
    text = str(clause_text or "")
    lower = text.lower()

    # Category fallback
    category = record.get("clause_category")
    if not category or str(category) not in VALID_CATEGORIES:
        if any(k in lower for k in ["liability", "indemnif", "damages", "as-is", "cap"]):
            category = "liability"
        elif any(k in lower for k in ["auto-renew", "automatically renew", "renewal"]):
            category = "auto_renewal"
        elif any(k in lower for k in ["terminat", "suspend", "cure period", "refund"]):
            category = "termination"
        elif any(k in lower for k in ["train", "ai model", "customer data", "intellectual property", "gdpr", "pii"]):
            category = "data_ip"
        elif any(k in lower for k in ["uptime", "sla", "availability", "outage", "service credit"]):
            category = "sla_ops"
        else:
            category = "commercial_payment"

    # notice_days fallback
    notice_days = record.get("notice_days")
    if notice_days is None:
        m = re.search(r"(\d+)\s*[- ]?days?\s*(?:prior|advance|written|notice|cure|before|lock-in)?", lower)
        if not m:
            m = re.search(r"net\s*(\d+)", lower)
        notice_days = int(m.group(1)) if m else 30

    # liability_cap_months fallback
    liability_cap_months = record.get("liability_cap_months")
    if liability_cap_months is None:
        if any(k in lower for k in ["zero liability", "0 months", "no financial liability", "unlimited liability", "strictly as-is"]):
            liability_cap_months = 0
        else:
            m = re.search(r"(\d+)\s*months?\s*(?:of\s+)?(?:fees|subscription|charges|cap)?", lower)
            liability_cap_months = int(m.group(1)) if m else 12

    # auto_renew_flag fallback
    auto_renew_flag = record.get("auto_renew_flag")
    if auto_renew_flag is None:
        if any(k in lower for k in ["does not automatically renew", "without auto-renewal", "no automatic renewal"]):
            auto_renew_flag = 0
        elif any(k in lower for k in ["auto-renew", "automatically renew", "auto-renews"]):
            auto_renew_flag = 1
        else:
            auto_renew_flag = 0

    # data_training_flag fallback
    data_training_flag = record.get("data_training_flag")
    if data_training_flag is None:
        if any(k in lower for k in ["never use customer data to train", "prohibits ai model training", "does not train", "zero secondary data usage"]):
            data_training_flag = 0
        elif any(k in lower for k in ["train", "fine-tune", "machine learning", "commercialize", "resell", "data broker"]):
            data_training_flag = 1
        else:
            data_training_flag = 0

    # uptime_sla_pct fallback
    uptime_sla_pct = record.get("uptime_sla_pct")
    if uptime_sla_pct is None:
        if any(k in lower for k in ["no uptime sla", "0% guarantee", "0.0% uptime", "0% uptime", "zero sla"]):
            uptime_sla_pct = 0.0
        else:
            m = re.search(r"(\d{2,3}(?:\.\d+)?)\s*%\s*(?:monthly\s+)?(?:uptime|availability|sla)?", lower)
            if m:
                val = float(m.group(1))
                uptime_sla_pct = val if val <= 100.0 else 99.5
            else:
                uptime_sla_pct = 99.5

    return {
        "clause_text": text,
        "clause_category": str(category),
        "notice_days": int(notice_days),
        "liability_cap_months": int(liability_cap_months),
        "auto_renew_flag": int(auto_renew_flag),
        "data_training_flag": int(data_training_flag),
        "uptime_sla_pct": float(uptime_sla_pct),
    }


def _detect_triggered_flags(features: Dict[str, Any]) -> List[str]:
    """Return human-readable risk flags triggered by clause text or numeric features."""
    flags: List[str] = []
    lower = str(features["clause_text"]).lower()

    if features["liability_cap_months"] == 0 or "unlimited liability" in lower or "zero liability" in lower:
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

    if any(k in lower for k in ["unilateral", "sole discretion", "without notice", "uncapped price"]):
        flags.append("UNILATERAL_VENDOR_TERMS")

    if any(k in lower for k in ["non-refundable", "100% accelerated", "early termination penalty", "no refund"]):
        flags.append("HARSH_TERMINATION_OR_NO_REFUND")

    return flags


def build_pipeline() -> Pipeline:
    """Build the ColumnTransformer + RandomForestClassifier pipeline."""
    preprocessor = ColumnTransformer(
        transformers=[
            (
                "text",
                TfidfVectorizer(max_features=1200, ngram_range=(1, 2)),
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
        n_estimators=120,
        max_depth=16,
        class_weight="balanced",
        random_state=42,
    )

    return Pipeline(
        steps=[
            ("preprocessor", preprocessor),
            ("classifier", clf),
        ]
    )


def train(train_dir: str, test_dir: str, model_dir: str) -> Tuple[Pipeline, float]:
    """Load train/test CSVs, fit pipeline, evaluate on test set, and save model.joblib."""
    train_path = os.path.join(train_dir, "train.csv")
    test_path = os.path.join(test_dir, "test.csv")

    train_df = pd.read_csv(train_path)
    test_df = pd.read_csv(test_path)

    X_train = train_df[FEATURE_COLUMNS]
    y_train = train_df["risk_label"].astype(int)

    X_test = test_df[FEATURE_COLUMNS]
    y_test = test_df["risk_label"].astype(int)

    pipeline = build_pipeline()
    pipeline.fit(X_train, y_train)

    y_pred = pipeline.predict(X_test)
    acc = float(accuracy_score(y_test, y_pred))

    print(f"TEST_ACCURACY={acc:.4f}")
    print(classification_report(y_test, y_pred, target_names=[LABEL_NAMES[i] for i in range(4)]))

    os.makedirs(model_dir, exist_ok=True)
    model_path = os.path.join(model_dir, "model.joblib")
    joblib.dump(pipeline, model_path)
    print(f"Saved model artifact to {model_path}")

    return pipeline, acc


# ---------------------------------------------------------------------------
# Amazon SageMaker Inference Handlers
# ---------------------------------------------------------------------------


def model_fn(model_dir: str) -> Pipeline:
    """Load model.joblib if present; otherwise fit the pipeline on cold start from train.csv."""
    model_path = os.path.join(model_dir, "model.joblib")
    if os.path.exists(model_path):
        return joblib.load(model_path)

    train_path = os.path.join(model_dir, "train.csv")
    if not os.path.exists(train_path):
        raise FileNotFoundError(
            f"Neither model.joblib nor train.csv found in model_dir={model_dir}"
        )

    train_df = pd.read_csv(train_path)
    X_train = train_df[FEATURE_COLUMNS]
    y_train = train_df["risk_label"].astype(int)

    pipeline = build_pipeline()
    pipeline.fit(X_train, y_train)

    test_path = os.path.join(model_dir, "test.csv")
    if os.path.exists(test_path):
        test_df = pd.read_csv(test_path)
        y_pred = pipeline.predict(test_df[FEATURE_COLUMNS])
        acc = float(accuracy_score(test_df["risk_label"].astype(int), y_pred))
        print(f"COLD_START_TEST_ACCURACY={acc:.4f}")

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
    parser = argparse.ArgumentParser(description="Train Fel-Engaz clause risk classifier.")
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
