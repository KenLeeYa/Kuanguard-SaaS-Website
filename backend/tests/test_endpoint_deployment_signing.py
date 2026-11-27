"""Project downloads bind exact configuration, CA and executable bytes to separate trust."""
from datetime import datetime, timedelta, timezone
import io
import json
import zipfile

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient
import pytest

from kuanguard.config import settings
from kuanguard.security import digest
from test_endpoint_health import endpoint as endpoint
from test_endpoint_deployments import create


@pytest.fixture(params=['0.7.0', '0.8.0'])
def deployment_package(tmp_path, monkeypatch, request):
    keys = {name: rsa.generate_private_key(public_exponent=65537, key_size=3072) for name in ('release', 'deployment')}
    for name, key in keys.items():
        (tmp_path / f'{name}-public.pem').write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        (tmp_path / f'{name}-private.pem').write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    archive = tmp_path / 'portable.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        z.writestr('EndpointHealth.exe', b'inert synthetic executable')
        z.writestr('EndpointHealth.dll', b'inert synthetic assembly')
    now = datetime.now(timezone.utc)
    with zipfile.ZipFile(archive) as z:
        files = [{'path': i.filename, 'size': i.file_size, 'sha256': digest(z.read(i))} for i in z.infolist()]
    def key_id(key):
        return digest(key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))
    manifest = {'schema': 'endpoint-release/v1', 'tool': 'EndpointHealth', 'version': request.param,
                'keyId': key_id(keys['release']), 'issuedAt': (now-timedelta(minutes=1)).isoformat(),
                'expiresAt': (now+timedelta(days=1)).isoformat(), 'archiveSha256': digest(archive.read_bytes()), 'files': files}
    raw = json.dumps(manifest).encode()
    (tmp_path / 'release.json').write_bytes(raw)
    (tmp_path / 'release.sig').write_bytes(keys['release'].sign(raw, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256()))
    package = {'version': request.param, 'path': str(archive), 'sha256': digest(archive.read_bytes()),
               'origin': 'https://localhost:8199', 'allowed_modules': ['system', 'security'],
               'root_certificate': 'synthetic CA bytes\n', 'release_manifest': str(tmp_path / 'release.json'), 'release_signature': str(tmp_path / 'release.sig')}
    (tmp_path / 'package.json').write_text(json.dumps(package))
    for field, value in {'ENDPOINT_PACKAGE_CONFIG_PATH': tmp_path / 'package.json',
                         'ENDPOINT_RELEASE_PUBLIC_KEY_PATH': tmp_path / 'release-public.pem',
                         'ENDPOINT_DEPLOYMENT_PRIVATE_KEY_PATH': tmp_path / 'deployment-private.pem',
                         'ENDPOINT_DEPLOYMENT_PUBLIC_KEY_PATH': tmp_path / 'deployment-public.pem',
                         'ENDPOINT_DEPLOYMENT_KEY_ID': key_id(keys['deployment'])}.items():
        monkeypatch.setenv(field, str(value))
    settings.cache_clear()
    return keys, tmp_path, key_id


def test_download_has_independently_verifiable_deployment_signature(endpoint, deployment_package):
    keys, folder, key_id = deployment_package
    row = create(endpoint)
    response = endpoint['client'].get(f"/internal/endpoint-health/deployments/{row['id']}/download")
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as z:
        body, signature = z.read('deployment.json.manifest.json'), z.read('deployment.json.sig')
        keys['deployment'].public_key().verify(signature, body, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256())
        manifest, config = json.loads(body), json.loads(z.read('deployment.json'))
        assert manifest['schema'] == 'endpoint-deployment-signature/v1'
        assert manifest['keyId'] == key_id(keys['deployment']) != key_id(keys['release'])
        assert manifest['configSha256'] == digest(z.read('deployment.json'))
        assert manifest['rootCertificateSha256'] == digest(z.read('root-ca.pem'))
        assert manifest['toolExeSha256'] == digest(z.read('tool/EndpointHealth.exe'))
        assert manifest['toolDllSha256'] == digest(z.read('tool/EndpointHealth.dll'))
        assert manifest['toolVersion'] == json.loads((folder / 'package.json').read_text())['version']
        assert datetime.fromisoformat(manifest['expiresAt']) == datetime.fromisoformat(config['expiresAt'])
        assert datetime.fromisoformat(manifest['issuedAt']) < datetime.fromisoformat(manifest['expiresAt'])
        for entry in ('Start.cmd', 'Offline.cmd', 'Sync.cmd'):
            script = z.read(entry).decode()
            assert '--public-key "%ENDPOINT_DEPLOYMENT_PUBLIC_KEY%"' in script
            assert '--key-id "%ENDPOINT_DEPLOYMENT_KEY_ID%"' in script
            assert 'if not defined ENDPOINT_DEPLOYMENT_PUBLIC_KEY exit /b 2' in script
        assert not any('private' in name or 'public.pem' in name or name == 'activation.txt' for name in z.namelist())


