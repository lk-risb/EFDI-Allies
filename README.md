# EFDI-Allies

Building blocks from a running EFDI setup, for partners who run their own: TAK, SitaWare and NFFI/FFI bridges with track fusion, access rules and an install playbook. Take what you need. The bridges work over a [Zenoh](https://zenoh.io/) router that you run: a standard one or [ours](zenoh-router/README.md). The protocol decoders come from the [transformer](https://github.com/lk-risb/transformer) repository.

| Folder | Content |
|---|---|
| [`c2/`](c2/README.md) | TAK, SitaWare and NFFI/FFI bridges, track fusion, `run_c2.py` |
| [`examples/zenoh-acl/`](examples/zenoh-acl/README.md) | Zenoh router access rules: exchange with a partner, send-only sensor sites |
| [`zenoh-router/`](zenoh-router/README.md) | the Zenoh router image we run: post-quantum key exchange, revoked certificates, stricter deny rules |
| [`ansible/`](ansible/README.md) | example playbook: the bridges on Debian machines, as systemd services |
| [`docs/`](docs/README.md) | connect a C2, adapt the code, JSON schemas |
| `transformer/` | link (git submodule) to the [transformer](https://github.com/lk-risb/transformer): protocols, engine, marker appearance |
| `scripts/` | `install.py` |

## Install

Runs on Linux, Windows and macOS. Needs git, Python 3.11 or newer, and your own Zenoh router.

```
git clone https://github.com/lk-risb/EFDI-Allies.git
cd EFDI-Allies
python3 scripts/install.py            # Windows: py scripts\install.py
```

Turn the environment on in each new terminal: `. .venv/bin/activate` (Windows PowerShell: `.venv\Scripts\Activate.ps1`).
Then copy `c2/c2.env.example` to `c2/c2.env` and edit it: router, namespace, C2.

To update: `git pull`, then the same `install.py` command.

Optional MGRS grid (needs a C compiler): `pip install -r requirements-mgrs.txt`.

## Run

```
python c2/run_c2.py translator               # every protocol route
python c2/run_c2.py tak-out                  # Zenoh tracks to TAK Server
```

Raw CAT-48 and CAT-20 radar tracks also need [fusion](c2/README.md#fusion). Without it, TAK and SitaWare do not draw them.

## Test

```
pip install -r requirements-test.txt
python3 -m pytest c2/tests
```

## License

EUPL-1.2, see [`LICENSE`](LICENSE). Third-party files keep their own licenses, see [`NOTICE`](NOTICE).
