# Security Policy

## Supported Versions

This repo doesn't tag releases — `main` is the only supported branch. Security fixes land there; there is nothing older to backport to.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

Use [GitHub Security Advisories](https://github.com/lk-risb/EFDI-Allies/security/advisories/new) to report privately — this keeps the report confidential until a fix ships.

Include, where possible:
- Affected component (a specific translator in `protocols/`, a bridge in `bridges/`, a layer in `layers/`)
- Steps to reproduce, ideally with a minimal crafted input (a byte sequence, XML/JSON payload, or protobuf message)
- Impact (what a malicious sensor/C2 feed could actually do — e.g. a decode crash, resource exhaustion, or a value that survives into the output CoT/NVG/SAPIENT stream unsanitized)

You should receive an acknowledgement within a few days. There's no fixed SLA — this is a small, partner-maintained reference repo — but reports are taken seriously and fixes are prioritized by severity.

## Scope

This repo is source code only: protocol translators (`protocols/`), TAK/SitaWare bridges and layers (`bridges/`, `layers/`), and the protobuf schemas behind them. There is no deployment, no running service, no credential store, and no admin panel here — each file is meant to be dropped into a consumer's own fabric and configured entirely through that consumer's own environment variables.

In scope: parsing/decoding bugs that could crash a process or misbehave on adversarial input from an untrusted sensor/C2 feed (a radar, a SitaWare/TAK connection, a SAPIENT sensor). Not in scope: vulnerabilities in upstream dependencies (Zenoh, ATAK/TAK Server, SitaWare, `defusedxml`, `protobuf`) — report those to their respective maintainers.

## Notes for Reviewers

- No secrets live in this repo. `apply_zenoh_auth()` is an intentional no-op stub in every file — the one place a deploying partner is expected to wire in their own Zenoh transport credentials; this repo ships no certificates, tokens, or endpoints.
- CoT XML ingress (`bridges/vendors/tak/tak_bridge.py`) parses untrusted input with `defusedxml`, not the stdlib `xml.etree.ElementTree`, specifically to reject entity-expansion attacks (XXE/billion-laughs) from a hostile or misbehaving TAK feed.
- SitaWare HTTPS is enforced (`bridges/vendors/sitaware/sitaware_bridge.py` refuses a plaintext `SITAWARE_URL`) so Basic Auth credentials a consumer supplies are never sent over an unencrypted channel.
- Vendored schemas (`protocols/vendors/sapient/sapient_msg/`) are unmodified copies of the official upstream BSI Flex 335 v2.0 contract — do not hand-edit them; re-vendor from [dstl/SAPIENT-Proto-Files](https://github.com/dstl/SAPIENT-Proto-Files) instead, so this repo's wire format never silently diverges from the standard it claims to speak.
