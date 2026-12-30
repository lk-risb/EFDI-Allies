# TAK and SitaWare

Bridges read tracks under `<DATA_NAMESPACE_PREFIX>/<PARTNER_NAMESPACE>` on your router.
Settings: `c2/c2.env`, or the file in `EFDI_C2_ENV`.

| Setting | Meaning |
|---|---|
| `ZENOH_LOCAL_ENDPOINT` | router, default `tcp/127.0.0.1:7448` |
| `ZENOH_TLS_CA`, `ZENOH_TLS_CERT`, `ZENOH_TLS_KEY` | for a `tls/` router |
| `POD_STATE_DIR` | state folder, default `/tmp` (`sitaware-in`: `state` in `c2`). Set it to keep state |
| `LOCAL_TIME_ZONE` | IANA name, shows local time on TAK stat cards |

## TAK Server

1. Get both `.p12` files from TAK Server.
2. Run `c2/tak-credentials.sh --client client.p12 --trust truststore-root.p12 --out c2/tak-certs`. It asks for the passwords. It needs `bash` and `openssl`: on Windows run it in Git Bash.
3. Set `TAK_HOST`, `TAK_PORT`, `TAK_TLS=1`, `TAK_CERT`, `TAK_KEY`, `TAK_CA`. Relative paths start in `c2/`.
4. Run `python c2/run_c2.py tak-out` (to TAK) and `python c2/run_c2.py tak-in` (from TAK).

## SitaWare

`python c2/run_c2.py sitaware-out` serves the NVG feed. Open its port to SitaWare only.

| Setting | Meaning |
|---|---|
| `SITAWARE_HQ_NVG_BIND`, `_PORT`, `_PATH` | default `127.0.0.1`, `8088`, `/nvg` |
| `SITAWARE_HQ_NVG_USER`, `_PASS` | feed login, required (or `SITAWARE_HQ_NVG_ALLOW_ANONYMOUS=1`) |
| `SITAWARE_HQ_NVG_TLS_CERT`, `_TLS_KEY` | required outside loopback (or `SITAWARE_HQ_NVG_ALLOW_INSECURE_HTTP=1`) |

More: [c2](../c2/README.md).

## What leaves to a C2

One gate, [`output_gate.py`](../c2/protocols/vendors/random/output_gate.py), checks each track in this order:

1. Echo: a track that came from that C2 does not go back.
2. Release rules.
3. A raw CAT-48 or CAT-20 track waits for its fused copy.
4. A delete passes.
5. Duplicates that fusion announced are held back (not on NFFI/FFI).
6. Your hook runs last.

Suspect is hostile; joker and faker are hostile with `EXERCISE`. Simulated targets start with `SIM`.

## Release rules

`${POD_STATE_DIR}/integrations/release/rules.json`:

```json
{"rules": [{"source": "radar-north", "to": ["tak"]}, {"source": "adsb", "affiliation": "hostile", "to": []}]}
```

`to` holds `tak`, `sitaware`; `affiliation` is optional. `source` is a prefix of `_src`; longest wins. No rule: send everywhere. Empty `to`: hold back.

## Hook

Set `TAK_OUT_HOOK=my_changes:for_tak` (or `SITAWARE_OUT_HOOK`, or `C2_OUT_HOOK` for both). The module must be on `PYTHONPATH`.

```python
def for_tak(track: dict):
    if track.get("affiliation") == "unknown":
        return None          # keep off TAK
    return track
```

Deletes skip the hook. A failing hook keeps the track off.

## Two instances, one C2

Set on each: its own `C2_FEED_PRIORITY`, and `EFDI_LEASE_MEMBERS` with the `PARTNER_NAMESPACE` of every instance (`my_unit`, or `unit_a,unit_b`).
The lowest priority alive feeds. Without the list, or cut off from each other, both feed.
A restarted instance waits `C2_FEED_WARM_S` (3900 s) while another one feeds, so that every source has sent again.
A load balancer finds the instance that feeds with `HEAD /feeding` (200, else 503) and must set the header `X-Feed-Failover: 1`.

## Fix

| Symptom | Fix |
|---|---|
| `Set TAK_HOST ...` or `TAK_CA is required` | complete the TAK settings |
| TLS name error from TAK | set `TAK_TLS_SERVER_NAME`; `TAK_HOST_FALLBACK` gives a second address |
| NVG feed refuses to start | set the login and TLS, or the two `ALLOW` settings |
| radar tracks missing | start `python c2/run_c2.py fusion`; CAT-48 also needs the radar position |
| a source missing on one C2 | check `rules.json` and your hook |
