"""MANIFEST PUBLISHER CONTRACT - approved delivery runs become rider manifests.

    publisher.publish(manifest: dict) -> manifest_ref: str
    publisher.open(manifest_ref: str) -> dict

`manifest` is rider-safe by construction (built in runs.build_manifest): stops, items, cash to collect.
It never contains credit/udhaar status, ledger balances or payment preferences.

MANIFEST_PUBLISHER=local (default, DEMO MODE): writes data/manifests/run-00001.json and returns
                         "local://manifests/run-00001.json".
MANIFEST_PUBLISHER=s3    Writes to a private, SSE-S3 encrypted bucket, using key
                         "<S3_MANIFEST_PREFIX>run-00001.json", return "s3://<bucket>/<key>"; open() reads it back
                         with get_object server-side so the app can reopen the stored manifest at
                         GET /api/manifests/open?ref=... . S3 is the single planned AWS service.
"""
from __future__ import annotations

import json
import re
from functools import cached_property
from pathlib import Path
from typing import Protocol

from .config import Settings
from .errors import IntegrationError, NotFound, ValidationError


class ManifestPublisher(Protocol):
    mode: str

    def publish(self, manifest: dict) -> str: ...

    def open(self, manifest_ref: str) -> dict: ...


def manifest_filename(manifest: dict) -> str:
    return f"run-{int(manifest['run_id']):05d}.json"


class LocalManifestPublisher:
    """DEMO MODE: stores manifests on local disk."""

    mode = "local"
    prefix = "local://manifests/"

    def __init__(self, directory: Path):
        self.directory = Path(directory)

    def publish(self, manifest: dict) -> str:
        self.directory.mkdir(parents=True, exist_ok=True)
        name = manifest_filename(manifest)
        path = self.directory / name
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return self.prefix + name

    def open(self, manifest_ref: str) -> dict:
        if not manifest_ref.startswith(self.prefix):
            raise ValidationError("Not a local manifest reference")
        name = manifest_ref[len(self.prefix):]
        if "/" in name or "\\" in name or ".." in name or not name.endswith(".json"):
            raise ValidationError("Invalid manifest reference")
        path = self.directory / name
        if not path.exists():
            raise NotFound(f"Manifest {manifest_ref} not found")
        return json.loads(path.read_text(encoding="utf-8"))


class S3ManifestPublisher:
    """Stores and retrieves approved rider manifests using the server's AWS credentials."""

    mode = "s3"

    def __init__(self, bucket: str, prefix: str = "manifests/", region: str = ""):
        self.bucket = bucket
        self.prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""
        self.region = region

    @cached_property
    def client(self):
        if not self.bucket:
            raise IntegrationError("Set S3_MANIFEST_BUCKET before approving an S3 delivery run.")
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:
            raise IntegrationError("Install the optional boto3 package to use S3.") from exc
        return boto3.client("s3", region_name=self.region or None, config=Config(
            connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 2},
        ))

    def publish(self, manifest: dict) -> str:
        key = self.prefix + manifest_filename(manifest)
        body = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=body,
                                   ContentType="application/json", ServerSideEncryption="AES256")
        except IntegrationError:
            raise
        except Exception as exc:
            raise IntegrationError("Could not write the rider manifest to S3. Check the AWS configuration.") from exc
        return f"s3://{self.bucket}/{key}"

    def open(self, manifest_ref: str) -> dict:
        ref_prefix = f"s3://{self.bucket}/{self.prefix}"
        if not manifest_ref.startswith(ref_prefix) or not re.fullmatch(
            r"run-[0-9]{5,}\.json", manifest_ref[len(ref_prefix):]
        ):
            raise ValidationError("Invalid S3 manifest reference")
        key = self.prefix + manifest_ref[len(ref_prefix):]
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
            with response["Body"] as body:
                return json.load(body)
        except IntegrationError:
            raise
        except Exception as exc:
            raise IntegrationError("Could not reopen the rider manifest from S3.") from exc


def get_publisher(settings: Settings) -> ManifestPublisher:
    if settings.manifest_publisher == "s3":
        return S3ManifestPublisher(settings.s3_manifest_bucket, settings.s3_manifest_prefix, settings.aws_region)
    return LocalManifestPublisher(settings.manifest_local_dir)
