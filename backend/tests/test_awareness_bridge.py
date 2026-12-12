import base64
import hashlib
import json
from io import BytesIO
import zipfile

import httpx


REPORT = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"


def test_bridge_is_explicitly_disabled_and_customer_cannot_use_it(platform):
    client = platform['login']('owner-a')
    project = client.get('/internal/projects').json()['items'][0]['id']
    response = client.get('/internal/social-link/reports', params={'project_id': project})
    assert response.status_code == 503
    assert response.json()['detail']['code'] == 'AWARENESS_NOT_CONFIGURED'
    customer = platform['login']('customer-a')
    assert customer.get('/internal/social-link/reports', params={'project_id': project}).status_code == 403


def configure(platform, monkeypatch):
    from kuanguard.config import settings
    import kuanguard.awareness_bridge as bridge
    client = platform['login']('owner-a')
    project = client.get('/internal/projects').json()['items'][0]
    config = settings()
    for key, value in {'awareness_bridge_url':'http://127.0.0.1:4281',
                       'awareness_bridge_token':'synthetic-bridge-token-at-least-32-characters',
                       'awareness_bridge_tenant_id':project['tenant_id'], 'awareness_bridge_project_id':project['id'],
                       'awareness_bridge_cell_id':'qa-sea-cell'}.items():
        monkeypatch.setattr(config, key, value)
    state = {'events':[{'email':'reader@customer.example','recipientName':'合成測試', 'department':'資安',
                       'occurredAt':'2026-09-16T01:00:00Z','action':'點閱連結','actorClass':'human_likely'}],
             'wrong_binding':False, 'status':200, 'wrong_hash':False}
    def remote(request):
        assert request.method == 'GET'
        assert request.headers['authorization'] == 'Bearer ' + config.awareness_bridge_token
        envelope = {'protocol':bridge.PROTOCOL,'cellId':config.awareness_bridge_cell_id,
                    'kuanguardTenantId':config.awareness_bridge_tenant_id,
                    'kuanguardProjectId':'other' if state['wrong_binding'] else project['id']}
        if request.url.path.endswith('/reports'):
            envelope['reports'] = [{'id':REPORT, 'fileName':'合成活動-分析.json', 'sha256':'a'*64, 'sizeBytes':100}]
        else:
            content = json.dumps({'schemaVersion':'2.0','campaignName':'合成 SEA 活動','targetCount':2,'events':state['events']}).encode()
            envelope.update({'reportId':REPORT,'sha256':'0'*64 if state['wrong_hash'] else hashlib.sha256(content).hexdigest(),
                             'contentBase64':base64.b64encode(content).decode()})
        return httpx.Response(state['status'], json=envelope)
    original = httpx.Client
    monkeypatch.setattr(bridge.httpx, 'Client', lambda **kwargs: original(transport=httpx.MockTransport(remote), **kwargs))
    return client, project, state, config


def test_bridge_live_report_hash_scope_and_freshness(platform, monkeypatch):
    client, project, state, _ = configure(platform, monkeypatch)
    listing = client.get('/internal/social-link/reports', params={'project_id':project['id']})
    assert listing.status_code == 200 and listing.json()['items'][0]['id'] == REPORT
    payload = {'project_id':project['id'], 'report_id':REPORT}
    response = client.post('/internal/social-link/preview', json=payload)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview['metrics']['uniqueClicked'] == 1 and preview['metrics']['deliveredCount'] is None
    assert preview['sourceIntegration']['cellId'] == 'qa-sea-cell'
    download = client.post('/internal/social-link/download', json={**payload, 'analysis_hash':preview['analysisHash']})
    assert download.status_code == 200
    with zipfile.ZipFile(BytesIO(download.content)) as z:
        analysis = json.loads(z.read('analysis.json'))
        assert analysis['analysisHash'] == preview['analysisHash']
        assert analysis['sourceIntegration']['reportId'] == REPORT
        assert b'reader@customer.example' not in z.read('analysis.json')
    state['events'].append({**state['events'][0], 'action':'開啟郵件'})
    assert client.post('/internal/social-link/download', json={**payload,'analysis_hash':preview['analysisHash']}).status_code == 409
    assert client.post('/internal/social-link/preview', json={**payload,'report_id':'../../etc/passwd'}).status_code == 422
    from kuanguard.seed import fixed
    assert client.get('/internal/social-link/reports', params={'project_id':fixed('project-b')}).status_code == 404


def test_bridge_rejects_wrong_source_and_does_not_follow_redirects(platform, monkeypatch):
    client, project, state, config = configure(platform, monkeypatch)
    payload = {'project_id':project['id'],'report_id':REPORT}
    state['wrong_binding'] = True
    assert client.post('/internal/social-link/preview', json=payload).status_code == 502
    state['wrong_binding'] = False
    state['wrong_hash'] = True
    assert client.post('/internal/social-link/preview', json=payload).status_code == 502
    state['wrong_hash'] = False
    state['status'] = 302
    assert client.post('/internal/social-link/preview', json=payload).status_code == 502
    config.awareness_bridge_url = 'https://attacker.example'
    assert client.post('/internal/social-link/preview', json=payload).status_code == 503
