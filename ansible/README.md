# ansible: stand up EFDI-Allies hosts

One playbook installs the code on Debian hosts and runs the services you choose (names from `c2/run-c2.sh`: `translator`, `tak-out`,
`sitaware-out`, ...) as systemd units `efdi-allies@<name>`. Idempotent: running it again changes nothing that is already right.

```text
playbooks/allies.yml             the playbook: allies_base, optional netbird, allies_app, allies_verify
roles/allies_base/               system packages, time sync
roles/netbird/                   optional: joins a NetBird mesh (use_netbird: true); the setup key is passed as a private file
roles/allies_app/                clones the repository, runs scripts/setup.sh, puts c2/c2.env in place, one systemd unit per service
roles/allies_verify/             clock, virtualenv imports, the chosen services are active
inventory/hosts.example.yml      copy to inventory/hosts.yml (git-ignored): your hosts and their services
inventory/group_vars/allies/     main.yml (settings), vault.example.yml (copy to vault.yml, encrypt; git-ignored)
```

```
cd ansible
cp inventory/hosts.example.yml inventory/hosts.yml        # your hosts; allies_services per host
ansible-playbook playbooks/allies.yml --check --diff      # what it would change
ansible-playbook playbooks/allies.yml --ask-vault-pass    # all hosts (--limit <host> for one)
```

Set `allies_repo_url` (your mirror or the upstream URL) in `inventory/group_vars/allies/main.yml`. `allies_c2_env_src` names the `c2.env` for
the site on your workstation (kept out of git); left empty, the role copies `c2/c2.env.example` once and you edit it on the host.