@pytest.mark.parametrize('failure', ['missing_private', 'missing_public', 'wrong_pin', 'wrong_private', 'weak_key', 'same_release_key'])
def test_new_deployment_fails_closed_without_separate_signing_trust(endpoint, deployment_package, monkeypatch, failure):
    keys, folder, key_id = deployment_package
    create(endpoint)
    if failure.startswith('missing_'):
        monkeypatch.setenv('ENDPOINT_DEPLOYMENT_' + failure.removeprefix('missing_').upper() + '_KEY_PATH', '')
    elif failure == 'wrong_pin':
        monkeypatch.setenv('ENDPOINT_DEPLOYMENT_KEY_ID', '0' * 64)
    elif failure == 'wrong_private':
        monkeypatch.setenv('ENDPOINT_DEPLOYMENT_PRIVATE_KEY_PATH', str(folder / 'release-private.pem'))
    else:
        key = keys['release'] if failure == 'same_release_key' else rsa.generate_private_key(public_exponent=65537, key_size=2048)
        (folder / 'deployment-private.pem').write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        (folder / 'deployment-public.pem').write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        monkeypatch.setenv('ENDPOINT_DEPLOYMENT_KEY_ID', key_id(key))
    settings.cache_clear()
    response = endpoint['client'].post('/internal/endpoint-health/deployments', json={
        'batch_id': endpoint['payload']['batch_id'], 'asset_id': 'QA-ENDPOINTHEALTH-001', 'device_class': 'PC'})
    assert response.status_code == 503
    assert 'PRIVATE KEY' not in response.text


def test_download_rechecks_pinned_deployment_key(endpoint, deployment_package, monkeypatch):
    _, folder, key_id = deployment_package
    row = create(endpoint)
    replacement = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    (folder / 'deployment-private.pem').write_bytes(replacement.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    (folder / 'deployment-public.pem').write_bytes(replacement.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    monkeypatch.setenv('ENDPOINT_DEPLOYMENT_KEY_ID', key_id(replacement))
    settings.cache_clear()
    assert endpoint['client'].get(f"/internal/endpoint-health/deployments/{row['id']}/download").status_code == 503


def test_system_trust_deployment_signs_null_ca(endpoint, deployment_package):
    _, folder, _ = deployment_package
    path = folder / 'package.json'
    config = json.loads(path.read_text())
    config['root_certificate'] = None
    path.write_text(json.dumps(config))
    row = create(endpoint)
    response = endpoint['client'].get(f"/internal/endpoint-health/deployments/{row['id']}/download")
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as z:
        assert json.loads(z.read('deployment.json.manifest.json'))['rootCertificateSha256'] is None
        assert 'root-ca.pem' not in z.namelist()


def test_default_collector_modules_survive_signed_download_and_enrollment(platform, endpoint, deployment_package):
    from kuanguard.api import app
    keys, folder, _ = deployment_package
    modules = ['system', 'software', 'security', 'firewall', 'antivirus', 'defender',
               'accounts', 'processes', 'services', 'startup', 'tasks', 'network', 'hosts']
    path = folder / 'package.json'
    package = json.loads(path.read_text())
    package['allowed_modules'] = modules
    path.write_text(json.dumps(package))
    row = create(endpoint)
    route = f"/internal/endpoint-health/deployments/{row['id']}"
    response = endpoint['client'].get(route + '/download')
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as z:
        body = z.read('deployment.json.manifest.json')
        keys['deployment'].public_key().verify(z.read('deployment.json.sig'), body,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256())
        assert json.loads(body)['configSha256'] == digest(z.read('deployment.json'))
        assert json.loads(z.read('deployment.json'))['allowedModules'] == modules
    token = endpoint['client'].post(route + '/activation', json={}).json()['enrollment_token']
    with TestClient(app, base_url='https://testserver') as agent:
        enrolled = agent.post('/agent/endpoint-health/enroll', json={
            'enrollment_token': token, 'client_nonce': 'ab' * 32})
        assert enrolled.status_code == 200
        assert enrolled.json()['allowed_modules'] == modules
    other = platform['login']('customer-b')
    assert other.get(route + '/download').status_code == 404
    assert other.post(route + '/activation', json={}).status_code == 404


@pytest.mark.parametrize('modules', [['system', 'unknown'], ['system', 'yara'], ['processes']])
def test_signed_package_rejects_unknown_optional_or_missing_system_modules(endpoint, deployment_package, modules):
    _, folder, _ = deployment_package
    path = folder / 'package.json'
    package = json.loads(path.read_text())
    package['allowed_modules'] = modules
    path.write_text(json.dumps(package))
    response = endpoint['client'].post('/internal/endpoint-health/deployments', json={
        'batch_id': endpoint['payload']['batch_id'], 'asset_id': 'QA-ENDPOINTHEALTH-001', 'device_class': 'PC'})
    assert response.status_code == 503
    assert response.json()['detail']['code'] == 'ENDPOINT_PACKAGE_UNAVAILABLE'
