---
status: accepted
---

# A Hosted Household's secrets are encrypted with a free OCI Vault key, through a root-owned decrypt service

On the server, every secret a Hosted Household holds (its Wilma, Eepos, eVaka and other Source passwords, and its Gateway Key) is an owner-only file in plain text or the wilma CLI's obfuscation: the secrets interface (ADR 0020) has the Keychain on macOS and Credential Manager on Windows behind it, and a Linux server has neither, since the usual keyring (libsecret) needs a desktop session and a daemon that a server's job user doesn't have. So every weekly boot volume backup and every deploy snapshot holds them readable, and a copy of either, away from the server, exposes them all. Under GDPR (#1126) we want that copy to expose nothing.

So each secret is stored encrypted with one key in OCI Vault, which Oracle keeps and the VM never stores. Only a small root-owned service on the server calls Vault, as the VM's instance principal. It listens on a Unix socket, takes the caller's uid from the socket, and encrypts or decrypts only secrets labelled with that caller's own Household. The Households' users can't reach the instance metadata endpoint themselves. The key is software-protected, in the tenancy's default virtual vault: OCI's Always Free resources cover all versions of such a key, and the hosted version uses only free services. The wilma CLI gets the password through its `WILMA_*` environment variables for each call, since it can't read an encrypted secret itself. The analysis is in `docs/spikes/1134-hosted-wilma-password-encryption.md`.

This protects backups, snapshots and copied homes, and keeps one Household's user from decrypting another's. It doesn't protect against root on the running server, which can ask the service as any Household, or the program while it runs: both see the plaintext. Decrypting then leaves a record in OCI's audit log, but nothing stops it.

## Considered Options

- **Owner-only files, as before.** Still what a family's own Linux machine keeps, with the protection of a file only its owner can read, no more. On the server replaced: a stolen backup or snapshot holds every secret readable.
- **A key file on the same server.** Rejected: the key is in every backup and snapshot beside the ciphertext, so it closes nothing that matters.
- **systemd-creds.** Rejected for this server: without a TPM2 its key is a file on the same disk, and the Households' user units can only decrypt with systemd 256 or later. `oci-a1` has no TPM (`/sys/class/tpm` is empty) and runs systemd 255 (checked 2026-12-13). Worth another look if the server moves to hardware with a TPM2.
- **Only the Wilma password.** Rejected: the same backup gap holds every secret, and one way to store secrets is simpler than two.
- **An HSM-protected key or a virtual private vault.** Not chosen: a private vault isn't free, and a software key already keeps the key off our disk, which is the threat here.

## Consequences

- If the Vault key is deleted or the tenancy is lost, every Hosted Household must give its Source passwords again and gets a new Gateway Key. The key is never deleted while Hosted Households exist.
- A backup restores only on a VM the Vault policy lets decrypt, in the same tenancy.
- When Vault or the service doesn't answer, the Brief leaves out the Sources it couldn't sign in to and says so, as when the Finnish egress is down (ADR 0046).
- The wilma CLI's session file keeps an unsalted hash of the password for environment logins. It must be scrubbed after each call, or a backup still allows fast offline guessing.
- On the server this replaces the owner-only files the secrets interface kept on Linux; on a family's own Linux machine they stay. SECURITY.md says what the encryption protects and what it doesn't.
