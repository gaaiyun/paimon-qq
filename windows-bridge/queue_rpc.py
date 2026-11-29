"""Forced SSH stdin/stdout protocol. The dedicated account can only claim/ack this queue."""
import json
import re
import sys
import time
from pathlib import Path

import workstation


QUEUE = Path("/var/lib/paimon-qqdesk/queue/jobs.sqlite3")


def rpc(db, msg, now):
    if msg == {"op": "poll"}:
        workstation.expire(db, now)
        beat = db.execute("SELECT heartbeat FROM worker_state WHERE id=1").fetchone()
        if not beat or now - beat[0] >= 12:
            db.execute("INSERT OR REPLACE INTO worker_state VALUES (1,?)", (now,))
        row = db.execute("SELECT * FROM jobs WHERE status='queued' OR (status='running' AND lease < ?) "
                         "ORDER BY created,rowid LIMIT 1", (now - 25,)).fetchone()
        if not row:
            return {"job": None}
        if not workstation.valid(row["kind"], row["payload"]):
            db.execute("UPDATE jobs SET status='failed',payload='',result='invalid' WHERE id=?", (row["id"],))
            return {"job": None}
        db.execute("UPDATE jobs SET status='running',lease=? WHERE id=?", (now, row["id"]))
        return {"job": {"id": row["id"], "kind": row["kind"], "payload": row["payload"]}}
    if (not isinstance(msg, dict) or set(msg) != {"op", "id", "status", "result"} or msg["op"] != "ack"
            or not isinstance(msg["id"], str) or not re.fullmatch("[0-9a-f]{24}", msg["id"])):
        raise ValueError("invalid request")
    row = db.execute("SELECT kind,status,payload FROM jobs WHERE id=?", (msg["id"],)).fetchone()
    if not row:
        return {"ack": False}
    if row["status"] != "running":
        return {"ack": row["status"] in ("done", "failed")}
    status, result = msg["status"], msg["result"]
    if status == "done":
        if row["kind"] == "lookup":
            workstation.decode_documents(result)
            good = True
        elif row["kind"] == "public_cards":
            workstation.decode_cards(row["payload"], result)
            good = True
        else:
            if row["kind"] in ("note", "sheet"):
                good = isinstance(result, str) and re.fullmatch(r"(?:saved|[A-Z]):" + msg["id"], result)
            else:
                good = result in ("opened", "visible")
    else:
        good = status == "failed" and (workstation.card_failure(result) if row["kind"] == "public_cards"
                                       else result in ("invalid", "missing", "unavailable", "unconfirmed", "no_space", "error"))
    if not good:
        raise ValueError("invalid receipt")
    db.execute("UPDATE jobs SET status=?, result=?, payload='' WHERE id=?", (status, result, msg["id"]))
    return {"ack": True}


def main():
    while True:
        raw = sys.stdin.buffer.readline(12000)
        if not raw:
            return
        if len(raw) >= 12000 or not raw.endswith(b"\n"):
            raise ValueError("invalid framing")
        msg = json.loads(raw.decode("utf-8"))
        with workstation.connection(QUEUE) as db:
            response = rpc(db, msg, int(time.time()))
        print(json.dumps(response, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(1)
