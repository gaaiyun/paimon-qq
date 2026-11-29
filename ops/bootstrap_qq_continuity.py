"""Import only plain user turns from the active QQ Paimon DM."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys

from dotenv import load_dotenv


def main():
    root = Path(os.environ.get("HERMES_HOME", "/opt/data")).resolve()
    load_dotenv(root / ".env")
    owner = os.environ["QQ_ALLOWED_USERS"]
    assert owner and "*" not in owner and "," not in owner
    sys.path.insert(0, str(root / "plugins/paimon-travel"))
    from continuity import bootstrap_history
    with sqlite3.connect((root / "state.db").as_uri() + "?mode=ro", uri=True) as state:
        matches = []
        for key, raw in state.execute("SELECT session_key,entry_json FROM gateway_routing WHERE scope=? "
                                      "AND session_key LIKE ?", (str(root / "sessions"), "%:qqbot:dm:%")):
            entry = json.loads(raw)
            origin = entry.get("origin", {})
            if (origin.get("platform") == "qqbot" and origin.get("chat_type") == "dm"
                    and origin.get("user_id") == origin.get("chat_id") == owner):
                matches.append((key, entry["session_id"]))
        assert len(matches) == 1
        key, sid = matches[0]
        assert state.execute("SELECT count(*) FROM sessions WHERE id=? AND session_key=? AND "
                             "source='qqbot' AND chat_type='dm' AND chat_id=? AND user_id=? AND archived=0",
                             (sid, key, owner, owner)).fetchone()[0] == 1
        messages = state.execute("SELECT id,content,timestamp FROM (SELECT id,content,timestamp FROM messages "
                             "WHERE session_id=? AND role='user' AND active=1 AND compacted=0 "
                             "ORDER BY id DESC LIMIT 500) ORDER BY id", (sid,)).fetchall()
    turns = [
        (f"history-{sid}-{message_id}", text, datetime.fromtimestamp(stamp, timezone(timedelta(hours=8))).date().isoformat())
        for message_id, text, stamp in messages
        if isinstance(text, str) and text.strip() and not text.lstrip().startswith(("/", "[", "{", ">", "「", "“"))
        and isinstance(stamp, (int, float)) and 0 < len(text) <= 500
    ]
    result = bootstrap_history(root / "paimon-travel", owner, turns)
    print("Active QQ DM bootstrap: candidates =", len(turns), "; state =", result["status"],
          "; processed =", result["processed"])


if __name__ == "__main__":
    main()
