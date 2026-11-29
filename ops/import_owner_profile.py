"""Import the owner's curated JSON over stdin; keep source paths and full texts local."""
import json
import os
from pathlib import Path
import sqlite3
import sys
import types

from dotenv import load_dotenv


def main():
    home = Path(os.environ.get("HERMES_HOME", "/opt/data")).resolve()
    load_dotenv(home / ".env")
    owner = os.environ["QQ_ALLOWED_USERS"]
    assert owner and not any(x in owner for x in (",","*"," "))
    with sqlite3.connect((home / "state.db").as_uri() + "?mode=ro", uri=True) as db:
        origins = [json.loads(row[0]).get("origin",{}) for row in db.execute(
            "SELECT entry_json FROM gateway_routing WHERE scope=? AND session_key LIKE ?",
            (str(home/"sessions"),"%:qqbot:dm:%"))]
    assert len(origins) == 1 and origins[0]["user_id"] == origins[0]["chat_id"] == owner
    assert origins[0]["platform"] == "qqbot" and origins[0]["chat_type"] == "dm"
    pkg = types.ModuleType("qq_owned")
    pkg.__path__ = [str(home/"plugins/paimon-travel")]
    sys.modules[pkg.__name__] = pkg
    from qq_owned.personal_profile import import_seed
    rows = json.loads(sys.stdin.read())
    folder = home / "paimon-travel"
    count = import_seed(folder, owner, rows)
    assert import_seed(folder, owner, rows) == 0
    from hashlib import sha256
    with sqlite3.connect(folder/"personal_profile.sqlite3") as db:
        active = db.execute("SELECT source_kind,COUNT(*) FROM records WHERE owner=? AND hidden=0 GROUP BY source_kind",
                       (sha256(owner.encode()).hexdigest(),)).fetchall()
    assert all(kind in {"obsidian","user_chat","qq"} for kind,total in active)
    print(json.dumps({"inserted":count,"active_by_source":dict(active),"repeat_inserted":0}))


if __name__ == "__main__":
    main()
