"""Browser defenses and authenticated/private cache boundaries stay enforced."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import ALLOWED_ORIGINS,app


def test_json_api_errors_have_browser_isolation_headers():
    response=TestClient(app).get('/api/security-missing-route')
    assert response.status_code==404
    assert response.headers['x-content-type-options']=='nosniff'
    assert response.headers['x-frame-options']=='DENY'
    assert response.headers['cross-origin-opener-policy']=='same-origin'
    assert "default-src 'none'" in response.headers['content-security-policy']
    assert "frame-ancestors 'none'" in response.headers['content-security-policy']


def test_authorization_or_internal_paths_never_enter_shared_caches():
    client=TestClient(app)
    for path,headers in [('/api/security-missing-route',{'Authorization':'Bearer test-invalid'}),
                         ('/api/internal/security-missing-route',{}),
                         ('/api/analytics/profile/security-missing-route',{})]:
        response=client.get(path,headers=headers)
        assert 'no-store' in response.headers['cache-control']
        assert 'private' in response.headers['cache-control']
        assert response.headers['cdn-cache-control']=='no-store'
        assert response.headers['vercel-cdn-cache-control']=='no-store'


def test_cors_permits_public_reads_but_not_credentialed_cross_origin_jobs():
    client=TestClient(app)
    origin=next((value for value in ALLOWED_ORIGINS if value!='*'),'http://localhost:5173')
    read=client.options('/api/health',headers={'Origin':origin,
        'Access-Control-Request-Method':'GET','Access-Control-Request-Headers':'content-type'})
    assert read.status_code==200
    assert read.headers.get('access-control-allow-credentials')!='true'
    job=client.options('/api/internal/career-summaries',headers={'Origin':origin,
        'Access-Control-Request-Method':'POST','Access-Control-Request-Headers':'authorization'})
    assert job.status_code==400
    assert job.headers.get('access-control-allow-credentials')!='true'


def test_deployment_csp_allows_the_score_widget_without_inline_script_or_framing():
    config=json.loads((Path(__file__).parents[1]/'vercel.json').read_text(encoding='utf-8'))
    # Service-scoped headers must run after the gateway selects the frontend.
    headers={h['key'].lower():h['value'] for rule in config['services']['frontend']['headers']
             if rule['source']=='/:path*' for h in rule['headers']}
    policy={part.strip().split()[0]:part.strip().split()[1:]
            for part in headers['content-security-policy'].split(';') if part.strip()}
    assert policy['script-src']==["'self'"]
    assert policy['script-src-attr']==["'none'"]
    assert policy['frame-src']==['https://cricketpulse.live']
    assert policy['frame-ancestors']==policy['object-src']==policy['base-uri']==["'none'"]
    assert policy['connect-src']==["'self'"]
    assert headers['x-content-type-options']=='nosniff'
    # Vercel's service router needs an explicit root match as well as nested
    # paths: verify homepage protection cannot drift from the SPA routes.
    root_headers={h['key'].lower():h['value'] for rule in config['services']['frontend']['headers']
                  if rule['source']=='/' for h in rule['headers']}
    assert root_headers==headers
