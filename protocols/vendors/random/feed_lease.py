"""One gateway at a time feeds each C2 instance; the others stand by with the full picture and take over when it goes.

Every gateway that could feed a C2 instance (one TAK Server, say) announces itself with a Zenoh liveliness token
`<prefix>/_lease/c2-feeder/<target id>/<priority>-<gateway name>` and watches the same key of every other gateway. The prefix is the parent of
the gateway's root (`xx/org` for `xx/org/gateway4`), so the token is outside every gateway's own root: a gateway refuses writes into its own
root from upstream (`pod-upstream-no-own-write`), and the swarm routers deny `**/_meta/**`; `<prefix>/_lease/**` is the one key both allow. The feeder is the lowest
`<priority>-<name>` alive: the same answer on every gateway, with nothing to configure and no gateway marked as the main one. A token disappears
when its gateway's service, router or link is gone, so the next one starts sending within the router's lease time.

Each C2 instance has its own lease, so with two gateways and two TAK Servers each normally feeds its nearer one (C2_FEED_PRIORITY, lower wins,
default 100) and one gateway feeds both when the other is lost.

Which C2 instance is which: two gateways at different sites often reach one TAK Server by different addresses, so the address is only the first
guess. As soon as a gateway has a TLS connection it re-keys the lease on the server's certificate fingerprint (`gate_for_sender`), which is the
same from everywhere. A gateway therefore feeds for a few seconds after its first connect before it learns who else is there (same uid, so TAK
only updates). Plain TCP has no such identity: there the id is the address, or `<KIND>_FEED_ID`.

Fail open, on purpose: if the lease cannot be set up, or the gateways cannot see each other (a cut between sites), each one feeds. A C2 fed twice
shows the same markers (same uid) and is still right; a C2 nobody feeds is blind. For the first SETTLE_S seconds a gateway only listens, so a
restart does not send before it knows who else is there.

The same lease decides which gateway translates a source (kind `translate`, `Leases`): two gateways that both receive one edge router or one peer
would otherwise each re-key it under their own root, and every subscriber of the prefix would see it twice. The gateway that does not hold the
lease stays subscribed (warm) and only skips the put, so it takes over within the router's lease time plus SETTLE_S.
"""
from __future__ import annotations

import hashlib
import os
import re
import threading
import time

SETTLE_S = float(os.environ.get("C2_FEED_SETTLE_S", "5"))


def target_id(kind: str, hosts: list) -> str:
    """The same id on every gateway for the same C2 instance: its kind and addresses (order does not matter). Gateways that reach one C2 by
    different addresses must be given the same id by hand (`<KIND>_FEED_ID`)."""
    override = os.environ.get("{}_FEED_ID".format(kind.upper()), "").strip()
    if re.fullmatch(r"[A-Za-z0-9._-]{1,64}", override):
        return override
    text = kind + ":" + ",".join(sorted("{}:{}".format(str(h).lower(), p) for h, p in hosts))
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def candidate(name: str, priority: int | None = None) -> str:
    if priority is None:
        try:
            priority = int(os.environ.get("C2_FEED_PRIORITY", "100"))
        except ValueError:
            priority = 100
    return "{:04d}-{}".format(max(0, min(9999, priority)), re.sub(r"[^A-Za-z0-9._-]", "-", name)[:64] or "gateway")


def holder(candidates) -> str | None:
    """The feeder among the candidates alive: the lowest `<priority>-<name>`."""
    return min(candidates) if candidates else None


def lease_prefix(root: str) -> str:
    """Where the tokens live: the parent of the gateway's root (`xx/org/gateway4` -> `xx/org`), shared by the gateways of one prefix."""
    root = root.strip("/")
    return root.rsplit("/", 1)[0] if "/" in root else root


def safe_target(target: str) -> str:
    """A source root such as `lt/sp/sp-rutc50-edge` as one key chunk."""
    return re.sub(r"[^A-Za-z0-9._-]", "-", target.strip("/"))[:120] or "none"


