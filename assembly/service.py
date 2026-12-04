import argparse
from contextlib import closing
from dataclasses import asdict
from http.server import ThreadingHTTPServer

import assembly.clamp as clamp
from assembly.release import sign_release
from assembly.retrieve import get_release
from bench.assignment import assign_fixture, get_fixture_use
from bench.calibration import record_calibration
from bench.compatibility import record_fixture
from bench.return_log import get_fixture_return
from fit.decisions import get_trial_decision, submit_trial
from fit.followup import ReplacementDuty, confirm_intake, dispatch_followup, get_replacement_duty
from fit.store import fit_transaction, load_piece_decision, open_fit_store, save_followup
from pattern.freeze import freeze_pattern
from pattern.join_rules import joint_anchor_keys
from pattern.pieces import get_piece_spec
from pattern.revisions import get_frozen_revision
from pattern.sets import get_set_configuration, initialize_set
from workshop_http import BusinessError, JsonHandler, fields, identifier, peer_address, request_json, server_url, unique_ids


class WorkshopRequestHandler(JsonHandler):
    def _initialize(self, db, value):
        config, created = initialize_set(db, value)
        if created:
            revision = get_frozen_revision(db, config.revision_id)
            for ordinal, slot in enumerate(config.roots):
                anchors = {hole: hole for hole in joint_anchor_keys(revision.joints, slot)}
                duty = ReplacementDuty(config.set_id, slot, revision.revision_id, slot, slot, None, None, anchors)
                save_followup(db, asdict(duty), ordinal)
        return (201 if created else 200), asdict(config)

    def _use(self, db, value):
        fields(value, ('trial_id', 'fixture_id', 'set_id', 'piece_id'))
        trial_id = identifier(value['trial_id'], 'trial_id')
        fixture_id = identifier(value['fixture_id'], 'fixture_id')
        set_id = identifier(value['set_id'], 'set_id')
        piece_id = identifier(value['piece_id'], 'piece_id')
        prior = get_fixture_use(db, trial_id)
        if prior is not None:
            duty = prior.handoff['duty']
            if (prior.fixture_id, duty['set_id'], duty['piece_id']) != (fixture_id, set_id, piece_id):
                raise BusinessError(409, 'fixture_use_conflict', trial_id=trial_id)
            return 200, asdict(prior)
        status, handoff = request_json(self.server.peer, 'GET', f'/handoffs/{set_id}/{piece_id}')
        if status == 404:
            raise BusinessError(404, 'piece_not_returned', set_id=set_id, piece_id=piece_id)
        if status != 200:
            raise BusinessError(503, 'handoff_source_unavailable')
        with fit_transaction(db):
            duty = get_replacement_duty(db, set_id, piece_id)
            revision = get_frozen_revision(db, duty.revision_id)
            piece = get_piece_spec(revision.pieces, duty.slot)
            if load_piece_decision(db, set_id, piece_id) is not None and get_fixture_use(db, trial_id) is None:
                raise BusinessError(409, 'piece_already_decided', piece_id=piece_id)
            confirm_intake(db, duty, handoff)
            use, created = assign_fixture(db, trial_id, fixture_id, handoff, piece)
        return (201 if created else 200), asdict(use)

    def _trial(self, db, body, query):
        delivery = query.get('delivery', ['auto'])
        if set(query) - {'delivery'} or delivery not in (['auto'], ['defer']):
            raise BusinessError(400, 'invalid_query')
        with fit_transaction(db):
            created = submit_trial(db, body)
        request_id = body['request_id']
        result = get_trial_decision(db, request_id)
        result['delivery'] = ([] if delivery == ['defer'] else
                              dispatch_followup(db, self.server.peer, request_id, 'auto'))
        return (201 if created else 200), result

    def _dispatch(self, db, trial_id, body):
        fields(body, ('delivery_id', 'piece_ids'))
        delivery_id = identifier(body['delivery_id'], 'delivery_id')
        piece_ids = unique_ids(body['piece_ids'], 'piece_ids', 1)
        return 200, {'request_id': trial_id, 'delivery': dispatch_followup(db, self.server.peer, trial_id,
                                                                        delivery_id, piece_ids)}

    def _get(self, db, path):
        name = path[0]
        if name == 'duties' and len(path) == 3:
            duty = get_replacement_duty(db, identifier(path[1], 'set_id'), identifier(path[2], 'piece_id'))
            revision = get_frozen_revision(db, duty.revision_id)
            spec = get_piece_spec(revision.pieces, duty.slot)
            return 200, {'duty': asdict(duty), 'spec': spec.payload()}
        if name == 'bench' and len(path) == 3 and path[1] == 'uses':
            trial_id = identifier(path[2], 'trial_id')
            use = get_fixture_use(db, trial_id)
            if use is None:
                raise BusinessError(404, 'unknown_fixture_use', trial_id=trial_id)
            return 200, {'use': asdict(use), 'return': get_fixture_return(db, trial_id)}
        if len(path) == 2:
            key = identifier(path[1], 'id')
            if name == 'patterns':
                return 200, get_frozen_revision(db, key).payload()
            if name == 'sets':
                return 200, asdict(get_set_configuration(db, key))
            if name == 'trials':
                return 200, get_trial_decision(db, key)
            if name == 'releases':
                return 200, get_release(db, key)
        raise BusinessError(404, 'unknown_route')

    def _release(self, db, value):
        return sign_release(db, value, self.server.peer)

    def _clamp_route(self, db, method, path, body):
        if path == ('clamp-transfers',):
            if method != 'POST':
                raise BusinessError(404, 'unknown_route')
            return clamp.register_transfer(db, body, self.server.peer)
        if len(path) == 2 and path[0] == 'clamp-transfers':
            transfer_id = identifier(path[1], 'transfer_id')
            if method == 'GET':
                return 200, clamp.delivery_view(db, transfer_id)
            raise BusinessError(404, 'unknown_route')
        if len(path) == 3 and path[0] == 'clamp-transfers':
            transfer_id = identifier(path[1], 'transfer_id')
            entry = path[2]
            if entry == 'grant':
                if method != 'POST':
                    raise BusinessError(404, 'unknown_route')
                return clamp.grant_endpoint(db, transfer_id, body)
            if method != 'POST':
                raise BusinessError(404, 'unknown_route')
            if entry == 'close':
                return clamp.delivery_close(db, transfer_id, body)
            if entry == 'authorize':
                return clamp.delivery_authorize(db, transfer_id, body, self.server.peer)
            if entry == 'open':
                return clamp.delivery_open(db, transfer_id, body, self.server.peer)
        return None

    def route(self, method, path, query, body):
        with closing(open_fit_store(self.server.db_path)) as db:
            if method == 'POST' and path == ('trials',):
                return self._trial(db, body, query)
            if query:
                raise BusinessError(400, 'invalid_query')
            if path and path[0] == 'clamp-transfers':
                result = self._clamp_route(db, method, path, body)
                if result is not None:
                    return result
                raise BusinessError(404, 'unknown_route')
            if method == 'GET':
                with fit_transaction(db):
                    return self._get(db, path)
            if path == ('releases',):
                return self._release(db, body)
            if path == ('bench', 'use'):
                return self._use(db, body)
            if len(path) == 3 and path[0] == 'trials' and path[2] == 'dispatch':
                return self._dispatch(db, identifier(path[1], 'request_id'), body)
            writes = {
                ('patterns', 'freeze'): freeze_pattern, ('sets', 'init'): self._initialize,
                ('bench', 'fixtures'): record_fixture, ('bench', 'calibrations'): record_calibration,
            }
            action = writes.get(path)
            if action is None:
                raise BusinessError(404, 'unknown_route')
            with fit_transaction(db):
                return action(db, body)


def build_workshop_server(db_path, cut_url=None, port=0):
    if cut_url is not None:
        peer_address(cut_url)
    with closing(open_fit_store(db_path, initialize=True)):
        pass
    server = ThreadingHTTPServer(('127.0.0.1', port), WorkshopRequestHandler)
    server.db_path = db_path
    server.peer = cut_url
    return server


def main():
    parser = argparse.ArgumentParser(description='桥西工坊试装与签交台')
    parser.add_argument('--db', required=True)
    parser.add_argument('--cut-url', required=True)
    parser.add_argument('--port', type=int, default=8060)
    args = parser.parse_args()
    with build_workshop_server(args.db, args.cut_url, args.port) as server:
        print(server_url(server), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
