"""The privacy rules: this computer only, no cloud AI, nothing personal in logs. All data made up."""

import json
import logging
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import openpyxl
import pytest
import uvicorn

from app import database, storage
from app.ai import client
from app.main import app
from fakes import hdfc_pdf, locked, text_pdf

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = 'made-up-Secret77'
ROWS = [
    ('01/09/26', 'UPI-ZEBRA TOYS-GIFT', '0000600000000001', '4,321.75', '', '55,678.25'),
    ('02/09/26', 'NEFT CR-QUOKKA-SALARY', '0000000000000002', '', '9,876.50', '65,554.75'),
]


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(database, 'DB_PATH', tmp_path / 'test.db')
    monkeypatch.setattr(database, '_sample_on', False)
    monkeypatch.setattr(client, 'ENV_PATH', tmp_path / '.env')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    running = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_config=None))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    while not running.started:
        time.sleep(0.02)
    yield f'http://127.0.0.1:{port}'
    running.should_exit = True
    thread.join(5)


def call(url, method='GET', body=None, **headers):
    request = urllib.request.Request(url, data=body, method=method, headers={k.replace('_', '-'): v for k, v in headers.items()})
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:
            return reply.status, reply.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def upload(url, content, password=None):
    parts = [b'--X\r\nContent-Disposition: form-data; name="file"; filename="zebra-september.pdf"\r\n\r\n' + content + b'\r\n']
    if password:
        parts.append(b'--X\r\nContent-Disposition: form-data; name="password"\r\n\r\n' + password.encode() + b'\r\n')
    status, text = call(f'{url}/upload-stream', 'POST', b''.join(parts) + b'--X--\r\n', Content_Type='multipart/form-data; boundary=X')
    return json.loads(text.strip().split('\n\n')[-1].removeprefix('data: '))


def test_other_websites_are_refused(server):
    assert call(f'{server}/transactions')[0] == 200
    assert call(f'{server}/transactions', Origin='http://localhost:5175')[0] == 200
    assert call(f'{server}/transactions', Host='rebound.example')[0] == 403
    assert call(f'{server}/transactions', 'DELETE', Origin='https://evil.example')[0] == 403
    assert call(f'{server}/sample/clear', 'POST', Origin='null')[0] == 403


def test_no_pages_that_load_from_a_cdn(server):
    assert [call(f'{server}/{page}')[0] for page in ('docs', 'redoc', 'openapi.json')] == [404] * 3


def test_password_and_statement_stay_out_of_logs_and_disk(server, caplog):
    caplog.set_level(logging.DEBUG)
    file = locked(hdfc_pdf(ROWS), PASSWORD)
    asked = upload(server, file)
    assert asked['needs_password'] and 'password-protected' in asked['error']
    wrong = upload(server, file, password='wrong-' + PASSWORD)
    assert wrong['needs_password'] and PASSWORD not in json.dumps(wrong)
    done = upload(server, file, password=PASSWORD)
    assert done['saved'] == 2 and done['balance']['status'] == 'ok' and PASSWORD not in json.dumps(done)

    # Change a category too: that path used to log the payee
    row = json.loads(call(f'{server}/transactions')[1])[0]
    call(f"{server}/transactions/{row['id']}", 'PATCH', b'{"category": "Shopping"}', Content_Type='application/json')

    assert caplog.records
    for secret in (PASSWORD, 'zebra', 'quokka', '4321', '4,321', '9876', '9,876', '600000000001'):
        assert secret.lower() not in caplog.text.lower(), secret
    assert not list(storage.INCOMING_DIR.iterdir())
    for path in storage.DATA_DIR.rglob('*'):
        assert path.is_dir() or PASSWORD.encode() not in path.read_bytes()


# ---------- AI ----------

