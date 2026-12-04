import json
from dataclasses import asdict

from assembly.release import ReleaseReceipt, get_saved_release_request, pending_release
from workshop_http import BusinessError


def deserialize_release(value):
    return ReleaseReceipt(**json.loads(value))


def get_release(db, request_id):
    row = get_saved_release_request(db, request_id)
    if row is None:
        raise BusinessError(404, 'unknown_release_request', request_id=request_id)
    set_id, state, payload = row
    if state == 'signed':
        # The stored snapshot already carries the full signed receipt,
        # including the optional clamp_transfer evidence block.
        return json.loads(payload)
    return pending_release(db, request_id, set_id)
