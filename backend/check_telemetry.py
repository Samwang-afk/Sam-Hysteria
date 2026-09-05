"""Run: python backend/check_telemetry.py. Uses synthetic counters, no production traffic."""
import importlib.util
import json
from pathlib import Path

import control

spec = importlib.util.spec_from_file_location('node_agent', Path(__file__).resolve().parents[1] / 'server/node_agent.py')
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)

before = agent.cpu_counters('cpu 100 0 20 800 30 0 0 50 100 100\n')
after = agent.cpu_counters('cpu 150 0 30 830 40 0 0 50 1000 1000\n')
assert agent.cpu_percent(before, after) == 60, 'Guest time must not be counted twice'
assert agent.cpu_percent(None, after) is None
assert agent.cpu_percent(after, before) is None, 'Counter reset must not produce a spike'
assert agent.cpu_percent(after, after) is None
heartbeat = dict(checked_at=1000, agent_version='0.2.0', mode='shadow',
                 auth={'ok': True, 'latency_ms': 1}, cache={'ok': True, 'age_seconds': 1, 'config_version': 1},
                 stats={'ok': None}, last_sync_at=999, last_report_at=None, connections=None)
assert control.validate_heartbeat(heartbeat, 1000) == heartbeat, 'Old agents remain accepted'
for value in (0, 60, 100, None):
    assert control.validate_heartbeat({**heartbeat, 'cpu_percent': value}, 1000)['cpu_percent'] == value
for value in (True, -1, 101, '10', 0.5, float('nan')):
    try:
        control.validate_heartbeat({**heartbeat, 'cpu_percent': value}, 1000)
    except ValueError:
        pass
    else:
        raise AssertionError(f'Invalid metric accepted: {value}')
for checked_at, cpu, expected in ((955, 60, (60, 955)), (954, 60, (None, None)), (1006, 1, (None, None)), (999, True, (None, None)), (999, 0, (0, 999))):
    row = {'health_json': json.dumps({'agent': {'checked_at': checked_at, 'cpu_percent': cpu}})}
    assert control.node_cpu_sample(row, 1000) == expected
for raw in ('{}', '[]', 'null', 'broken'):
    assert control.node_cpu_sample({'health_json': raw}, 1000) == (None, None)
print('PASS: CPU deltas, old-agent compatibility, metric validation and staleness')
