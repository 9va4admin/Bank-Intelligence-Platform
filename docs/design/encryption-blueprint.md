# Encryption at Rest — Configurable, Bring-Your-Own-Key

**Status:** Approved by the bank owner (4 Dec 2026), decisions in section 10. Phase 1 (the `shared/crypto` module) is built and tested but not yet used by any data; later
phases are not built.

## 1. Goal

Each bank decides which *additional* data is encrypted and may replace ASTRA's keys with its own.
A fixed set of data is always encrypted and cannot be switched off.
Authorised users still see decrypted values on screen, so verification is unaffected.

## 2. Where we are today

| Item | State |
|---|---|
| Cheque images | Default bucket encryption set by the application (MinIO key; local key only) |
| Drawee and payee holder names | pgcrypto column encryption, one key per bank, no key versions |
| Account numbers in tables and vault keys | Keyed hash plus last 4 digits |
| Workflow history, queue messages, cache | Not reviewed; may hold account numbers and names in clear |
| Uploads when bucket encryption fails | Only a warning is logged |
| Database and server disks | Not verified |

## 3. What is encrypted

### 3.1 Always (Layer 1, no setting exists to turn it off)

1. Cheque images, including crops, signature specimens and files that embed images.
2. Account numbers, wherever stored in a recoverable form.
3. Customer names: drawer, drawee, payee, account holder.

For these the bank chooses only the key.

### 3.2 Bank's choice (Layer 3, on or off)

| Group | Examples | Default |
|---|---|---|
| Amounts | exact amounts in vaults and workflow data | On |
| AI-read text | extracted fields, model explanations | On |
| Reviewer text | remarks, override reasons | Off |
| Contact details | staff and branch email and phone | On |
| Working stores | other fields in workflow history, queue messages, cache | Off |
| Reports and exports | generated report files | On |

Always-encrypted data stays encrypted inside working stores even when that group is off.

**Not encryptable by design:** identifiers needed to find records (bank id, instrument id, dates,
status, account hash, last 4 digits). The audit trail is never altered or re-encrypted; it must not
receive clear personal data in the first place.

## 4. Keys

### 4.1 Provider choice

| Provider | Key held in | Who operates it |
|---|---|---|
| `astra_default` | The bank's deployment of Vault, key generated at onboarding | Bank IT |
| `bank_vault` | The bank's own Vault transit engine | Bank security team |
| `bank_hsm` | The bank's HSM (PKCS#11 or KMIP) | Bank security team |

In all three the key stays inside the bank. ASTRA the vendor never holds it.
A key is never typed into a screen, stored in our database or written to a log. Configuration holds
only a reference such as `provider + key name`.

### 4.2 Envelope encryption

