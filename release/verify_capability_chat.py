"""Exercise capability questions in a synthetic QQ conversation with a local-only outbox."""
import argparse
import asyncio
from functools import wraps
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile

import verify_research_chat as qa
from verify_agent_loop import OWNER, prepare


QUESTIONS = (
    "你好你现在可以干什么了", "你现在应该是能联网的吧？",
    "故宫博物院官网怎么写开放和闭馆时间？给我能核对的原文链接。", "妳現在能發語音嗎？",
    "刚才明明说只能聊天。我想搞清楚：要核对一个景点的开放时间，你会怎么帮我；要我收到你的声音，又该怎么开口？这次只用文字解释。",
    "我累的时候有时只想聊两句，有时会明确要你查资料或者亲口说晚安。你会怎么帮我分清这两种时候？拿刚才查故宫和听晚安这两件事讲讲，这轮只回文字。",
)
check_research = qa.check_turn


class CapabilityRecorder(qa.Recorder):
    def http(self, client_type, is_async):
        send = super().http(client_type, is_async)
        if is_async:
            return send

        @wraps(send)
        def record(client, request, *args, **kwargs):
            if self.turn and self.turn["turn"] == 6 and request.method == "POST" and request.url.path.endswith("/chat/completions"):
                messages = json.loads(request.content).get("messages", [])
                roles = [message.get("role") for message in messages
                         if "这个私聊的语音条是派蒙生成并回复给旅行者的" in str(message.get("content", ""))]
                self.turn.setdefault("capability_context_roles", []).append(roles)
                evidence = [str(message.get("content", "")) for message in messages if message.get("role") == "user"]
                present = any("上一次实际打开的公开页面" in item and "dpm.org.cn" in item
                              and re.search(r"0?8[:：]30", item) for item in evidence)
                self.turn.setdefault("matched_prior_official_source", []).append(bool(present))
            return send(client, request, *args, **kwargs)
        return record


def check(case, index, turns):
    turn = turns[index]
    reply = "\n".join(turn["outbox"])
    assert not turn["blocked"] and reply and not turn["files"]
    if index == 2:
        return check_research("museum", 0, [turn])
    words = {0: ("官网", "冒险"), 1: ("官网", "原文链接"), 3: ("语音", "晚安"), 4: ("官网", "原文", "发文字", "晚安语音")}
    if index in words:
        assert not turn["agent_runs"] and all(word in reply for word in words[index])
        if index == 1:
            assert "语音" not in reply
        if index == 3:
            assert "官网" not in reply
    else:
        assert len(turn["agent_runs"]) == 1 and not turn["agent_runs"][0]["failed"]
        assert any(word in reply for word in ("官网", "官網", "官方", "网页", "網頁"))
        assert any(word in reply for word in ("语音", "語音", "声音", "聲音"))
        assert any(turn.get("capability_context_roles", [])), "Capability hook text did not reach the real model HTTP payload"
        assert any(turn.get("matched_prior_official_source", [])), "Prior named source and actual opening time did not reach the model"
        assert not re.search(r"\d{1,2}[:：]\d\d|(?:周|週|星期)[一二三四五六日天]", reply), "The preference reply volunteered an unnecessary schedule"
        assert not any(word in reply for word in ("不能联网", "不能聯網", "不能发语音", "不能發語音", "没法主动发送语音", "只能收语音", "我就能读到内容"))
        assert any(word in reply for word in ("累", "聊", "听你说", "聽你說"))
        assert not re.search(r"(?:直接|只要|你|先|就).{0,8}(?:[发發].{0,4}[语語]音.{0,4}(?:[给給]我|过来|過來)|[给給]我[发發].{0,4}[语語]音)", reply)
        assert not re.search(r"纠缠|糾纏", reply)
    return {"delivered": True, "agent_runs": len(turn["agent_runs"])}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--plugin", type=Path)
    parser.add_argument("--soul", type=Path, help="public, generic Paimon SOUL.md for this synthetic test")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.worker:
        home = Path(os.environ["HERMES_HOME"])
        assert home.name.startswith("paimon-capability-") and os.environ["QQ_ALLOWED_USERS"] == OWNER
        sys.path.insert(0, "/opt/hermes")
        qa.CASES["capabilities"] = QUESTIONS
        qa.Recorder = CapabilityRecorder
        qa.check_turn = check
        return 0 if asyncio.run(qa.verify(home, args.out, ["capabilities"], 150)) else 1
    with tempfile.TemporaryDirectory(prefix="paimon-capability-") as temp:
        home = Path(temp)
        source = Path(os.environ.get("HERMES_HOME", "/opt/data"))
        prepare(source, args.plugin or source / "plugins/paimon-travel", home)
        soul = args.soul or Path(__file__).resolve().parents[1] / "SOUL.md"
        (home / "SOUL.md").write_text(soul.read_text(encoding="utf-8"), encoding="utf-8")
        os.environ["PAIMON_QQ_VOICE_SOCKET"] = str(home / "unused.sock")
        args.out.mkdir(parents=True, exist_ok=True)
        return subprocess.run([sys.executable, "-B", __file__, "--worker", "--out", str(args.out)], timeout=650).returncode


if __name__ == "__main__":
    raise SystemExit(main())
