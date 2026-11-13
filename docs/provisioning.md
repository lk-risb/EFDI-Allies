# New EFDI-Allies host: from bare hardware to a running bridge

This is a living document. It describes the files in `provision/` and `ansible/` as they are now. It keeps no change log (the git history does).

Two steps, each with its own tool:

1. **`provision/`** puts Debian 13 on the machine and makes it reachable: a `debian` user with your SSH key and passwordless `sudo`, SSH on, password login off. Optionally it joins the machine to a NetBird mesh. Nothing else.
2. **`ansible/`** turns that machine into an EFDI-Allies host: system update, clock sync, the code, its virtualenv, and one systemd service per bridge you choose.

You do not have to SSH into each machine to install software: after step 1, one command from your workstation does step 2 for every host in the inventory.

## Step 1: the operating system

Pick the method that fits the machine. Both take the same inputs.

| | Use when | Tool |
|---|---|---|
| **Cloud image + seed** | a VM or a board that boots a Debian 13 *genericcloud* image | `provision/make-seed.sh` makes a small ISO labelled `CIDATA`; attach it to the first boot |
| **Unattended installer** | bare metal, or a VM from scratch | `provision/make-installer.sh` rebuilds the official Debian 13 netinst ISO so it installs without questions |

What you need first:

- Your SSH **public** key (the `.pub` file).
- A host name (letters, digits, hyphens), for example `ALLIES-01`.
- Optional: a NetBird setup key in a file (use a one-time key per host; then `--netbird-url` with your management URL is required), a time zone (default `Etc/UTC`), and a break-glass console password hash (below).

**Seed (cloud image):**

```bash
provision/make-seed.sh --hostname ALLIES-01 --ssh-key ~/.ssh/id_ed25519.pub \
    [--netbird-key-file nb.key --netbird-url https://netbird.example.org] [--timezone Europe/Berlin] [--ip 10.0.0.211/24 --gateway 10.0.0.1 --dns 10.0.0.1] --out seed.iso
```

Attach `seed.iso` to the VM next to a Debian 13 genericcloud image and boot it.

**Installer (bare metal):**

```bash
provision/make-installer.sh --iso debian-13.x.y-amd64-netinst.iso --disk /dev/sda --hostname ALLIES-01 \
    --ssh-key ~/.ssh/id_ed25519.pub [--netbird-key-file nb.key --netbird-url https://netbird.example.org] [--console-password-hash-file hash.txt] [--timezone Europe/Berlin] \
    [--ip ... --gateway ... --dns ...] --out installer.iso
```

Download the netinst ISO from Debian and check it against Debian's `SHA256SUMS` first. Write `installer.iso` to a USB stick and boot the machine from it.

**Warning: the installer erases `--disk` without asking.** The disk is a required argument on purpose: check that it is the right machine and the right disk. The layout follows EFDI-Docs: whole disk, LVM, one partition, SSH server and standard utilities only, IPv6 off.

### Secrets

- The seed and the installer ISO hold the NetBird setup key when you give one. Treat the file as a secret and delete it after use. The first boot joins the mesh once and then removes the key and the copies cloud-init and the installer keep.
- Use a **one-time** (or short-lived) setup key per host.
- No account has a password unless you pass `--console-password-hash-file`. Make the hash with `mkpasswd -m yescrypt` (or `openssl passwd -6`), keep the plain password in your password manager, one per site. That password works at the keyboard and screen only: SSH password login stays off. To unlock root from the console, log in as `debian` and use `sudo`.
- Not in this repository: keys, hashes, certificates.

When the machine has booted and (if you gave a key) appears in your NetBird dashboard, go to step 2.

## Step 2: Ansible

On your workstation, once:

```bash
cd ansible
uv tool install ansible-core                  # or: pipx install ansible-core
cp inventory/hosts.example.yml inventory/hosts.yml
cp inventory/group_vars/allies/vault.example.yml inventory/group_vars/allies/vault.yml
ansible-vault encrypt inventory/group_vars/allies/vault.yml      # only needed when use_netbird is true
```

Edit `inventory/hosts.yml`: one line per host, its address, and `allies_services`, the bridges that host runs. The names are those of `scripts/run-c2.sh`: `translator`, `tak-out`, `tak-in`, `sitaware-out`, `sitaware-in`, `nffi-layer`, `ffi-layer`, `nffi-bridge`, `ffi-bridge`.

Fill in `inventory/group_vars/allies/main.yml`: `allies_repo_url` (required, no default: where the hosts clone EFDI-Allies from), `use_netbird` (default `false`; when `true`, `netbird_management_url` is required too) and `allies_c2_env_src`. The last is the path, on your workstation, of the settings file (`c2.env`, see `c2.env.example` and `docs/c2-bridges.md`) for this site; leave it empty to get the example copied once and edit it on the host.

Run:

```bash
ansible-playbook playbooks/allies.yml --ask-vault-pass            # every host, 10 at a time
ansible-playbook playbooks/allies.yml --limit ALLIES-01           # one host
ansible-playbook playbooks/allies.yml --check --diff              # what it would change
```

Run it again any time: it is idempotent. A batch that fails more than 20% stops the rollout.

What it does per host: system upgrade and base packages, host name, clock sync (chrony), NetBird join (only when `use_netbird` is true; it then checks that this machine really is the peer you meant, not an old identity), checkout of this repository, `scripts/setup.sh` (virtualenv and protobuf bindings), the settings file with mode 0600, one systemd unit `efdi-allies@<name>.service` for each chosen bridge, and checks (clock, imports, services active).

### Configure the bridges

The services read `c2.env` in the checkout (`~/efdi-allies/c2.env`). Before the TAK or SitaWare services can connect, put in it your TAK Server address and client certificates, your Zenoh router and your data root (`docs/c2-bridges.md`). After editing it: `sudo systemctl restart efdi-allies@tak-out`.

## What was and was not tested

- The seed and installer render (`tests/test_provision.py`: 14 tests, ISO building is skipped when `xorriso` is missing).
- The Ansible playbook passes `--syntax-check`.
- Not run: this exact pack against a machine. The same provisioning files and NetBird role were run on Debian 13 VMs in EFDI-Edge (seed, unattended installer, join with a stub `netbird`), not on bare metal or UEFI hardware, and not with a real NetBird setup key.
