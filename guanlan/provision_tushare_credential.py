"""Interactive, no-echo provisioning for the local current-user Tushare DPAPI vault."""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from credential_store import DEFAULT_TUSHARE_VAULT, store_tushare_token


def main() -> int:
    parser = argparse.ArgumentParser(description="Provision the local current-user Tushare credential.")
    parser.add_argument("--replace", action="store_true", help="replace an already provisioned local credential")
    args = parser.parse_args()
    try:
        store_tushare_token(getpass.getpass("请输入 Tushare Token（输入不会显示）："), replace=args.replace)
    except (OSError, ValueError) as error:
        print(f"凭据未写入：{error}")
        return 1
    print(f"凭据已为当前 Windows 用户加密保存：{DEFAULT_TUSHARE_VAULT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
