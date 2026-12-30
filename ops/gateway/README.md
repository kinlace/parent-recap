# The maintainers' gateway

The server that the Gateway Keys the maintainers hand out go through (ADR 0014), and where Hosted Households run (ADR 0029), which anyone in Finland can sign up for while there's room (ADR 0059). Everything needed to rebuild it is here, and none of it is secret (ADR 0015). Where the running server is and how to reach it are in the maintainers' Bitwarden, not here.

- `host-setup.sh` sets up the VM (Ubuntu/Debian): system updates, SSH with keys only, a firewall that lets in only HTTPS from the internet (logins come over Tailscale SSH, see "Logging in"), Caddy, and a login for the AI assistant that can read logs but has no sudo.
- `gateway-setup.sh` installs and upgrades Bifrost (ADR 0016), the Brief relay and, given a release of the program, the program every Hosted Household runs (ADR 0035) and the hosted version's sign-up service (ADR 0031) behind Caddy. It works on any systemd Linux with Caddy and `python3` installed.
- `config.json`, `bifrost.service`, `brief_relay.py`, `brief-relay.service`, `brief-stop.html`, `Caddyfile`, `bifrost.env.example`, `admin` (the maintainers' one command, see "Runbook") and `parent-recap-check.service` and `.timer` with `maintainers.env.example` (see "The nightly check"), `parent-recap-autodeploy.service` and `.timer` (see "Upgrade, check, switch back"), and `agent_relay.py`, `agent-relay-net` and `agent-relay.service` with `agent-relay.env.example` (see "The Agent Relay") are what it installs, and for the Hosted Households `parent-recap` (the shared program's command), `parent-recap-signup.service`, `signup.env.example`, `signup.sudoers` and `household-user`. The env examples hold only variable names.
- `secrets_service.py`, `secrets-requirements.txt`, `parent-recap-secrets.socket`, `parent-recap-secrets.service` and `vault.env.example` are the decrypt service for the Hosted Households' secrets (see "The hosted secrets service"), which `gateway-setup.sh` installs.
- `oci-quota.json` is the Oracle Cloud quota policy that lets the account create only Always Free resources.
- `set-smtp-credentials.sh` puts the sending domain's SMTP credentials into their own env file, whose names are in `brief-relay.env.example` (see "The sending domain").

This is how we run it. Take as much as fits your own setup. `host-setup.sh` works on any Ubuntu 24.04 server; on another Linux, do its steps yourself (updates, SSH keys only, firewall, install Caddy) and go straight to `gateway-setup.sh`. On a cloud other than Oracle's, use that cloud's own firewall too: the script only opens port 443 in front of the reject-all rule Oracle's image ships, and takes out the image's port 22 rule once Tailscale is up; on an image without those rules it adds none of its own. Steps 1–4, 9 and 12 below are Oracle's.

## Building the server

Our VM is an Oracle Cloud Always Free Ampere A1 in Stockholm (`eu-stockholm-1`). Steps 1–4, 9 and 12 are in Oracle's console or its `oci` CLI.

1. **Pay-As-You-Go.** Upgrade the Oracle account to Pay-As-You-Go. Always Free resources stay free, and Oracle doesn't reclaim them as idle.
2. **Spending guards.** In Billing, add a budget of $1 a month that emails the maintainers on any actual spend. Then add the quota policy, which makes anything not Always Free impossible to create:

   ```sh
   oci limits quota create --compartment-id <tenancy OCID> --name free-tier-only \
     --description "Only Always Free compute and storage" \
     --statements file://ops/gateway/oci-quota.json
   ```

   It also zeroes `kms` `virtual-private-vault-count`, so a virtual private vault, which isn't free ([Vault quotas](https://docs.oracle.com/en-us/iaas/Content/Quotas/Concepts/resourcequotas_topic-Vault_Quotas.htm); [Always Free Resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm): "virtual private vaults are not included in the Always Free resources"), can't be created. The secrets key (step 12) is software-protected in a `DEFAULT` vault. No quota is set for an HSM-protected key: OCI documents none. The same page says the first 20 key versions protected by an HSM are free anyway, and the $1 budget above emails the maintainers on any charge past them, so HSM keys are left to that allowance and that alert (Xi, 2026-12-13).

