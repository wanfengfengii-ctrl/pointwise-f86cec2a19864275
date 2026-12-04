import json
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import TemporaryDirectory
from threading import Lock

from demo import WorkshopSession
from workshop_http import request_json


class RelayHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        self._relay('GET')

    def do_POST(self):
        self._relay('POST')

    def _relay(self, method):
        body = None
        mode = None
        if method == 'POST':
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            if self.path == '/cuts/accept':
                with self.server.lock:
                    mode = self.server.failures.pop(body.get('piece_id'), None)
        if mode == 'before':
            self.close_connection = True
            return
        status, reply = request_json(self.server.upstream, method, self.path, body)
        if mode == 'after' and status in (200, 201):
            self.close_connection = True
            return
        data = json.dumps(reply).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def build_relay(upstream):
    server = ThreadingHTTPServer(('127.0.0.1', 0), RelayHandler)
    server.upstream = upstream
    server.lock = Lock()
    server.failures = {}
    return server


class WorkshopTestCase(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix='workshop-tests-')
        self.addCleanup(directory.cleanup)
        self.shop = WorkshopSession(directory.name, build_relay)
        self.shop.start()
        self.addCleanup(self.shop.stop)

    def drop_accept(self, piece_id, mode):
        with self.shop.relay.lock:
            self.shop.relay.failures[piece_id] = mode

    def release_message(self, request_id='Q'):
        return {'request_id': request_id, 'set_id': 'rehearsal'}

    def ready_original(self):
        self.shop.prepare()
        return self.shop.pass_piece(self.shop.accept('R'), 'trial-R')
