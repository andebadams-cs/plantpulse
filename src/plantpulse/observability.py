"""Structured logging and CloudWatch Embedded Metric Format (EMF) helpers.

EMF lets a Lambda publish custom metrics by printing JSON to stdout — no
PutMetricData API call, so it works from inside a VPC with no NAT gateway.
"""

from __future__ import annotations

import json
import logging
import os
import time

NAMESPACE = "PlantPulse"


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.setLevel(os.environ.get("LOG_LEVEL", "INFO"))
    return logger


def emit_metrics(function: str, metrics: dict[str, float], unit: str = "Count") -> None:
    print(
        json.dumps(
            {
                "_aws": {
                    "Timestamp": int(time.time() * 1000),
                    "CloudWatchMetrics": [
                        {
                            "Namespace": NAMESPACE,
                            "Dimensions": [["Function"]],
                            "Metrics": [{"Name": k, "Unit": unit} for k in metrics],
                        }
                    ],
                },
                "Function": function,
                **metrics,
            }
        )
    )
