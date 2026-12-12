"""Sign local deployment bytes with trust independent of the portable release."""
from datetime import datetime, timedelta, timezone
import json

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from .config import settings
from .endpoint_release import bounded, sha


def signing_key(expected_id=None):
    config = settings()
    if config.app_env not in {"test", "development"} or config.deployment_surface != "local":
        raise ValueError("Local deployment signing only")
    private = serialization.load_pem_private_key(bounded(config.endpoint_deployment_private_key_path, 16384), password=None)
    public = serialization.load_pem_public_key(bounded(config.endpoint_deployment_public_key_path, 16384))
    release = serialization.load_pem_public_key(bounded(config.endpoint_release_public_key_path, 16384))
    if not isinstance(private, rsa.RSAPrivateKey) or private.key_size < 3072 or not isinstance(public, rsa.RSAPublicKey):
        raise ValueError("Deployment key strength")
    der = public.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    key_id = sha(der)
    if (private.public_key().public_numbers() != public.public_numbers()
            or key_id != config.endpoint_deployment_key_id or (expected_id is not None and key_id != expected_id)
            or der == release.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)):
        raise ValueError("Deployment trust mismatch")
    return private, key_id


def sign_deployment(config_bytes, package, archive):
    private, key_id = signing_key(package["deployment_key_id"])
    config = json.loads(config_bytes)
    now = datetime.now(timezone.utc)
    expires = datetime.fromisoformat(config["expiresAt"])
    if not expires.tzinfo or not now < expires <= now + timedelta(days=30) or package["version"] not in {"0.7.0", "0.8.0"}:
        raise ValueError("Deployment lifetime or version")
    root = package.get("root_certificate")
    manifest = {"schema": "endpoint-deployment-signature/v1", "keyId": key_id,
                "issuedAt": now.isoformat(), "expiresAt": expires.isoformat(), "configSha256": sha(config_bytes),
                "rootCertificateSha256": sha(root.encode("utf-8")) if root else None, "toolVersion": package["version"],
                "toolExeSha256": sha(archive.read("EndpointHealth.exe")), "toolDllSha256": sha(archive.read("EndpointHealth.dll"))}
    body = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    return body, private.sign(body, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256())
