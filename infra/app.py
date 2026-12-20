#!/usr/bin/env python3
"""AWS CDK entrypoint for Fel-Engaz in eu-north-1 (project 775981996419)."""

import aws_cdk as cdk
from fel_engaz_stack import FelEngazStack

app = cdk.App()

FelEngazStack(
    app,
    "FelEngazStack",
    env=cdk.Environment(
        account="775981996419",
        region="eu-north-1",
    ),
    description="Fel-Engaz Contract Negotiation & Clause-Risk Simulator MVP (eu-north-1)",
)

app.synth()
