import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import TemporaryDirectory
from threading import Barrier, Event

from assembly.service import build_workshop_server
from cut.service import build_cut_server
from demo import WorkshopSession, serve
from workshop_http import PeerUnavailable, request_json, server_url


class Relay(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        self.forward("GET")

    def do_POST(self):
        self.forward("POST")

    def forward(self, method):
        gate = self.server
        if gate.blocked.is_set():
            self.close_connection = True
            return
        body = None
        if method == "POST":
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        try:
            code, value = request_json(gate.upstream, method, self.path, body)
        except PeerUnavailable:
            self.close_connection = True
            return
        if gate.drop_reply == (method, self.path) and code in (200, 201):
            gate.dropped.set()
            self.close_connection = True
            return
        data = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True


def relay(upstream, drop_reply=None):
    gate = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    gate.upstream = upstream
    gate.blocked = Event()
    gate.dropped = Event()
    gate.drop_reply = drop_reply
    return gate


class Lab(WorkshopSession):
    def __init__(self, directory, port=0):
        super().__init__(directory)
        self.port = port

    def start(self):
        if self.stack is not None:
            raise RuntimeError("already running")
        with ExitStack() as stack:
            workshop = build_workshop_server(self.fit_db, port=self.port)
            stack.callback(workshop.server_close)
            self.fit_url = server_url(workshop)
            to_workshop = stack.enter_context(serve(relay(self.fit_url)))
            cut = stack.enter_context(serve(build_cut_server(self.cut_db, server_url(to_workshop))))
            self.cut_url = server_url(cut)
            to_cut = stack.enter_context(serve(relay(self.cut_url)))
            workshop.peer = server_url(to_cut)
            stack.enter_context(serve(workshop))
            self.gates = (to_workshop, to_cut)
            self.stack = stack.pop_all()

    def disconnect(self, enabled):
        for gate in self.gates:
            if enabled:
                gate.blocked.set()
            else:
                gate.blocked.clear()

    def url(self, side):
        return {"delivery": self.fit_url, "transport": self.cut_url}[side]

    def call(self, side, path, body=None, expected=(200,)):
        method = "GET" if body is None else "POST"
        status, value = request_json(self.url(side), method, path, body)
        assert status in expected, (side, path, expected, status, value)
        return status, value

    def lose_reply(self, side, path, body):
        with serve(relay(self.url(side), ("POST", path))) as gate:
            try:
                request_json(server_url(gate), "POST", path, body)
            except PeerUnavailable:
                assert gate.dropped.is_set(), (side, path, "no successful reply reached relay")
            else:
                raise AssertionError((side, path, "reply reached caller"))


def ready(lab):
    lab.prepare()
    trial = lab.pass_piece(lab.accept("R"), "trial-R")
    assert trial["outcome"] == "passed", trial
    return trial["observation"]["handoff"]["handoff_id"]


TRANSFER = "/clamp-transfers/C1"
RELEASE = {"request_id": "Q", "set_id": "rehearsal"}


def payload(request_id, handoff="handoff-cut-R"):
    return {"request_id": request_id, "handoff_id": handoff}


def register(lab):
    handoff = ready(lab)
    assert handoff == payload("C1")["handoff_id"]
    lab.call("delivery", "/clamp-transfers", {**payload("C1"), "set_id": "rehearsal", "trial_id": "trial-R"}, (201,))
    lab.call("transport", TRANSFER + "/close", payload("TC"), (201,))
    return lab.call("delivery", TRANSFER + "/close", payload("DC"), (201,))[1]


def smoke(lab):
    ready(lab)
    lab.disconnect(True)
    for gate, path in zip(lab.gates, ("/trials/trial-R", "/handoffs/rehearsal/R")):
        try:
            request_json(server_url(gate), "GET", path)
        except PeerUnavailable:
            continue
        raise AssertionError((path, "peer link should be down"))
    lab.disconnect(False)
    lab.lose_reply("delivery", "/releases", RELEASE)
    test_receipt = lab.fit("/releases/Q")
    assert test_receipt["first_receipt"] and test_receipt["joints"][0]["actual"] == [10, 0], test_receipt
    lab.restart()
    assert lab.fit("/releases", RELEASE) == test_receipt
    print(json.dumps(test_receipt, ensure_ascii=False))


def pending(lab):
    value = lab.fit("/releases", RELEASE, 202)
    assert value["state"] == "pending" and value["first_receipt"] is None, value
    assert lab.fit("/releases/Q")["first_receipt"] is None


def confirm_release(lab, delivery_close, transport_open):
    signed = lab.fit("/releases", RELEASE, 201)
    assert signed["joints"][0]["actual"] == [10, 0], signed
    proof = signed["clamp_transfer"]
    assert proof["transfer_id"] == "C1" and proof["transport_open"] == transport_open, proof
    assert proof["delivery_close"] == delivery_close, proof
    lab.restart()
    assert lab.fit("/releases/Q") == signed
    assert lab.fit("/releases", RELEASE) == signed
    print(json.dumps(proof, ensure_ascii=False))


def transport_first(lab):
    closed = register(lab)
    pending(lab)
    lab.lose_reply("transport", TRANSFER + "/authorize", payload("T"))
    lab.disconnect(True)
    lab.call("delivery", TRANSFER + "/authorize", payload("D"), (202, 409))
    lab.lose_reply("transport", TRANSFER + "/open", payload("T"))
    lab.restart()
    lab.disconnect(True)
    assert lab.fit(TRANSFER)["events"] == [closed]
    pending(lab)
    opened = lab.call("transport", TRANSFER + "/open", payload("T"), (200,))[1]
    lab.call("transport", TRANSFER + "/open", payload("T", "foreign"), (409,))
    assert [e["request_id"] for e in lab.cut(TRANSFER)["events"]] == ["TC", "T"]
    lab.disconnect(False)
    confirm_release(lab, closed, opened)
    lab.call("delivery", TRANSFER + "/authorize", payload("D"), (409,))


def delivery_first(lab):
    closed = register(lab)
    lab.call("delivery", TRANSFER + "/authorize", payload("D"), (201,))
    lab.disconnect(True)
    lab.lose_reply("delivery", TRANSFER + "/open", payload("D"))
    lab.restart()
    lab.disconnect(True)
    lab.call("transport", TRANSFER + "/authorize", payload("T"), (202,))
    assert [e["request_id"] for e in lab.cut(TRANSFER)["events"]] == ["TC"]
    opened = lab.call("delivery", TRANSFER + "/open", payload("D"), (200,))[1]
    reclosed = lab.call("delivery", TRANSFER + "/close", payload("DC2"), (201,))[1]
    assert lab.fit(TRANSFER)["events"] == [closed, opened, reclosed]
    lab.disconnect(False)
    lab.call("transport", TRANSFER + "/authorize", payload("T"), (201,))
    transported = lab.call("transport", TRANSFER + "/open", payload("T"), (201,))[1]
    confirm_release(lab, reclosed, transported)
    assert lab.call("delivery", TRANSFER + "/open", payload("D"), (200,))[1] == opened


def race(lab):
    register(lab)
    start = Barrier(2, timeout=4)

    def authorize(side, request_id):
        start.wait()
        return lab.call(side, TRANSFER + "/authorize", payload(request_id), (200, 201, 202, 409))[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        cut = pool.submit(authorize, "transport", "T")
        fit = pool.submit(authorize, "delivery", "D")
        statuses = [cut.result(), fit.result()]
    assert sum(code in (200, 201) for code in statuses) <= 1, statuses
    lab.disconnect(True)
    results = [lab.call(side, TRANSFER + "/open", payload(ticket), (201, 202, 409))[0]
               for side, ticket in (("transport", "T"), ("delivery", "D"))]
    assert sum(code == 201 for code in results) <= 1, (statuses, results)
    assert all(grant not in (200, 201) or opened == 201 for grant, opened in zip(statuses, results)), (statuses, results)
    print(json.dumps({"authorize": statuses, "open": results}))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("serve", "smoke", "exercise"))
    parser.add_argument("--host", choices=("127.0.0.1",), default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if args.mode == "serve":
        with TemporaryDirectory() as directory, Lab(directory, args.port) as lab:
            ready(lab)
            print(json.dumps({"workshop": lab.fit_url, "cut": lab.cut_url}), flush=True)
            try:
                Event().wait()
            except KeyboardInterrupt:
                return
    else:
        cases = (smoke,) if args.mode == "smoke" else (transport_first, delivery_first, race)
        for case in cases:
            with TemporaryDirectory() as directory, Lab(directory) as lab:
                case(lab)


if __name__ == "__main__":
    main()
