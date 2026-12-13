"""Validate persistent services before starting a public serverless deployment."""
import ipaddress
import ssl

import certifi

from sqlalchemy.engine import make_url


def validate_serverless(config):
    url = make_url(config.get("SQLALCHEMY_DATABASE_URI") or "")
    host = (url.host or "").lower().rstrip(".")
    local = not host or host == "localhost" or host.endswith((".localhost", ".local"))
    try:
        address = ipaddress.ip_address(host)
        local = local or not address.is_global
    except ValueError:
        pass
    if local:
        raise RuntimeError("Vercel requires an online MySQL DATABASE_URL. A local XAMPP address cannot be used by a cloud function.")
    backend = config.get("MEDIA_STORAGE_BACKEND")
    if backend == "s3":
        if not config.get("MEDIA_S3_BUCKET"):
            raise RuntimeError("Configure a private MEDIA_S3_BUCKET before deploying WorkForce.")
    elif backend == "vercel_blob":
        if not config.get("BLOB_READ_WRITE_TOKEN") or not config.get("BLOB_STORE_ID"):
            raise RuntimeError("Connect a private Vercel Blob store before deploying WorkForce.")
    else:
        raise RuntimeError("Vercel photo uploads require private s3 or vercel_blob media storage; its local disk is temporary.")
    if not config.get("SESSION_COOKIE_SECURE"):
        raise RuntimeError("SESSION_COOKIE_SECURE must be true on Vercel.")


def mysql_tls_context(ca_pem=None):
    # Certificate and hostname verification stay enabled, including for providers
    # that issue their own CA. Never copy local XAMPP's unencrypted settings online.
    return ssl.create_default_context(cadata=ca_pem) if ca_pem else ssl.create_default_context(cafile=certifi.where())
