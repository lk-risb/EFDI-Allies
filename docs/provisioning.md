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

### Putting the installer on a USB stick and booting it

`installer.iso` is a hybrid ISO: write it to the stick as it is (no unpacking, no "make bootable" step). **Writing erases the whole stick; the installer then erases the machine's disk.** Two different disks, check both.

Linux or macOS (needs a stick of 2 GB or more):

```bash
lsblk -o NAME,SIZE,MODEL,TRAN          # find the stick: TRAN usb, the size you expect. macOS: diskutil list
sudo dd if=installer.iso of=/dev/sdX bs=4M conv=fsync status=progress     # sdX = the STICK, not your own disk
sync
```

Use the whole device (`/dev/sdX`), not a partition (`/dev/sdX1`). Pick the device from `lsblk` every time: the letter changes between plugs, and a wrong one wipes your workstation disk. On Windows write the ISO with Rufus in **DD Image mode**, or balenaEtcher. Delete `installer.iso` and the stick's contents after the install when it held a NetBird setup key.

Or let the script do it safely: `sudo provision/write-usb.sh --iso installer.iso`. It lists the USB disks it would accept (size and model) and you pick one by number; `--device /dev/sdX` names it directly. It refuses a device that is not a USB disk, is a partition, holds the running system or is smaller than the ISO. It shows the model and size and asks you to type `WIPE /dev/sdX`, writes the ISO, then reads the stick back and compares it with the ISO (a difference is an error: do not use that stick). If the stick is mounted (desktops auto-mount them), it is listed as such and its partitions are unmounted after you confirm and before writing; it never forces an unmount, and stops if something has files open on it. For scripts, `--confirm-device /dev/sdX` (the same path again) replaces the typed question.

**One stick per device?** The ISO carries that device's host name, disk, IP and one-time NetBird key, so each device needs its own ISO. The same stick can be rewritten for the next device: run `make-installer.sh` (about 30 seconds), then `write-usb.sh` (a few minutes). For a fleet, keep one stick per technician and one ISO per device, and delete each ISO after use because it holds a key.

Boot it:

1. Plug the stick into the target machine and open its one-time boot menu (usually F12, F10, F11 or Esc at power-on) and choose the stick. Choose the **UEFI** entry on a UEFI machine; the plain stick name is the BIOS/legacy entry.
2. The boot menu shows "unattended install (ERASES THE DISK)" and starts it by itself after 10 seconds. From here nothing asks anything.
3. **`--disk` is fixed when you build the ISO.** On a machine with several disks, or when the stick itself shows up as `/dev/sda`, the name you chose may point at the wrong disk. If unsure, boot a Debian live system once on that machine and run `lsblk` before you build the ISO.
4. The installer **powers the machine off** when it is done (on purpose: a reboot with the stick still in would start the erase again). Remove the stick, then power on. `--reboot-when-done` makes it reboot instead; only use it when the machine cannot boot the stick again.
5. The machine needs a wired network with internet access during the install (the packages come from the Debian mirror). The netinst image carries no non-free firmware, so a network card that needs firmware will not work: use a different card or a firmware-enabled image.

### One stick for many machines (`--generic`)

A per-device stick holds that machine's host name and, for the installer, its disk, so you rewrite it for every machine. `--generic` (on `make-installer.sh` and on `make-seed.sh`) leaves both out, so one stick installs any number of machines:

- **Name:** the machine is named after its first physical network card: the MAC address in lower case without colons (for example `a4bb6d0f12ab`). "First" means first in the kernel's interface name order, so on a machine with several cards read the name once it is up. The host name is easy to change later (`hostnamectl`). If your network trusts the host name for anything (certificates, DNS), set the real name after the install.
- **Disk (installer only):** the one internal disk, meaning not USB-attached and not removable, so the boot stick is never picked. With no such disk, or with two or more, the install stops with an error and erases nothing; make a per-device installer (`--disk`) for that machine. The seed needs no disk: it only configures an image that is already installed.
- **NetBird:** the setup key comes from `--netbird-key-file` and the management URL from `--netbird-url` (required with a key); nothing is built in. If you use NetBird at all: because many machines share the stick, use a reusable setup key with an expiry and a use count (a one-time key would work for one machine only). Whoever finds the stick can enrol machines until the key expires or runs out, so keep that short. The key is baked in when the stick is written: a new key or URL means writing the stick again.
- **Certificates and other per-host secrets** are never on the stick.

```
provision/make-installer.sh --iso debian-13.5.0-amd64-netinst.iso --generic --ssh-key ~/.ssh/id_ed25519.pub --netbird-key-file nb.key --netbird-url https://netbird.example.org
provision/make-seed.sh --generic --ssh-key ~/.ssh/id_ed25519.pub --netbird-key-file nb.key --netbird-url https://netbird.example.org
```

### Several network cards, a proxy, or no direct internet

The installer takes DHCP on the first network card that has a link. With `--ip` it sets that address on that card. It then installs packages from `deb.debian.org`. Three options change that for sites where it does not fit (all optional, all checked when the ISO is built):

