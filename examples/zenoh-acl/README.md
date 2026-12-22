# Zenoh access rules

Two router configurations to copy and change. Both deny everything that is not listed, and both need a certificate for every link (mTLS).

| File | Use |
|---|---|
| [`border-router.json5`](border-router.json5) | exchange tracks with one partner: each side writes only under its own name (`from/<country>/<organisation>/`) |
| [`send-only-sensors.json5`](send-only-sensors.json5) | sensor sites: each one sends only its own data, receives nothing but its own commands |

1. Copy the file to your router. Change the names, certificate names, interfaces and addresses that its comments point at.
2. Put the certificates in `/etc/zenoh/tls/`. The router reads: `router.pem`, `router-key.pem`, `own-ca.pem` and, at the border, `partner-ca.pem`.
3. Start it: `zenohd -c <file>`.
4. Check both directions: one key that must cross and one that must not.

## Good to know

- Rules see the name in a certificate, not who issued it. Give each side of a border its own CA and its own interface.
- A track needs four rules to cross: write in, read out, and the same pair on the other side. If one is missing, nothing arrives and nothing is logged.
- `**` does not match keys with an `@` part. Zenoh keeps recovery data there (`<key>/@adv/...`). To let a receiver catch up after a cut, list `<root>/**/@adv/**` too.
- An unchanged Zenoh router stops a denied key only when the whole key lies inside the rule. A sender can put on `from/bb/org-b/**`, which also touches `from/bb/org-b/ctl/cmd`. Let your
  programs ignore samples whose key holds a wildcard, or build the router with the patch in [EFDI-Gateway](https://github.com/lk-risb/EFDI-Gateway) (`compose/zenoh-router/patches/`).

`c2/tests/test_acl_templates.py` runs both files on a real router with real certificates (Docker and openssl needed). It runs on one machine, so it does not show the split by interface.
