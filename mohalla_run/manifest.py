"""MANIFEST PUBLISHER CONTRACT - approved delivery runs become rider manifests.

    publisher.publish(manifest: dict) -> manifest_ref: str
    publisher.open(manifest_ref: str) -> dict

`manifest` is rider-safe by construction (built in runs.build_manifest): stops, items, cash to collect.
It never contains credit/udhaar status, ledger balances or payment preferences.

MANIFEST_PUBLISHER=local (default, DEMO MODE): writes data/manifests/run-00001.json and returns
                         "local://manifests/run-00001.json".
MANIFEST_PUBLISHER=s3    AWAITING INTEGRATION (Codex branch): S3ManifestPublisher below is a stub. Expected
                         behaviour: put_object to a PRIVATE bucket (Block Public Access on, SSE-S3), key
                         "<S3_MANIFEST_PREFIX>run-00001.json", return "s3://<bucket>/<key>"; open() reads it back
                         with get_object server-side so the app can reopen the stored manifest at
                         GET /api/manifests/open?ref=... . S3 is the single planned AWS service.
"""
from __future__ import annotations

import json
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
    """AWAITING INTEGRATION - implemented on the Codex branch (boto3 put_object/get_object, private bucket)."""

    mode = "s3"

    def __init__(self, bucket: str, prefix: str = "manifests/", region: str = ""):
        self.bucket = bucket
        self.prefix = prefix
        self.region = region

    def publish(self, manifest: dict) -> str:
        raise IntegrationError(
            "S3 manifest publishing is not wired on this branch (MANIFEST_PUBLISHER=s3). "
            "Use MANIFEST_PUBLISHER=local, or merge the Codex S3 integration branch."
        )

    def open(self, manifest_ref: str) -> dict:
        raise IntegrationError("S3 manifest reopening is not wired on this branch.")


def get_publisher(settings: Settings) -> ManifestPublisher:
    if settings.manifest_publisher == "s3":
        return S3ManifestPublisher(settings.s3_manifest_bucket, settings.s3_manifest_prefix, settings.aws_region)
    return LocalManifestPublisher(settings.manifest_local_dir)
