#!/usr/bin/env python3
"""ffi_layer.py - TAK users as an FFI (APP-11 Edition D) force-tracking feed.

The same feed as nffi_layer.py (TAK users from tak_bridge.py, sent to a receiver this layer connects out to, or served on a port), but written as the APP-11(D) FriendlyForceInformation message instead of NFFI. SitaWare's manager has both
payloads (its servers take "Payload Message": NFFI or FFI), and FFI is the newer one: its UnitSymbol comes with a SymbolStandard, so it can
carry the numeric APP-6(D) dismounted individual where the NFFI unitSymbol takes only 15 letters or digits. It is a separate layer so the NFFI
route stays as it is; run one of the two against a client, not both. Tried on a live SitaWare 6.21: its IP1 Client takes the FFI messages
and draws the letter symbol (APP-6(B)) as it does from NFFI; with APP-6(D) it accepted them but drew a plain frame, no person icon.

The message structure is copied from what a live SitaWare 6.21 IP1 Classic Server writes as FFI (transformer/docs/references/nffi/NFFI.md): the
namespace urn:nato:mtf:app-11(d):1:ffi, MessageIdentifier, GeodeticDatum WGE, one TrackInformation per message with TrackSource, the
security label, TrackPositionalData (time, position in degrees and minutes) and TrackIdentificationData (UnitSymbol, SymbolStandard,
UnitShortName), each behind the 16-byte header with the first byte 0x14 (0x04 on NFFI). The IP1 Client form has no payload setting: the
client takes whichever of the two arrives.

Env (at least one of FFI_LAYER_CONNECT and FFI_LAYER_PORT is required; the layer does not start without one):
  FFI_LAYER_CONNECT          host:port of the FFI client to connect out to (comma-separated for several)
  FFI_LAYER_RECONNECT_S      seconds between connection attempts (default 10)
  FFI_LAYER_PORT             TCP port to listen on, if the receiver dials in instead
  FFI_LAYER_BIND             address to listen on (default 127.0.0.1: set the one address the receiver reaches, e.g. the VPN address)
  FFI_LAYER_ALLOW            comma-separated source addresses that may connect (default: any that can reach the port)
  FFI_LAYER_SYMBOL_STANDARD  APP-6(B) (the 15-character letter code) or APP-6(D) (the 20-digit dismounted individual; default APP-6(B))
  FFI_LAYER_STALE_S          drop a track this long after its last report (default 600)
  FFI_LAYER_REFRESH_S        re-send every track this often (default 30)
The country, system and subsystem are those of nffi_layer.py (NFFI_COUNTRY, EFDI, TAK).
"""

import os

from layers.vendors.sitaware import force_tracks
from layers.vendors.sitaware import nffi_layer as nffi

SYMBOL_STANDARD = os.environ.get("FFI_LAYER_SYMBOL_STANDARD", "APP-6(B)").strip() or "APP-6(B)"


def track_message(track: dict, now: float | None = None) -> bytes | None:
    """One APP-11(D) FriendlyForceInformation message with one track for a TAK client's friendly unit track, in the structure a SitaWare
    6.21 IP1 server writes as FFI; None when it has no usable position or is not a TAK client. With FFI_LAYER_SYMBOL_STANDARD=APP-6(D)
    the unit symbol is the 20-digit dismounted individual instead of the 15-character letter code."""
    sender = force_tracks.Sender(system=nffi.SYSTEM, country=nffi.COUNTRY, symbols=SYMBOL_STANDARD)
    found = force_tracks.ffi_document(track, sender, now)
    if found is None:
        return None
    body, when = found
    document = force_tracks.XML_DECLARATION + body + b"\n"
    return nffi.ip1_header(0x14, len(document), when) + document


def main() -> None:
    nffi.run("FFI_LAYER", track_message, "FFI", "TAK users -> FFI (APP-11 Edition D) force-tracking feed")


if __name__ == "__main__":
    main()