| Option | Use when |
|---|---|
| `--interface enp3s0` | the machine has several network cards and the installer must use one named card (name from `ip link` on a live system of the same hardware; names differ per machine type). Without it a cable in the wrong port gives the wrong address. |
| `--mirror mirror.example.org` (`--mirror-dir /debian`) | the machine installs from your own Debian mirror (host name and optional `:port`, plain HTTP, no path; the path is `--mirror-dir`, default `/debian`). The installed system keeps using that mirror for `apt`. |
| `--proxy http://proxy.example.org:3128` | the machine reaches the internet only through a proxy. No user name or password in the URL (it would be stored on the stick and on the machine). The installed machine keeps the proxy for `apt` (`/etc/apt/apt.conf.d/80proxy`, http and https), so the Ansible run and later updates work on a proxy-only network too. |

**Machine with no internet at install time.** The installer cannot download packages, so the install fails or leaves a bare system. What works is a Debian mirror on the local network, which the machine does reach: set one up (for example `apt-mirror`, `aptly` or `apt-cacher-ng` on any server that has internet) holding Debian 13 `main` and `main/debian-installer`, and build the ISO with `--mirror <that host>`. The first boot's NetBird join and the Ansible run need the NetBird repository and your NetBird server, so leave out `--netbird-key-file` and join the mesh later, once the network exists. Installing from a full Debian DVD ISO with no mirror at all is a different preseed path; it is **not** supported or tested here.

None of these three options was run on a real install. They change lines of the generated preseed (`d-i netcfg/choose_interface`, `d-i mirror/http/hostname`, `d-i mirror/http/directory`, `d-i mirror/http/proxy`); the build refuses malformed values and a unit test checks that.

### Network boot (PXE) instead of a USB stick

For several machines on one wired network you can skip the stick. The machine boots the same unattended install from the network. `provision/make-pxe.sh` writes the files for **one machine, identified by its MAC address**:

```bash
provision/make-pxe.sh --netboot netboot.tar.gz --tftp-root /srv/tftp --http-root /srv/http --server http://10.0.0.5:8080 \
    --mac aa:bb:cc:dd:ee:ff --disk /dev/sda --hostname HOST-01 --ssh-key ~/.ssh/id_ed25519.pub [same options as make-installer.sh]
provision/make-pxe.sh --remove --tftp-root /srv/tftp --http-root /srv/http --mac aa:bb:cc:dd:ee:ff     # after it has installed
```

Get `netboot.tar.gz` from `deb.debian.org/debian/dists/trixie/main/installer-amd64/current/images/netboot/` and check it against the `SHA256SUMS` one level up (`../SHA256SUMS`, the line for `netboot/netboot.tar.gz`). The script only writes files; you run the servers:

- **DHCP and TFTP.** Your DHCP server hands out the boot file: `pxelinux.0` for BIOS machines and `debian-installer/amd64/bootnetx64.efi` for UEFI machines (DHCP options 66 and 67, or in `dnsmasq`: `enable-tftp`, `tftp-root=/srv/tftp`, `dhcp-match=set:efi64,option:client-arch,7`, `dhcp-boot=tag:efi64,debian-installer/amd64/bootnetx64.efi`, `dhcp-boot=tag:!efi64,pxelinux.0`). Give the machine a DHCP **reservation** for a fixed address: the network settings come from DHCP, so `--ip`, `--gateway` and `--dns` are not accepted here.
- **HTTP** for `--http-root`, at the URL you give with `--server`. The installer fetches `<mac with dashes>.cfg` from it. That file holds the NetBird key and the password hash and is written with mode 600, so run the HTTP server as the user that runs `make-pxe.sh` (or `chmod 640` it to the server's group). Serve it only on a trusted network, with **directory listing off** (nginx `autoindex off`, Caddy without `browse`; not `python3 -m http.server`, which lists every file, lab use only).

What happens: a machine whose MAC has an entry installs by itself and is **erased without asking**. A machine with no entry gets Debian's normal interactive menu and nothing is erased. The installer powers the machine off when it is done, so it does not reinstall itself while it is still set to boot from the network. Run `--remove` afterwards: it deletes that machine's entry and its preseed (and with it the key).

Risks: anything that PXE-boots on that network and has an entry is wiped, so keep the network isolated and the entries few and short-lived. The preseed travels over plain HTTP: use one-time NetBird keys. `--disk` is fixed per machine, as with the stick.

Tested: the files the script writes (unit tests), and a BIOS PXE install of a VM on QEMU's built-in DHCP/TFTP (kernel over TFTP, preseed over HTTP, packages through a proxy): it installed, powered itself off after 410 s and booted to SSH 33 s later, with the key login, sudo, locked root, motd and apt proxy in place. That run found that the hostname must be on the kernel command line (the network is up before the preseed is read, so a preseed hostname came too late and the machine kept `debian`); `make-pxe.sh` now writes `hostname=`. Not tested: a real network with dnsmasq or another DHCP server, UEFI PXE, real hardware. The `dnsmasq` lines come from its documentation and were not run.

How long it takes (measured in a VM on a fast LAN and internet connection, not on hardware): about 275 s for an ISO install and 38 s from first boot to SSH; about 410 s for the PXE run above (it includes the PXE boot) and 33 s to SSH. On real hardware the time depends mostly on the mirror speed, the disk and the firmware start-up; the time to a fully ready edge (Ansible run, certificate) was not measured.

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
