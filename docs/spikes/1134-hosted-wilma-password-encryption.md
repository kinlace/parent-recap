# Spike #1134: storing a Hosted Household's Wilma password encrypted

An analysis for #1134 (parent #1126), no code. Xi decides; the decision becomes an ADR and its own implementation ticket.

**Recommendation, in short:** OCI Vault, reached only through a small root-owned decrypt service on the server, with the wilma CLI given the password in its environment (`WILMA_*`) for each run. It is the only option of the three that keeps a stolen backup or snapshot from exposing the password on this server. Its shape, `VM.Standard.A1.Flex`, isn't among the shapes OCI offers Shielded Instances on, the instances that have a TPM ([Shielded Instances, Supported Shapes and Images](https://docs.oracle.com/en-us/iaas/Content/Compute/References/shielded-instances.htm)). No option protects against root on the running server. A few things are still to confirm before building it, listed under [Open checks](#open-checks).

## How it is today

- At sign-up, `signup household` runs as the Household's user and saves the Wilma sign-in the way the CLI does: [`_store_wilma`](../../app/src/family_brief/signup/household.py) calls `setup_wilma.save_signin`. The CLI's config, `~/.config/wilmai/config.json`, holds the password as Base64 of `"wilmai::" + password`. The salt is in [`setup_wilma.py`](../../app/src/family_brief/setup_wilma.py) (`SALT`) and in the CLI's [`dist/config.js`](https://unpkg.com/@wilm-ai/wilma-cli@2.5.0/dist/config.js) (`obfuscateSecret`, `revealSecret`). The CLI's README calls this "lightweight obfuscation (not encryption)" ([README](https://unpkg.com/@wilm-ai/wilma-cli@2.5.0/README.md), Security).
- The CLI's `auto` secret store can't help on the server. On Linux its keychain is the Secret Service, which it refuses to use without `DBUS_SESSION_BUS_ADDRESS` ("no Secret Service here (no desktop session)"). It never uses the kernel keyring, which a reboot empties ([`dist/secret-store.js`](https://unpkg.com/@wilm-ai/wilma-cli@2.5.0/dist/secret-store.js), `keyringBackend.check` and `keyringEntry`). So `auto` falls back to the file, as [docs/sources.md](../sources.md#where-the-wilma-password-is-stored) says.
- The evening job is a systemd **user** unit of the Household's lingering user ([`jobs_linux.py`](../../app/src/family_brief/system/jobs_linux.py)). The collector runs the CLI with `own_node.wilma_env()`, which sets `WILMAI_SECRET_STORE=auto` ([`own_node.py`](../../app/src/family_brief/own_node.py)).
- Who can read the password today is in [SECURITY.md, Who can read it](../../SECURITY.md#who-can-read-it). Root can. Another Household's user can't (homes are `700`). The sign-up service can't either: `signup.sudoers` lets it run only its own commands as the Household. Every weekly boot volume backup holds it, kept 28 days ([ops/gateway/README.md, Backups](../../ops/gateway/README.md#backups)). So does each deploy snapshot, a root-only `tar.gz` of every home on the same disk ("Upgrade, check, switch back" in the same README).

So the real gap is one case: **a copy of the disk or of a home, away from the running server.** That covers a backup someone exports or restores, a snapshot archive copied off, or a home tarball. Encryption at rest can close that gap. It can't stop root on the live server, or the program while it runs, because both see the plaintext at run time.

## What the wilma CLI can take instead of its file

Checked in the pinned 2.5.0 ([`setup_wilma.WILMA_CLI_VERSION`](../../app/src/family_brief/setup_wilma.py)):

- **Environment variables.** `WILMA_TENANT`, `WILMA_USERNAME`, `WILMA_PASSWORD` and optionally `WILMA_TOTP_SECRET` give one account. When all three are set, they win over the saved config ([`dist/credentials.js`](https://unpkg.com/@wilm-ai/wilma-cli@2.5.0/dist/credentials.js), `ENV_VARS`, `resolveAccount`, `resolveAccounts`). The README documents this for "agents that keep secrets in their own store" ([README](https://unpkg.com/@wilm-ai/wilma-cli@2.5.0/README.md), Login). The environment of a running process is readable only by its own user and root.
- **Only one account per process.** With the variables set, `resolveAccounts` returns exactly that one account. A Household with two Wilmas (#647) would need the collector to run the CLI once per sign-in. Today it reads all of them in one call with `--all-students` ([`collectors/wilma.py`](../../app/src/family_brief/collectors/wilma.py)). The hosted sign-up makes one Wilma, so this matters only if a maintainer adds a second one.
- **Caveat: a hash of the password ends up in the sessions file.** For an environment login, the CLI saves the Wilma session under two keys ([`dist/session-keys.js`](https://unpkg.com/@wilm-ai/wilma-cli@2.5.0/dist/session-keys.js) `fileLoginKeys`; [`dist/agent-data.js`](https://unpkg.com/@wilm-ai/wilma-cli@2.5.0/dist/agent-data.js) `saveUnder`). One of them, v1, is an unsalted SHA-256 of the address, username and password, written to `wilmai-sessions.json` beside the config ([`dist/session-store.js`](https://unpkg.com/@wilm-ai/wilma-cli@2.5.0/dist/session-store.js)). Anyone with a backup could test guessed passwords against it offline, fast. Whichever option is chosen, the implementation has to deal with that, by one of:
  - removing v1 keys from that file after each CLI call. The program can compute them, and the session is still found by its v2 key, which holds no password. The CLI writes v1 again on every save, so a backup or snapshot taken while a run is going can still catch one. Snapshots are taken with no evening run running, but weekly backups can't be timed that way.
  - asking upstream ([aikarjal/wilmai](https://github.com/aikarjal/wilmai)) for an environment login that saves only v2 keys, as keychain logins already do (`keychainLoginKeys`).
  - `WILMAI_NO_SESSION_CACHE=1`. Ruled out: the CLI would sign in on every command, and each sign-in signs the parent out of Wilma in their own browser (comment at the top of `session-store.js`).
- The CLI can't read a password from a file descriptor or a command, apart from `--password-stdin` for `wilma login`, which saves the login to its file ([`dist/index.js`](https://unpkg.com/@wilm-ai/wilma-cli@2.5.0/dist/index.js), around line 691). So every option below hands the password over through the `WILMA_*` variables. The saved profile can't stay in the config with its password taken out: a profile without a readable password fails with "can't be read. Log in again" (`accountFor` in `credentials.js`).

What changes in Parent Recap is therefore the same for every option. The sign-up stores the password encrypted, plus the tenant and username, instead of a CLI profile with a password. Each CLI call (the evening run, `doctor`, `signup health`) decrypts it and passes it in `wilma_env()`. The sessions file is scrubbed of v1 keys. What differs between the options is where the key lives.

## Option A: a key file on the same server

A key, such as `/etc/parent-recap/secrets.key`, readable by the `parent-recap-households` group, encrypts each Household's password, for example with AES-GCM and the Household's label as associated data.

- **Protects against:** a copy of a home alone, without `/etc`. For example, a home tarball sent somewhere by mistake. Not much else.
- **Doesn't protect against:**
  - a stolen boot volume backup: the key is on the same disk, and the README says the backups hold everything the disk does.
  - a deploy snapshot: it sits on the same disk as the key, and whoever can read it is root.
  - root.
  - the evening run.
  - any Household user. The key has to be readable by every Household's user for its user unit to decrypt, so one compromised Household's user holds the key for all of them. It still can't read the others' ciphertext while homes stay `700`.
- **Sign-up and evening run:** `signup household` encrypts and the run decrypts, both in Python, with no new service.
- **Maintainers' operations:**
  - make the key once in `gateway-setup.sh`.
  - restoring a backup or snapshot keeps working, because the key comes with it.
  - rotating the key means re-encrypting every Household.
- **Verdict:** this is obfuscation with extra steps. It doesn't close the gap above.

## Option B: systemd-creds

`systemd-creds encrypt` seals a secret with the host key `/var/lib/systemd/credential.secret`, the TPM2, or both. A unit gets it back decrypted with `LoadCredentialEncrypted=`, in `$CREDENTIALS_DIRECTORY`. systemd.exec(5) says this directory "is only accessible to the user associated with the unit", and to root. The decision to keep secrets on Linux as owner-only files, which ADR 0061 replaces on the server, already named this option as "the step up". Docs: [systemd-creds(1)](https://www.freedesktop.org/software/systemd/man/latest/systemd-creds.html), [systemd.exec(5), Credentials](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#Credentials).

- **Protects against:**
  - with a TPM2: a stolen backup or snapshot, because the key is derived from the TPM2 chip and isn't stored on the disk ([systemd.exec(5), Credentials](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#Credentials)).
  - with only the host key, which is a file on the boot volume: the same as Option A, a copy of a home without `/var/lib/systemd`.
- **Doesn't protect against:** root, or the evening run. Without a TPM, not a stolen backup either.
- **Sign-up and evening run:**
  - The evening job is a user unit. systemd.exec(5) says credentials "targeted for services of the per-user service manager must be encrypted with systemd-creds encrypt --user", and that "per-user service managers cannot decrypt secrets intended for the system or for other users" ([Credentials](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#Credentials)). systemd-creds(1) marks `--user` "Added in version 256" ([systemd-creds(1)](https://www.freedesktop.org/software/systemd/man/latest/systemd-creds.html)). The server is Ubuntu 24.04 ([`host-setup.sh`](../../ops/gateway/host-setup.sh)), and Ubuntu 24.04's systemd is 255: 255.4-1ubuntu8 at release, 255.4-1ubuntu8.19 in noble-updates ([Launchpad: systemd in noble](https://launchpad.net/ubuntu/noble/+source/systemd)). So the server's systemd has no `--user` credentials. On 255, the Households' jobs would have to become system units with `User=ph-…`, which means rewriting the Linux jobs adapter and how `signup household` and `schedule uninstall` install and remove the jobs.
  - systemd-creds(1) says the host key is "only accessible to the root user". So encrypting with it needs root, and the sign-up would need one more sudo rule.
  - `doctor`, and `signup health` through it, which run the CLI outside the unit, would need their own way to the credential.
- **Maintainers' operations:**
  - nothing new to run day to day.
  - restoring a backup on a new VM works only while the host key comes with it, and with a TPM2 it doesn't work at all: every Household signs in again.
  - checking for a TPM: `ls /dev/tpm*` on `oci-a1`.
- **Verdict:** good where there is a TPM2 and systemd 256 or later. Here it is likely Option A with more moving parts, unless the A1 VM has a TPM.

## Option C: OCI Vault, through a root-owned decrypt service

A key in an OCI Vault, which Oracle keeps in its own key management service and never on the VM, encrypts each password. The ciphertext and the Household's label as associated data go in the Household's home. KMS Encrypt and Decrypt take an associated-data map. OCI describes it as "an encryption context for the encrypted data", under 4096 characters (OCI CLI [`kms crypto decrypt`](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/kms/crypto/decrypt.html), `--associated-data`; SDK [`EncryptDataDetails`](https://github.com/oracle/oci-python-sdk/blob/master/src/oci/key_management/models/encrypt_data_details.py)). The pages read don't say whether Decrypt refuses a ciphertext given different associated data than at Encrypt. So the decrypt service checks the label itself and doesn't rely on that (see [Open checks](#open-checks)). Encrypting is itself an API or CLI call, `oci kms crypto encrypt` ([Encrypting Data](https://docs.oracle.com/en-us/iaas/Content/KeyManagement/Tasks/usingkeys_topic-To_encrypt_data_by_using_your_Vault_master_encryption_key.htm)). The VM authenticates as itself with an instance principal: a token from the metadata endpoint at `169.254.169.254` (SDK [`instance_principals_security_token_signer.py`](https://github.com/oracle/oci-python-sdk/blob/master/src/oci/auth/signers/instance_principals_security_token_signer.py); [Calling services from an instance](https://docs.oracle.com/en-us/iaas/Content/Identity/Tasks/callingservicesfrominstances.htm)).

The instance principal is the VM's, not a Household's. OCI warns: "Any user who has access to the instance (who can SSH to the instance), automatically inherits the privileges granted to the instance" ([Calling services from an instance](https://docs.oracle.com/en-us/iaas/Content/Identity/Tasks/callingservicesfrominstances.htm)). So any process on the VM that reaches the metadata endpoint could call Decrypt. So the Households must not call Vault directly. Instead:

- a small **root-owned decrypt service** on a Unix socket (a systemd socket unit) holds the instance principal, learns the caller's uid from `SO_PEERCRED`, and decrypts only ciphertext whose associated data names that caller's `ph-…` label.
- the metadata endpoint is closed to the Households' group with an `iptables -m owner --gid-owner` rule, so a Household's user can't get the VM's token itself.
- the IAM policy for the VM's dynamic group allows only `use keys` on that one key.

What each part does:

- **Protects against:**
  - a stolen backup or snapshot, and a copied home. The ciphertext is useless without the Vault key, which Vault holds and the VM never stores.
  - one Household's user decrypting another's.
  - a bug in the sign-up service, partly. It still sees the password at sign-up, as today. Later, it runs a few commands as the Household (`signup.sudoers`), and the decrypt service would accept those, since they run with the Household's uid. Of those commands, only `signup health`, which signs in to Wilma through `doctor`, needs the password. The ADR should keep it from printing or returning the password, as today.
- **Doesn't protect against:**
  - root on the running server, which can ask the decrypt service or the metadata endpoint.
  - the evening run itself.
  - someone who controls the OCI tenancy: they could boot a restored backup into the dynamic group, or change the policy.
- **Sign-up and evening run:**
  - `signup household` asks the decrypt service to encrypt and stores the ciphertext, tenant and username. Encrypting is a call to Vault as the VM, as decrypting is, so it goes through the service too.
  - each run asks the service for the password before its first CLI call: one Vault call per run.
  - when Vault or the service doesn't answer, Wilma is left out of the Brief, which says so, as when the Finnish egress is down (ADR 0046).
- **Maintainers' operations:**
  - once, in the console: a vault and a key, a dynamic group matching the VM, and one policy.
  - one more service in `gateway-setup.sh` and in the nightly check.
  - key rotation with KMS key versions. How ciphertext made with an older version decrypts after a rotation still needs checking in the Vault docs.
  - a restored backup works on a new VM in the same dynamic group, for example matched by compartment. A deploy snapshot restore works unchanged.
  - its cost: the price of one key and its Encrypt and Decrypt calls still needs checking (see [Open checks](#open-checks)).
- **Verdict:** the only option that closes the backup and snapshot gap on hardware without a TPM. It costs one small root service and some IAM setup.

## Comparison

|                                             | A: key on the server        | B: systemd-creds                                     | C: OCI Vault via root service         |
| ------------------------------------------- | --------------------------- | ---------------------------------------------------- | ------------------------------------- |
| Root on the live server                     | Not protected               | Not protected                                        | Not protected                         |
| Stolen boot volume backup / deploy snapshot | Not protected (key on disk) | Only with a TPM2                                     | Protected                             |
| A home copied alone                         | Protected, without `/etc`   | Protected, without the host key or TPM               | Protected                             |
| Another Household's user                    | Holds the key for all       | Protected                                            | Protected (uid check)                 |
| Sign-up service bug                         | As today                    | As today, plus one sudo rule                         | As today; `signup health` can decrypt |
| Evening run changes                         | Decrypt in Python           | Jobs become system units on systemd 255              | Ask the decrypt service               |
| New operations                              | A key file                  | None day to day; re-sign-in after a VM move with TPM | Vault, policy, one service            |
| wilma CLI                                   | `WILMA_*` env               | `WILMA_*` env                                        | `WILMA_*` env                         |

Every option also needs the v1 session-key scrub (or the upstream change), or a backup still holds a fast hash of the password.

## Recommendation

**Option C, OCI Vault through a root-owned decrypt service**, for every secret a Hosted Household holds, not only Wilma's: the Eepos and eVaka passwords and the Gateway Key in `~/.family/secrets` ([`secrets_linux.py`](../../app/src/family_brief/system/secrets_linux.py)). The secrets interface stays as it is (ADR 0020, ADR 0061): this is its Linux adapter, used when hosted. Together with:

1. the wilma CLI given the password in `WILMA_*` for each call, and the Households' CLI profiles without a password, and
2. the v1 session keys removed from `wilmai-sessions.json` after each call, plus an upstream request for v2-only environment logins.

If the open checks show the A1 VM has a TPM2 and systemd 256 or later, B becomes the simpler choice with no cloud dependency, and this should be looked at again. A alone isn't worth building: SECURITY.md would have to keep saying the same thing.

## Open checks

These couldn't be settled from this spike's sandbox, which had no SSH to the server. They should be confirmed before the ADR:

- On `oci-a1` (the read-only `mini` login is enough): `systemctl --version` (255 is expected: [Launchpad: systemd in noble](https://launchpad.net/ubuntu/noble/+source/systemd)) and `ls /dev/tpm*` (none is expected: `VM.Standard.A1.Flex` isn't in the shape list of [Shielded Instances](https://docs.oracle.com/en-us/iaas/Content/Compute/References/shielded-instances.htm)).
- Whether KMS Decrypt refuses a ciphertext given different associated data than at Encrypt, and how ciphertext from an older key version decrypts after a rotation, in OCI's Vault API reference.
- The OCI Vault price of one software-protected key and its Encrypt and Decrypt calls. Oracle's pricing page, `oracle.com/security/cloud-security/pricing/`, couldn't be read from here (it answered 403).
