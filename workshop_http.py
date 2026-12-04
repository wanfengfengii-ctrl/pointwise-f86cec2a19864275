import hashlib
import http.client
import json
import re
import sqlite3
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, unquote, urlsplit


class BusinessError(Exception):
    def __init__(self, status, code, **details):
        super().__init__(code)
        self.status = status
        self.body = {'error': code, **details}


class PeerUnavailable(Exception):
    pass


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(json_text(value).encode('utf-8')).hexdigest()


def fields(value, required, optional=()):
    if not isinstance(value, dict):
        raise BusinessError(400, 'expected_object')
    missing = sorted(set(required) - value.keys())
    extra = sorted(value.keys() - set(required) - set(optional))
    if missing or extra:
        raise BusinessError(400, 'invalid_fields', missing=missing, extra=extra)
    return value


def identifier(value, field):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}', value):
        raise BusinessError(400, 'invalid_id', field=field)
    return value


def sequence(value, field, minimum=0):
    if not isinstance(value, list) or len(value) < minimum:
        raise BusinessError(400, 'invalid_list', field=field, minimum=minimum)
    return value


def unique_ids(value, field, minimum=0):
    result = [identifier(item, field) for item in sequence(value, field, minimum)]
    if len(result) != len(set(result)):
        raise BusinessError(400, 'duplicate_id', field=field)
    return result


def integer(value, field, minimum=None):
    if type(value) is not int or (minimum is not None and value < minimum):
        raise BusinessError(400, 'invalid_integer', field=field)
    return value


def peer_address(base):
    address = urlsplit(base)
    if (address.scheme != 'http' or address.hostname != '127.0.0.1' or not address.port
            or address.username or address.password or address.path not in ('', '/')
            or address.query or address.fragment):
        raise ValueError('peer must be an http://127.0.0.1:PORT address')
    return address


def _reject_constant(value):
    raise ValueError(value)


def request_json(base, method, path, body=None):
    address = peer_address(base)
    connection = http.client.HTTPConnection(address.hostname, address.port, timeout=4)
    payload = None if body is None else json_text(body).encode('utf-8')
    headers = {} if payload is None else {'Content-Type': 'application/json'}
    try:
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        value = json.loads(response.read(), parse_constant=_reject_constant)
        if not isinstance(value, dict):
            raise ValueError('expected peer object')
        return response.status, value
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise PeerUnavailable() from exc
    finally:
        connection.close()


def server_url(server):
    return f'http://127.0.0.1:{server.server_address[1]}'


class JsonHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._serve('GET')

    def do_POST(self):
        self._serve('POST')

    def log_message(self, format, *args):
        pass

    def _read_body(self):
        if self.headers.get_content_type() != 'application/json':
            raise BusinessError(415, 'expected_json')
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 1_048_576:
                raise ValueError('size')
            value = json.loads(self.rfile.read(size), parse_constant=_reject_constant)
            if not isinstance(value, dict):
                raise ValueError('object')
            return value
        except (ValueError, RecursionError) as exc:
            raise BusinessError(400, 'invalid_json') from exc

    def _serve(self, method):
        try:
            target = urlsplit(self.path)
            path = tuple(unquote(part) for part in target.path.strip('/').split('/'))
            query = parse_qs(target.query, keep_blank_values=True)
            body = self._read_body() if method == 'POST' else None
            status, value = self.route(method, path, query, body)
        except BusinessError as exc:
            status, value = exc.status, exc.body
        except PeerUnavailable:
            status, value = 503, {'error': 'peer_unavailable'}
        except sqlite3.Error:
            status, value = 503, {'error': 'storage_error'}
        data = json_text(value).encode('utf-8')
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
