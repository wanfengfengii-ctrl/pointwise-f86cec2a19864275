import argparse
from contextlib import closing
from dataclasses import asdict
from http.server import ThreadingHTTPServer

import cut.clamp as clamp
from cut.handoff import get_handoff, return_piece
from cut.intake import accept_cut, get_intake
from cut.store import cut_transaction, find_intake_by_request, find_intake_by_responsibility, open_cut_store
from workshop_http import BusinessError, JsonHandler, fields, identifier, peer_address, request_json, server_url


class CutRequestHandler(JsonHandler):
    def _accept(self, value):
        fields(value, ('request_id', 'set_id', 'piece_id'))
        request_id = identifier(value['request_id'], 'request_id')
        set_id = identifier(value['set_id'], 'set_id')
        piece_id = identifier(value['piece_id'], 'piece_id')
        with closing(open_cut_store(self.server.db_path)) as db:
            known = (find_intake_by_request(db, request_id)
                     or find_intake_by_responsibility(db, set_id, piece_id))
            descriptor = None
            if not known:
                status, offered = request_json(self.server.peer, 'GET', f'/duties/{set_id}/{piece_id}')
                if status == 200:
                    descriptor = offered
                elif status != 404:
                    raise BusinessError(503, 'duty_source_unavailable')
            with cut_transaction(db):
                receipt, created = accept_cut(db, request_id, set_id, piece_id, descriptor)
        return (201 if created else 200), asdict(receipt)

    def _clamp_route(self, db, method, path, body):
        if len(path) == 2 and path[0] == 'clamp-transfers':
            transfer_id = identifier(path[1], 'transfer_id')
            if method == 'GET':
                return 200, clamp.transport_view(db, transfer_id)
            raise BusinessError(404, 'unknown_route')
        if len(path) == 3 and path[0] == 'clamp-transfers':
            transfer_id = identifier(path[1], 'transfer_id')
            entry = path[2]
            if method != 'POST':
                raise BusinessError(404, 'unknown_route')
            if entry == 'close':
                return clamp.transport_close(db, transfer_id, body, self.server.peer)
            if entry == 'authorize':
                return clamp.transport_authorize(db, transfer_id, body, self.server.peer)
            if entry == 'open':
                return clamp.transport_open(db, transfer_id, body)
        return None

    def route(self, method, path, query, body):
        if query:
            raise BusinessError(400, 'invalid_query')
        if method == 'POST' and path == ('cuts', 'accept'):
            return self._accept(body)
        with closing(open_cut_store(self.server.db_path)) as db:
            if path and path[0] == 'clamp-transfers':
                result = self._clamp_route(db, method, path, body)
                if result is not None:
                    return result
                raise BusinessError(404, 'unknown_route')
            if method == 'POST' and path == ('cuts', 'return'):
                with cut_transaction(db):
                    receipt, created = return_piece(db, body)
                return (201 if created else 200), asdict(receipt)
            if method == 'GET' and len(path) == 2 and path[0] == 'intakes':
                return 200, asdict(get_intake(db, identifier(path[1], 'request_id')))
            if method == 'GET' and len(path) == 3 and path[0] == 'handoffs':
                return 200, asdict(get_handoff(db, identifier(path[1], 'set_id'), identifier(path[2], 'piece_id')))
        raise BusinessError(404, 'unknown_route')


def build_cut_server(db_path, workshop_url=None, port=0):
    if workshop_url is not None:
        peer_address(workshop_url)
    with closing(open_cut_store(db_path, initialize=True)):
        pass
    server = ThreadingHTTPServer(('127.0.0.1', port), CutRequestHandler)
    server.db_path = db_path
    server.peer = workshop_url
    return server


def main():
    parser = argparse.ArgumentParser(description='桥西工坊制作台')
    parser.add_argument('--db', required=True)
    parser.add_argument('--workshop-url', required=True)
    parser.add_argument('--port', type=int, default=8061)
    args = parser.parse_args()
    with build_cut_server(args.db, args.workshop_url, args.port) as server:
        print(server_url(server), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
