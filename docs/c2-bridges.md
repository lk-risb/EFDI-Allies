# C2 bridges: from your Zenoh data to your TAK and SitaWare

This is a living document: it describes the code as it is now and is edited together with the code. It keeps no change log (the git history does).

The same files run on EFDI's own gateway and here, so a partner can point their Zenoh data at them, change what they want to change, and send the result to their own C2 systems. Nothing in them needs EFDI's gateway: they are Zenoh clients of a router you run, they read your keys, and they talk to your TAK Server or SitaWare.

## How the pieces split

| | What it does | Files |
|---|---|---|
| **Layer** | How a track looks in a C2 system: icons, colours, shapes, remarks. Pure functions: no sockets, no Zenoh. | `transformer/layers/vendors/tak/tak_layer.py`, `transformer/layers/vendors/sitaware/sitaware_layer.py`, `nffi_layer.py`, `ffi_layer.py` |
| **Bridge** | Every connection, both ways, in every protocol that C2 speaks. | `c2/bridges/vendors/tak/tak_bridge.py`, `c2/bridges/vendors/sitaware/sitaware_bridge.py`, `sitaware_nvg_bridge.py`, `c2/bridges/vendors/nffi/` |
| **Helpers** | Sending (`tak_transport.py`), which source may go where (`release_rules.py`), two instances sharing one C2 (`feed_lease.py`), your own changes (`track_hook.py`). | `transformer/protocols/vendors/random/` |

## Data in, your changes, data out

```
your sensors / translators ──► your Zenoh router ──► bridge (--direction out) ──► your TAK Server / SitaWare
                                  <root>/<domain>/.../tracks/v1            │
                                                                           ├─ release rules (which source may go to which C2)
                                                                           ├─ your hook: track_hook.apply (change the track, or keep it off)
                                                                           └─ the layer draws it
your TAK Server / SitaWare ──► bridge (--direction in) ──► your Zenoh router (tagged so it is not sent back)
```

The data root is `<prefix>/<PARTNER_NAMESPACE>`: set `DATA_NAMESPACE_PREFIX` and `PARTNER_NAMESPACE` (see `transformer/control/namespace_prefix.py`). Out bridges read the track keys under it (`air/…/tracks/v1`, `land/…`, `sea/…`; the exact list is `_TOPIC_COT` in `tak_layer.py`), in bridges publish under it.

## Your own changes before the C2

Write a function in a module of yours that is on `PYTHONPATH`:

```python
# my_changes.py
def for_tak(track: dict):
    track["callsign"] = track.get("callsign", "").upper()
    if track.get("affiliation") == "unknown":
        return None                      # keep this one off TAK
    return track
```

and name it: `TAK_OUT_HOOK=my_changes:for_tak` (or `SITAWARE_OUT_HOOK`, or `C2_OUT_HOOK` for both). It runs after the release rules and before drawing, on a copy. A delete never goes through it, so a marker already drawn can always be removed. A hook that raises, or that cannot be loaded, keeps the track off the C2 and prints the error once: a redaction that broke must not let the original through. Details: `transformer/protocols/vendors/random/track_hook.py`.

## Which source goes to which C2

`${POD_STATE_DIR}/integrations/release/rules.json`:

```json
{"rules": [{"source": "radar-north", "to": ["tak"]}, {"source": "adsb", "to": ["tak", "sitaware"]}]}
```

A rule names a source (the `_src` of the track, as a prefix; the longest wins) and the C2 systems it may go to. A source with no rule goes everywhere; a rule with an empty list holds it back. The file is read again every few seconds.

## Connect to TAK Server

1. Get a client certificate for the bridge from your TAK Server (its certificate tool, or a data package): a client `.p12` and the server's truststore `.p12`.
2. Turn them into the three PEM files the bridge takes: `c2/tak-credentials.sh --client client.p12 --trust truststore-root.p12 --out ./tak-certs`. The `.p12` passwords are asked for with a hidden prompt, or read from files (`--client-password-file`, `--trust-password-file`); they are never taken on the command line. The key is written mode 0600.
3. Copy `c2/c2.env.example` to `c2/c2.env` and set `TAK_HOST`, `TAK_PORT` (8089, the mutual-TLS streaming port), `TAK_TLS=1`, `TAK_CERT`, `TAK_KEY`, `TAK_CA`.
4. `c2/run-c2.sh tak-out` sends your tracks to TAK, `c2/run-c2.sh tak-in` reads TAK's CoT into Zenoh.

If you dial an address that is not in the server certificate, set `TAK_TLS_SERVER_NAME`. `TAK_HOST_FALLBACK` is a second path to the same server.

## Connect to SitaWare

`c2/run-c2.sh sitaware-out` serves an NVG 2.0.2 feed on `SITAWARE_HQ_NVG_BIND`:`SITAWARE_HQ_NVG_PORT` (default 8088, path `/nvg`) that SitaWare imports as a pull feed; SitaWare polls it, so open that port to the SitaWare server only. `c2/run-c2.sh sitaware-in` reads SitaWare's REST API (`SITAWARE_URL`, `SITAWARE_USER`, `SITAWARE_PASS`, `SITAWARE_CA_FILE`); the docstring of `sitaware_bridge.py` lists every setting, including the Keycloak sign-in of SitaWare 6.22. NFFI and FFI force tracking: `nffi-layer`, `ffi-layer`, `nffi-bridge`, `ffi-bridge`.

## Your Zenoh router

The bridges are Zenoh clients. `ZENOH_LOCAL_ENDPOINT` is your router (default `tcp/127.0.0.1:7448`). For `tls/…` give your own CA and client certificate with `ZENOH_TLS_CA`, `ZENOH_TLS_CERT`, `ZENOH_TLS_KEY`; without them the EFDI file names in `EFDI_CERT_DIR` are used.

## Two instances, one C2

Two bridges feeding the same TAK Server or SitaWare would draw every marker twice. Give each a `C2_FEED_PRIORITY` (a number): the lowest alive one feeds and the others stand by, so when it dies the next one takes over (the lease listens for 5 s before a new instance starts feeding; the takeover time itself is not measured). If an instance cannot see the others it feeds anyway: a blind C2 is worse than a doubly fed one (`transformer/protocols/vendors/random/feed_lease.py`).

## What is shared with EFDI-Gateway

The files listed above are byte for byte the ones in EFDI-Gateway (`tools/shared-files.txt` there). A change to one is made in both repositories in the same pass. `c2/run-c2.sh`, `c2/tak-credentials.sh` and `c2/c2.env.example` are shared too, and work the same in EFDI-Gateway (`c2/run-c2.sh tak-out` there). Left out here on purpose: `tak_alert_layer.py` (GeoChat alerts from the Lithuanian air-raid sources) and everything that needs EFDI's admin console.
