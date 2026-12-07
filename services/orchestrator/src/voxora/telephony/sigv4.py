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
from typing import Any, Callable, Dict, Optional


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


_STS_NS = "{https://sts.amazonaws.com/doc/2011-06-15/}"


def assume_role_credentials(
    role_arn: str,
    source: CredentialsProvider,
    region: str,
    session_name: str = "voxora-studio",
    external_id: Optional[str] = None,
    duration_seconds: int = 3600,
    transport: Any = None,
    refresh_margin_seconds: int = 300,
) -> CredentialsProvider:
    """STS AssumeRole (Query API, SigV4 service `sts`) with cached refresh.

    `source` supplies the caller's identity (static keys or the botocore
    chain); the assumed role's short-lived credentials are cached until
    `refresh_margin_seconds` before their Expiration.
    """
    import threading
    import xml.etree.ElementTree as ET

    if transport is None:
        from ..crm.http import UrllibTransport

        transport = UrllibTransport()
    url = f"https://sts.{region}.amazonaws.com/"
    lock = threading.Lock()
    cache: Dict[str, Any] = {"creds": None, "expires": None}

    def fetch() -> AwsCredentials:
        form = {
            "Action": "AssumeRole",
            "Version": "2011-06-15",
            "RoleArn": role_arn,
            "RoleSessionName": session_name,
            "DurationSeconds": str(duration_seconds),
        }
        if external_id:
            form["ExternalId"] = external_id
        body = urllib.parse.urlencode(form).encode("utf-8")
        headers = sign_request(
            "POST",
            url,
            {"Content-Type": "application/x-www-form-urlencoded; charset=utf-8"},
            body,
            source(),
            region,
            "sts",
        )
        response = transport.request("POST", url, headers, body, 15.0)
        if not 200 <= response.status < 300:
            snippet = response.body.decode("utf-8", errors="replace")[:300]
            raise RuntimeError(f"STS AssumeRole failed ({response.status}): {snippet}")
        root = ET.fromstring(response.body)
        node = root.find(f"{_STS_NS}AssumeRoleResult/{_STS_NS}Credentials")
        if node is None:
            raise RuntimeError("STS AssumeRole response has no Credentials")

        def text(tag: str) -> str:
            value = node.findtext(f"{_STS_NS}{tag}")
            if not value:
                raise RuntimeError(f"STS AssumeRole response is missing {tag}")
            return value

        expires = datetime.fromisoformat(text("Expiration").replace("Z", "+00:00"))
        cache["expires"] = expires
        return AwsCredentials(text("AccessKeyId"), text("SecretAccessKey"), text("SessionToken"))

    def provide() -> AwsCredentials:
        with lock:
            expires = cache["expires"]
            now = datetime.now(timezone.utc)
            if cache["creds"] is None or expires is None or (
                (expires - now).total_seconds() < refresh_margin_seconds
            ):
                cache["creds"] = fetch()
            return cache["creds"]

    return provide