- A **data key** encrypts the data. The **master key** (the bank's choice above) encrypts the data key.
- Only the wrapped data key is stored. It is unwrapped in memory and cached briefly.
- Each encrypted value carries `format version, key id, key version, nonce, ciphertext`.
- AES-256-GCM, with bank id, table, column and record id bound as authenticated data, so a value
  cannot be moved to another record.
- Images: MinIO SSE-KMS pointing at the same chosen provider.

Encryption moves from the database (`pgp_sym_encrypt`) into one shared application module, so keys
are no longer sent to the database inside queries.

### 4.3 Rotation and takeover

1. Add the new key and run a check: wrap, unwrap, and compare.
2. New writes use the new key. Reads use whatever key id the value names.
3. A background job re-encrypts old data in batches and can be paused and resumed.
4. The old key is retired only after a verification pass finds nothing left under it.

Replacing the ASTRA default with a bank key is this same procedure.

**Retention-locked images** (10-year object lock) cannot be rewritten. For these, rotation re-wraps
the data keys only, and the older master key version must be retained until the last object under it
expires. This must be proven against MinIO before it is promised.

**Backups** made before a change still need the old key. Key retirement must follow backup expiry.

## 5. Configuration and control

| Setting | Meaning |
|---|---|
| `security.encryption.optional_groups` | Which groups in 3.2 are on |
| `security.encryption.key_provider` | `astra_default`, `bank_vault`, `bank_hsm` |
| `security.encryption.key_ref` | Name or label of the key, never the key |

- Maker (bank_it_admin) and a different checker approve every change; each step is audited.
- Turning a group on encrypts old data by background job. Turning it off affects new data only and
  shows a warning; old data stays encrypted.
- A change is refused if the key check in 4.3 step 1 fails.
- Screen shows, per group: on or off, key id in use, percentage of old data converted, last verification.

## 6. Failure behaviour

| Failure | Behaviour |
|---|---|
| Key service unreachable on write | Value is not stored in clear. The write is retried; the item goes to human review |
| Key service unreachable on read | Screen shows "protected value unavailable". No fallback to clear text |
| Short outage | Cached data keys keep processing going (cache lifetime is a setting) |
| Near the clearing deadline | The IET watchdog keeps running; encryption never blocks a filing decision |
| Bucket not encrypted | Uploads to it are refused and an alert is raised |
| Bank destroys or loses its key | Data under it is unrecoverable by anyone. Bank signs acceptance at onboarding |

A long key outage during clearing hours can push many cheques to manual review without readable
data. Banks must run their key service at the same availability as the platform.

## 7. Performance

Unwrapping goes through a cached data key, so per-cheque cost is a local AES operation. The 600 ms
decision target and the 5 ms vault lookup must be re-measured with encryption on before release.

## 8. Build order

| Phase | Content | Done when |
|---|---|---|
| 1 | Shared encryption module, envelope format, key versions, providers `astra_default` and `bank_vault` | Round trip, rotation and outage tests pass against a real Vault |
| 2 | Move names onto it; refuse unencrypted buckets; production MinIO KMS | Stored values and objects inspected directly |
| 3 | Account numbers and the always-encrypted fields in workflow history, queue messages, cache | A scan of each store finds no clear account number or name |
| 4 | Optional groups, re-encryption job | Resume and verification tests pass |
| 5 | Admin screen with maker and checker | Tested with two users |
| 6 | `bank_hsm` | Tested against the bank's actual HSM model |
| 7 | Drop old plain-text columns; update compliance mapping from evidence | Mapping cites test evidence |

**Phase 1 notes (4 Dec 2026).** Round trip, rotation, takeover and outage tests pass against a real Vault
transit engine (outage simulated by pointing at a closed port). Still open: client-certificate (mTLS)
connection to the key service; production Vault policies and token renewal; the cipher is not yet wired
into any service.

**Phase 2 notes (4 Dec 2026).** Drawee and payee names now use the envelope cipher (58 local rows moved and
verified one by one). Uploads to a bucket that is not confirmed as encrypted are refused. Existing banks run
`scripts/move_names_to_envelope.py` once, then drop the `*_pre_envelope` copies after checking screens.

Still open from phase 2:
- **Production MinIO KMS is not configured.** The bank's MinIO needs its KMS connected to its Vault and platform
  `minio.kms_key_id` set; this needs the bank's cluster and has not been tried.
- A refused upload is logged but raises no alert yet.
- PPS payee names, account-vault holder names and alert contact details still use the older column encryption
  (encrypted, but not with a bank-chosen key).

**Phase 3a notes (4 Dec 2026).** Full account number for inward review: kept encrypted in `cts.instrument_account`
by the existing drawee-name activity, shown by `GET /v1/cts/review/{instrument_id}/account` for one opened item to
`ops_reviewer` and `ops_manager` within their bank, sub-member and processing unit, audited first, not cached.
Open: outward screens; decision log and other lists stay masked; cheques processed before this hold no number.

## 9. Outside the application

Disk encryption for database, event bus, cache and server volumes is a deployment requirement. The
platform can check and report it, not switch it on.

## 10. Decisions (4 Dec 2026)

1. The always-encrypted list in 3.1 is approved.
2. The on/off defaults in 3.2 are approved.
3. `bank_hsm` is optional and can follow the first pilot.
4. **Reviewers see the full account number**, so they can confirm it. See section 11.

## 11. Showing full account numbers

- Store the full number encrypted (always-encrypted class), next to the existing hash used for lookup
  and the last 4 digits used in logs.
- Decrypt in the API only for roles that make or check cheque decisions (`ops_reviewer`, `ops_manager`),
  within their processing unit and bank type (SB or SMB) scope.
- Everyone else, including `fraud_analyst`, keeps seeing `****1234`. Logs, audit records and
  notifications stay masked.
- Each view of a full number is audited.
- Never sent to an AI prompt, and never returned in lists that do not need it.
- This changes API response content, so add a new optional field rather than altering the masked one.
- Records created before this is built hold no full number and keep showing the last 4 digits.

This revises the project rules "store only account hash and last 4 digits" and "API responses return
masked values"; update `.claude/rules/pii-data-protection.md` when it is built (phase 3).
