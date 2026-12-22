# Security policy

## Report a vulnerability

Do not open a public issue. Use [GitHub Security Advisories](https://github.com/lk-risb/EFDI-Allies/security/advisories/new).
Give the component, the steps (with a small input if possible) and the impact.

Only `main` gets fixes.

## Scope

In scope: the code in this repository, mainly input from untrusted sensors and C2 systems (crash, resource use, unsafe values in output).
Not in scope: faults in Zenoh, TAK Server, SitaWare or Python packages. Report those upstream.

## What you must secure

- Who may publish on your Zenoh router. The bridges trust it.
- Keys and passwords in `c2/c2.env` and the certificate folders. Keep them out of git.
- Sender `ALLOW` lists of UDP and TCP routes.
- Login and TLS of the NVG feed.
- Your hook: it runs as part of the bridge.
