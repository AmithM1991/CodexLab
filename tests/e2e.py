"""Run real HTTP checks against an isolated Uvicorn server: python tests/e2e.py."""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
BASE = 'http://127.0.0.1:18001'
checks = 0

def request(path, method='GET', body=None, expected=200):
    global checks
    data = json.dumps(body).encode() if body is not None else None
    req = Request(BASE + path, data=data, method=method, headers={'Content-Type': 'application/json'})
    try:
        response = urlopen(req, timeout=5)
    except HTTPError as exc:
        response = exc
    with response:
        raw = response.read()
        assert response.code == expected, (path, response.code, raw)
        checks += 1
        return json.loads(raw) if raw and raw[:1] in (b'{', b'[') else raw

with tempfile.TemporaryDirectory() as directory:
    data_path = Path(directory) / 'tasks.json'
    code = "from pathlib import Path; from app import store; import uvicorn; store.DATA_FILE = Path(" + repr(str(data_path)) + "); uvicorn.run('app.main:app', host='127.0.0.1', port=18001, log_level='error')"
    def start():
        process = subprocess.Popen([sys.executable, '-c', code], cwd=ROOT)
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError('Test server exited')
            try:
                with urlopen(BASE + '/health', timeout=.2):
                    return process
            except OSError:
                time.sleep(.05)
        process.terminate()
        process.wait()
        raise RuntimeError('Test server did not start')
    process = start()
    try:
        assert request('/health') == {'status': 'ok'}
        request('/docs')
        request('/openapi.json')
        assert request('/tasks') == []
        one = request('/tasks', 'POST', {'title': 'Launch Plan', 'description': 'Partner WORKSHOP'}, 201)
        assert one['id'] == 1 and one['status'] == 'open' and one['priority'] == 'medium'
        assert one['completed_at'] is None and one['created_at']
        two = request('/tasks', 'POST', {'title': 'Archive report', 'priority': 'high'}, 201)
        assert two['id'] == 2 and two['description'] == '' and two['priority'] == 'high'
        assert request('/tasks/1') == one
        assert len(request('/tasks')) == 2
        for query in ('q=lAuNcH', 'q=workshop', 'q=UNCH', 'status=open&q=PLAN'):
            assert [t['id'] for t in request('/tasks?' + query)] == [1]
        assert request('/tasks?q=unmatched') == []
        assert request('/tasks?status=done') == []
        done = request('/tasks/1/complete', 'POST')
        assert done['status'] == 'done' and done['completed_at']
        assert request('/tasks/1') == done
        assert json.loads(data_path.read_text())[0]['status'] == 'done'
        assert [t['id'] for t in request('/tasks?status=open')] == [2]
        assert [t['id'] for t in request('/tasks?status=done&q=workshop')] == [1]
        assert request('/tasks?status=open&q=workshop') == []
        request('/tasks/999', expected=404)
        request('/tasks/999/complete', 'POST', expected=404)
        for path in ('/tasks/abc', '/tasks/abc/complete', '/tasks?status=In%20Progress', '/tasks?q='):
            request(path, 'POST' if path.endswith('/complete') else 'GET', expected=422)
        for payload in ({}, {'title': 'ab'}, {'title': 'x'*81}, {'title': 'Valid', 'description': 'x'*201}, {'title': 'Valid', 'priority': 'urgent'}):
            request('/tasks', 'POST', payload, 422)
        assert len(request('/tasks')) == 2
        process.terminate()
        process.wait(timeout=10)
        process = start()
        assert request('/tasks/1') == done
        assert len(request('/tasks')) == 2
        print(f'PASS: {checks} HTTP checks, including persistence after server restart.')
    finally:
        process.terminate()
        process.wait(timeout=10)