def test_ai_is_off_by_default_and_old_cloud_settings_are_ignored(tmp_path, monkeypatch):
    env = tmp_path / '.env'
    monkeypatch.setattr(client, 'ENV_PATH', env)
    assert not client.is_configured()
    env.write_text('AI_PROVIDER=openai\nOPENAI_API_KEY=made-up\nDEEPSEEK_API_KEY=made-up\n')
    assert not client.is_configured()


@pytest.mark.parametrize('url', [
    'https://api.example.com', 'http://192.168.1.5:11434', 'http://localhost.evil.example:11434',
    'http://localhost@evil.example', 'http://user@localhost:11434', 'http://0.0.0.0:11434', 'ftp://localhost',
])
def test_only_this_computer(url):
    with pytest.raises(client.AIError, match='must be on this computer'):
        client.ollama_models(url)


@pytest.fixture
def fake_ollama():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            self.reply({'models': [{'name': 'llama3.1:latest'}, {'name': 'big:120b-cloud'}, {'name': 'other', 'remote_host': 'https://ollama.com'}]})

        def do_POST(self):
            seen.append(self.path)
            self.rfile.read(int(self.headers['Content-Length']))
            self.reply({'message': {'content': '{"ok": true}'}})

        def reply(self, data):
            if self.server.redirect:
                self.send_response(302)
                self.send_header('Location', 'http://127.0.0.1:9/elsewhere')
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def log_message(self, *args):
            pass

    httpd = HTTPServer(('127.0.0.1', 0), Handler)
    httpd.redirect, httpd.seen = False, seen
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def _config(httpd, model):
    return client.get_config({'model': model, 'base_url': f'http://127.0.0.1:{httpd.server_port}'}, provider='ollama')


def test_local_model_works_without_the_proxy(fake_ollama, monkeypatch):
    import asyncio
    monkeypatch.setenv('HTTP_PROXY', 'http://127.0.0.1:9')
    assert asyncio.run(client.test_connection(_config(fake_ollama, 'llama3.1')))['ok']


@pytest.mark.parametrize('model', ['big:120b-cloud', 'other'])
def test_cloud_models_get_nothing(fake_ollama, model):
    import asyncio
    with pytest.raises(client.AIError):
        asyncio.run(client.test_connection(_config(fake_ollama, model)))
    assert '/api/chat' not in fake_ollama.seen


def test_redirects_are_not_followed(fake_ollama):
    fake_ollama.redirect = True
    with pytest.raises(client.AIError):
        client.ollama_models(_config(fake_ollama, 'x')['base_url'])


# ---------- tools/mask_layout.py ----------

def _mask(path, *options):
    run = subprocess.run([sys.executable, str(ROOT / 'tools' / 'mask_layout.py'), str(path), *options],
                         capture_output=True, text=True, encoding='utf-8')
    assert run.returncode == 0, run.stderr
    return run.stdout


# Coordinates, counts and the script's own words are not masked text, so check the values themselves
SECRETS = ['zebra', 'toys', 'gift', 'quokka', 'salary', '4,321', '9,876', '55,678', '600000000001', '50100000001234', '01/09/26']


@pytest.mark.parametrize('kind', ['pdf', 'xlsx', 'csv'])
def test_masked_layout_shows_nothing_real(tmp_path, kind):
    path = tmp_path / f'zebra.{kind}'
    header = ['Date', 'Narration', 'Chq./Ref.No.', 'Value Dt', 'Withdrawal Amt.', 'Deposit Amt.', 'Closing Balance']
    table = [['MR ZEBRA QUOKKA', '14 Toys Street'], header] + [[r[0], r[1], r[2], r[0], *r[3:]] for r in ROWS]
    table.append(['Opening Balance', '55,678.25 Cr', '3 Sep 2026'])
    if kind == 'pdf':
        path.write_bytes(hdfc_pdf(ROWS))
    elif kind == 'xlsx':
        book = openpyxl.Workbook()
        book.active.title = 'Zebra'
        for r in table:
            book.active.append(r)
        book.save(path)
    else:
        path.write_text('\n'.join(';'.join(r) for r in table), encoding='utf-8')

    out = _mask(path)
    for secret in SECRETS:
        assert secret not in out.lower(), secret
    assert 'Narration' in out and '99/99/99' in out and re.search(r'9,999\.99', out)
    assert 'xxx-xxxxx xxxx' in out and 'UPI' not in out
    assert 'UPI-xxxxx xxxx' in _mask(path, '--codes')
    if kind != 'pdf':
        assert 'Opening Balance' in out and '99,999.99 Cr' in out and '9 Mon 9999' in out


