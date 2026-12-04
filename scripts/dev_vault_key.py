"""LOCAL DEVELOPMENT ONLY. The dev Vault keeps keys in memory, so a restart would make stored values
unreadable. This keeps a backup of the data key in secrets/ (git-ignored) and restores it. Never use an
exportable key anywhere else. Run after every Vault start:  python scripts/dev_vault_key.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import httpx

ADDR, TOKEN, MOUNT, KEY = "http://localhost:18200", "astra-dev-root-token", "transit", "astra-data"
BACKUP = Path(__file__).resolve().parents[1] / "secrets" / "dev_vault_transit.backup"


def main() -> int:
    with httpx.Client(base_url=ADDR, headers={"X-Vault-Token": TOKEN}, timeout=10) as vault:
        if f"{MOUNT}/" not in vault.get("/v1/sys/mounts").raise_for_status().json()["data"]:
            vault.post(f"/v1/sys/mounts/{MOUNT}", json={"type": "transit"}).raise_for_status()
        exists = vault.get(f"/v1/{MOUNT}/keys/{KEY}").status_code == 200
        if not exists and BACKUP.exists():
            vault.post(f"/v1/{MOUNT}/restore/{KEY}", json={"backup": BACKUP.read_text()}).raise_for_status()
            print("dev key restored")
            return 0
        if not exists:
            vault.post(f"/v1/{MOUNT}/keys/{KEY}").raise_for_status()
            vault.post(f"/v1/{MOUNT}/keys/{KEY}/config",
                       json={"exportable": True, "allow_plaintext_backup": True}).raise_for_status()
        backup = vault.get(f"/v1/{MOUNT}/backup/{KEY}").raise_for_status().json()["data"]["backup"]
        BACKUP.parent.mkdir(exist_ok=True)
        BACKUP.write_text(backup)
        print("dev key backed up")
    return 0


if __name__ == "__main__":
    sys.exit(main())
