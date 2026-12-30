# Zenoh router image

Zenoh 1.10.2 with the changes we run ourselves. A standard Zenoh router and its clients still connect to it. The bridges in this repository work with either.

| Change | Why |
|---|---|
| Hybrid post-quantum key exchange (X25519MLKEM768), X25519 as fallback | recorded traffic stays closed later |
| `transport.link.tls.revocation_list` | a revoked certificate is refused |
| A deny rule also stops a key that only overlaps it | in the standard router a put on `a/**` gets past a deny on `a/b/**` |
| One failed TLS or QUIC connection no longer delays the others | |
| TLS libraries with the fixes for RUSTSEC-2026-0349 and RUSTSEC-2026-0382 | |

## Build and run

Needs Docker. The first build compiles Zenoh.

```
docker build -t efdi-zenoh-router:1.10.2-pq-crl-acl-3 zenoh-router
docker run -d --init --name zenoh-router --restart unless-stopped --network host \
  -v /etc/zenoh:/etc/zenoh:ro efdi-zenoh-router:1.10.2-pq-crl-acl-3 -c /etc/zenoh/router.json5
```

Start from a file in [`examples/zenoh-acl/`](../examples/zenoh-acl/README.md). The router runs as user 10001, so that user must be able to read the configuration, the certificates and the key.

## Revoked certificates

Give the router one PEM file with the revocation lists of your certificate authorities:

```
transport: { link: { tls: { revocation_list: "/etc/zenoh/tls/crl.pem" } } }
```

- The router does not start when that file is missing.
- It reads the file at the start: restart it after a new list.
- A certificate from an authority without a list in the file is accepted.

## Only post-quantum

`-e EFDI_ZENOH_KX_PQ_ONLY=true` refuses every link without the post-quantum key exchange. Use it only when every router and client that connects can do it. The standard Python package cannot.