class FeedLease:
    def __init__(self, session, root: str, target: str, name: str, now=time.monotonic, log=print, kind: str = "c2-feeder") -> None:
        self.me = candidate(name)
        self.root, self.target, self.kind = root.strip("/"), target, kind
        self.key, self.watch = self._keys(target)
        self._session, self._now, self._log = session, now, log
        self._alive: set[str] = set()
        self._lock = threading.Lock()
        self._started = None
        self._enabled = False
        self._was = None
        self._handles = []

    def start(self) -> "FeedLease":
        try:
            import zenoh
            live = self._session.liveliness()
            self._handles.append(live.declare_token(self.key))
            self._handles.append(live.declare_subscriber(self.watch, lambda sample: self.on_token(str(sample.key_expr), sample.kind == zenoh.SampleKind.PUT), history=True))
            self._enabled = True
            self._log("feed lease: {} (watching {})".format(self.key, self.watch), flush=True)
        except Exception as exc:  # noqa: BLE001 - no lease means this gateway feeds, as before
            self._log("feed lease not available, feeding regardless: {}: {}".format(type(exc).__name__, exc), flush=True)
        self._started = self._now()
        return self

    def retarget(self, target: str) -> None:
        """The C2 instance turned out to have a better identity (its certificate): drop the old token and watch, and listen first again."""
        if target == self.target:
            return
        for handle in self._handles:
            try:
                handle.undeclare()
            except Exception:  # noqa: BLE001 - an old handle that will not go must not stop the new lease
                pass
        self._handles = []
        with self._lock:
            self._alive.clear()
        self.target = target
        self.key, self.watch = self._keys(target)
        self._was = None
        if self._enabled:
            self._enabled = False
            self.start()
        else:
            self._started = self._now()

    def _keys(self, target: str) -> tuple[str, str]:
        base = "{}/_lease/{}/{}".format(lease_prefix(self.root), self.kind, target)
        return "{}/{}".format(base, self.me), base + "/*"

    def on_token(self, key: str, alive: bool) -> None:
        name = key.rsplit("/", 1)[-1]
        with self._lock:
            (self._alive.add if alive else self._alive.discard)(name)

    def holding(self) -> bool:
        """True when this gateway is the one that feeds now."""
        if not self._enabled:
            return True
        with self._lock:
            mine = holder(self._alive | {self.me}) == self.me
            first = holder(self._alive - {self.me})
        if mine and self._started is not None and self._now() - self._started < SETTLE_S:
            mine = False                                   # still listening for who else is there
        if mine != self._was:
            self._was = mine
            self._log("{} lease {}: {}".format(self.kind, self.key.rsplit("/", 2)[-2], "this gateway holds it" if mine else "standing by, {} holds it".format(first or "nobody yet")), flush=True)
        return mine


class Leases:
    """One lease per source, made on first use (a relay peer or an edge root appears at run time): `holding(target)` says whether this gateway
    re-keys that source now. A new source is held back for SETTLE_S while this gateway listens for the others (fail open after that)."""

    def __init__(self, session, root: str, kind: str = "translate", name: str | None = None, log=print) -> None:
        self.session, self.root, self.kind, self.log = session, root.strip("/"), kind, log
        self.name = name or self.root.rsplit("/", 1)[-1]
        self._leases: dict[str, FeedLease] = {}
        self._lock = threading.Lock()

    def holding(self, target: str) -> bool:
        target = safe_target(target)
        with self._lock:
            lease = self._leases.get(target)
            if lease is None:
                lease = self._leases[target] = FeedLease(self.session, self.root, target, self.name, log=self.log, kind=self.kind).start()
        return lease.holding()


def gate_for_sender(lease: FeedLease, sender, kind: str):
    """The gate for a sender that connects out over TLS: once the peer's certificate is known the lease is keyed on it, not on the address."""
    fixed = bool(os.environ.get("{}_FEED_ID".format(kind.upper()), "").strip())

    def gate() -> bool:
        fingerprint = getattr(sender, "peer_fingerprint", None)
        if fingerprint and not fixed:
            lease.retarget("{}-{}".format(kind, fingerprint[:20]))
        return lease.holding()
    return gate
