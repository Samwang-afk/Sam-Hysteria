"""Run: python backend/check_documentation.py. Isolated docs, telemetry and account display checks."""
import json
import os
import tempfile
import time
from unittest.mock import patch, Mock

import benchmark
import control
import portal

assert benchmark.ping_average('rtt min/avg/max/mdev = 20.1/21.8/23.5/1.2 ms') == 22
for output in ('100% packet loss', 'rtt min/avg/max/mdev = 1/10001/3/0 ms', 'rtt min/avg/max/mdev = 1/NaN/3/0 ms'):
    assert benchmark.ping_average(output) is None
response = Mock(status=200)
headers = {'Content-Length': str(benchmark.DOWNLOAD_BYTES)}
response.getheader.side_effect = lambda name, default=None: headers.get(name, default)
response.read.side_effect = lambda count: b'x' * count
connection = Mock()
connection.getresponse.return_value = response
with patch('benchmark.http.client.HTTPSConnection', return_value=connection):
    assert benchmark.download(12345, time.monotonic()+3) > 0
    connection.set_tunnel.assert_called_with('download.samutcheck.pro', 443)
    connection.close.assert_called()
    headers['Content-Length'] = '1000000000'
    assert benchmark.download(12345, time.monotonic()+3) is None
    headers['Content-Length'] = str(benchmark.DOWNLOAD_BYTES)
    response.read.side_effect = lambda count: b''
    assert benchmark.download(12345, time.monotonic()+3) is None

with tempfile.TemporaryDirectory() as directory:
    cfg = {'db': os.path.join(directory, 'docs.db'), 'portal_origin': 'https://portal.example.com', 'api_host': 'api.example.com'}
    control.init_db(cfg['db'])
    service = portal.Portal(control, cfg, b'x'*32)
    timestamp = int(time.time())
    with service.db() as db:
        db.execute("INSERT INTO nodes(id,display_name,server_host,port_start,port_end,sni,key_ref) VALUES ('kl','Kuala Lumpur, Malaysia','private-host',443,443,'private-sni','private-key-path')")
        db.execute("INSERT INTO portal_node_guides VALUES ('kl', '<script>must remain text</script>', 'CN2 Carrier // 900 Mbps')")
        db.execute("INSERT INTO node_benchmarks VALUES ('kl', ?, 63, 145, 12500000, 'US observer')", (timestamp,))
        db.execute("INSERT INTO node_benchmarks VALUES ('kl', ?, 1, 2, 3, 'expired observer')", (timestamp - 86401,))
    doc = service.documentation()
    serialized = json.dumps(doc)
    assert not any(secret in serialized for secret in ('private-host', 'private-sni', 'private-key-path', 'expired observer'))
    assert doc['nodes'][0]['measurements'][0]['rtt_ms'] == 63
    assert doc['nodes'][0]['why'] == '<script>must remain text</script>'
    service.admin_action('create', {'name': 'friend'})
    with service.db() as db:
        account_id = db.execute("SELECT id FROM accounts WHERE name = 'friend'").fetchone()[0]
    control.account_topup(cfg['db'], account_id, 200*1024**3, timestamp=timestamp, request_id='documentation-grant1', actor='admin<test>')
    control.account_topup(cfg['db'], account_id, 50*1024**3, timestamp=timestamp+1, request_id='documentation-grant2', actor='admin')
    detail = control.admin_account_detail(cfg['db'], account_id, timestamp+2)
    html = control.admin_account_page(detail, 'csrf').decode()
    assert detail['account']['total'] == 250*1024**3
    assert len(detail['grants']) == 2 and detail['grants'][0]['ends_at'] == timestamp+30*86400
    assert 'admin&lt;test&gt;' in html and '200 GB → 250 GB' in html
    assert 'name="expires_at"' not in html and 'name="quota_gb"' not in html and '<th>迁移</th>' not in html
print('PASS: benchmark bounds, public data whitelist, live guides, plan history and admin escaping')
