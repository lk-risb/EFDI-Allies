# Agent contract

EFDI-Allies holds the vendor protocol decoders and layers (ASTERIX, SAPIENT, protobuf) for allied systems. It is self-contained.

## Required behavior

- Read `CLAUDE.md` in this repository first: it holds the project knowledge and the standing rules, and applies to every agent and tool.
- The operator commits and pushes. Do not commit, push, merge, rebase, tag, reset or clean. Keep the commit message in `docs/COMMIT_MSG.txt` (gitignored, the only commit-message file) and add no co-author or session trailers.
- Inspect existing code and ownership before changing anything; extend what exists instead of building a parallel system. Fix a bug at its root cause and grep every caller.
- Never print, copy or store secret values: passwords, tokens, setup keys, private keys, CA keys, kubeconfigs. The operator creates secrets and runs `sudo`; an agent only checks names and sizes.
- Before anything that deletes, closes, kills or overwrites, look at the target first, and never test a destructive command on something in use. Never bypass an SSH host-key check; accepting a key is the operator's job.
- Update the documentation (English and Lithuanian) and the agent notes in the same change as the code. Lithuanian text keeps established English technical terms (HA, failover, layout, bucket, access key, reverse proxy) and says "sensorius", not "jutiklis".
- A structural fix goes to every sibling repo that shares the pattern (EFDI-Core, EFDI-Edge, EFDI-Inter, EFDI-Allies, TAK, EFDI-Kube).
- Write public addresses as `x.x.x.<last digits>` in documentation. Never add partner or radar-site details to a published output.
- Say plainly what was verified and what was not. Report commands actually run, failures, live changes and the exact next step for the operator.

## Canonical paths

- Protocols: `protocols/vendors/`; bridges: `bridges/`; layers: `layers/`; documentation: `docs/` (sources and verification in `docs/references`)

## Validation

- Verify every decoder against its published standard and record the source and result in `docs/references` (update the existing entry, do not only say it in chat).

## Repository specifics

- Radar privacy: `protocols/vendors/asterix/radar_privacy.py` strips the site, coverage and `range_nm`/`azimuth_deg` from CAT-34/48 output unless the radar is listed in `integrations/radar/visibility.json`. Never add those fields to a layer output.
- Never quote or copy vendor-internal material (ISO texts, confidential sheets) into the repository or its docs; trial-and-error facts only.
- Keep it self-contained: no dependency on the gateway repo.
