"""Local integration check: archive restoration, access control and cache invalidation."""
import http.cookiejar
import json
import os
import uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener

base = os.environ.get('BASE_URL', 'http://localhost:4200').rstrip('/')
config = dict(line.split('=', 1) for line in Path('.env').read_text().splitlines()
              if '=' in line and not line.startswith('#'))
client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
guest = build_opener()
csrf = ''
created = []


def request(path, method='GET', body=None, expected=200, anonymous=False, token=True):
    headers = {'Content-Type': 'application/json'}
    if token and csrf:
        headers['X-CSRF-Token'] = csrf
    req = Request(base + path, method=method, headers=headers,
                  data=None if body is None else json.dumps(body).encode())
    try:
        response = (guest if anonymous else client).open(req, timeout=20)
    except HTTPError as error:
        response = error
    with response:
        data = response.read()
        assert response.status == expected, (path, response.status, data[:200])
        return json.loads(data) if data and response.headers.get('Content-Type', '').startswith('application/json') else None


try:
    csrf = request('/api/admin/login', 'POST', {
        'username': os.environ.get('ADMIN_USERNAME', config.get('ADMIN_USERNAME', 'arzamas')),
        'password': os.environ.get('ADMIN_PASSWORD', config['ADMIN_PASSWORD'])
    })['csrf_token']
    marker = 'restore-' + uuid.uuid4().hex
    for i in range(3):
        p = request('/api/admin/products', 'POST', {
            'name': marker + str(i), 'category': 't-shirts', 'brands': [marker],
            'sizes': ['L'], 'description': 'Restore test', 'theme': 'Test',
            'price_cents': 15000, 'images': [], 'sold': False, 'is_demo': True
        }, 201)
        created.append(p['id'])
    pid = created[1]
    before = request(f'/api/admin/products/{pid}')
    path = f'/api/admin/products/{pid}/restore'
    request(f'/api/admin/products/{pid}/archive', 'POST', {})

    def ids(sold, admin=False):
        query = urlencode({'search': marker, 'sold': str(sold).lower(), 'limit': 8, 'offset': 0})
        page = request(('/api/admin/products/page?' if admin else '/api/products/page?') + query,
                       anonymous=not admin)
        return [p['id'] for p in page['items']]

    # Warm both public page caches and the product cache before changing status.
    assert ids(False) == [created[0], created[2]]
    assert ids(True) == [pid]
    assert request(f'/api/products/{pid}', anonymous=True)['sold']
    request(path, 'POST', {}, expected=401, anonymous=True)
    request(path, 'POST', {}, expected=403, token=False)
    restored = request(path, 'POST', {})
    assert restored == before, 'Restoration must preserve every other product field'
    assert ids(False) == created, 'Original default catalog position must be retained'
    assert ids(True) == []
    assert ids(False, True) == created
    assert ids(True, True) == []
    assert not request(f'/api/products/{pid}', anonymous=True)['sold']
    assert request(path, 'POST', {}) == restored, 'Repeat restoration must be safe'
    request('/api/admin/products/2147483647/restore', 'POST', {}, expected=404)
    print('PASS: restore, preserved fields/order, public/admin lists, warm cache, auth/CSRF, repeat and 404')
finally:
    for pid in created:
        request(f'/api/admin/products/{pid}', 'DELETE', expected=204)
