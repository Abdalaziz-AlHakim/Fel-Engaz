"""Train and deploy the Fel-Engaz clause-risk model on Amazon SageMaker Serverless Inference.

Obeys .agent/rules/aws-guardrails.md:
- Region strictly eu-north-1
- Private S3 bucket (BlockPublicAccess all True)
- SageMaker Serverless Inference ONLY (never Real-Time endpoints)
"""

from __future__ import annotations

import json
import os
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError
import sagemaker
from sagemaker.serverless import ServerlessInferenceConfig
from sagemaker.sklearn.model import SKLearnModel

REGION = "eu-north-1"
DEFAULT_PROFILE = os.environ.get("AWS_PROFILE", "future-startup")
ROLE_NAME = "FelEngazSageMakerRole"
ENDPOINT_NAME = "fel-engaz-risk-endpoint"
FRAMEWORK_VERSION = "1.2-1"


def ensure_private_bucket(s3_client: Any, bucket_name: str) -> None:
    """Create S3 bucket in eu-north-1 if missing and enforce BlockPublicAccess."""
    try:
        s3_client.head_bucket(Bucket=bucket_name)
        print(f"Reusing existing S3 bucket: {bucket_name}")
    except ClientError as exc:
        error_code = exc.response.get("Error", {}).get("Code", "")
        if error_code in ("404", "NoSuchBucket", "NotFound"):
            print(f"Creating private S3 bucket: {bucket_name} in {REGION}")
            s3_client.create_bucket(
                Bucket=bucket_name,
                CreateBucketConfiguration={"LocationConstraint": REGION},
            )
        else:
            raise

    # Enforce 100% private access and default encryption
    s3_client.put_public_access_block(
        Bucket=bucket_name,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
    )
    s3_client.put_bucket_encryption(
        Bucket=bucket_name,
        ServerSideEncryptionConfiguration={
            "Rules": [
                {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}
            ]
        },
    )


def ensure_sagemaker_role(iam_client: Any, account_id: str, bucket_name: str) -> str:
    """Create or reuse FelEngazSageMakerRole for sagemaker.amazonaws.com."""
    try:
        resp = iam_client.get_role(RoleName=ROLE_NAME)
        role_arn = resp["Role"]["Arn"]
        print(f"Reusing existing IAM role: {role_arn}")
        return role_arn
    except iam_client.exceptions.NoSuchEntityException:
        pass

    trust_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "sagemaker.amazonaws.com"},
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringEquals": {"aws:SourceAccount": account_id}
                },
            }
        ],
    }

    print(f"Creating IAM role: {ROLE_NAME}")
    resp = iam_client.create_role(
        RoleName=ROLE_NAME,
        AssumeRolePolicyDocument=json.dumps(trust_policy),
        Description="Execution role for Fel-Engaz SageMaker training and serverless inference",
    )
    role_arn = resp["Role"]["Arn"]

    iam_client.attach_role_policy(
        RoleName=ROLE_NAME,
        PolicyArn="arn:aws:iam::aws:policy/AmazonSageMakerFullAccess",
    )

    s3_inline_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"],
                "Resource": [
                    f"arn:aws:s3:::{bucket_name}",
                    f"arn:aws:s3:::{bucket_name}/*",
                ],
            }
        ],
    }
    iam_client.put_role_policy(
        RoleName=ROLE_NAME,
        PolicyName="FelEngazMLBucketAccess",
        PolicyDocument=json.dumps(s3_inline_policy),
    )

    print("Waiting 10 seconds for IAM role propagation...")
    time.sleep(10)
    return role_arn


def delete_existing_endpoint_if_present(sm_client: Any, endpoint_name: str) -> None:
    """Delete existing endpoint and endpoint-config if redeploying to avoid name collision."""
    try:
        sm_client.describe_endpoint(EndpointName=endpoint_name)
        print(f"Deleting existing endpoint '{endpoint_name}' before fresh serverless deploy...")
        sm_client.delete_endpoint(EndpointName=endpoint_name)
        waiter = sm_client.get_waiter("endpoint_deleted")
        waiter.wait(EndpointName=endpoint_name)
    except ClientError as exc:
        if "Could not find endpoint" not in str(exc):
            raise

    try:
        sm_client.describe_endpoint_config(EndpointConfigName=endpoint_name)
        sm_client.delete_endpoint_config(EndpointConfigName=endpoint_name)
    except ClientError as exc:
        if "Could not find endpoint configuration" not in str(exc):
            raise


