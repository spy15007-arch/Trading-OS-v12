"""Configure m.Stock Type A credentials locally without echoing secrets."""
from __future__ import annotations

import getpass
import shutil
from datetime import datetime
from pathlib import Path

from dotenv import set_key


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    env_file = root / ".env"
    template = root / ".env.example"

    if not env_file.exists():
        if template.exists():
            shutil.copy2(template, env_file)
        else:
            env_file.write_text("# Local credentials; do not commit this file.\n", encoding="utf-8")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = Path.home() / "TradingOS-Preserved" / f"mStock-TypeA-{stamp}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / ".env"
    shutil.copy2(env_file, backup)

    print("m.Stock Type A local configuration")
    print("Secrets are entered on this computer and are not displayed.")
    api_key = getpass.getpass("m.Stock API key: ").strip()
    if not api_key:
        raise SystemExit("API key is required. Existing .env is unchanged.")

    use_totp = input("Is TOTP enabled for m.Stock Trading APIs? [Y/n]: ").strip().lower()
    if use_totp in {"", "y", "yes"}:
        auth_mode = "TOTP"
        username = ""
        password = ""
        print("TOTP mode selected. No authenticator seed is needed or stored.")
        print("The feed will prompt for the current six-digit code at each new session.")
    else:
        auth_mode = "SMS"
        username = getpass.getpass("m.Stock username: ").strip()
        password = getpass.getpass("m.Stock password: ")
        if not username or not password:
            raise SystemExit("Username and password are required for SMS OTP mode.")

    values = {
        "MSTOCK_API_KEY": api_key,
        "MSTOCK_AUTH_MODE": auth_mode,
        "MSTOCK_USERNAME": username,
        "MSTOCK_PASSWORD": password,
        "MSTOCK_TOTP_SECRET": "",
    }
    for key, value in values.items():
        set_key(str(env_file), key, value, quote_mode="always")

    print("\nm.Stock Type A settings saved locally.")
    print("Backup of the previous .env:")
    print(backup)
    print("Authentication mode:", auth_mode)
    print("Rotating TOTP codes are never saved. Access tokens remain memory-only.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