def test_masked_gpay_layout_shows_only_googles_wording(tmp_path):
    path = tmp_path / 'gpay.pdf'
    path.write_bytes(text_pdf([
        'Transaction statement',
        'quokka@example.com 9876543210',
        [(37, 'Date & time'), (135, 'Transaction details'), (536, 'Amount')],
        [(37, '01 Aug, 2026'), (135, 'Paid to Zebra Toys'), (536, '₹4,321.75')],
        [(37, '10:53 AM'), (135, 'UPI Transaction ID: 600000000001')],
        [(135, 'Paid by Marsupial Bank 5678')],
    ], broken_widths=True))
    out = _mask(path, '--gpay')
    for secret in ('quokka', 'example', 'zebra', 'toys', 'marsupial', '9876543210', '4,321', '600000000001', '5678', 'aug', '10:53'):
        assert secret not in out.lower(), secret
    assert "'UPI Transaction ID:': yes" in out
    assert 'Recognised as Google Pay: yes' in out and 'Payments read: 1. Not read: 0.' in out
    assert 'MMM,' in out
    assert 'x:word' in out and ':UPI ' in out and '9,999.99' in out


def test_masked_layouts_of_other_banks(tmp_path):
    """Made-up files with the kinds of headings SBI and Axis use"""
    sbi = tmp_path / 'sbi.xls'  # tab-separated text with an Excel name
    sbi.write_text('\n'.join([
        'Account Name\t:Mrs QUOKKA ZEBRA', 'Account Number\t:_00000098765432101', '',
        'Txn Date\tValue Date\tDescription\tRef No./Cheque No.\t Debit\tCredit\tBalance',
        '1 Sep 2026\t1 Sep 2026\tTO TRANSFER-UPI/DR/600000000001/MARSUPIAL--\tTRANSFER TO 1234\t4,321.75\t \t55,678.25',
    ]), encoding='utf-8')
    axis = tmp_path / 'axis.csv'
    axis.write_text('\n'.join([
        'Name :- QUOKKA ZEBRA', 'Tran Date,CHQNO,PARTICULARS,DR,CR,BAL,SOL',
        '01-09-2026,-,UPI/P2M/600000000001/MARSUPIAL/PAY,4321.75, ,55678.25,987',
    ]), encoding='utf-8')
    for path, heading in ((sbi, 'Txn Date | Value Date | Description'), (axis, 'Tran Date | CHQNO | PARTICULARS | DR | CR | BAL | SOL')):
        out = _mask(path, '--codes')
        assert heading in out and 'Headings: row' in out
        for secret in ('quokka', 'zebra', 'marsupial', '4321', '4,321', '98765', '600000000001', '1234', '987'):
            assert secret not in out.lower(), secret
    assert 'really a text file' in _mask(sbi)


def test_masking_tool_shows_the_page_with_the_transactions(tmp_path):
    cover, table = ['Welcome Zebra'], [[(20, 'Date'), (90, 'Description'), (300, 'Debit'), (400, 'Balance')]]
    path = tmp_path / 'pages.pdf'
    path.write_bytes(text_pdf(cover, cover, table, cover))
    assert '--- page 3' in _mask(path) and 'HEADINGS' in _mask(path)
    only = _mask(path, '--pages', '3')
    assert '--- page 3' in only and '--- page 1' not in only
    path.write_bytes(text_pdf(cover, cover, cover, table, *[cover] * 8))
    assert '--- page 4' in _mask(path) and 'HEADINGS' in _mask(path)