def invoke_test_clauses(runtime_client: Any, endpoint_name: str) -> None:
    """Invoke the deployed Serverless endpoint with 1 Safe clause and 1 Critical clause."""
    test_cases = [
        (
            "SAFE CLAUSE",
            {
                "clause_text": (
                    "Each party's aggregate liability under this Agreement is mutually capped at "
                    "24 months of fees paid or payable, with mutual carve-outs for gross negligence, "
                    "willful misconduct, and IP indemnification. Indirect damages are excluded symmetrically."
                ),
                "clause_category": "liability",
                "notice_days": 30,
                "liability_cap_months": 24,
                "auto_renew_flag": 0,
                "data_training_flag": 0,
                "uptime_sla_pct": 99.95,
            },
        ),
        (
            "CRITICAL CLAUSE",
            {
                "clause_text": (
                    "Provider delivers the Service strictly AS-IS with zero liability (0 months cap), "
                    "may train external AI models on unredacted Customer Data without restriction, "
                    "and the Agreement automatically renews for 36 months unless cancelled 120 days prior "
                    "with uncapped price increases."
                ),
                "clause_category": "data_ip",
            },
        ),
    ]

    print("\n--- Serverless Endpoint Test Invocations ---")
    for label, payload in test_cases:
        response = runtime_client.invoke_endpoint(
            EndpointName=endpoint_name,
            ContentType="application/json",
            Accept="application/json",
            Body=json.dumps(payload).encode("utf-8"),
        )
        result = json.loads(response["Body"].read().decode("utf-8"))
        print(f"\n[{label}]")
        print(json.dumps(result, indent=2))


def main() -> None:
    ml_dir = Path(__file__).resolve().parent
    train_csv = ml_dir / "train.csv"
    test_csv = ml_dir / "test.csv"
    train_script = ml_dir / "train.py"

    if not train_csv.exists() or not test_csv.exists():
        raise FileNotFoundError(
            "ml/train.csv or ml/test.csv not found. Run ml/generate_dataset.py first."
        )

    boto_session = boto3.Session(profile_name=DEFAULT_PROFILE, region_name=REGION)
    sts_client = boto_session.client("sts")
    s3_client = boto_session.client("s3")
    iam_client = boto_session.client("iam")
    sm_client = boto_session.client("sagemaker")
    runtime_client = boto_session.client("sagemaker-runtime")

    account_id = sts_client.get_caller_identity()["Account"]
    bucket_name = f"fel-engaz-ml-{account_id}"
    print(f"Detected AWS project/account: {account_id} | Region: {REGION} | Profile: {DEFAULT_PROFILE}")

    ensure_private_bucket(s3_client, bucket_name)
    role_arn = ensure_sagemaker_role(iam_client, account_id, bucket_name)

    # Upload train.csv and test.csv to s3://fel-engaz-ml-<account_id>/ml-artifacts/data/
    s3_prefix = "ml-artifacts/data"
    train_key = f"{s3_prefix}/train.csv"
    test_key = f"{s3_prefix}/test.csv"
    print(f"Uploading {train_csv.name} and {test_csv.name} to s3://{bucket_name}/{s3_prefix}/")
    s3_client.upload_file(str(train_csv), bucket_name, train_key)
    s3_client.upload_file(str(test_csv), bucket_name, test_key)

    # Package train.csv and test.csv into model.tar.gz for SKLearnModel Serverless cold-start fit
    model_tar_key = "ml-artifacts/output/model.tar.gz"
    with tempfile.TemporaryDirectory() as tmp_dir:
        tar_path = Path(tmp_dir) / "model.tar.gz"
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(str(train_csv), arcname="train.csv")
            tar.add(str(test_csv), arcname="test.csv")
        print(f"Uploading model.tar.gz to s3://{bucket_name}/{model_tar_key}")
        s3_client.upload_file(str(tar_path), bucket_name, model_tar_key)

    model_s3_uri = f"s3://{bucket_name}/{model_tar_key}"

    sm_session = sagemaker.Session(
        boto_session=boto_session,
        default_bucket=bucket_name,
    )

    # Deploy ONLY a Serverless Inference Endpoint (never Real-Time)
    delete_existing_endpoint_if_present(sm_client, ENDPOINT_NAME)
    serverless_config = ServerlessInferenceConfig(
        memory_size_in_mb=3072,
        max_concurrency=5,
    )

    sk_model = SKLearnModel(
        model_data=model_s3_uri,
        role=role_arn,
        entry_point=str(train_script),
        framework_version=FRAMEWORK_VERSION,
        py_version="py3",
        sagemaker_session=sm_session,
        code_location=f"s3://{bucket_name}/ml-artifacts/code",
        name="fel-engaz-risk-model",
        env={"SAGEMAKER_MODEL_SERVER_WORKERS": "1"},
    )

    # Clean up prior model name if redeploying
    try:
        sm_client.delete_model(ModelName="fel-engaz-risk-model")
    except ClientError as exc:
        if "Could not find model" not in str(exc):
            raise

    print(
        f"Deploying Serverless Inference Endpoint '{ENDPOINT_NAME}' "
        "(memory=3072 MB, max_concurrency=5, workers=1)..."
    )
    sk_model.deploy(
        endpoint_name=ENDPOINT_NAME,
        serverless_inference_config=serverless_config,
    )

    desc = sm_client.describe_endpoint(EndpointName=ENDPOINT_NAME)
    print(
        f"Endpoint '{ENDPOINT_NAME}' status: {desc['EndpointStatus']} | "
        f"ARN: {desc['EndpointArn']}"
    )

    invoke_test_clauses(runtime_client, ENDPOINT_NAME)


if __name__ == "__main__":
    main()
