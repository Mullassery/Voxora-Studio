"""Minimal AWS Signature Version 4 signer (stdlib only).

Implements the documented SigV4 algorithm for JSON REST services such as
Amazon Connect: canonical request -> string to sign -> HMAC-SHA256 key
derivation -> `Authorization` header. Kept dependency-free so the
orchestrator does not need boto3; credentials can still come from
botocore's provider chain when it is installed (see `aws_credentials`).
"""

from __future__ import annotations

import hashlib
import hmac
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Dict, Optional


@dataclass(frozen=True)
class AwsCredentials:
    access_key_id: str
    secret_access_key: str
    session_token: Optional[str] = None


CredentialsProvider = Callable[[], AwsCredentials]


def static_credentials(
    access_key_id: str, secret_access_key: str, session_token: Optional[str] = None
) -> CredentialsProvider:
    creds = AwsCredentials(access_key_id, secret_access_key, session_token or None)
    return lambda: creds


def botocore_credentials() -> CredentialsProvider:
    """Default AWS provider chain (instance/task roles, SSO, profiles).

    Requires the optional `aws` extra (`pip install "voxora-orchestrator[aws]"`).
    Credentials are re-read per request so rotating role credentials work.
    """
    try:
        import botocore.session  # type: ignore[import-not-found]
    except ImportError as error:
        raise ValueError(
            "No static AWS credentials configured and botocore is not installed: set "
            "AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY or "
            'pip install "voxora-orchestrator[aws]" to use the AWS credential chain'
        ) from error
    session = botocore.session.get_session()

    def provide() -> AwsCredentials:
        resolved = session.get_credentials()
        if resolved is None:
            raise RuntimeError("AWS credential chain returned no credentials")
        frozen = resolved.get_frozen_credentials()
        return AwsCredentials(frozen.access_key, frozen.secret_key, frozen.token)

    return provide


def _hmac(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()


def _uri_encode(value: str, encode_slash: bool) -> str:
    return urllib.parse.quote(value, safe="-_.~" if encode_slash else "-_.~/")


def sign_request(
    method: str,
    url: str,
    headers: Dict[str, str],
    body: bytes,
    credentials: AwsCredentials,
    region: str,
    service: str,
    now: Optional[datetime] = None,
) -> Dict[str, str]:
    """Return a copy of `headers` with SigV4 `Authorization` and date headers."""
    parsed = urllib.parse.urlsplit(url)
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    amz_date = moment.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = moment.strftime("%Y%m%d")

    signed = {key.lower().strip(): " ".join(str(value).split()) for key, value in headers.items()}
    signed["host"] = parsed.netloc
    signed["x-amz-date"] = amz_date
    if credentials.session_token:
        signed["x-amz-security-token"] = credentials.session_token

    canonical_uri = "/".join(_uri_encode(segment, True) for segment in (parsed.path or "/").split("/"))
    query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    canonical_query = "&".join(
        f"{_uri_encode(key, True)}={_uri_encode(value, True)}"
        for key, value in sorted(query_pairs)
    )
    signed_names = sorted(signed)
    canonical_headers = "".join(f"{name}:{signed[name]}\n" for name in signed_names)
    signed_headers = ";".join(signed_names)
    payload_hash = hashlib.sha256(body or b"").hexdigest()
    canonical_request = "\n".join(
        [method.upper(), canonical_uri or "/", canonical_query, canonical_headers, signed_headers, payload_hash]
    )

    scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    key = _hmac(("AWS4" + credentials.secret_access_key).encode("utf-8"), date_stamp)
    key = _hmac(key, region)
    key = _hmac(key, service)
    key = _hmac(key, "aws4_request")
    signature = hmac.new(key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    out = dict(headers)
    out["X-Amz-Date"] = amz_date
    if credentials.session_token:
        out["X-Amz-Security-Token"] = credentials.session_token
    out["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={credentials.access_key_id}/{scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return out
