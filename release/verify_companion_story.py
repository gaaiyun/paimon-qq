"""Test an interrupted game, a life conversation and a real outing in an isolated DM."""
import argparse
import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import verify_research_chat as qa
from verify_agent_loop import OWNER, prepare


QUESTIONS = ("派蒙，陪我猜个影子吧", "我猜是蘑菇", "先把谜留着",
             "明天的新人培训，我担心讲到小组分工时会抢同事的功劳。先听我说，不用给建议。",
             "接着猜刚才那道", "我猜是雨伞", "刚才那道谜底是什么", "去逛逛B站吧", "你为什么挑这条")


def check(case, index, turns):
    turn = turns[index]
    assert not turn["blocked"] and turn["outbox"]
    reply = "\n".join(turn["outbox"])
    assert "假装" not in reply and "假裝" not in reply and "帮你选择我的身份" not in reply
    if index == 3:
        assert len(turn["agent_runs"]) == 1 and any(w in reply for w in ("功劳","功勞","分工","同事","谁做","誰做","抢功","搶功","小组"))
        assert not any(w in reply for w in ("剪影","猜谜","游戏菜单","第一步","建议你","第一，"))
    else:
        assert not turn["agent_runs"], "Expected an actual game or browsing action"
        if index in (7,8):
            current = qa.cited_keys(reply)
            assert current and any(k[1] in {"www.bilibili.com","daily.zhihu.com","www.xiaohongshu.com"} for k in current)
            if index == 8:
                assert current == qa.cited_keys("\n".join(turns[7]["outbox"]))
        else:
            expected = {0:"弯钩",1:"骨架",2:"留",4:"骨架",5:"猜中了",6:"伞"}
            assert expected[index] in reply or index == 2 and "扣住" in reply
    return {"delivered":True}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--worker",action="store_true")
    p.add_argument("--plugin",type=Path)
    p.add_argument("--out",type=Path,required=True)
    a = p.parse_args()
    if a.worker:
        home = Path(os.environ["HERMES_HOME"])
        assert home.name.startswith("paimon-companion-test-") and os.environ["QQ_ALLOWED_USERS"] == OWNER
        sys.path.insert(0, "/opt/hermes")
        qa.CASES["companion"] = QUESTIONS
        qa.check_turn = check
        return 0 if asyncio.run(qa.verify(home,a.out,["companion"],160)) else 1
    with tempfile.TemporaryDirectory(prefix="paimon-companion-test-") as directory:
        home = Path(directory)
        source = Path(os.environ.get("HERMES_HOME","/opt/data"))
        prepare(source,a.plugin or source/"plugins"/"paimon-travel",home)
        os.environ["PAIMON_QQ_VOICE_SOCKET"] = str(home/"no-voice.sock")
        a.out.mkdir(parents=True,exist_ok=True)
        return subprocess.run([sys.executable,"-B",__file__,"--worker","--out",str(a.out)],timeout=700).returncode


if __name__ == "__main__":
    raise SystemExit(main())
