"""One gateway feeds each C2 instance: the same choice on every gateway, takeover when the feeder's token goes, feeding when in doubt."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] ))

from protocols.vendors.random import feed_lease as fl  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def lease(name, clock, enabled=True):
    one = fl.FeedLease(None, "xx/org/" + name, "abc123", name, now=clock, log=lambda *a, **k: None)
    one._enabled, one._started = enabled, clock()
    return one


def test_the_same_c2_has_the_same_id_on_every_gateway(monkeypatch):
    monkeypatch.delenv("TAK_FEED_ID", raising=False)
    assert fl.target_id("tak", [("TAK.example.org", 8089), ("10.0.0.5", 8089)]) == fl.target_id("tak", [("10.0.0.5", 8089), ("tak.example.org", 8089)])
    assert fl.target_id("tak", [("tak-a", 8089)]) != fl.target_id("tak", [("tak-b", 8089)])
    monkeypatch.setenv("TAK_FEED_ID", "tak-vilnius")
    assert fl.target_id("tak", [("anything", 1)]) == "tak-vilnius"


def test_both_gateways_agree_on_one_feeder_and_the_other_takes_over(monkeypatch):
    monkeypatch.delenv("C2_FEED_PRIORITY", raising=False)
    monkeypatch.setenv("EFDI_LEASE_MEMBERS", "gw-a,gw-b")
    clock = Clock()
    a, b = lease("gw-a", clock), lease("gw-b", clock)
    for one in (a, b):                                  # each sees the other's token
        one.on_token("xx/org/_lease/c2-feeder/abc123/" + a.me, True)
        one.on_token("xx/org/_lease/c2-feeder/abc123/" + b.me, True)
    assert not a.holding() and not b.holding()          # still listening
    clock.t = fl.SETTLE_S + 1
    assert a.holding() and not b.holding()
    b.on_token("xx/org/_lease/c2-feeder/abc123/" + a.me, False)      # gw-a is gone
    assert b.holding()
    b.on_token("xx/org/_lease/c2-feeder/abc123/" + a.me, True)       # and back: it feeds again, gw-b stands by
    assert not b.holding()


def test_priority_decides_before_the_name(monkeypatch):
    monkeypatch.setenv("C2_FEED_PRIORITY", "10")
    near = fl.candidate("gw-z")
    monkeypatch.setenv("C2_FEED_PRIORITY", "100")
    far = fl.candidate("gw-a")
    assert fl.holder({near, far}) == near and fl.holder(set()) is None


def test_a_gateway_alone_or_without_a_lease_feeds():
    clock = Clock()
    alone = lease("gw-a", clock)
    clock.t = fl.SETTLE_S + 1
    assert alone.holding()                              # a cut between sites looks the same: each one feeds
    assert lease("gw-b", clock, enabled=False).holding()


def test_the_sender_queues_nothing_while_another_gateway_feeds():
    from protocols.vendors.random.tak_transport import TcpSender
    sender = TcpSender([("127.0.0.1", 9)])
    try:
        sender.gate = lambda: False
        sender.send("<event/>")
        assert sender._q.qsize() == 0
        sender.gate = lambda: True
        sender.send("<event/>")
        assert sender._q.qsize() <= 1                   # queued (the writer thread may already have taken it)
    finally:
        sender._stop.set()


def test_a_standing_by_gateway_answers_an_empty_but_valid_nvg_document():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "control"))
    from defusedxml import ElementTree as SafeET
    from layers.vendors.sitaware.sitaware_layer import NVGFeedCache
    root = SafeET.fromstring(NVGFeedCache.empty_document())
    assert root.tag.endswith("}nvg") and len(root) == 0 and root.get("version")


def test_the_nffi_feed_keeps_its_table_but_sends_nothing_while_standing_by():
    from layers.vendors.sitaware.nffi_layer import NffiFeed

    class Client:
        def __init__(self):
            self.sent = []

        def sendall(self, data):
            self.sent.append(data)

    feed = NffiFeed(builder=lambda track, now: b"msg-" + track["uid"].encode())
    feed.gate = lambda: False
    client = Client()
    feed.add_client(client)
    feed.update({"uid": "a"})
    assert client.sent == [] and feed.messages() == [b"msg-a"]
    feed.gate = lambda: True
    feed.refresh()                                       # the takeover: the whole table goes out
    assert client.sent == [b"msg-a"]


def test_two_gateways_that_dial_one_tak_server_by_different_addresses_end_up_on_one_lease(monkeypatch):
    monkeypatch.delenv("TAK_FEED_ID", raising=False)
    clock = Clock()

    class Sender:
        peer_fingerprint = None

    leases, senders = [], []
    for name, address in (("gw-a", "192.0.2.41"), ("gw-b", "198.51.100.2")):
        one = fl.FeedLease(None, "xx/org/" + name, fl.target_id("tak", [(address, 8089)]), name, now=clock, log=lambda *a, **k: None)
        one._started = clock()
        leases.append(one)
        senders.append(Sender())
    gates = [fl.gate_for_sender(lease, sender, "tak") for lease, sender in zip(leases, senders)]
    assert leases[0].target != leases[1].target                        # by address they look like two servers
    for sender in senders:
        sender.peer_fingerprint = "ab" * 32                            # the same certificate seen from both sites
    for gate in gates:
        gate()
    assert leases[0].target == leases[1].target == "tak-" + "ab" * 10
    assert leases[0].key.endswith("/tak-" + "ab" * 10 + "/" + leases[0].me)


def test_a_fixed_feed_id_is_never_replaced_by_the_certificate(monkeypatch):
    monkeypatch.setenv("TAK_FEED_ID", "tak-vilnius")

    class Sender:
        peer_fingerprint = "cd" * 32

    lease = fl.FeedLease(None, "r/gw", fl.target_id("tak", [("x", 1)]), "gw", log=lambda *a, **k: None)
    fl.gate_for_sender(lease, Sender(), "tak")()
    assert lease.target == "tak-vilnius"


def test_a_token_from_a_gateway_that_is_not_a_member_is_ignored(monkeypatch):
    monkeypatch.setenv("EFDI_LEASE_MEMBERS", "gw-a,gw-b")
    clock = Clock()
    a = lease("gw-a", clock)
    a.on_token("xx/org/_lease/c2-feeder/t/0000-intruder", True)     # anything that may declare liveliness under the prefix
    clock.t += 10
    assert a.holding()


def test_without_a_member_list_no_other_token_counts(monkeypatch):
    monkeypatch.delenv("EFDI_LEASE_MEMBERS", raising=False)
    monkeypatch.setenv("EFDI_GATEWAY_SYNC_PATH", "/nonexistent/gateway-sync.json")
    monkeypatch.setenv("POD_STATE_DIR", "/nonexistent")
    clock = Clock()
    a = lease("gw-a", clock)
    a.on_token("xx/org/_lease/c2-feeder/t/0000-gw-b", True)
    clock.t += 10
    assert a.holding()                                               # fails open: feeds like a gateway that cannot see the others
