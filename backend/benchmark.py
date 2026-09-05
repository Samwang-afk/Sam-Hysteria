#!/usr/bin/env python3
"""Hourly, bounded documentation measurements using existing non-billable probe credentials."""
import argparse
import http.client
import ipaddress
import math
import os
import re
import socket
import ssl
import subprocess
import time
from contextlib import closing

import control
import probe

DOWNLOAD_HOST = 'download.samutcheck.pro'
DOWNLOAD_PATH = '/files/benchmark.bin'
DOWNLOAD_BYTES = 1024 ** 2


def ping_average(output):
    match = re.search(r'(?:min/avg/max/(?:mdev|stddev))\s*=\s*[\d.]+/([\d.]+)/', output)
    if not match:
        return None
    value = float(match[1])
    return round(value) if math.isfinite(value) and 0 <= value <= 10000 else None


def rtt(server):
    host = server.rsplit(':', 1)[0].strip('[]')
    try:
        # Resolve before invoking ping so a configured hostname cannot become an option.
        address = socket.getaddrinfo(host, None, type=socket.SOCK_DGRAM)[0][4][0]
        ipaddress.ip_address(address)
        result = subprocess.run(['/bin/ping', '-n', '-c', '3', '-i', '0.2', '-W', '1', address],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=5, env={**os.environ, 'LC_ALL': 'C'}, check=False, text=True)
        return ping_average(result.stdout) if result.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def download(port, deadline):
    started = time.monotonic()
    connection = http.client.HTTPSConnection('127.0.0.1', port, timeout=probe._remaining_timeout(deadline), context=ssl.create_default_context())
    connection.set_tunnel(DOWNLOAD_HOST, 443)
    try:
        connection.request('GET', DOWNLOAD_PATH, headers={'Host': DOWNLOAD_HOST, 'Accept-Encoding': 'identity', 'User-Agent': 'sam-benchmark/1', 'Connection': 'close'})
        stream = connection.sock
        response = connection.getresponse()
        if response.status != 200 or response.getheader('Content-Length') != str(DOWNLOAD_BYTES) or response.getheader('Content-Encoding', 'identity') != 'identity':
            return None
        received = 0
        while received < DOWNLOAD_BYTES:
            stream.settimeout(probe._remaining_timeout(deadline))
            chunk = response.read(min(65536, DOWNLOAD_BYTES - received))
            if not chunk:
                return None
            received += len(chunk)
        elapsed = time.monotonic() - started
        return round(received / elapsed) if elapsed > 0 else None
    finally:
        connection.close()


def measure(node, timeout, descriptor):
    sample = {'rtt_ms': rtt(node['server']), 'response_ms': None, 'download_bps': None}
    def canary(port, deadline):
        started = time.monotonic()
        try:
            if probe._https_canary(port, deadline):
                sample['response_ms'] = round((time.monotonic() - started) * 1000)
        except (OSError, ValueError):
            pass
        try:
            sample['download_bps'] = download(port, deadline)
        except (OSError, ValueError, http.client.HTTPException):
            pass
        return True
    probe.probe_node(node, timeout, binary_descriptor=descriptor, canary=canary)
    return sample


def run(config_path, source):
    if not 1 <= len(source) <= 80 or not source.isprintable():
        raise ValueError('source must identify the observer in 1–80 printable characters')
    config = probe.load_config(config_path)
    descriptor = probe._open_verified_binary(probe.HYSTERIA_BINARY, probe.HYSTERIA_SHA256)
    try:
        for node in config['nodes']:
            sample = measure(node, min(30, config['timeout_seconds']), descriptor)
            timestamp = int(time.time())
            with closing(control.db_connect(config['db'])) as db, db:
                db.execute('INSERT OR REPLACE INTO node_benchmarks VALUES (?, ?, ?, ?, ?, ?)',
                           (node['id'], timestamp, sample['rtt_ms'], sample['response_ms'], sample['download_bps'], source))
                db.execute('DELETE FROM node_benchmarks WHERE sampled_at < ?', (timestamp - 2 * 86400,))
            print(node['id'], sample, flush=True)
    finally:
        os.close(descriptor)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=probe.DEFAULT_CONFIG)
    parser.add_argument('--source', required=True, help='Public observer location/network, e.g. US control server (Evoxt)')
    args = parser.parse_args()
    run(args.config, args.source)
