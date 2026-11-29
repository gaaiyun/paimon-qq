"""Create a fresh private QQ profile for a separately installed Hermes Agent."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import tempfile


def install(repo, home, owner):
    if not re.fullmatch(r"[A-Za-z0-9_-]{2,128}", owner):
        raise ValueError("Pass the official QQ C2C user_openid of the intended owner")
    if home.exists() or home.is_symlink():
        raise FileExistsError("Choose a new profile directory")
    config = {
        "model": {"default": "grok-4.7", "provider": "custom"},
        "agent": {"max_turns": 8},
        "platform_toolsets": {"qqbot": ["paimon_public"], "cli": [], "cron": []},
        "qqbot": {"enabled": True, "dm_policy": "allowlist", "allow_from": [owner], "group_policy": "disabled",
                  "allow_admin_from": [owner], "user_allowed_commands": ["paimon-travel"]},
        "unauthorized_dm_behavior": "ignore",
        "plugins": {"enabled": ["paimon-travel"]},
        "gateway": {"multiplex_profiles": False, "max_concurrent_sessions": 1},
        "mcp_servers": {},
    }
    home.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=home.parent) as root:
        stage = Path(root) / "profile"
        stage.mkdir(mode=0o700)
        shutil.copytree(repo / "release/paimon-travel", stage / "plugins/paimon-travel",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        shutil.copyfile(repo / "SOUL.md", stage / "SOUL.md")
        (stage / "config.yaml").write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        (stage / ".env").write_text("QQ_APP_ID=\nQQ_CLIENT_SECRET=\nQQ_ALLOWED_USERS=" + owner +
                                  "\nQQ_ALLOW_ALL_USERS=false\nGATEWAY_ALLOW_ALL_USERS=false\n"
                                  "OPENAI_BASE_URL=\nOPENAI_API_KEY=\nPAIMON_WINDOWS_BRIDGE=false\n", encoding="utf-8")
        (stage / ".env").chmod(0o600)
        stage.rename(home)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("--owner", required=True, help="official C2C user_openid")
    args = parser.parse_args()
    install(Path(__file__).resolve().parents[1], args.home.absolute(), args.owner)
    print("Profile created. Fill .env, select your Grok 4.7 provider in Hermes, then start the gateway with this HERMES_HOME.")
