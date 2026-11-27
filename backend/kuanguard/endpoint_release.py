"""Verify a detached tool release against an independently configured trust key."""
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from .hostcheck import local_path


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def bounded(path, limit):
    with local_path(Path(path)).open("rb") as stream:
        raw = stream.read(limit + 1)
    if not raw or len(raw) > limit:
        raise ValueError("release size")
    return raw


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate release field")
        result[key] = value
    return result


def verify_release(package, raw, public_key_path):
    """Return signed bytes; every failure is a closed package availability gate."""
    try:
        body = bounded(package["release_manifest"], 1024 * 1024)
        signature = bounded(package["release_signature"], 2048)
        key = serialization.load_pem_public_key(bounded(public_key_path, 16384))
        if not isinstance(key, rsa.RSAPublicKey) or key.key_size < 3072:
            raise ValueError("release key strength")
        key.verify(signature, body, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256())
        manifest = json.loads(body.decode("utf-8"), object_pairs_hook=unique)
        key_id = sha(key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))
        if (manifest["schema"] != "endpoint-release/v1" or manifest["tool"] != "EndpointHealth"
                or manifest["version"] != package["version"] or manifest["keyId"] != key_id
                or manifest["archiveSha256"] != sha(raw)):
            raise ValueError("release binding")
        issued = datetime.fromisoformat(manifest["issuedAt"].replace("Z", "+00:00"))
        expires = datetime.fromisoformat(manifest["expiresAt"].replace("Z", "+00:00"))
        if not issued.tzinfo or not expires.tzinfo or not issued <= datetime.now(timezone.utc) < expires:
            raise ValueError("release lifetime")
        for field, value in (("release_sha256", sha(body)), ("signature_sha256", sha(signature))):
            if package.get(field, value) != value:
                raise ValueError("release snapshot changed")
        expected = {}
        if not isinstance(manifest["files"], list) or not 1 <= len(manifest["files"]) <= 5000:
            raise ValueError("release files")
        for item in manifest["files"]:
            name = item["path"]
            if name in expected or type(item["size"]) is not int or item["size"] < 0 or not re.fullmatch("[0-9a-f]{64}", item["sha256"]):
                raise ValueError("release file metadata")
            expected[name] = item
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members = archive.infolist()
            if len(members) > 5000 or sum(i.file_size for i in members) > 512 * 1024 * 1024:
                raise ValueError("release expansion")
            seen, found = set(), set()
            for member in members:
                name = member.filename
                path = PurePosixPath(name)
                if (path.is_absolute() or not path.parts or ".." in path.parts or "\\" in name or ":" in name
                        or str(path) != name.rstrip("/") or any(p.endswith((".", " ")) for p in path.parts)
                        or name.rstrip("/").casefold() in seen or (member.external_attr >> 16) & 0o170000 == 0o120000):
                    raise ValueError("release path")
                seen.add(name.rstrip("/").casefold())
                if member.is_dir():
                    continue
                item = expected.get(name)
                if not item or item["size"] != member.file_size or item["sha256"] != sha(archive.read(member)):
                    raise ValueError("release file integrity")
                found.add(name)
            if found != set(expected):
                raise ValueError("release file inventory")
        return body, signature
    except (InvalidSignature, OSError, KeyError, TypeError, AttributeError, UnicodeError, RecursionError, zipfile.BadZipFile, RuntimeError) as error:
        raise ValueError("release verification failed") from error