3. **Network.** Create a VCN with a public subnet. Give the subnet one security list of its own, whose only ingress rules are TCP 443 and ICMP type 3 code 4, both from `0.0.0.0/0`: no SSH, no port 80. Don't attach the VCN's default security list to the subnet, and give the VM's VNIC no network security group.
4. **VM.** Shape `VM.Standard.A1.Flex`, 1 OCPU and 6 GB, image Ubuntu 24.04 (aarch64), public IP, your SSH public key (only for a rescue: port 22 stays closed). Under "Advanced options" → "Management", give the cloud-init script below as the "Initialization script" ([Oracle: Creating an Instance](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/launchinginstance.htm)), so the VM joins the maintainers' tailnet with Tailscale SSH on at its first boot: nothing else can log in to it (see "Logging in"). Stockholm often has no A1 capacity ("Out of host capacity"). Keep retrying, a few times an hour, until a launch succeeds; it can take a day.

   ```sh
   #!/bin/bash
   curl -fsSL https://tailscale.com/install.sh | sh
   tailscale up --ssh --auth-key='<auth key>'
   ```

   Make the auth key on the Keys page of Tailscale's admin console: not reusable, pre-approved (needed only if the tailnet has device approval on), tagged `tag:gateway`, expiring in 1 day, the shortest it allows ([Tailscale: Auth keys](https://tailscale.com/kb/1085/auth-keys)). The script stays in the VM's metadata as `user_data`, which anything on the VM can read from Oracle's metadata service ([Oracle: Getting Instance Metadata](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/gettingmetadata.htm)), so the key must be spent and expired by then. A tagged device's key expiry is disabled by default, so the VM stays on the tailnet ([Tailscale: Tags](https://tailscale.com/kb/1068/tags)).

5. **DNS.** Point an A record for the gateway's hostname at the VM's public IP. The IP is ephemeral: a VM made again, such as from a backup, gets a new one (see "Backups").
6. **Host setup.** From your machine, over Tailscale SSH. `<server>` here and below is the VM's name on the tailnet, never its public IP:

   ```sh
   ssh ubuntu@<server> "sudo bash -s" < ops/gateway/host-setup.sh
   ```

   It also takes out the image's own firewall rule for port 22, once Tailscale is up, and makes the assistant's read-only login `mini`.

7. **Gateway.** The first run asks for the Anthropic API key and the admin login, and keeps them in `/etc/bifrost/bifrost.env` on the server only, and for the maintainers' address the nightly check mails (see "The nightly check"):

   ```sh
   scp -r ops/gateway ubuntu@<server>:/tmp/
   ssh -t ubuntu@<server> "sudo GATEWAY_HOST=<hostname> bash /tmp/gateway/gateway-setup.sh"
   ```

   Caddy gets the hostname's certificate over port 443 (TLS-ALPN-01), so port 80 stays closed. Check with `curl -i https://<hostname>/` (404) and a call with a Gateway Key (below).

8. **Spend limit.** In the Anthropic Console, create a workspace for the gateway, put the gateway's API key in it and set that workspace's monthly spend limit to $10 (Settings > Workspaces > Spend limits). The default workspace can't be limited.
9. **Backups.** Assign the weekly backup policy to the VM's boot volume (see "Backups").
10. **Record it.** Keep the provider, region, IP, hostname, tailnet name and SSH logins in the maintainers' private notes, not here.
11. **Hosted Households** (ADR 0029), once the gateway answers. All on the server, as in "Hosted Households" below:
    - **The program and the service.** Run step 7 again with `PARENT_RECAP_RELEASE` (see "Install it"). Check that `systemctl status parent-recap-signup` is active and an unknown `https://<hostname>/join/x` gets 404. From then on the server deploys each new release by itself the next morning, which upgrades every Household and checks one; any other deploy is `sudo admin deploy` on the server (see "Upgrade, check, switch back").
    - **Invite.** `sudo admin invite` prints an Invite Link (see "Invite a Household"). Sign up your own Household with it first: it is the first to sign in to Wilma from the server.
    - **Status.** `sudo admin households` lists every Household's last run and checks (see "See every Household's status").
    - **Remove.** `sudo admin remove ph-…` removes a Household with its data (see "Remove a Household").

    A server built again from these steps has no Households: their homes, the Invite Links and `households.json` are on the old server and in its backups only. To keep them, make the new VM from a backup instead (see "Backups"). Otherwise invite each family again; its Wilma login and MyClub links come with the new sign-up, and deleting the old VM deletes the old Households with it.

12. **The secrets key** (ADR 0061), once, before the first Hosted Household: a vault, one key, a dynamic group that matches only this VM and a policy that lets it use that one key. The decrypt service (see "The hosted secrets service") then encrypts and decrypts every Household's secrets with it. The commands below are from OCI's CLI reference and `oci <command> --help` (oci-cli 3.96.3, checked 2026-12-13); they were run against our tenancy on 2026-12-13, creating the vault `parent-recap`, the key `household-secrets`, the dynamic group `gateway-vm` and the policy `gateway-vault`. `<tenancy OCID>` is the root compartment, and `--endpoint` is the vault's own, since Key Management has one per vault.

    1. [The vault](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/kms/management/vault/create.html), of type `DEFAULT`: the shared one, which is free. Never `VIRTUAL_PRIVATE` (the quota refuses it). Its [`get`](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/kms/management/vault/get.html) gives the two endpoints:

       ```sh
       V=$(oci kms management vault create --compartment-id <tenancy OCID> \
         --display-name parent-recap --vault-type DEFAULT \
         --wait-for-state ACTIVE --query data.id --raw-output)
       MGMT=$(oci kms management vault get --vault-id "$V" \
         --query 'data."management-endpoint"' --raw-output)
       oci kms management vault get --vault-id "$V" --query 'data."crypto-endpoint"' --raw-output
       ```

       The last line is the crypto endpoint for step 5.

    2. [The key](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/kms/management/key/create.html), `--protection-mode SOFTWARE` (free for every key version: [Always Free Resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)), an AES key of 32 bytes. Never `HSM`. `oci kms management key create --generate-param-json-input key-shape` prints the shape's fields:

       ```sh
       K=$(oci kms management key create --endpoint "$MGMT" \
         --compartment-id <tenancy OCID> --display-name household-secrets \
         --protection-mode SOFTWARE --key-shape '{"algorithm":"AES","length":32}' \
         --wait-for-state ENABLED --query data.id --raw-output)
       ```

       Never delete it while Hosted Households exist (ADR 0061).

    3. [A dynamic group](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/iam/dynamic-group/create.html) that matches only `oci-a1`, by the instance's OCID (`oci compute instance list --compartment-id <tenancy OCID>`), not by compartment, so no other VM ever gets the key ([Writing matching rules](https://docs.oracle.com/en-us/iaas/Content/Identity/dynamicgroups/Writing_Matching_Rules_to_Define_Dynamic_Groups.htm)):

       ```sh
       oci iam dynamic-group create --compartment-id <tenancy OCID> --name gateway-vm \
         --description "The gateway VM, for Vault" \
         --matching-rule "Any {instance.id = '<instance OCID>'}"
       ```

       Our tenancy has Identity Domains, one domain, `Default`. The legacy `oci iam dynamic-group` commands act on it (checked 2026-12-13: `oci iam dynamic-group list` answers against it), so the command above is the one to use, and the policy names the group plainly (`Default/` may be left out, as Oracle's [policy syntax](https://docs.oracle.com/en-us/iaas/Content/Identity/Concepts/policysyntax.htm) says). A tenancy whose group has to live in another domain uses [`oci identity-domains dynamic-resource-group create`](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/identity-domains/dynamic-resource-group/create.html) instead, with that domain's `--endpoint`, `--schemas` (a file from `--generate-param-json-input schemas`), `--display-name` and `--matching-rule`, and then names the group with its domain, `'<domain>'/'gateway-vm'`.

    4. [A policy](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/iam/policy/create.html) that lets the group `use keys` on that one key ([Details for Vault](https://docs.oracle.com/en-us/iaas/Content/Identity/policyreference/keypolicyreference.htm)), and nothing else:

       ```sh
       cat >policy.json <<EOF
       ["Allow dynamic-group gateway-vm to use keys in tenancy where target.key.id = '$K'"]
       EOF
       oci iam policy create --compartment-id <tenancy OCID> --name gateway-vault \
         --description "The gateway VM uses the secrets key" --statements file://policy.json
       ```

    5. The server: run step 7 again with the key and the crypto endpoint, which it keeps in `/etc/parent-recap-secrets/vault.env`:

       ```sh
       ssh -t ubuntu@<server> "sudo GATEWAY_HOST=<hostname> VAULT_KEY_ID=<$K> VAULT_CRYPTO_ENDPOINT=<https://...> bash /tmp/gateway/gateway-setup.sh"
       ```

    A VM made again, such as from a backup (see "Backups"), has a new instance OCID: change the dynamic group's matching rule to it, or the restored server can't decrypt.

Both scripts are safe to run again.

## Logging in

Nothing logs in from the internet: port 22 is closed in the security list and in the host's firewall, and only 443 is open. Every login comes over Tailscale SSH: `tailscaled` intercepts the tailnet's traffic to port 22 on the VM's Tailscale address and lets it in by the tailnet's policy, without `authorized_keys` ([Tailscale: Tailscale SSH](https://tailscale.com/kb/1193/tailscale-ssh)), and the firewall chain it adds (`ts-input`) lets the tailnet in. Tailscale isn't set up by `host-setup.sh`: the VM joins at its first boot (step 4). On a VM made without that script, run its two lines over plain SSH, check that `ssh ubuntu@<server>` works over the tailnet, run `host-setup.sh` again and then close port 22 in the security list.

The tailnet's policy (Tailscale's admin console → Access controls) says who gets which login. One that gives what "Who holds access" below says, with tag names of your choosing (this is an example, not a copy of the live policy):

```json
"tagOwners": { "tag:gateway": ["<maintainer>"], "tag:assistant": ["<maintainer>"] },
"ssh": [
  { "action": "check", "src": ["<maintainer>"], "dst": ["tag:gateway"], "users": ["ubuntu"] },
  { "action": "accept", "src": ["tag:assistant"], "dst": ["tag:gateway"], "users": ["mini"] }
]
```

A tagged machine, such as the assistant's, has no user identity ([Tailscale: Tags](https://tailscale.com/kb/1068/tags)), so the maintainer's rule doesn't cover it and it gets only `mini`. `check` makes the maintainer sign in again with their identity provider, after which logins work for the check period, 12 hours unless `checkPeriod` sets another ([Tailscale: Tailscale SSH](https://tailscale.com/kb/1193/tailscale-ssh)). The policy must also let those sources reach the gateway on TCP 22 in its `acls` or `grants`, beside the `ssh` rules (same page).

## Who holds access

One maintainer runs the server.

- **Oracle's console**, with MFA on, is that maintainer's alone. Its recovery codes are in the maintainers' password manager. The console can read the VM's disk and its backups (ADR 0037), so who holds it can read everything on the server.
- **The admin login** (`ubuntu`, with sudo) is that maintainer's too, from their own devices only (the `check` rule in "Logging in"). It runs `sudo admin …` (see "Runbook") and the setup scripts.
- **The AI assistant's login** (`mini`) reads only: logs and service status (it is in `systemd-journal` and `adm`), no sudo, and nothing of the gateway's state or secrets. It comes from the assistant's tagged machine, which isn't the maintainer's device and so can't use the admin login.
- **The tailnet's admin console** decides who gets which login, so it stays with the same maintainer.

## Backups

The VM's boot volume is backed up weekly by Oracle (ADR 0037), for losing the VM. A bad deploy is switched back with the deploy's own snapshot (see "Upgrade, check, switch back"), not these.

**The policy.** `gateway-weekly`, assigned to the boot volume: an incremental backup every Sunday at 03:00 UTC, kept 28 days, so at most four exist at a time, within the tenancy's quota of 5 (`oci-quota.json`). No retention lock or delete protection, and no copy to another region (Stockholm has no paired region). They are Always Free. The backups hold everything the disk does, the provider key and the SMTP credentials among it, encrypted with Oracle's keys; the Hosted Households' secrets, their Wilma passwords and Gateway Keys, are in them only as tokens of the decrypt service (ADR 0061), once the migration of #1230 and #1231 has run, and a backup taken before it holds them in their old form until it expires.

Set it up in the console, or from the CLI (check the flags with `--help` first; these haven't been run as written):

```sh
P=$(oci bv volume-backup-policy create --compartment-id <tenancy OCID> \
  --display-name gateway-weekly \
  --schedules '[{"backupType":"INCREMENTAL","period":"ONE_WEEK","dayOfWeek":"SUNDAY","hourOfDay":3,"timeZone":"UTC","retentionSeconds":2419200}]' \
  --query data.id --raw-output)
oci bv volume-backup-policy-assignment create --asset-id <boot volume OCID> --policy-id "$P"
```

**Restore.** When the VM is lost:

1. In the console, Boot Volume Backups → the backup → Restore boot volume, in the same availability domain, with no backup policy.
2. Create an instance from that boot volume, as in step 4 but without the cloud-init script: the copy holds the old VM's Tailscale identity, so it comes up on the tailnet as the old VM did (not yet tried: #666).
3. Point the gateway's A record at the new VM's public IP (step 5): it isn't the old one. If the Agent Relay is on, add a secondary private IP to the new VM's VNIC and move the relay's reserved public IP to it, so its DNS record stays; if the private IP isn't the old one, change `AGENT_RELAY_PRIVATE_IP` and restart `agent-relay`.
4. Assign `gateway-weekly` to the new boot volume, and delete the old VM if it is still there.

Never boot a copy while the old VM still runs: it would run the Households' evening runs too, and take over the gateway's Tailscale identity. A restore loses what changed since the backup: Households that signed up since are invited again, Gateway Keys made since are made again, and Briefs archived since are gone.

Tried on 2026-11-05: a backup was restored to a new boot volume, which reached Available, and then deleted unbooted. Booting a restored copy, in a subnet with no way out, is left for before a public launch (#666).

## What the gateway does

- Only `POST /v1/messages`, `POST /v1/brief` (see "Sending the Brief"), `POST /v1/brief/key`, `POST /v1/brief/recipients` and the confirmation page `/brief/confirm` (see "Send-only keys on request"), `POST /v1/report` (see "Run Reports"), `POST /v1/problem` (see "Problem Reports"), the Brief's stop page `/brief/stop`, the sign-up page `/join/<code>` and the page that replaces a sign-in, `/signin` (see "Hosted Households"), and the hosted Agent Connector's `/mcp` with its sign-in's `/.well-known/oauth-*` and `/oauth/*` (see "The hosted Agent Connector"), the Agent Relay's `/v1/relay/connect` for a local Household's computer when the relay is on (see "The Agent Relay"), and the one file under `/.well-known/muse-challenge/` that shows Muse's connector review we run this host, are reachable from the internet. Caddy sends `/v1/messages` to Bifrost's Anthropic endpoint, the `/v1/brief` paths, `/brief/confirm`, `/v1/report` and `/v1/problem` to the Brief relay, `/join/` and `/signin` to the sign-up service and `/mcp`, `/.well-known/oauth-*` and `/oauth/*` to the Agent Connector service, `/v1/relay/connect` to the Agent Relay, serves the stop page as a static file, answers the Muse file itself, and answers 404 to everything else, so the admin API and UI are only reachable through an SSH tunnel.
- A request without a Gateway Key is refused. Clients send `model: "parent-recap"`, which `config.json` maps to the real model, so changing model is a config change, not a release.
- Request and reply text is not stored (`disable_content_logging`, and the per-request override is off). Token counts, cost and status are. Caddy keeps no access log.
- A Gateway Key is a Bifrost virtual key with a $0.10 budget that resets daily. A key past its budget gets HTTP 402 `budget_exceeded`.

## The sending domain

Briefs sent from Parent Recap's own address (ADR 0028) leave as `brief@parentrecap.com` through OCI Email Delivery in the same tenancy and region as the VM (`eu-stockholm-1`), so there is no second cloud account or card. Nobody reads that address: it has no forward, and the Brief says replies go unread. The public contact address is `hello@` (see "The contact address"). Set up 2026-10-28 (#524) with the `oci` CLI; the same commands rebuild it.

**In OCI (Email Delivery, tenancy compartment).** An email domain `parentrecap.com` with a DKIM key (selector `prk2026`) and an email return path `rp.parentrecap.com`, so SPF and DKIM both align with the From address under DMARC; an approved sender `brief@parentrecap.com`. The sender identity is the IAM user `brief-sender` in group `email-senders`, whose only policy is `Allow group email-senders to use email-family in tenancy`: it can send mail and nothing else, and it has no console password. Its SMTP credentials are the only secret.

**At Porkbun (DNS).** Four records, added through Porkbun's API with the maintainers' key:

| Record | Name                 | Value                                                                        |
| ------ | -------------------- | ---------------------------------------------------------------------------- |
| CNAME  | `prk2026._domainkey` | `prk2026.parentrecap.com.dkim.arn1.oracleemaildelivery.com`                  |
| CNAME  | `rp`                 | `arn1.rp.oracleemaildelivery.com`                                            |
| TXT    | `@` (existing SPF)   | `v=spf1 include:_spf.porkbun.com include:eu.rp.oracleemaildelivery.com ~all` |
| TXT    | `_dmarc`             | `v=DMARC1; p=quarantine; adkim=r; aspf=r`                                    |

**What it keeps and what it costs.** Email Delivery stores no message content; it keeps bounces, complaints (a suppression list) and delivery metrics. There is no archiving to turn off, and none must ever be turned on. Sending is inside Always Free (3,000 messages a month, 100 a day), and `oci-quota.json` has `set email-delivery quota max-emails-day to 100 in tenancy` so the tenancy cannot be billed for more. Oracle accepted that statement but its limits API reports no effective value for it, so the cap is not proven to be enforced: the `$1` budget from step 2 is the backstop.

**Hotmail and Outlook.com junk the domain at first.** On 2026-10-28 the test sends passed SPF, DKIM and DMARC at both Gmail and Microsoft (`compauth=pass`), landed in Gmail's inbox, and were still scored spam by Microsoft (`SCL 5`), with a Brief-shaped message as much as a two-line test. The sending IP is clean and the authentication is complete, so what is missing is history for `parentrecap.com`: Microsoft's filter learns from how recipients treat the mail. Decided (#524): accept it and warm up. A Hotmail or Outlook.com Recipient finds the first Brief in Junk and marks it "Not junk" once, which puts the sender on that mailbox's trusted list; the setup page and the first Brief say so (#527). Email Delivery adds a `List-Unsubscribe` header of its own unless the message carries an HTTPS one, so the Brief relay sets its own.

**Put the credentials on the host.** Prompts for the SMTP username and password and writes them to `/etc/brief-relay/brief-relay.env` (`BRIEF_SMTP_USERNAME`, `BRIEF_SMTP_PASSWORD`); the Brief relay reads them from there, and the script restarts it. It is not `bifrost.env`, because Bifrost's unit loads that file into Bifrost's environment and Bifrost only proxies model calls. SMTP endpoint `smtp.email.eu-stockholm-1.oci.oraclecloud.com`, port 465 (TLS) or 587 (STARTTLS), AUTH PLAIN.

```sh
scp ops/gateway/set-smtp-credentials.sh ubuntu@<server>:/tmp/
ssh -t ubuntu@<server> "sudo bash /tmp/set-smtp-credentials.sh"
```

**Rotate the SMTP credentials.** Make a new pair for `brief-sender`, put it on the host, then delete the old one. New credentials take a few minutes to work.

```sh
U=$(oci iam user list --compartment-id <tenancy OCID> --name brief-sender --query 'data[0].id' --raw-output)
oci iam smtp-credential list --user-id "$U"                 # note the old one's id
oci iam smtp-credential create --user-id "$U" --description "gateway, <date>"   # shown once
oci iam smtp-credential delete --user-id "$U" --smtp-credential-id <old id>
```

**Rotate the DKIM key.** Create a second DKIM on the email domain with a new selector, add its CNAME at Porkbun, wait until it is `ACTIVE`, then delete the old DKIM and its record.

**Check it.** `oci email domain get --email-domain-id <id>` shows `is-spf` and the active DKIM; `oci email suppression list --compartment-id <tenancy OCID>` shows addresses Email Delivery has stopped sending to (bounced or complained) and is where to look when a family says the Brief stopped coming.

## The contact address

`hello@parentrecap.com` is the address the site publishes (#1108). Set up 2026-12-04.

**Receiving.** A Porkbun email forward sends it to both maintainers' Gmail. Forwards are per address (no catch-all); they are listed in Porkbun's Domain Management under the domain's EMAIL column, or by the API's `email/getForwards`, which needs a key with the `email` scope.

**Replying as `hello@`.** Each maintainer adds it in Gmail under "Send mail as" with Resend's SMTP: `smtp.resend.com`, port 587 (TLS), user `resend`, and as password their own Resend API key with Sending access limited to `parentrecap.com`, so one can be revoked without the other. It is not OCI Email Delivery, because OCI's SMTP offers only `AUTH PLAIN` and Gmail's check fails against it. Resend's DNS records at Porkbun are a DKIM TXT at `resend._domainkey` and CNAMEs `rsend` and `send` to Resend's servers; they sit beside the OCI records above and change none of them. A test reply on 2026-12-04 passed SPF, DKIM and DMARC at Gmail.

## Sending the Brief

`brief_relay.py` (the `brief-relay` unit) sends a Household's Brief from `brief@parentrecap.com` (ADR 0028). It is Python's standard library on the host's own `python3`, listens on `127.0.0.1:8081`, and Caddy sends `POST /v1/brief` to it. Bifrost only proxies model calls, so the relay is its own service. It runs as a throwaway system user and reads Bifrost's admin login from `bifrost.env` (without the Anthropic key) and the SMTP credentials from their own `/etc/brief-relay/brief-relay.env`.

**The request.** The program posts JSON with its Gateway Key in `x-api-key`, as for `/v1/messages`. One request is one message to all of the Household's Recipients, in `To`:

```json
{
  "to": ["parent@example.com", "partner@example.fi"],
  "subject": "…",
  "text": "…",
  "html": "…",
  "attachments": [
    {
      "filename": "events.ics",
      "content_type": "application/ics",
      "data": "<base64>"
    }
  ]
}
```

`html` and `attachments` are optional. An attachment sent as `text/calendar` goes out as `application/ics`. The program attaches one `.ics` per event, because Gmail can't show a file of 7 or more events and puts "Unable to load event" above the Brief instead (#1034). At most 10 Recipients, 20 attachments and 2 MB a request; an address must be a plain `name@domain`. The From is `Parent Recap <brief@parentrecap.com>` and there is no Reply-To: the Brief's footer, which the program adds, says the address is unread. `List-Unsubscribe` points at `https://<hostname>/brief/stop` (`brief-stop.html`), which says how a Household stops the Brief in its own config.

**The answers.** 200 `{"sent": n, "refused": n}` once Email Delivery has taken the message, with `"unconfirmed": [address, …]` when a key made on request left out Recipients who haven't confirmed. 401 for a missing, unknown or inactive key; 403 `recipient not confirmed` with `unconfirmed` when such a key has no confirmed Recipient in `to`; 429 for a key past its daily cap; 400 or 413 for a malformed or too large request. 502 when Email Delivery refused the message or couldn't be reached, 503 when Bifrost couldn't be asked about the key: a 5xx means "try again later", a 4xx "fix the request or the key". Each error has a short `error` saying why.

**The key.** The relay looks the key up in Bifrost's virtual-key list on localhost with the admin login, so a Household's one Gateway Key covers writing and sending the Brief, and revoking it (below) stops both.

**The cap.** Each key may send 4 messages a UTC day (`DAILY_CAP` in `brief_relay.py`, and `ON_REQUEST_DAILY_CAP` for a key made on request): the Brief, Weekend Picks and room for a retry, or both in two languages on a Friday. At 10 Recipients each, one key can use at most 40 of the tenancy's 100 a day, so a leaked key can neither become a spam relay nor use up every other Household's sending. A message Email Delivery didn't take doesn't count. The counts are in `/var/lib/brief-relay/sent.json`. Before raising the cap or adding Households that send this way, check the total against the 100 a day.

**What it keeps.** Nothing of the message. Each request logs one line to the journal: the key's name, the number of Recipients, the request's size and the outcome (`journalctl -u brief-relay`), never the subject, body, attachments or addresses. For each key it keeps the date it last sent a Brief, for `admin keys` (`last-sent.json` beside `sent.json`: the key's id and a date, written at most once a day a key, and nothing written to the journal). For keys made on request it keeps the addresses bound to each (see the next section).

**Check it.** From a maintainer's machine, with a real Gateway Key, send a test with an `.ics` to a Gmail and a Hotmail inbox:

```sh
ics=$(printf 'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Parent Recap//test//EN\r\nMETHOD:PUBLISH\r\nBEGIN:VEVENT\r\nUID:relay-test@parentrecap.com\r\nDTSTAMP:20261028T120000Z\r\nDTSTART;VALUE=DATE:20261030\r\nSUMMARY:Relay test\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n' | base64 | tr -d '\n')
curl -s https://<hostname>/v1/brief -H "x-api-key: $GATEWAY_KEY" -H 'content-type: application/json' -d '{
  "to": ["<gmail address>", "<hotmail address>"], "subject": "Relay test", "text": "Relay test.",
  "html": "<p>Relay test.</p>",
  "attachments": [{"filename": "events.ics", "content_type": "application/ics", "data": "'"$ics"'"}]}'
```

## Send-only keys on request

Every Brief is sent through the relay (ADR 0032), so every Household needs a Gateway Key. A Household whose AI is its own Claude Code or Codex needs one only for sending, and the program asks the relay for it itself (ADR 0033): the setup page once the Recipients are saved, `parent-recap setup confirm` from the chat, and `doctor` and the evening run of an installed Household that has none. Keys that write the Brief still come from the maintainers (Runbook below).

**Asking for a key.** `POST /v1/brief/key`, no key, JSON `{"recipients": [{"address": "…", "language": "fi"}, …]}`, the setup parent first, at most 6. The relay makes a Bifrost virtual key named `on-request-<8 hex>`, described `made on request <date>`, with no `provider_configs` and no budget, so Bifrost refuses its model calls; binds the addresses to it, none confirmed; and mails each a link to confirm, from `brief@parentrecap.com`, in its language (Finnish, English or Chinese; any other gets English). The email says who asked (the setup parent's address) and that ignoring it is enough. The answer is 200 `{"key": "sk-bf-…", "recipients": [{"address", "confirmed": false}], "mailed": [address, …]}`, 400 for a malformed request, 429 over a limit, 503 when Bifrost couldn't be asked.

**Confirming.** The link is `https://<hostname>/brief/confirm?t=<token>`. Opening it shows a small page with a Confirm button, in the Recipient's language; only pressing it (a `POST`) confirms, so a mail scanner that opens links confirms nothing. A link stays good as long as its address is bound, and sending it again sends the same link; a token that isn't bound gets a page saying to ask for a new email.

**Binding changed Recipients and sending the link again.** `POST /v1/brief/recipients` with the key in `x-api-key` and `{"recipients": […], "resend": false}`. The key is then bound to exactly those addresses: one already bound keeps whether it confirmed, a new one is mailed its link, one left out is unbound. With `"resend": true` each still unconfirmed address is mailed its link again. It answers the same `recipients` and `mailed` (429 when `resend` could mail nobody for the limits). A key made by hand isn't bound: the relay answers that every address is confirmed and changes nothing. The program sends this from the setup page and from `doctor`, which `manage` runs after changing the Recipients.

**Sending with it.** `POST /v1/brief` with a key made on request goes only to the addresses in `to` that are bound to it and confirmed; the others are left out and named in `unconfirmed`, and with none left it gets 403 `recipient not confirmed`. Keys made by hand send to any address, as before.

**Limits**, per UTC day (`KEYS_PER_CALLER`, `KEYS_PER_DAY`, `MAILS_PER_ADDRESS` and `MAILS_PER_DAY` in `brief_relay.py`): 3 keys per caller (by IP address, from Caddy's `X-Forwarded-For`), 20 keys in all, 3 confirmation emails per address, whoever asks, and 30 confirmation emails in all. So the confirmation emails, the only mail sent before a Recipient says yes, use at most 30 of the tenancy's 100 a day. A key request over a limit makes no key.

**What it keeps.** `bindings.json` in the relay's state directory (`/var/lib/private/brief-relay/`, owner-only, the unit's dynamic user): for each key made on request its Bifrost id and name, the date, and each bound address with its language, its link's token and when it confirmed. The day's counts keep a caller's IP address and each email address only as a truncated SHA-256, and start again each UTC day. Nothing else: no message and no key value. The journal has `key-request`, `bind` and `confirm` lines with the key's name, a count and the outcome, never an address, a token or a caller.

**Check it.** From a maintainer's machine, with your own address:

```sh
curl -s https://<hostname>/v1/brief/key -H 'content-type: application/json' \
  -d '{"recipients": [{"address": "<your address>", "language": "en"}]}'
```

The email comes from `brief@parentrecap.com`; open its link and press Confirm. Then send a test Brief to that address with the key from the answer, as in "Sending the Brief" (it arrives), and to another address (403). Revoke the key afterwards (Runbook).

## Run Reports

After each evening run a Household's program can send the maintainers a Run Report: how the run ended, in fixed words and numbers, nothing of the Household's (ADR 0048). The Brief relay takes it.

**The request.** `POST /v1/report` with the report as JSON, at most 16 KB. A Household with a Gateway Key sends it in `x-api-key`, as for the Brief; an unknown or switched-off key gets 401. A Household without one (one that sends from its own Gmail can have none) sends instead `x-report-id`, 32 lowercase hex digits its program made at random, which name nobody. Those are limited as key requests are, per UTC day: 10 per caller (by IP address, from Caddy's `X-Forwarded-For`) and 1000 in all (`REPORTS_PER_CALLER` and `REPORTS_PER_DAY` in `brief_relay.py`), then 429. A key may send 10 a UTC day (`REPORTS_PER_KEY`). A refused report doesn't count. Neither a key nor an id: 401.

**What it takes.** Only the fields and fixed keys the program names (`FIELDS` in `app/src/family_brief/last_run.py`), which `brief_relay.py` holds too (`REPORT_FIELDS`), and with at least `at` and `exit`. A report with any other field, a value outside the fixed keys, or free text where a key belongs gets 400, and nothing of it is kept or logged. A test (`app/tests/integration/test_report_relay.py`) fails when the two lists differ, so a new field or cause key is added to both, in one change. The answer is only whether it was taken: 200 `{"taken": true}`, or an error with a short `error`.

**What it keeps, where and for how long.** Each report taken is one line, the report as it came with the time it came, in `/var/lib/private/brief-relay/reports/<UTC day>/<who>.jsonl` (owner-only, the unit's dynamic user), where `<who>` is `key-<the Gateway Key's Bifrost id>` or `id-<the report's id>`: never the key's value. A day's folder is deleted 30 days after that day (`REPORT_DAYS`): when a report comes, and each hour while the relay runs. The day's counts are in `report-counts.json` beside it, per key by its Bifrost id and per caller only as a truncated SHA-256 of its IP address; they start again each UTC day. The weekly boot volume backups hold the reports too, for up to 28 days more (see "Backups").

**See them.** `sudo admin reports` prints each Household that sent a Run Report in the last 30 days, one line each, by its Gateway Key's name as `admin keys` prints it (with its `id` when two keys share the name, a key since deleted by its `id`, a Household without a key by its report id), followed by who holds the key in brackets, such as `on-request-4e4edb14 (顺顺)`, an email in it printed as `<address>` (none for a key made on request no one named yet with `admin key name`, see "Name who holds a key"): its last run's time (Helsinki's), version, system, exit code and the Brief's outcome, and any Source, AI or other failure by its key (`failed: wilma=wilma-egress, ai=busy`), a WhatsApp Linked Device that was without a connection over 24 hours (`NOT_CONNECTED_MARKED`) by its count (`whatsapp=0 (not connected 7 days)`, #1130), and how the program's last update went unless that is `none` (`update switched-back`). A Household whose last report came over a day ago (`REPORT_STALE`) is marked ⚠️ and listed first: its computer was off, asleep or signed out, or the job never started. The others are ❌ when that run failed (a non-zero exit or the Brief not sent), else ✅. `sudo admin reports KEY-OR-ID`, with a key's name or `id` or a report id, prints that Household's runs of the last 30 days, oldest first, one line each, with also how it was started, its duration, peak memory, the AI's result and what each Source read, WhatsApp's count with the time without a connection when over 24 hours. A report says that time only from a program that sends it (`not_connected_hours` in WhatsApp's result, 0 while connected, none while not paired); one connected now but asleep for a night stays under 24 hours. It prints only a report's fixed words and numbers, a key's name and who holds it, never a key's value or an address, so its output can be pasted as it is (see "What can be pasted").

**What it logs.** One line a report (`journalctl -u brief-relay --grep '^report '`): `key=<the key's name>` or `id=<the report's id>`, the request's size and the outcome (`taken`, or the status and why it was refused). Never the report's body, and for a refused report nothing of what was in it. A report from an unknown key, or with an id that isn't 32 hex digits, logs `-` for who sent it.

## Problem Reports

A parent whose Parent Recap isn't working can send the maintainers a Problem Report from Parent Recap Check, only by answering yes to the question it asks after `doctor`'s results (#925, ADR 0048): `doctor`'s output, the version and system, the last lines the program itself wrote in its logs (the evening run's, the update's and the newest install's) and one line of the parent's own. Unlike a Run Report it can hold free text, such as addresses and the Kids' names: the parent read all of it before saying yes. The Brief relay takes it.

**The request.** `POST /v1/problem` with the report as JSON, at most 64 KB (`MAX_PROBLEM_BYTES`), over that 413. With the Household's Gateway Key in `x-api-key`, or without one, as after an install that never finished, with the program's report id in `x-report-id`, as for a Run Report; an unknown or switched-off key gets 401, and the program then sends it again under its report id. Per UTC day a key may send 5 (`PROBLEMS_PER_KEY`), a caller without a key 5 (by IP address, `PROBLEMS_PER_CALLER`), and those without a key 100 in all (`PROBLEMS_PER_DAY`), then 429. A refused report doesn't count.

**What it takes.** An object of `version`, `system`, `system_version`, `doctor` (text), `logs` (`run`, `update` and `install`, each a list of lines) and `note` (one line, at most 300 characters), with at least the first three and `doctor` (`PROBLEM_FIELDS` in `brief_relay.py`). Anything else gets 400. Its words are not checked: the parent chose to send them.

**What it keeps, where and for how long.** Each report taken is one file, `/var/lib/private/brief-relay/problems/<UTC day>/p-<8 hex digits>.json`, with the time it came and what it came under (`key-<the Gateway Key's Bifrost id>` or `id-<the report id>`), never the key's value. A day's folder is deleted 30 days after that day (`REPORT_DAYS`), when a report comes and each hour, as Run Reports are. The day's counts are in `problem-counts.json` beside it, per key by its Bifrost id and per caller only as a truncated SHA-256 of its IP address. The weekly boot volume backups hold them too, for up to 28 days more (see "Backups").

**See them.** `sudo admin problems` lists the reports of the last 30 days, oldest first, one line each: its id, when it came (Helsinki's time), whom from (named as `admin reports` names a Household), the version and system, how many of `doctor`'s checks failed, and whether the parent wrote a line; none of its words. `sudo admin problems p-XXXXXXXX` shows one whole: the parent's line, `doctor`'s output and the log lines, with anything a terminal would act on printed as a space. That holds addresses and names: read it on the server, never paste it (see "What can be pasted").

**What it logs.** One line a report (`journalctl -u brief-relay --grep '^problem '`): `key=<the key's name>` or `id=<the report id>`, the request's size and the outcome (`taken as=p-…`, or the status and why it was refused). Never a word of the report.

## Email Delivery's quota

Briefs, confirmation emails and Hosted Households' Briefs all leave through the relay, and the nightly check's mail with the relay's credentials; they share the tenancy's 100 messages a day, the `max-emails-day` quota in `oci-quota.json` that keeps sending inside Always Free's 3,000 a month ([Always Free Resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)). Email Delivery counts each Recipient of a message as one email, and each 2 MB of a message as another ([Limits by Service, Email Delivery](https://docs.oracle.com/en-us/iaas/Content/General/service-limits/default.htm#Email_Delivery_Limits)), so a Brief to 4 Recipients is 4. It isn't split between them (agreed 2026-10-30, #627): confirmations are capped at 30 a day (`MAILS_PER_DAY`), which leaves at least 70 for Briefs.

**The warning.** The relay counts every message Email Delivery took, Briefs and confirmations alike, per UTC day in `/var/lib/brief-relay/quota.json` (the day and the count, nothing else). The first time a day's count passes 70 (`QUOTA_WARN_AT` in `brief_relay.py`) it logs one warning line, at journald's warning priority, and no more that day:

```
quota day=2026-11-12 sent=71 of 100: past 70, see ops/gateway/README.md "Email Delivery's quota"
```

See whether any day passed it, with the assistant's login too:

```sh
journalctl -u brief-relay -p warning --grep '^quota '
```

**When it shows up.** One day past 70 is a busy Friday; past 70 on most days means the Households have outgrown the 100, and a day's mail past it may be refused (502) if the quota is enforced (see "The sending domain"). Oracle counts its own limit over the last 24 hours, the relay per UTC day, so the warning is an early sign, not the exact edge. At about 30 Households, before that happens, raise the limit. The 100 is our own quota, not Oracle's limit: Oracle's default `max-emails-day` for a Pay-As-You-Go tenancy, which this is (step 1 of "Building the server"), is 50,000, and Always Free's can't be raised ([Limits by Service, Email Delivery](https://docs.oracle.com/en-us/iaas/Content/General/service-limits/default.htm#Email_Delivery_Limits)). Always Free covers 3,000 emails a month (link above); before raising the quota past that, look up what Oracle charges for more.

1. See the tenancy's own Email Delivery limits on the Console's Limits, Quotas and Usage page ([Service Limits](https://docs.oracle.com/en-us/iaas/Content/General/Concepts/servicelimits.htm)).
2. If `max-emails-day` there is below the new number (the next Households' Briefs at 10 Recipients each, with the 30 confirmations on top), ask Oracle for more: in the Console, Help > Request a limit increase, add the item service Email Delivery, limit `max-emails-day`, with the reason "transactional email to opted-in Recipients, about N a day" ([Creating a Limit Increase Request](https://docs.oracle.com/en-us/iaas/Content/General/service-limits/create-request.htm)). It needs SPF and DKIM on the sending domain, which `parentrecap.com` has, and Oracle evaluates it on questions about the sending domain, practices and volume ([Overview of Email Delivery](https://docs.oracle.com/en-us/iaas/Content/Email/Concepts/overview.htm)). Oracle answers in minutes to days, by email to the account's primary contact when it is granted or needs more information (same page as the request).
3. Then change `set email-delivery quota max-emails-day to 100` in `oci-quota.json` to the new number and update the `free-tier-only` quota policy with it (step 2 of "Building the server"), raise the `$1` budget to the expected spend, and set `QUOTA_PER_DAY` and `QUOTA_WARN_AT` in `brief_relay.py` to match, then run step 7 again.

## Hosted Households

The hosted version runs Hosted Households on this server, each as its own Linux user (ADR 0029, ADR 0031). Anyone in Finland can sign up, while there's room (ADR 0059): a Household is made by the sign-up service from the public Invite Link (see "The public Invite Link and the cap") or one the maintainers send: the family opens it on their phone, picks Finnish, English or Chinese, types their Wilma town and login, types their Recipients or checks those the link prefilled, and goes on to paste each Kid's MyClub calendar link (more under "Add another club" for a Kid in several clubs, #810), or, with Wilma, leave them all empty if they don't use MyClub, and press Done (Valmis, 完成).

**Install it.** Copy an unpacked release of the program (or a checkout) to the server beside `ops/gateway`, and run step 7 with `PARENT_RECAP_RELEASE` pointing at it:

```sh
scp -r <unpacked release> ubuntu@<server>:/tmp/parent-recap
ssh -t ubuntu@<server> "sudo GATEWAY_HOST=<hostname> PARENT_RECAP_RELEASE=/tmp/parent-recap bash /tmp/gateway/gateway-setup.sh"
```

It installs the program once for the whole server (ADR 0035): the release's `install.sh`, run as root, puts it in `/usr/local/lib/parent-recap/<version>` with its pinned Python and Node (ADR 0011), and the wilma CLI (ADR 0008) goes beside them; it is owned by root and readable by all. `/usr/local/lib/parent-recap/current` then points at that release, and `/usr/local/lib/parent-recap/bin/parent-recap` (`parent-recap` here) runs the program through it. The sign-up service and every Household run that command, each as its own user, and a Household's evening job runs `current`'s Python, so whatever `current` points at is what runs next. A Household's user holds only its own data: its config, the wilma CLI's sign-in, the Gateway Key file, the archive and the logs, all in its home. The script then makes the service's user `parent-recap-signup` (home `/var/lib/parent-recap-signup`); installs the `household-user` helper in `/usr/local/lib/parent-recap-signup`, the sudoers file and `/etc/parent-recap-signup/signup.env`; and starts the `parent-recap-signup` unit (`parent-recap signup serve`) on `127.0.0.1:8082`, which reads Bifrost's admin login from `bifrost.env`. Last it makes the hosted Agent Connector's user `parent-recap-agents` with its state folder `/var/lib/parent-recap-agents` and starts its unit (see "The hosted Agent Connector").

**Upgrade, check, switch back.** Once the server is built, it deploys each new release by itself the next morning (ADR 0045, below: "The morning's automatic deploy"). Any other deploy is one command on the server (ADR 0036), a release tag or `main`:

```sh
sudo admin deploy v0.12.0
```

The server fetches that commit of the public repo itself (`github.com` over HTTPS, into `/var/lib/parent-recap-deploy/repo.git`); nothing is copied from your machine. When a fix can't wait for a release, deploy `main`, or a commit on `main` by its hash, instead: `sudo admin deploy main`. Anything else, such as another branch or a hash `main` doesn't have, is refused, and so is an unreleased commit whose `test` check hasn't passed on GitHub (asked of GitHub's public API, without a login; a `test` skipped because the commit changed only docs counts as passed, as it does for merging). A refused deploy changes nothing.

An unreleased commit's check is its own: of a pull request with several commits, only the last one ran `test` on `main`, so deploy that one. A merged PR doesn't wait for that check to run again on `main`, though: while the commit's own `test` is missing or still running, it deploys at once when it has the same code (the same tree) as the head of the PR it came from and that head's `test` passed, and says so (`✅ <commit> has the same code as <head>, whose test check passed`). The PR's `test` ran on its head merged into `main` as it was then, so this holds only when the head was built on `main` as it was when the PR landed (rebased onto it); a head built on an older `main` waits for the commit's own check. A commit whose own `test` failed is refused even then.

It is refused too while any Household's evening run is still running, and while one is due within 30 minutes, at the time its own config says (see "The time a Household's Brief comes"), or `admin households`, which it runs first, marks a Household, unless you give `--anyway`, for the fix for exactly what it marks. Nothing deploys under a running evening run: it ends within minutes. The sign-up hands out times from 16:00 to 21:55, so deploy by hand before 15:30 or after the last run, or look at `sudo admin households` for a gap.

It checks out the whole commit, `ops/` included, into `/usr/local/lib/parent-recap-deploy/<commit>` (its first 12 hex digits), and runs that commit's `gateway-setup.sh` with it: Bifrost, the Brief relay, `admin` itself, the units, the Caddyfile and the sudoers file come from that commit, and the program is installed beside the one in use, in `/usr/local/lib/parent-recap/<commit>`. `current` then points at it and the services restart: every Household runs it from its next run, its evening Brief included. Deploys are kept by commit, not by version, since an unreleased commit carries the version of the release before it: the deploy before stays on disk, to switch back to. Each deploy is recorded in `/var/lib/parent-recap-deploy/deploys.json` (its commit, its tag or `unreleased`, the time, its snapshot, and whether its install failed), and `admin households` first says which commit runs, marked unreleased until a release tag is deployed.

A bad deploy breaks every Household's next Brief at once, so it then checks itself: each service's `/health`, that `https://<hostname>/` still answers 404 outside its routes, and one Household's evening run, which it starts as the evening job's timer would (sending that Household's Brief to its Recipients), waits for, and reports how it ended. That Household is named once on the server; until it is, a server with Households refuses to deploy:

```sh
sudo mkdir -p /etc/parent-recap-deploy
echo CHECK_HOUSEHOLD=ph-XXXXXXXX | sudo tee /etc/parent-recap-deploy/deploy.env
```

Make it a Household of its own, signed up through an Invite Link whose only Recipient is a mailbox the maintainers keep for these checks, so every deploy mails that mailbox and no family. Ours is `ph-e106d09d` (signed up 2026-11-04). Don't remove it, and leave it out when counting Hosted Households.

A failed check exits 1 and says so; the run's logs are in `~ph-…/ParentRecap/logs/run-stderr.log`, and `sudo admin households` shows every Household.

Before a deploy changes anything, it takes a snapshot of the server's state: Bifrost's (`/var/lib/bifrost`, the Gateway Keys and their spend), the Brief relay's (`/var/lib/private/brief-relay`), the sign-up service's (`/var/lib/parent-recap-signup`, `households.json` and the Invite Links), their config in `/etc` (`bifrost`, `brief-relay`, `parent-recap-signup`) and every Household's home. It is one archive, `/var/lib/parent-recap-deploy/snapshots/<time>-<commit>.tar.gz`, that only root can read, since it holds every secret those do. The last 3 are kept, and also the one taken before the deploy that runs first came, which `--restore` (below) needs. When there isn't room for it and the deploy (1 GB beyond the snapshot), or it can't be written, the deploy stops there and changes nothing. The three services are stopped while their own state is archived, so a database isn't caught mid-write, and started again before the homes are, which are taken with no evening run running.

`sudo admin deploys` lists the deploys on disk, the last first, with `*` beside the one that runs, which one `admin rollback` would switch to, and the snapshots.

To switch back, from a deploy whose check failed, whose `gateway-setup.sh` failed partway (recorded as failed, as it may have changed some of the server), or one found bad later:

```sh
sudo admin rollback
```

It switches back to the deploy before the one that runs, by the record: it runs that commit's `gateway-setup.sh` again from its folder, so the program, Bifrost, the Brief relay, `admin`, the units, the Caddyfile and the sudoers file are that commit's again, the services restart, and every Household runs it from its next run. Its program is installed already, so it isn't installed again, unless `/usr/local/lib/parent-recap/<commit>` is gone. It says from which deploy to which, records the switch, and checks each service's `/health` and the 404; it doesn't run a Household's evening run, so read `sudo admin households` after the next one. Run again, it goes one further back; after a rollback and a new deploy, it goes back to what ran before that deploy. It refuses, changing nothing, when there is nothing to switch back to: no deploy recorded before the one that runs, a `current` set by hand, or the deploy before's checkout no longer on disk (deploy that one again by its commit). It refuses too while an evening run is running. Switched back to a commit from before `admin rollback` existed, its own `admin` has no `rollback`: deploy forward again with `sudo admin deploy`.

A release must not leave a Household's data unreadable to the release before it (ADR 0036); one that does says so in its changelog. Switching back from it also needs the state from before it:

```sh
sudo admin rollback --restore
```

It says what it will do and asks you to type `yes`. Then it stops Bifrost, the Brief relay and the sign-up service and each Household's evening timers, puts back the snapshot taken before the deploy that runs (each folder in it whole, unpacked beside it first and then swapped in), switches back as above, which starts the services again, and starts the timers again. What changed since that snapshot is lost: Briefs archived since, keys made since, and a Household that signed up since loses its line in `households.json`; its home, not in the snapshot, is kept, and it says so. A Household's home in the snapshot is skipped, by its label with the reason, when its user no longer exists (the Household was removed since) or holds another uid than the one the home was owned by: unpacked with that uid, the home would be readable by whoever holds it now, such as a Household that signed up since. The other folders are restored as usual. Without that deploy's snapshot on disk it refuses before asking. When a service won't stop, it restores nothing; when the restore or the switch fails, it starts the services and timers again and says what is restored, and running it again finishes it. A folder a restore cut short (by a power cut, say) left set aside, `.<name>.before-restore`, is put back by the next one.

Remove a deploy that isn't `current` and that you won't switch back to with `sudo rm -rf /usr/local/lib/parent-recap/<commit> /usr/local/lib/parent-recap-deploy/<commit>`, and an old snapshot with `sudo rm /var/lib/parent-recap-deploy/snapshots/<name>`. Deploying the same commit again installs it again in place, so there is nothing to switch back to.

**The morning's automatic deploy** (ADR 0045). Every morning at 10:00 Finnish time, `parent-recap-autodeploy.timer` runs `admin autodeploy run` as root. It fetches `stable` from the public repo, which the release workflow moves only to a tag whose tests passed and that is the highest version so far. When `stable` points at a release tag (`vX.Y.Z`) the server doesn't run, nor a later commit (a `deploy main` since, say), it runs `admin deploy vX.Y.Z` as you would, with the same refusals, snapshot and checks, and mails the maintainers (`MAINTAINERS_ADDRESS`, as the nightly check):

- **The checks passed:** the version it now runs, the one before, how the check Household's evening run ended, and that release's section of `CHANGELOG.md`.
- **A check failed, or `gateway-setup.sh` failed partway:** it runs `admin rollback` (without `--restore`) and mails the version it tried, which check failed, and whether the switch-back's own checks passed. A release that failed a check, or that you switched back from, isn't deployed again by itself, even when the switch-back was refused (an evening run still running): deploy it or its fix by hand.
- **The release needs the snapshot to switch back** (its changelog section carries the marker in CONTRIBUTING.md's "Releasing"): nothing is deployed, and it mails, once, that the release waits for a deploy by hand. Deploy it with `sudo admin deploy vX.Y.Z` when you can watch it.
- **Refused** (an evening run running or due, `admin households` marking a Household, no room for the snapshot, GitHub not answering): nothing changed, and it tries again the next morning. It mails only on the third day running a deploy was refused, and every third day after while it still is, with the last reason.

When `stable` is what runs, it does nothing and mails nothing. The mails carry no address, Kid's name or message text: versions, commits, check results and Household labels only. The deploys it makes are recorded in `admin deploys` as any other.

```sh
sudo admin autodeploy pause    # each morning's timer checks nothing and mails nothing
sudo admin autodeploy resume
sudo admin autodeploy status   # paused or not, and the last automatic attempt: when and how it ended
```

`admin households` says when automatic deploys are paused. Pause them before deploying by hand something you don't want replaced (it never replaces a later commit of `main`, only an older one), or while a bad release is being fixed. `autodeploy status`'s state is `/var/lib/parent-recap-deploy/autodeploy.json`. See the attempts with `journalctl -u parent-recap-autodeploy` and the next with `systemctl list-timers parent-recap-autodeploy`; `sudo admin autodeploy run` runs one now. A morning the server was down waits for the next morning. `gateway-setup.sh` installs the timer and turns it on, so a server deployed once by hand with a commit that has it deploys the next release by itself.

**Move a Household made before the shared program.** Until 2026-11-02 the sign-up installed the program in each Household's home (`~/ParentRecap/app` with its `runtime`, `wilma` and `bin`), and its evening job ran that copy. `admin households` and `admin remove` already work for it, through the shared program. To have it run the shared program too, on the server, with its label:

```sh
cd / && sudo -u ph-0123abcd -H -- /usr/local/lib/parent-recap/bin/parent-recap schedule install
sudo -u ph-0123abcd sh -c 'grep -q "^hosted:" /home/ph-0123abcd/.family/config.yaml || sed -i "1i hosted: true" /home/ph-0123abcd/.family/config.yaml'
sudo cat /home/ph-0123abcd/.config/systemd/user/parent-recap-daily.service    # ExecStart is /usr/local/lib/parent-recap/current/…
sudo rm -rf /home/ph-0123abcd/ParentRecap/{app,runtime,wilma,baileys,bin,plugin} /home/ph-0123abcd/.local/bin/parent-recap
```

The first line rewrites its evening job, at the same time, to run the shared program. The second adds `hosted: true` at the top of its config (`~/.family/config.yaml`, owner-only) when the line isn't there, as its user so the file keeps its owner and mode: a Household made before the sign-up wrote it (#669) reads as one on a family's own computer, and its Brief's footer says so. The last removes its own copy, and the link to it install.sh made, and keeps its archive and logs (`ParentRecap/*.md` and `ParentRecap/logs`). Its `~/.family/install-record.json` still names the removed copy, which nothing on the server reads first: the program looks beside itself. Then run its evening run and read `admin households`, as after a deploy.

**Invite a Household.** On the server, with the Recipients the family gave you and the language each reads the Brief in. It prints the link; send it over a private channel:

```sh
sudo admin invite --recipient parent@example.com:fi --recipient partner@example.com:en --days 30 --note "Virtanen family"
```

`sudo admin invite --help` lists its options and the languages a Recipient may read: `fi`, `en` and `zh`, which are reviewed, and the best-effort ones the page also offers, such as `ar`, `so` or `ru` (docs/config.md, "Reviewed and best-effort languages"). `--language` is the page's, any of the languages a Recipient may read, until the family picks another, and the link works for `--days`.

`--note` is optional, for the maintainers only: say whose link it is, such as `via Zhao 2026-11-06 #3` for one of a batch handed to whoever introduces families. It goes with the link into the Household's line in `households.json` and beside its user in `admin households` and `admin find`, and is never shown on the family's page. Keep it to what you would put in a log: a name, not an address or a password.

**The family's name.** The page also asks the family, as its first field and in its language, what to call them: a short name of their choosing, such as `the Virtanens` or `王家`, which it says only the maintainers see (#814). It is required, kept on one line and to 60 characters, and an address (anything with an `@`) is refused, so `admin households` stays free of addresses. When the Household is made it joins the note: its line in `households.json` holds `via Zhao 2026-11-06 #3 · 王家`, or the name alone for a link minted without a note, and `admin households` and `admin find` show it in the brackets. Links minted before this get it too, since the note is written at sign-up.

The link is a random code, kept with the Recipients and the note in the service's owner-only store (`/var/lib/parent-recap-signup/signup/invites/`). It works once, until it expires, and a Household made from it retires it, Recipients and all. A link that isn't good, or any other address under `/join/`, gets the same 404 as the rest of the server.

**A link with seats.** One link several families use, such as one handed to an organisation that introduces families, is minted with `--seats` and no `--recipient` (the command refuses both together, since each family types its own Recipients). The public link anyone may have is `--public` instead (see "The public Invite Link and the cap"):

```sh
sudo admin invite --seats 10 --days 90 --language en --note "via Moniheli"
```

Each sign-up through it makes its own Household, as through a one-seat link, and uses one seat; the families' sign-ups are told apart by a random sign-up id the page carries (`?s=` in the address of its steps), so several can sign up at once; at most 50 may wait between the page's two steps at a time, and the 51st is told to try again later. A seat is taken when the family posts its MyClub step and the Household starts being made, under a lock, so two families on the last seat can't both get it: the one too late sees the closed page. A sign-up that fails uses no seat: a wrong Wilma password never takes one, and a Household that isn't made gives its seat back. A service stopped or restarted while making one leaves its seat used: lower `used` in the link's file by hand if it matters. When its last seat is used or it expires, the link answers with a page in its language saying sign-up through it is closed and to write to hello@parentrecap.com, with HTTP 410. That page says the code was real; it is meant for a link already shared widely. A one-seat link that is bad, used or expired still gets the bare 404. A full or expired link with seats stays in the store, with nothing of a family in it, until a maintainer deletes its file. `admin households` lists, after the Households, each open link by its note (never its code) with its seats used and when it expires, such as `- via Moniheli: 7 of 10 seats used, until 2027-03-12 10:00 UTC`.

**The public Invite Link and the cap.** Anyone in Finland can sign up through one public Invite Link, shown on parentrecap.com and on the hosted Agent Connector's sign-in page, until the server hosts as many Households as it is sized for (#1176, ADR 0059). Mint it, or print it again, with:

```sh
sudo admin invite --public
```

It is a link with seats that never expires on its own and has no seats of its own: the cap alone stops it. Only one is open at a time, so running the command again prints the same link (and says it was open already); it takes `--language` and `--note` (`public` unless given) when it mints, and refuses `--seats`, `--days` and `--recipient`. It works as any link with seats: each family gets its own sign-up id, and its Household's note reads `public · the family's name`. `admin households` lists it as `- public: the public link, 7 signed up, no expiry`. To close it for good, delete its file in the store (`/var/lib/parent-recap-signup/signup/invites/`, the one with `"public": true`); the next `--public` mints a new one, with a new address.

The cap is on every link, the public one, those with seats and the one-seat ones alike: once the Households hosted, the Demo Household not counted and those being made counted, reach `HOSTED_CAP` (default 25), the page, its first step and its MyClub step all answer with a page in the family's language saying sign-up is closed for now and to write to hello@parentrecap.com, with HTTP 503, and nothing is made. A one-seat link stays good for when there is room. The MyClub step checks the cap and takes the link's seat under one lock, so two families can't both get the last place; a Household that isn't made gives its place back. `admin households` ends with `N of CAP Households: …`.

The sign-up that makes the count reach `HOSTED_ALERT` (default 20) mails the maintainers once, in the same mail as `admin signed-up`'s, under the subject `Parent Recap: 20 of 25 hosted Households used, a new one ph-…`: what is used and the options, raise the cap, pause, or grow the server first. The next sign-ups don't mail it again; a count that drops below it, by `admin remove`, and comes back mails it again.

Both are set, with `SIGNUP_URL` below, in the sign-up service's `/etc/parent-recap-signup/signup.env` (root, mode 0600), which `gateway-setup.sh` writes with `GATEWAY_HOST` and keeps the rest of on each deploy (a `rollback` to a release before #1176 doesn't: set them again). Change one, then restart the services:

```sh
sudo nano /etc/parent-recap-signup/signup.env   # HOSTED_CAP=30, HOSTED_ALERT=25, SIGNUP_URL=https://…/join/…
sudo systemctl restart parent-recap-signup parent-recap-agents
```

`HOSTED_CAP=0` pauses sign-up through every link. A value that isn't a whole number stops the sign-up service from starting (its journal says which), so read `systemctl status parent-recap-signup` after the restart. `SIGNUP_URL` is the public link as `admin invite --public` prints it: the hosted Agent Connector's code page then adds a line saying a parent not signed up yet can sign up there, the same for every address typed, so it says nothing of who gets a Brief (ADR 0058). Without it, or with one that isn't `https://`, the page has no such line.

**What a sign-up does.** The service signs in to Wilma with the login typed and reads the Kids before anything is made: a wrong password is said on the page, and the link stays good. The page then asks for each Kid's MyClub link; the checked answers, the Wilma password among them, wait for it in the service's memory only, for up to 30 minutes, after which the family signs in again. Each link given is downloaded once to check it, and one that doesn't open is said on the page; an empty one leaves MyClub off for that Kid. Then it makes the Household's user (`ph-` and 8 random hex digits, with a home only it can read, lingering so its timers run), mints its Gateway Key named after that user, and runs the shared `parent-recap signup household` as it (nothing is installed for it) with the answers, the Wilma login, the MyClub links and the key on its stdin. That writes the config (`hosted: true`, so each Brief's footer says it comes from the hosted version; Kids from Wilma with their MyClub links, the Recipients, the gateway as AI and sender, Wilma on, WhatsApp off, the calendar as an `.ics` in the email), the Wilma sign-in (its address, username and Kids in the config, its password as a token of the decrypt service, and no profile in the wilma CLI's own config, #1231), the key as a token of the decrypt service in an owner-only file (ADR 0061), and the evening job, which runs the shared program. Last, it runs `parent-recap run --first-brief` as the user, which makes the first Brief from the last three days, as the setup page's first Brief step does, even when nothing is new, and sends it to every Recipient in their language from `brief@parentrecap.com`. Each Household's Brief comes in the hour the family picked on the page, 16:00 to 21:00 (21:00 unless it picks another, #1410), at the slot of that hour, in 5-minute steps, that the fewest Households have, so the runs don't all start at once. If the evening run started first because its slot came up just then, the first Brief waits for it to end. A step that fails, the first Brief included, takes back the user with its home and jobs and the key, and the link stays good. The page then says the first Brief was sent and when the next ones come, and, when a Recipient is on Hotmail or Outlook.com, to look in Junk and mark it "Not junk" once. Only the user name, its evening time and the note, the link's joined with the name the family gave, are kept in the store's `households.json`. Last, the service runs `sudo admin signed-up ph-…`, which mails the maintainers (`MAINTAINERS_ADDRESS`, as the nightly check does, from `brief@parentrecap.com` with the relay's SMTP credentials, counted in the day's quota) the new label, its note with the family's name and the time its Brief comes, and nothing else: no address, no Kid's name, no Source login. A mail that can't go is logged in the service's journal (`The maintainers weren't mailed of Household ph-…`) and the Household stays made; `admin households` lists it all the same.

**A family replaces a sign-in itself (#1360).** When a parent changes their Wilma, Eepos or eVaka password, the Brief says that Source refused the sign-in and links to `https://<gateway>/signin`, a page of the sign-up service (ADR 0067, `family_brief/signup/signin.py`), so no maintainer has to be told a password. There is nothing to do on the server.

- **What the parent does.** They type an address that gets the Household's Brief, then the 6-digit code mailed to it, pick one of the Wilma, Eepos and eVaka sign-ins the Household already has, and type a username and password. The page answers the same for any address; only a Recipient of exactly one Household is mailed a code (10 minutes, 5 tries, 3 an address an hour, each one of the confirmation mails' 30 a day), and never the Demo Household's addresses. An address in two Households' Briefs gets none: change that Household's config by hand.
- **What the service does.** To know whose Brief an address gets it runs `parent-recap signup signin` as each Household's user, and keeps the answer 10 minutes. It signs in with what was typed at once, as the sign-up does, Wilma's through the Finnish proxy. If that works and shows the same Kids, the same command, given the new sign-in on its stdin, stores the password as a token of the decrypt service and puts the username in the config in the old one's place; the old username's password is deleted. Otherwise the page says why (a wrong password, no answer, other Kids) and the old sign-in stays, as it does when saving fails partway. Then every Recipient is mailed once, in their language, which Source's sign-in was replaced and from which address, with no username or password in it.
- **Its limits.** 5 sign-ins a code, 10 a Household in 24 hours whoever asks, one at a time a Household, and 30 pages an hour from one IP address. They are counted in memory, so a restart of the service starts them again.
- **What still comes to us.** A family whose Kids at the Source changed, such as a new child: the page tells them to write to us. And one whose Wilma asks for a two-step code, which the page has no field for, as the sign-up page has none: it only says Wilma couldn't be read.
- **Its mail** goes through the Brief relay under `AGENTS_MAIL_KEY`, as the hosted Agent Connector's does (see "The hosted Agent Connector"). Without the key the service's journal says so, `/signin` answers 404 and the sign-up works on.

**See every Household's status.** On the server; it reads nothing of a Household's messages, so any maintainer may run it:

```sh
sudo admin households
```

For each Household in `households.json` it runs `parent-recap signup health` as the Household's user, and prints its user with its Invite Link's note in brackets, such as `ph-0123abcd (Virtanen family)`, the time its Brief comes, when its last run ended and how, how long it took and its peak memory (from `last-run.json` beside its `state.json`), such as `last run 2026-10-30 18:00 UTC, ok, 7 s, 180 MB`, and each of `doctor`'s checks by its key with ✅, ⚠️ or ❌, run then without the model's test call. A last run that failed is marked ❌, a run not ended an hour after its time ⚠️ overdue, one whose last run or `doctor` named a cause for what it couldn't read ⚠️ with that cause on a line of its own, such as `cause: wilma: Finnish egress unreachable` (see "The Finnish egress for Wilma"), and a Household whose program is older than the command ❓. It prints no message text, subject, address or Kid's name, not even doctor's words, which name them. Its summary line counts the Households of the sign-up's cap, the Demo Household not counted, such as `7 of 25 Households: 0 failed, 0 overdue, 0 unknown` (see "The public Invite Link and the cap"). It exits 1 when any Household is marked. Last, when the server waits for a reboot to apply updates (the file `/run/reboot-required` exists, which Ubuntu's [Server documentation](https://ubuntu.com/server/docs/how-to/software/upgrade-your-release/) says means a reboot is needed), it says `Reboot pending: the server waits for a reboot to apply updates`. Every night the server checks this for you and mails what is wrong (see "The nightly check").

**See and change one Household.** A Household's Recipients and MyClub links are set by its sign-up; a family without a computer asks the maintainers to change them (#782). On the server, with its label:

```sh
sudo admin household ph-0123abcd             # what it has
sudo admin household ph-0123abcd recipients  # change its Recipients
sudo admin household ph-0123abcd myclub      # change its Kids' MyClub links
```

Each runs the shared program as the Household's own user (`signup show`, `signup recipients`, `signup myclub`), so its config keeps its owner and mode. Root runs it, not the sign-up service's user, which may read no MyClub link. A label that is no Household's in `households.json` is refused.

- **What it has.** Its Recipients, each with its language, and the Weekend Picks' own (`weekend_to`) when it has any; its Kids as Wilma gave them (or as the family named them, without Wilma), each with its MyClub links, one a line, or `none`. It holds addresses, Kids' names and links, which are secrets: read it on the server, never paste it (see "What can be pasted").
- **Recipients.** It prints the list it has and asks for the new one, one `ADDRESS[:LANGUAGE]` a line (any language the sign-up page offers, as its prompt lists them; without one, the Household's language), the parent first, an empty line to end. They are asked for, never given on the command line, because `sudo` logs each command line to the journal, as `key new` asks for the holder's email. It shows the change and writes it only after `yes`, as the sign-up writes it; `weekend_to` stays as it was. Then it binds the Household's Gateway Key to the new list as `doctor` does (see "Binding changed Recipients and sending the link again"): a key the sign-up made isn't bound, so nothing changes at the relay. Last, `admin` disconnects each agent whose connection an address no longer among the Recipients confirmed, and says how many (see "Agent connections"); when the config can't be read then, it says the agents weren't checked and exits 1.
- **MyClub.** It asks for each Kid in turn: paste their links, one per club (#810), separated by spaces or one a line until an empty line, which take the place of what the Kid has; press Enter to keep what the Kid has, or type `none` to turn MyClub off for that Kid. Each new link is downloaded once to check it, as the sign-up does; one that doesn't download, isn't MyClub's or is another Kid's stops it with nothing written. It shows the change and writes it only after `yes`.

The Household's next run, and its next `admin households`, use what was written. A Kid comes from Wilma, so none is added or removed here; the evening time is "Move a Household's Brief to another time".

**The time a Household's Brief comes.** The time `admin households` shows is the Household's own, from its config (`schedule` in `~/.family/config.yaml`, in its `timezone`), which its evening timer follows and `signup health` reports; `admin deploy`'s refusal while a run is due soon reads the same. The time in its line in `households.json` is only the slot the sign-up handed out, which later sign-ups skip. It is shown instead only when `signup health` says no time: a program older than #780, or a config that won't load.

**Move a Household's Brief to another time.** There is no `admin` task for it. On the server, with its label and the new time (here 16:00, in the Household's `timezone`), as the Household's user, so its config keeps its owner and mode:

```sh
cd / && sudo -u ph-0123abcd -H -- /usr/local/lib/parent-recap/current/app/.venv/bin/python -I -c 'import yaml; p = "/home/ph-0123abcd/.family/config.yaml"; d = yaml.safe_load(open(p, encoding="utf-8")); d.setdefault("schedule", {}).update(daily_hour=16, daily_minute=0); open(p, "w", encoding="utf-8").write(yaml.safe_dump(d, allow_unicode=True, sort_keys=False))'
cd / && sudo -u ph-0123abcd -H -- /usr/local/lib/parent-recap/bin/parent-recap schedule install
```

The first line sets the time in its config, written as the sign-up writes it. The second reinstalls its evening job at that time and prints it (`Brief: every day at 16:00`). `sudo admin households` then shows the new time. Its line in `households.json` keeps its old slot, which stays taken; that is harmless.

**How long a Household's archive is kept.** After each evening run, the program deletes the Household's Briefs, messages and Weekend Picks of evenings more than 30 days ago, and the lines of its logs written before then (ADR 0057). To keep another number of days for one Household, set `archive.keep_days` in its config as above, here 60, as its user; its next evening run deletes by it. Say so in SECURITY.md's "The hosted version" when it changes for every Household.

```sh
cd / && sudo -u ph-0123abcd -H -- /usr/local/lib/parent-recap/current/app/.venv/bin/python -I -c 'import yaml; p = "/home/ph-0123abcd/.family/config.yaml"; d = yaml.safe_load(open(p, encoding="utf-8")); d.setdefault("archive", {}).update(keep_days=60); open(p, "w", encoding="utf-8").write(yaml.safe_dump(d, allow_unicode=True, sort_keys=False))'
```

**Find a Household.** Only its note, its Invite Link's with the name the family gave, says which family a label is. When a parent asks about their Brief, or a family on its own computer about its Gateway Key, find it from a Recipient address they give, or the holder's name:

```sh
sudo admin find parent@example.com
sudo admin find Korhonen
```

It searches two things and prints what matched in each:

- **Hosted Households.** It reads each Household's config (`/home/ph-…/.family/config.yaml`, which root can read) with the shared program's Python, and prints the label of each Household whose Brief or Weekend Picks Recipients include the address (the whole address), ignoring case, with its Invite Link's note in brackets, such as `ph-0123abcd (Virtanen family)`, and nothing else of its config. It follows no link in a Household's home, `.family` or config, since a Household's user can make one.
- **Gateway Keys.** Each key whose `description` (who holds it, with the holder's email when `key new` was given one) or one of the addresses bound to a key made on request (`bindings.json` in the relay's state directory) holds the text, ignoring case, is printed with its `admin keys --addresses` line (made, last used, spend) and, for a key made on request, its addresses. A Hosted Household's key (named `ph-…`) is followed by that Household's lines from `admin households`. It never prints a key's value.

When one of the two can't be searched, such as Bifrost not answering, it says why and still prints the other. It exits 1 only when neither a Household nor a key matched.

**Remove a Household.** On the server, with the Household's label, its user as `ls /home`, `admin households` and the sign-up's log show it:

```sh
sudo admin remove ph-0123abcd
```

It prints each step as it goes: first every agent the Household connected disconnected (see "Agent connections"; when that can't be done, nothing is removed), then the evening jobs removed by the shared program run as the Household's user, its Gateway Key revoked on the admin API, its user deleted with its home (and so its config with its MyClub links, Wilma sign-in, key file, archive of Briefs, and the `state.json` and `last-run.json` that `admin households` reads), and its line taken off the store's `households.json`, which frees its evening slot and takes it off `admin households`' list. The shared program stays, for the other Households. Outside the backups below, nothing of the Household stays on the server but log lines that held nothing of the family: the journal's lines naming its label, and Bifrost's per-request token counts and cost. Its home, with everything in it, stays in the deploy snapshots taken before the removal, which only root can read, until they are pruned, up to 4 deploys later (see "Upgrade, check, switch back"); `rollback --restore` never brings it back. It also stays in the weekly boot volume backups (ADR 0037) for up to 4 weeks, until the last one taken before the removal expires 28 days after it was taken (see "Backups"). A label that is no Household's is refused and nothing is touched. If a step fails, such as the admin API not answering, it stops there and says so; the Household stays on the list, and running the command again does the rest. Jobs its program couldn't remove go with its user anyway, since deleting the user ends everything running as it.

It runs `parent-recap signup remove` as the sign-up service's user with Bifrost's admin login on its stdin, never in its environment or on its command line: `sudo` writes the variables it keeps for a command into its log line, which the assistant's read-only login can read (#1091). Until #1091 it kept them in the environment, so the password of each `admin remove` before it is in the journal and in `/var/log/auth.log`: see "Rotate the admin password".

**Sudo.** The service's user may run, as root, only `household-user add|remove ph-…`, which refuses any other name, and `admin signed-up ph-…`, which takes only a Household's label in `households.json` and mails what is above (#814); it can't read the SMTP credentials or the maintainers' address itself. As a member of `parent-recap-households`, the Households' group, it may run only its own commands, with exactly their arguments (`signup.sudoers`): the shared `parent-recap` with `signup household`, `run --first-brief`, `signup health`, `schedule uninstall` or `signup signin`. A Household's user can't change that program, which root owns. So a bug in the sign-up service can't read a Household's Wilma password, MyClub links or Gateway Key; `signup signin` gives back its Recipients, its sign-ins' places and Kids, and a username only when two sign-ins look the same, never a password. It could still replace a sign-in, and rewrite a Household's config, its Recipients among them, through `signup household`, and so have a first Brief, made from the last three days' messages, sent to an address of its choosing. A password or key never goes on a command line.

**What it logs.** One line a sign-up (`journalctl -u parent-recap-signup`): the Household's user and evening time, or why the sign-up wasn't taken. Never a request's address, which carries the code, or its body, which carries the Wilma password. For a sign-in replaced on `/signin`, or not, one line with the Household's label, the Source and how it ended, never who asked or a username.

**Agent connections.** A Hosted Household's parent can connect their own AI agent, such as ChatGPT, to the hosted Agent Connector, confirming it with a code mailed to one of the Household's Recipients (ADR 0058). Each connection is a grant in the Agent Connector service's state, `/var/lib/parent-recap-agents/grants.json`, which deploy snapshots hold: its Household, the client, the address that confirmed it, when it was made and last used, and its tokens as hashes only. A connection ends 30 days after its code, and is deleted with its tokens at the next sign-in after that. On the server:

```sh
sudo admin agents                                # every Household's connections
sudo admin agents ph-0123abcd                    # one Household's
sudo admin agents revoke ph-0123abcd g-0123abcd  # disconnect one, by its grant
sudo admin agents revoke ph-0123abcd --all       # disconnect all of the Household's
```

`agents` prints one line a connection, oldest first: the Household's label, the grant (`g-` and 8 hex digits), the client's name as the client gave it (shortened, an address in it as `<address>`), when it was connected and last used, in UTC, and `confirmed by <address>`, never the address itself, a Kid's name or a token, so it can be pasted (see "What can be pasted"). `agents revoke` deletes the grant with every token of it, so the agent's next call gets 401 and the parent must connect it again with a new code; a grant that isn't that Household's is refused. Use it when a family asks, or at once when a token may have leaked. `admin remove` disconnects all of a Household's agents first, and `admin household … recipients` those an address taken off the Recipients confirmed. A server without the service has no grants file: `agents` says no agent is connected. `rollback --restore` brings back the grants file as the snapshot had it, connections revoked since among them: run `agents revoke` again for those after a restore.

## The hosted Agent Connector

Each tool's arguments and results, for app directory reviewers: [docs/agent-connector-tools.md](../../docs/agent-connector-tools.md).

A Hosted Household's parent reads its archive from their own AI agent, such as ChatGPT, through the remote MCP server at `https://<gateway>/mcp` (ADR 0058, #1151). It is its own service: the `parent-recap-agents` unit (`parent-recap agents serve`, `parent-recap-agents.service`), under its own system user `parent-recap-agents`, on `127.0.0.1:8083`, with its state in `/var/lib/parent-recap-agents` (the grants file of "Agent connections"). `gateway-setup.sh` installs all of it with the shared program, and checks it answers on `/health`.

- **Routes.** Caddy sends `/mcp`, `/.well-known/oauth-*` and `/oauth/*` (its sign-in) to it. `/mcp` takes a POST with one JSON-RPC message and answers with JSON, never an event stream; `GET /mcp` answers 405, and any other path 404. A request without a token of a standing grant, for this server's `/mcp`, gets 401 with `WWW-Authenticate: Bearer resource_metadata="https://<gateway>/.well-known/oauth-protected-resource"`.
- **Sign-in** (#1153, `agent_oauth.py`). Its own OAuth 2.1 server, issuer `https://<gateway>`: Protected Resource Metadata at `/.well-known/oauth-protected-resource` (and `…/mcp`), Authorization Server Metadata at `/.well-known/oauth-authorization-server`, the pages at `/oauth/authorize`, tokens at `/oauth/token`, Dynamic Client Registration at `/oauth/register`, and the link in the connection mail at `/oauth/disconnect`. Authorization code with PKCE S256 only, `iss` in every redirect back. `resource` is `/mcp`, the one resource it protects: a missing one, the bare origin or a trailing slash is taken as `/mcp` (the OpenAI Platform's tool scan sent one of them, #1156), and any other is refused with `invalid_target` and logged with the value asked for. There is no `/.well-known/openid-configuration`: [OpenAI's Authentication page](https://developers.openai.com/apps-sdk/build/auth) takes either it or `oauth-authorization-server`, and the [MCP authorization spec](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization) has clients support both. ChatGPT comes as its Client ID Metadata Document, `https://chatgpt.com/oauth/client.json`, which the service fetches (HTTPS, 16 KB, 5 seconds, no redirect, public addresses only) and keeps an hour; its `redirect_uris` are taken exactly, except that an HTTP one to `localhost`, `127.0.0.1` or `::1` is taken on any port with the same host and path (RFC 8252 section 7.3), as Claude Code lists `http://localhost/callback` and comes back on a port of its own each session (#1198). The token endpoint still wants the very redirect URI the code was issued for. The parent types an address; the page answers the same whatever it is, and then the service asks each Household's `agent-connector` for its Recipients (the same command, a request no agent can send, kept 10 minutes), and only to a Recipient of exactly one Household mails a 6-digit code (10 minutes, 5 tries, 3 an address an hour) in their language. After the code and a consent page, it makes the grant and mails that address which agent was connected, with a link that disconnects it. An access token lasts an hour; a refresh token is rotated on each use and lasts at most 30 days from the code, and one used twice disconnects its grant.
- **Its mail** goes through the Brief relay's `POST /v1/agents/mail` on localhost, which Caddy doesn't route, under `AGENTS_MAIL_KEY`: `gateway-setup.sh` makes it once in `/etc/parent-recap-agents/mail.env` (root's, mode 0600), and this unit, the relay's and the sign-up service's, for its `/signin` page, read it. Each code is one of the confirmation mails' 30 a day (`MAILS_PER_DAY`, "Send-only keys on request"): past them, no code is sent that day, and the page still says the same. The connection mail follows a counted code, so it isn't refused. Without the key or `GATEWAY_HOST` the service exits 78 and isn't restarted.
- **The one command.** It answers `initialize` and `ping` itself. For `tools/list` and each tool call it runs `sudo -u ph-XXXXXXXX /usr/local/lib/parent-recap/bin/parent-recap agent-connector` with that one request on stdin, and passes back the answer. Its line in `signup.sudoers` lets `parent-recap-agents` run exactly that, with no other argument, as a member of `parent-recap-households`, and nothing else, as root or anyone. So it reads no Household's files itself, and `agent-connector` reads the archive, through the AI filter for agents, and writes only its count of calls and when `refresh` last read. A Hosted Household's `refresh` reads Wilma only, through the home proxy as the evening run does, at most once every 15 minutes per Household (ADR 0060), and its other tools reach back only as far as its archive keeps (30 days, ADR 0057).
- **Isolation.** The sudoers line lets it run the command as any Household: which Household a request reads is the Household of its bearer token's grant, and nothing else. That mapping is what keeps one family's agent out of another's archive.
- **Limits.** Per connection 60 calls an hour and 500 in 24 hours, then 429 with a short reason. One call at a time per Household: another waits up to 5 seconds, then gets 429. 30 seconds a call, 90 for a `refresh`: one that runs longer is stopped and the agent told. At most 4 calls at once on the server: a fifth waits as long, then gets 429. Per IP address an hour: 30 requests to the sign-in's pages, 1000 to the token endpoint (high, so that an agent's company that refreshes many families' connections from a few addresses isn't throttled; OpenAI publishes the address ranges ChatGPT calls from, [Apps SDK, Authentication](https://developers.openai.com/apps-sdk/build/auth)) and 10 registrations, counted in memory under a hash keyed anew at each start, so no IP address is stored.
- **What it logs** (`journalctl -u parent-recap-agents`): only a call that failed or ran out of time, with the Household's label, each connection made or disconnected, with the Household's label and the grant, a resource the authorize page refused, with the value asked for, and each refused token request. That one logs one line, `A token request was refused: <why> (grant …, issued to client …, asked by client …)` (#1357): another client than the code or refresh token was issued to, another redirect URI or none, a verifier that doesn't match, a code or refresh token that has expired, was used before or isn't known, or another resource. The grant is the one the line about the connection being made names; it and the client it was issued to are `unknown` when the code or refresh token isn't known, as once its grant is gone, or when the request was refused before its code or refresh token was redeemed and that one couldn't be used any more. A client id or resource that isn't a plain URL or an id the service made is logged only as `one that isn't logged`, since it could hold anything. Past the token endpoint's limit it logs one line a minute per IP address, without the address. That line never has a code, a token, a verifier or an email address, and no line has a tool's arguments or an answer. Only the authorize page's line has a value as the client sent it, the resource, cut at 200 characters. How often a Household's agent calls each tool is counted in its own home, as on a family's computer.

### The Demo Household

A Hosted Household with two made-up Kids and no Source (CONTEXT.md, ADR 0058, #1155), for ChatGPT's app reviewers, who can't get a mailed code, for our own end-to-end checks and for videos. On the server:

```bash
sudo admin demo            # makes it, once; prints its label
sudo admin demo password   # asks demo@parentrecap.com's password twice, at least 12 characters
sudo admin demo password review@parentrecap.com   # the second reviewer address's own password
```

- **What it is.** `demo` runs `parent-recap signup demo` as the sign-up service's user, which makes a Household's user as a sign-up does and runs `signup household` as it with `{"demo": true}`: a config marked `hosted` and `demo` (`demo/hosted.py`), with one Recipient, `demo@parentrecap.com`, no Source, no Wilma sign-in and no Gateway Key. Its evening job, at 00:05 Helsinki time, writes its fixture archive instead of running the evening run (`demo/hosted.yaml`): the last seven evenings, dated from that day, with the two Kids' Wilma exams in the coming week, MyClub events, teacher and class messages, one Held-back Message, each evening's Brief, all in English. It reads no Source, calls no model and sends nothing. Run again, `demo` only prints the label of the one there is.
- **Its passwords.** Only the Demo Household's agent signs in with a password: on the authorize page, its two reviewer addresses, `demo@parentrecap.com` and `review@parentrecap.com` (#1242, for an app directory that wants two test users, as Muse does), are each asked for their own password instead of a code, and only once one is set; every other address gets the code page as before, and a password posted for one is refused. `demo password [review@parentrecap.com]` asks one on the terminal, never on the command line, which `sudo` logs, and keeps only its PBKDF2 hash in the grants file, so `rollback --restore` brings back the passwords the snapshot had; it refuses any other address. A new password disconnects only the agents that address connected with the old one. Both addresses sign in to the same Household, whose one Recipient is `demo@parentrecap.com`, so changing its Recipients with `household … recipients` disconnects `review@`'s agents too. Give the reviewers the addresses and the passwords in the app's submission, never in the repo. No code or connection mail is sent to either.
- **Left out.** households.json marks it `"demo": true`. `admin households` names it on a line of its own without a mark, runs no `signup health` as it and leaves it out of its counts; so the nightly check never mails it. `deploy`, `rollback` and the morning's automatic deploy neither wait for its job nor run it, and it can't be `CHECK_HOUSEHOLD`. `household ph-…` shows it; `remove ph-…` removes it, with its passwords.

## The Agent Relay

A local Household's cloud agent reaches the Agent Connector on the family's own computer through the gateway, which forwards encrypted bytes it can't read (ADR 0062, #1246). #1260 is the forwarding, #1261 the computer's certificate and #1262 the agents' sign-in with signed tokens; the computer's checking of tokens, the resident process and the switch in `manage` come in the tickets after them. **It is off**: nothing of it runs until a maintainer turns it on below, and no family's program opens the connection yet.

- **The computer's connection.** The family's computer opens one connection to `https://<gateway>/v1/relay/connect` (Caddy sends it to the `agent-relay` unit on `127.0.0.1:8084`), with its Gateway Key in `x-api-key` and `Upgrade: parent-recap-relay`. The key must be an active Bifrost virtual key, as for the Brief relay, and is checked again every 5 minutes, so `admin key off` closes the connection. The answer, `101 Switching Protocols`, names the Household's relay hostname in `x-relay-host`: a random 12-character label under `relay.parentrecap.com`, made the first time the key connects and kept for that key in `/var/lib/agent-relay/relay-hosts.json` (the key's Bifrost id to the label), so it stays the same across reconnects, restarts and deploys. It is random because certificates are published in Certificate Transparency logs. A newer connection with the same key replaces the older one. After the 101, frames go both ways (`agent_relay.py`'s `HEADER`): a stream opened, its bytes, its end, and a ping every 30 seconds; a connection silent for 90 seconds is closed, and the computer reconnects. Reloading Caddy closes the connections too.
- **The agents' connections.** An agent's TLS connection for `<label>.relay.parentrecap.com` arrives at `AGENT_RELAY_SNI_LISTEN` as it is. The relay reads the server name in its ClientHello and, when that Household's computer is connected, opens a stream over the computer's connection and passes the bytes both ways, the ClientHello first, at most 100 streams a computer at once. Any other name, or one whose computer isn't connected, is closed without an answer. The relay has no certificate for relay names, and none is ever made: the computer holds its own, so TLS ends on the computer.
- **The computer's certificate (#1261).** The computer gets the certificate for its relay hostname from Let's Encrypt itself (`family_brief/relay_certificate.py`), with ACME's TLS-ALPN-01 challenge: Let's Encrypt opens a TLS connection to the hostname on port 443 with the ALPN protocol `acme-tls/1`, which reaches the computer through the forwarding above like any agent's, and the computer answers it with a one-off certificate. So the key is made on the computer and never leaves it (Let's Encrypt gets only a CSR), and the gateway needs no plain-HTTP route and no DNS credentials. Each computer has its own ACME account, without an email address. It renews once two thirds of the certificate's lifetime has passed (30 days before a 90-day one expires), retries a failure after an hour, doubling up to once a day, and keeps its state in `~/.family/relay/certificate.json` for `doctor`. The relay needs nothing more for it than the forwarding on 443; a CAA record on `parentrecap.com` or `relay.parentrecap.com`, if one is ever added, must allow `letsencrypt.org`. Let's Encrypt allows 50 new certificates a week for `parentrecap.com`; renewals don't count.
- **The agents' sign-in (#1262).** An agent signs in on the hosted Agent Connector's own sign-in, naming the Household's address, `https://<label>.relay.parentrecap.com/mcp`, as its `resource`. The service asks the relay on `127.0.0.1:8084` which Gateway Key the computer connected for that name has (`GET /v1/relay/household?host=…`, answered only while it is connected), then the Brief relay which addresses bound to that key confirmed (`POST /v1/agents/recipients`), and mails the code only to one of those. A key made by hand is bound to none, so its Household can't sign in. Both are on localhost, which Caddy doesn't route, under `AGENTS_MAIL_KEY`. The access token is signed (`family_brief/relay_tokens.py`): for an hour, scope `read`, that address as its audience, naming its grant and nothing of the family; the service signs it with an Ed25519 key it makes the first time in `/var/lib/parent-recap-agents/token-key`. The refresh token stays in the grants file, as a Hosted Household's. Every 2 seconds the relay reads from the service (`GET /v1/relay/grants`) the public key and each relay Household's grants that stand, and sends each connected computer its own, when it connects and whenever they change, so a grant revoked by its disconnect link, by a reused refresh token or by `sudo admin agents revoke <relay hostname> …` stops working on the computer in moments. `sudo admin agents` lists a relay Household's agents under its relay hostname. Relay Households' sign-in is on only while `/etc/agent-relay/agent-relay.env` exists (the service reads its `AGENT_RELAY_DOMAIN`); without it, a sign-in naming a relay address gets `invalid_target`, and a Hosted Household's sign-in doesn't change either way. Losing the key file only means a new one: the computers get its public key at once, and agents get new tokens at their next refresh.
- **A family turning it off (#1265).** `parent-recap setup relay off` on the computer stops its resident process, then sends `DELETE /v1/relay/connect` with its Gateway Key on the same route. The relay closes that key's connection, has the agents service revoke every grant of the Household's hostname (`POST /v1/relay/revoke` on `127.0.0.1:8083`, under `AGENTS_MAIL_KEY`, which Caddy doesn't route), and then forgets the hostname in `relay-hosts.json`, so turned on again the computer gets a new address. While the grants can't be revoked the hostname is kept and the computer gets 503, and the family runs `off` again. `journalctl -u agent-relay` logs `relay released household=<key name>`. Turning it on (`setup relay on --agreed`, after its notice) also releases any address left from before, so no agent connected to an earlier address reaches the computer again.
- **Rate limits (#1267).** So that one computer or agent can't load the gateway. Per key: at most 60 connections an hour, 10 at once in a burst, counted by the key as sent before Bifrost is asked; past that the computer gets `429` with `Retry-After` and waits. Per hostname: at most 120 agent streams a minute, 60 in a burst; past that a stream is closed unanswered, as for an unknown name. Per hostname, both ways together: 1 MiB a second, 8 MiB in a burst; past that the bytes wait rather than being cut. A stream whose agent stops reading is closed once 4 MiB wait for it, so it can't hold up the Household's other streams; the computer does the same for its own server. Each can be changed in the settings file (`AGENT_RELAY_CONNECTS_PER_HOUR`, `AGENT_RELAY_CONNECT_BURST`, `AGENT_RELAY_STREAMS_PER_MINUTE`, `AGENT_RELAY_STREAM_BURST`, `AGENT_RELAY_BYTES_PER_SECOND`, `AGENT_RELAY_BYTE_BURST`) and `systemctl restart agent-relay`.
- **What it keeps and logs: metadata only.** Only the hostnames file, and per key its name, whether its computer is connected and when it last connected and disconnected (`relay-connections.json`, for `admin relay`). `journalctl -u agent-relay` has, per Household (the key's name), when its computer connected, was replaced and disconnected, when a limit cut it off (`relay limited household=… limit=…`, at most once a minute each), and for each stream its byte counts in and out and how long it lasted. Never a key, an agent's address or any byte of a stream, which it can't read anyway: TLS ends on the computer. A test sends a marked question and answer through the gateway and the computer and finds neither in any log or file of either (`test_agent_relay_connector.py`).
- **Seeing it (#1266).** `sudo admin relay` lists each relay Household: its hostname, its Gateway Key's name, whether its computer is connected now (since when) or when it last connected and disconnected, and its agents, as `admin agents` lists them. When `agent-relay` isn't running it says so and shows no computer connected. `sudo admin relay revoke <relay hostname> GRANT|--all` disconnects one or all of its agents, as `admin agents revoke` does. On the family's computer, `parent-recap doctor` shows whether the relay is on and its address, whether the computer is connected to the gateway, the certificate's expiry and how many agents are connected (the grants the relay last sent it), each with what to do when it's wrong. The resident process keeps that in `~/.family/relay/connection.json`: times and counts only.

```bash
sudo admin relay                                                   # every relay Household
sudo admin relay revoke k3f9x2abcd12.relay.parentrecap.com --all   # disconnect all its agents
```

- **When the computer can't be reached.** The agent's connection fails at the gateway and nothing answers in its place (ADR 0062). The Agent Connector's instructions, which the agent gets each time it connects, say that this means the family's computer is off, asleep or offline, or the relay was turned off (each tool's description repeats it), and that a family with a Hosted Household can also add the hosted connector for the school Sources; the two are not merged.

**Turning it on** needs three things a maintainer sets up by hand, once:

1. **Its own public IP** (ADR 0065). Caddy holds port 443 on every address of the server, and relay names need it too, for agents and for Let's Encrypt's TLS-ALPN-01 challenge. So relay names get an address of their own, and Caddy's traffic isn't touched. In Oracle's console, on the VM's VNIC: add a secondary private IP, and put a new **reserved** public IP on it (an ephemeral one can't go there). The subnet's security list already lets in 443. Oracle says a reserved public IP carries no charge.
2. **DNS.** A record `*.relay.parentrecap.com` pointing at that public IP, at Porkbun. No AAAA: the gateway has no public IPv6 address.
3. **The settings.** Copy `agent-relay.env.example` to `/etc/agent-relay/agent-relay.env` (root's, mode 0600), set `AGENT_RELAY_PRIVATE_IP` to the secondary **private** IP, and run `gateway-setup.sh` again (or `sudo admin deploy`), which enables and starts `agent-relay` once the file is there. Check with `systemctl status agent-relay` and `journalctl -u agent-relay`.

While the relay runs, `agent-relay-net` keeps the address on the server's interface and three firewall rules: what arrives on port 443 of that address goes to the relay's port 8085, that port takes only such connections (and the tailnet's), and one source address may have at most 200 open at once. The unit adds the rules when the relay starts, so also after a reboot, and removes them when it stops. A relay that doesn't start doesn't fail a deploy: the nightly check mails it.

To turn it off: `sudo systemctl disable --now agent-relay` and remove the settings file; the computers' connections close and their names stop reaching them (Caddy answers on that address then, with no certificate for them).

## The hosted secrets service

Every secret a Hosted Household holds is to be stored encrypted with one key in OCI Vault, which the VM never stores, so a copy of a backup or snapshot exposes none (ADR 0061, #1126). The program's secrets interface uses the service for the Source passwords, the Gateway Key (#1230, below) and the Wilma password (#1231, below). This is the service and what it needs on the server. The key, vault, dynamic group and policy are step 12 of "Building the server".

**The service.** `secrets_service.py`, root's, listens on `/run/parent-recap-secrets.sock` (`parent-recap-secrets.socket`, mode 0660 for the group `parent-recap-households`, so only a Household's user, and root, can connect). `gateway-setup.sh` installs it with the OCI SDK and its packages in a venv of its own, from `secrets-requirements.txt` (prebuilt packages only, each with its SHA-256 checksums, installed with `pip --require-hashes`: how to move the pins is at its top), `/usr/local/lib/parent-recap-secrets/venv`, and starts it on the first call. It learns who is calling from the kernel (`SO_PEERCRED`), not from the request: the caller's uid must be that of a user named `ph-XXXXXXXX` in the group `parent-recap-households`, as `household-user` makes each Household's, and that name is the Household's label. Anyone else is refused every request but `ping`.

**What it takes.** One JSON line a connection: `{"op":"encrypt","plaintext":<base64>}` answers `{"ok":true,"token":"pr1:ph-XXXXXXXX:<ciphertext>"}`; `{"op":"decrypt","token":…}` answers `{"ok":true,"plaintext":<base64>}`; `{"op":"ping"}` answers `{"ok":true}` without asking Vault. A token names its Household, and Vault gets that label as the associated data of both Encrypt and Decrypt. Decrypt refuses a token whose label isn't the caller's before Vault is asked, and Vault refuses it too: a ciphertext decrypted with other associated data, or none, fails with `400 InvalidParameter` (tested on our key, 2026-12-13). So a token copied from another Household and relabelled still decrypts to nothing. A plaintext may be up to 16 KB.

**Its settings.** `/etc/parent-recap-secrets/vault.env` (root's, mode 0600, names in `vault.env.example`): `KEY_ID` and `CRYPTO_ENDPOINT`, which `gateway-setup.sh` writes from `VAULT_KEY_ID` and `VAULT_CRYPTO_ENDPOINT` (step 12). Without them the service exits 78 and every call fails: the nightly check says so.

**The metadata endpoint.** The service asks Vault as the VM's instance principal, with the token the metadata endpoint at `169.254.169.254` gives ([Getting Instance Metadata](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/gettingmetadata.htm): it listens there on IPv4 and dual-stack VNICs, and at `fd00:c1::a9fe:a9fe` on IPv6-only ones). So no Household's user may reach it: `gateway-setup.sh` adds `iptables -I OUTPUT 1 -d 169.254.169.254 -m owner --gid-owner parent-recap-households --suppl-groups -j REJECT` and the same for `fd00:c1::a9fe:a9fe` with `ip6tables` (our VNIC has an IPv4 address, so that one is for the day it doesn't), and saves both with `netfilter-persistent` (the package host-setup.sh installs), so it survives a reboot. `--suppl-groups` makes it match a process that has the group as a supplementary one, as a Household's user does ([iptables-extensions(8)](https://man7.org/linux/man-pages/man8/iptables-extensions.8.html), `owner`). Root, which the service runs as, isn't in the group. Check it:

```sh
sudo iptables -S OUTPUT | grep 169.254.169.254                             # the rule is there
sudo ip6tables -S OUTPUT | grep fd00:c1::a9fe:a9fe                         # and its IPv6 twin
sudo -u ph-XXXXXXXX curl -m 3 http://169.254.169.254/opc/v2/instance/   # as a Household's user: refused at once
sudo curl -m 3 -H 'Authorization: Bearer Oracle' http://169.254.169.254/opc/v2/instance/   # answers
sudo -u ph-XXXXXXXX curl -m 3 -g 'http://[fd00:c1::a9fe:a9fe]/opc/v2/instance/'   # refused at once too
```

**What it logs.** One line a call to `journalctl -u parent-recap-secrets`: the label (or `not a Household`), the operation and how it ended. Never a plaintext or a ciphertext, nor the message of a Vault error, which the SDK fills with the request.

**How the program uses it (#1230).** On a Hosted Household's user (a user named `ph-XXXXXXXX` in the group `parent-recap-households`, the test the service applies to a caller too, not the config's `hosted`), `family_brief/system/secrets_linux.py` asks the service to encrypt on `put` and stores only the token in `~/.family/secrets/<name>`, and reads the token and asks the service to decrypt on `get`. A family's own Linux machine keeps plain owner-only files. When the service or Vault doesn't answer, `get` raises `SecretsError`: each Source that needs its password is left out of the Brief with its reason on the coverage line, as when the Finnish egress is down (ADR 0046), and a Gateway Key that can't be read means no Brief that evening, with `doctor`'s `gateway-key` check, so `admin households` and the nightly check, saying why. A plain file a Household still has from before is read as it is, so the evening between a deploy and the migration still runs. The migration, once after the first deploy with #1230: `sudo admin secrets encrypt` runs `parent-recap signup encrypt-secrets` as each Household's own user (the service encrypts only for its caller's Household), which replaces each plain secret's file with its token and removes any half-written file. It can be run again: a secret already a token is left as it is. A Household it fails for, such as while Vault is down, is named, the others go on, and it exits 1; run it again once the service answers. It prints each Household's label and two counts, never a secret or a secret's name, so its output can be pasted. A new Household's secrets are encrypted when the sign-up writes them. Check one: `sudo cat /home/ph-…/.family/secrets/*` shows only `pr1:ph-…:` lines.

**The Wilma password (#1231).** The wilma CLI can't read an encrypted secret, so on a Hosted Household whose config has a `wilma.signins` list, the program asks the service for the password once when a reading of Wilma starts and gives it to each CLI command in `WILMA_TENANT`, `WILMA_USERNAME` and `WILMA_PASSWORD` (and `WILMA_TOTP_SECRET`), for that command only: the evening run, `doctor` (and so `signup health` and the nightly check), and the Agent Connector's `refresh` all read that way (`family_brief/wilma_hosted.py`). The CLI takes one account per command from its environment, so a Household with two sign-ins runs it once for each. The CLI saves each such login's session under a v2 key, which holds nothing of the password, and under a v1 key, an unsalted SHA-256 of the address, username and password, which anyone with a backup could test guesses against: the program removes the v1 key from `~/.config/wilmai/wilmai-sessions.json` after each command, so the file holds none unless a backup is taken while a command runs. When the service or Vault doesn't answer, Wilma is left out of the Brief with its reason on the coverage line, and `doctor`'s `wilma` line says to look at the service. `sudo admin secrets encrypt` moves a Household signed up before this: after encrypting its plain files it moves the Wilma sign-in from the CLI's config, `~/.config/wilmai/config.json`, into `wilma.signins` in the Household's config and the password (and a two-step key, if any) into the encrypted secrets, removes the profile and its password from the CLI's config, and removes the v1 keys from the sessions file, leaving the sessions. The line it prints per Household is `encrypted N, already encrypted M; Wilma sign-ins moved K, already moved L`, with no secret in it. It can be run again (a sign-in already moved is left as it is); a Household it fails for is named and the rest go on. Until it has run, a Household with its sign-in still in the CLI's config reads Wilma from there as before. Check one: `sudo grep -c passwordObfuscated /home/ph-…/.config/wilmai/config.json` says `0` (or the file is gone); the sessions file holds one 64-hex key for each sign-in, not two. A Wilma sign-in that stays in the CLI's config is only one a maintainer made by hand with the CLI.

**Who can still decrypt.** Root on the running server, which can ask as any Household, and the programs that run as a Household while they run, the wilma CLI with the Wilma password in its environment among them: both see the plaintext (ADR 0061). Each decrypt is in OCI's audit log.

## The nightly check

Every night at 23:00 Finnish time, after the last evening slot (they go from 16:00 to 21:55) and the hour `admin households` gives a run before calling it overdue, `parent-recap-check.timer` runs `admin check --mail` as root (#745). It checks:

- **Every Hosted Household**, by running `admin households`' status: each one marked ❌ (its last run failed), ⚠️ (overdue, or a cause named, such as `cause: wilma: Finnish egress unreachable`) or ❓ (its status couldn't be read). A status that couldn't be run at all is said too. Skipped when the sign-up service isn't installed.
- **The gateway's services**: `caddy`, `bifrost`, `brief-relay`, `parent-recap-signup` and `agent-relay`, each one that is enabled and not running.
- **The decrypt service** (see "The hosted secrets service"), when its socket unit is enabled: it prints `✅ the decrypt service answers` or `❌ … doesn't answer`, and one that doesn't answer goes in the mail. A `ping` on its socket tests it, so it also catches a missing `vault.env`; it doesn't ask Vault, so a key or policy Vault refuses shows only in `journalctl -u parent-recap-secrets` and the Households' runs.
- **A pending reboot**: the file `/run/reboot-required`, which [Ubuntu's Server documentation](https://ubuntu.com/server/docs/how-to/software/upgrade-your-release/) says exists when a reboot is needed after updates.
- **The Finnish egress for Wilma**, when one is set (see "The Finnish egress for Wilma"): it prints `✅ the Finnish egress for Wilma answers` or `❌ … doesn't answer`, and one that doesn't answer, or isn't an `http://HOST:PORT`, goes in the mail, without its address.
- **A WhatsApp Linked Device not connected for long**, on a Household's own computer (#1130): each Household whose last two Run Reports (see "Run Reports") both say its paired Linked Device was without a connection for over 24 hours, by the label `admin reports` gives it. Two in a row, so one evening after a long sleep isn't mailed; the program keeps retrying such a link, so the Brief only lacks WhatsApp and the family isn't told. `sudo admin reports KEY-OR-ID` shows its runs.

It mails the maintainers one message every night, `something is wrong` or `all well`, from `brief@parentrecap.com`, through Email Delivery with the relay's SMTP credentials, so it counts toward the day's quota (see "Email Delivery's quota"). **No mail by the morning means the check itself, or its mail, failed** (#1393): see "By hand" below. The mail also gives how many Households there are, how many failed or are overdue, and the status lines of each Household made that day or the day before, well or not, so nobody has to sign in to see how a new one's first evening went. It holds only that count, the status lines of those Households and of the ones marked (their labels, Invite Link notes, times, exits, check statuses and causes), the names of the services down, the reboot, the egress and the labels of the Households whose WhatsApp isn't connected, with nothing else of their Run Reports: never message text, an address or a Kid's name, which the status never prints.

**Each evening's outcome, for a script** (#1429). The nightly check also logs one line per Hosted Household to its journal, well or not, the Demo Household left out. The assistant's login (`mini`) reads them without sudo:

```sh
journalctl -u parent-recap-check -o cat --since -7days --grep '^household-day date='
```

```text
household-day date=2026-11-04 household=ph-0123abcd outcome=sent
household-day date=2026-11-04 household=ph-4567cdef outcome=failed cause=nothing-read
```

`date` is the day in Helsinki whose evening run the line is about. `cause` is there only when the outcome is `failed`. One space separates the fields, always in this order; a later version may add a field at the end. The outcomes:

- `sent`: a Brief reached a Recipient, also when a later step of the run failed or another run came after it that evening, such as a deploy's check. The short Brief that says a Source keeps failing counts too, unless another run came after it.
- `nothing-to-tell`: the run ended well and had nothing to tell, so no Brief, as in a school holiday.
- `failed`: no Brief was delivered. `cause` is a fixed word of `last-run.json` (`CAUSES` in `family_brief/last_run.py`): `nothing-read` when no Source could be read (the family gets at most a short Brief that says so), else `unknown`, whose reason is in the run's own log.
- `no-run`: no run has ended since the day's time: it is overdue, was killed before it could say how it ended, or the Household signed up after its time and no first Brief ran. A first Brief sent after that time counts as the day's. A Household moved to a time later than the sign-up's last, 21:55, can be `no-run` every night, as its run may not have ended by 23:00.
- `unknown`: the Household's status, or its `last-run.json`, couldn't be read or doesn't say, or a later day's run has replaced that evening's.

A line holds nothing else: never the Household's note, a name, an address or message text. A check made late, because the server was down at 23:00, is about the evening it missed: one started before 23:00 gives the day before. If the check is started again (`systemctl start parent-recap-check`), the journal has that day's lines twice: a script should keep the first. A day without lines is one whose check didn't run or was stopped at its 2 hours. `sudo admin check` logs none, and `sudo admin check --mail` by hand prints them on the terminal, not in the journal.

## The Finnish egress for Wilma

The Helsinki and Vantaa Wilmas turn away a request from outside Finland with a check the wilma CLI can't pass, a 403 at its login-token step (`login_blocked` from wilma CLI 2.5.1). So the server sends every wilma CLI call it makes, the sign-up's sign-in check and each Hosted Household's evening run, `doctor` and `signup health`, through an HTTP CONNECT proxy on a maintainer's Mac in Finland, over the tailnet (ADR 0046, #856). Only the wilma CLI gets the proxy, as Node's `NODE_USE_ENV_PROXY=1` and `HTTPS_PROXY`: no other Source's request and no model call goes that way. The proxy itself, which passes only `*.inschool.fi:443` from this server, and the Tailscale ACL that lets the server reach its port, are set up outside this repo.

**Where it is set.** `/etc/parent-recap/wilma-egress.env` (`WILMA_EGRESS_PROXY=http://HOST:PORT`), root's, readable by every Household's user, which `gateway-setup.sh` makes empty when it is missing. Empty means no egress: the wilma CLI goes direct, as before. The address names a maintainer's machine, so it is the server's, never the repo's. To set or change it, run step 7 again with `WILMA_EGRESS_PROXY=http://HOST:PORT` before `bash`; `WILMA_EGRESS_PROXY=none` empties it. Each run reads it as it starts, so nothing needs restarting.

**When it doesn't answer.** Before a run's first wilma call (and again after 2 minutes, for the sign-up service, which keeps running), the program checks that the proxy's port answers within 3 seconds. When it doesn't, the CLI goes direct for that run and says so in the run's log. Espoo, which has no such check, is still read; a Wilma that turns the server away is put down to the egress: the family's Brief says only that Wilma couldn't be reached tonight and the maintainers know, naming no machine or maintainer; the run notes the cause in `last-run.json`, so `admin households` marks the Household ⚠️ with `cause: wilma: Finnish egress unreachable`, and the nightly check mails it. A sign-up whose Wilma turns the server away says on the page that Wilma can't be reached right now and to try again later, never that the password is wrong. `sudo admin check` says whether the proxy answers now.

**The address** is the server's, not the repo's, and the sign-up's mail of each new Household (see "What a sign-up does") and the automatic deploy's mails (see "The morning's automatic deploy") go to it too: `/etc/brief-relay/maintainers.env` (`MAINTAINERS_ADDRESS`, commas between several; `maintainers.env.example`). The first run of `gateway-setup.sh` asks for it; to set or change it, run step 7 again with `MAINTAINERS_ADDRESS=<address>` before `bash`. Without it the check still runs and says in its journal that it mailed nobody.

**By hand.** `sudo admin check` prints what the mail would say, and mails nothing; `sudo admin check --mail` mails it now, as at night. See the last runs with `journalctl -u parent-recap-check` and the next with `systemctl list-timers parent-recap-check`. The check's own run fails (`systemctl --failed`) only when its mail couldn't go (no address, no SMTP credentials, or Email Delivery refused it) or it ran past 2 hours. A night the server was down at 23:00 is checked when it is up again.

## Runbook

What you want, and the command for it. Each runs on the server as `sudo admin …`; the sections named say more.

| What you want                                             | Command                                                                                                          |
| --------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| A family runs hosted on the server                        | `invite --recipient ADDRESS[:LANGUAGE] … --note "…"` (see "Invite a Household")                                  |
| The public link anyone can sign up through                | `invite --public`, the same link each time (see "The public Invite Link and the cap")                            |
| More or fewer Households, or pause sign-up                | None: `HOSTED_CAP` in signup.env, `0` pauses (see "The public Invite Link and the cap")                          |
| A Hosted Household's Gateway Key                          | None: the sign-up makes it; never make one by hand (see "What a sign-up does")                                   |
| A send-only key for a Household on its own computer       | `key new LABEL "WHO HOLDS IT" --send-only`, only if it can't get one by itself (see "Send-only keys on request") |
| A key that writes the Brief and sends it                  | `key new LABEL "WHO HOLDS IT"` (see "Create a Gateway Key and give it to a Household")                           |
| Every key, who holds it, its use and spend                | `keys`; this month's spend: `cost`                                                                               |
| Stop a key, or start it again                             | `key off NAME-OR-ID`, `key on NAME-OR-ID`                                                                        |
| Say which family holds a key, such as one made on request | `key name NAME-OR-ID "WHO HOLDS IT"` (see "Name who holds a key")                                                |
| Every Hosted Household's status                           | `households`                                                                                                     |
| A Hosted Household's Recipients, Kids and MyClub links    | `household ph-XXXXXXXX` (see "See and change one Household")                                                     |
| Add or change a Hosted Household's Recipients             | `household ph-XXXXXXXX recipients`, asks for the list (see "See and change one Household")                       |
| Add, fix or turn off a Kid's MyClub link                  | `household ph-XXXXXXXX myclub`, asks for each Kid (see "See and change one Household")                           |
| A Hosted Household's Brief at another time                | None: two commands as its user (see "Move a Household's Brief to another time")                                  |
| Which Household has this address                          | `find ADDRESS` (see "Find a Household")                                                                          |
| Which Gateway Key a family holds, by name or address      | `find TEXT` (see "Find a Household")                                                                             |
| Encrypt the Households' secrets after the deploy of #1230 | `secrets encrypt`, once; safe to run again (see "The hosted secrets service")                                    |
| Take a Hosted Household off the server                    | `remove ph-XXXXXXXX` (see "Remove a Household")                                                                  |
| Which agents a Hosted Household connected                 | `agents ph-XXXXXXXX`; every Household's: `agents` (see "Agent connections")                                      |
| Disconnect a Household's agent, or all of them            | `agents revoke ph-XXXXXXXX GRANT` or `--all` (see "Agent connections")                                           |
| The Demo Household for app reviewers, and its password    | `demo`, then `demo password [review@parentrecap.com]`, asked on the terminal (see "The Demo Household")          |
| A new release on the server                               | None: the server deploys it the next morning and mails you (see "The morning's automatic deploy")                |
| A release that waits for a deploy by hand, or `main`      | `deploy vX.Y.Z` or `deploy main` (see "Upgrade, check, switch back")                                             |
| Stop the automatic deploys, or start them again           | `autodeploy pause`, `autodeploy resume`; how the last one ended: `autodeploy status`                             |
| Undo the last deploy, the program alone or the data too   | `rollback`, `rollback --restore` (see "Upgrade, check, switch back")                                             |
| What is wrong tonight                                     | `check` (see "The nightly check")                                                                                |
| How each family's own computer's evenings went            | `reports`; one Household's last 30 days: `reports KEY-OR-ID` (see "Run Reports")                                 |
| The Problem Reports parents sent from Parent Recap Check  | `problems`; one whole: `problems p-XXXXXXXX`, read on the server only (see "Problem Reports")                    |

**What can be pasted.** The output of `households`, `keys`, `cost`, `reports`, `problems` (the list, without an id), `key name`, `key off`, `key on`, `check`, `deploys`, `autodeploy`, `secrets encrypt`, `agents` (with `agents revoke`), `demo`, `demo password` and `--help` carries no address, no Kid's name and no key's value, so it can be pasted into a chat, such as one with an AI assistant, as it is: where they show who holds a key, an email in it is printed as `<address>`, and `agents` prints the address that confirmed a connection as `<address>` and no token. `households` (and `find`) now show beside each Household the name the family chose to be called at sign-up, such as `王家`, after the Invite Link's note: a name the family gave for the maintainers, still never an address, which the page refuses there. `invite --public` prints only the public link, which is public anyway. `find`, `invite` and `keys --addresses` echo addresses, and `key new` prints a key's value: read those on the server, or take the addresses and the key out before pasting. `household` prints a Household's addresses, its Kids' names and their MyClub links, which are secrets: read it on the server only, never paste it. `problems p-XXXXXXXX` prints a Problem Report whole, which can hold a family's addresses, Kids' names and anything else in `doctor`'s output and its logs: read it on the server only, never paste it.

Every routine task is one command on the server: SSH in, then `sudo admin <task>`. Nothing runs on the server from a laptop, and nothing below is run on the public address. `gateway-setup.sh` installs it as `/usr/local/sbin/admin` from `ops/gateway/admin`. It reads the admin login from `/etc/bifrost/bifrost.env` itself, never the provider key beside it, and calls Bifrost's admin API on localhost, so no tunnel is needed. `sudo admin --help` lists its tasks:

| Task                                         | What it does                                                                                                            |
| -------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `invite --recipient ADDRESS[:LANGUAGE] …`    | Mints an Invite Link and prints it (see "Invite a Household")                                                           |
| `invite --public`                            | Mints the public Invite Link, or prints it again (see "The public Invite Link and the cap")                             |
| `households`                                 | Every Hosted Household's last run and checks, and how many of the cap (see "See every Household's status")              |
| `keys [--addresses]`                         | Every Gateway Key: who holds it, what it can do, made, last used, spend; `--addresses` prints its addresses (below)     |
| `cost`                                       | This month's model spend per key and in all (below)                                                                     |
| `reports [KEY-OR-ID]`                        | Each Household's last Run Report, those silent over a day first; one Household's runs of 30 days (see "Run Reports")    |
| `problems [ID]`                              | The Problem Reports of 30 days, without their words; with an id, that one whole (see "Problem Reports")                 |
| `key new LABEL "WHO HOLDS IT" [--send-only]` | Asks for the holder's email, makes a Gateway Key and prints its value (below)                                           |
| `key off NAME-OR-ID`, `key on NAME-OR-ID`    | Turns a Gateway Key off or back on (below)                                                                              |
| `key name NAME-OR-ID "WHO HOLDS IT"`         | Sets who holds a Gateway Key, as `keys` and `reports` show it (below)                                                   |
| `find TEXT`                                  | Households with this Recipient, keys holding it in who holds them or their addresses (see "Find a Household")           |
| `household ph-XXXXXXXX [recipients\|myclub]` | One Household's Recipients, Kids and MyClub links, or changes them (see "See and change one Household")                 |
| `secrets encrypt`                            | Encrypts every Household's plain secrets and Wilma sign-in, as that Household's user (see "The hosted secrets service") |
| `remove ph-XXXXXXXX`                         | Removes a Hosted Household with everything of it (see "Remove a Household")                                             |
| `agents [ph-XXXXXXXX]`                       | The agents each Household connected: client, connected, last used (see "Agent connections")                             |
| `agents revoke ph-XXXXXXXX GRANT\|--all`     | Disconnects one of a Household's agents, or all of them (see "Agent connections")                                       |
| `demo`, `demo password [review@…]`           | Makes the Demo Household; sets a reviewer address's password, asked on the terminal (see "The Demo Household")          |
| `deploy vX.Y.Z\|main\|COMMIT [--anyway]`     | Snapshots the state, fetches that commit and installs it all (see "Upgrade, check, switch back")                        |
| `deploys`                                    | The deploys on disk, marking the current one (see "Upgrade, check, switch back")                                        |
| `rollback [--restore]`                       | Switches back whole to the deploy before; `--restore` also restores its snapshot (see "Upgrade, check, switch back")    |
| `autodeploy pause\|resume\|status`           | Stops or starts the morning's automatic deploy, or says how it last ended (see "The morning's automatic deploy")        |
| `check [--mail]`                             | What is wrong tonight; `--mail` mails it, as at night (see "The nightly check")                                         |
| `signed-up ph-XXXXXXXX`                      | Mails the maintainers a new Household's label, note and time; the sign-up runs it (see "What a sign-up does")           |

Run without root it refuses and says why. It prints only to the terminal and writes no log of its own, and no key's value is printed except by `key new`. `sudo` logs each command line to the system journal, as it did for the scripts `admin` replaced, so an address given to `invite` or `find` is there, and a note should stay a name. Those scripts (`keys.sh` and `new-key.sh` in `/usr/local/lib/brief-relay/`, `invite.sh`, `status.sh` and `remove.sh` in `/usr/local/lib/parent-recap-signup/`) are gone: the next run of `gateway-setup.sh` deletes them from the server.

**Create a Gateway Key and give it to a Household.** The `name` is a neutral label, because it is written to Bifrost's request log and the relay's journal, which more people can read. It starts with what the key can do, so a maintainer reading a list or a log tells the kinds apart: `ai-` for a key that writes the Brief and sends it, `send-` for one that only sends, each followed by the Household's label. Keys made by the program carry their own: a Hosted Household's is its user (`ph-…`), and one made on request starts `on-request-`. The key's value is the same kind of `sk-bf-…` for all of them; `admin keys` (below) says what each can do from what Bifrost holds, not from its name. Who holds the key goes in its `description` (the Household, its AI backend, the date), which only the admin API returns; it is kept only in the gateway's database, never in the repo. The printed `sk-bf-…` value is the key: send it to the Household over a private channel and don't save it anywhere. Bifrost keeps it in plaintext and the key list returns it too, so a lost key can be read back, and the admin login (kept only in the maintainers' password manager) can read every Household's key.

`admin key new` makes it: the label (lowercase letters, digits and dashes) becomes `ai-<label>`, who holds it and today's date go into the `description` (`<Household>, gateway AI, <date>`), and it prints the name and the `sk-bf-…` value. First it asks for the holder's email, so `admin find` finds the key by it later: type it, or press Enter to skip. It must be a plain `name@domain` (it asks again otherwise) and goes only into the `description`, after who holds it (`<Household>, <email>, gateway AI, <date>`). It is asked for, never given on the command line, because `sudo` writes each command line to the system journal, which the assistant's read-only login can read. Without a terminal to ask on, it skips the question. The key may call only the `parent-recap` model through the gateway's Anthropic provider, with a $0.10 budget that resets daily. When Bifrost made no key, it says so with Bifrost's reply and prints no key:

```sh
sudo admin key new pilot-a "<Household>"
```

**Create a send-only Gateway Key.** A Household whose AI backend is its own Claude Code or Codex gets one on request by itself (see "Send-only keys on request"), so this is only for a Household that can't, such as one whose Recipients can't confirm by email. A key made here isn't bound to addresses, so it sends to any. It has no `provider_configs` and no budget: Bifrost refuses its model calls (400 or 403) and the relay accepts it, since the relay only checks that the key exists and is active. Same handover and the same question for the holder's email, named `send-<label>` and described `<Household>, own Claude Code or Codex, <date>` (the email, if given, after `<Household>`), with `--send-only`:

```sh
sudo admin key new pilot-b "<Household>" --send-only
```

**Name who holds a key.** A key made on request is described only `made on request <date>`, so `admin keys` and `admin reports` can't tell which family holds it but by its addresses, which they hide. `admin key name`, by the key's name or its `id` from `admin keys`, sets who holds it (its `description`, on Bifrost's admin API; it replaces what was there), such as the family's name, and says what it changed, with an email in either as `<address>`. `admin keys` and `admin reports` then show it. It works for any key, such as one made without a description. A name no key has, or one two keys share, is refused and nothing is changed; give the `id` then. Who holds it is one line, shown as typed in output that is pasted, so keep it a family's name, never a Kid's; it never prints a key's value:

```sh
sudo admin key name on-request-4e4edb14 "顺顺"
```

**See every key.** One line a key: its name and `id`; who holds it (its `description`) when it has one; `writes+sends` or `sends only` (whether Bifrost has a provider behind it); `on` or `off`; `made <date>`; `last used <date>` or `never`; and its spend today, against its daily budget if it has one, and over the last 30 days. A key made on request (name `on-request-…`, description `made on request <date>`) is followed by how many addresses are bound to it and how many of them confirmed. It prints no address, so its output can be pasted (see "What can be pasted"): an email in who holds a key (the holder's, when `key new` was given one) is printed as `<address>`. It prints no key's value and writes nothing:

```sh
sudo admin keys
```

```text
ai-pilot-a  id=…  Korhonen family, <address>, gateway AI, 2026-10-01  writes+sends  on  made 2026-10-01  last used 2026-11-04  today $0.02 of $0.10  30 days $0.33
on-request-…  id=…  made on request 2026-10-28  sends only  on  made 2026-10-28  last used 2026-10-29  today $0.00  30 days $0.00
  2 addresses, 1 confirmed
```

With `--addresses` it prints who holds each key as it is, and under a key made on request each address bound to it, its language and whether it confirmed, as `find` does; read that on the server rather than pasting it:

```sh
sudo admin keys --addresses
```

```text
on-request-…  id=…  made on request 2026-10-28  sends only  on  made 2026-10-28  last used 2026-10-29  today $0.00  30 days $0.00
  parent@example.com (fi): confirmed 2026-10-28T19:02:11Z
  partner@example.fi (zh): not confirmed
```

Days are UTC days. `made` is when Bifrost made the key. `last used` is the later of the key's last model call in Bifrost's request log, which keeps each request's key, time, token counts and cost for 90 days (`log_retention_days` in `config.json`), and the last Brief the relay sent with it, which the relay keeps per key (see "What it keeps" under "Sending the Brief"); so a key last used over 90 days ago only for model calls shows `never`. A model call Bifrost refused, such as a send-only key's, isn't use. The spend is the sum of the request log's cost for the key. When the request log can't be read, the keys are still listed, with `?` for last use and spend, and it says why.

A key whose Recipients never confirmed sends nothing; revoke it when tidying up. A key made on request is revoked as any other, below: the relay then answers 401 to it, and its entry in `bindings.json` is no longer used.

**Revoke, or turn a key back on.** A Hosted Household's key goes with it (see "Remove a Household"). For any other, turn it off by its name or its `id` from `admin keys`; `key on` turns it back on. It says what it changed, or that the key already was so. A name no key has, or one two keys share, is refused and nothing is changed; give the `id` then. A key off can neither write nor send the Brief: Bifrost refuses its model calls and the relay answers 401.

```sh
sudo admin key off ai-pilot-a
sudo admin key on ai-pilot-a
```

**Check spend.** `admin keys` prints what each key spent today and over the last 30 days. `admin cost` prints this month's (UTC) spend per key from the same request log, a key since deleted by its `id`, and the total:

```sh
sudo admin cost
```

These are Bifrost's own figures, from its price list. What is billed is the Anthropic Console's, for the gateway's workspace, which also enforces its $10 monthly limit; `admin cost` says so.

**Upgrade.** Try the new version on your own machine first (`npx -y @maximhq/bifrost --transport-version vX.Y.Z`). Then, in `gateway-setup.sh`, change `BIFROST_VERSION` and both `SHA256_*` lines (hash the binaries at `https://downloads.getmaxim.ai/bifrost/<version>/linux/<arm64|amd64>/bifrost-http`), land that on `main`, and deploy it on the server with `sudo admin deploy main` (once its `test` check passed) or with the next release's tag (see "Upgrade, check, switch back"). The old version stays in `/usr/local/lib/bifrost/`; `sudo admin rollback` switches back to it with the deploy before.

**Rotate the provider key.** Create the new key in the Console first (in the gateway's workspace, whose monthly limit is the gateway's ceiling), then:

```sh
scp ops/gateway/set-provider-key.sh ubuntu@<server>:/tmp/
ssh -t ubuntu@<server> "sudo bash /tmp/set-provider-key.sh"
```

Make a test call, then delete the old key in the Console.

**Rotate the admin password.** Do it when the password may have been seen, such as after a version of `admin remove` before #1091, which put it in the system journal. Deploy a version with #1091 first, so no new log line holds the new one. Then, on the server, make a new password in the maintainers' password manager, and:

```sh
sudoedit /etc/bifrost/bifrost.env        # replace BIFROST_ADMIN_PASSWORD's value
sudo systemctl restart bifrost brief-relay parent-recap-signup
sudo admin keys                          # lists the keys: the new login works
```

The three units read the login from that file; `admin` reads it there too. If `admin keys` is refused with HTTP 401, Bifrost kept the old login in its config store (`/var/lib/bifrost/config.db`): put the old value back and restart the three, so the services work again, then change the password in Bifrost's own settings first and in the file after. Then take the old password out of the logs, which the assistant's login can read. This drops every journal line and every `auth.log` line written before now, of every unit, so look first at what you need of them:

```sh
sudo zgrep -c BIFROST_ADMIN_PASSWORD /var/log/auth.log*  # the rotated ones too, .gz or not
sudo journalctl --rotate
sudo journalctl --vacuum-time=1s
sudo truncate -s 0 /var/log/auth.log
sudo rm -f /var/log/auth.log.*
sudo journalctl --grep BIFROST_ADMIN_PASSWORD             # prints no entries
```

**Change the model.** Edit the `aliases` entry in `config.json`, land it on `main`, and deploy it with `sudo admin deploy` (see "Upgrade, check, switch back").

**Check it is up.** The assistant's login can read logs and status: `journalctl -u bifrost -u brief-relay -u parent-recap-signup -u caddy -u parent-recap-check -u parent-recap-autodeploy`, `systemctl status bifrost brief-relay parent-recap-signup`. The nightly check mails the maintainers when one isn't running (see "The nightly check").
