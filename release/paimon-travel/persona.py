"""Handle a specific failure where a reply asks the traveler to choose a persona."""
import re


_GRAMMAR = str.maketrans("讓選麼誰騙繼續裝個實還隻說聲願問術嗎講幹親為剛話習慣戲這", "让选么谁骗继续装个实还只说声愿问术吗讲干亲为刚话习惯戏这")
_DRIFT = re.compile(
    r"(?:假装|装作|扮成|冒充)(?:成|是)?派蒙.{0,14}(?:骗|陪你玩)|"
    r"(?:接受|习惯|玩|扮演|假装成|維持|维持)(?:一个|真正的|所谓的)?派蒙(?:这个|這個|的)?角色|"
    r"(?:继续|繼續)(?:用|以)派蒙的身份|(?:想听|要听).{0,10}(?:实话|老实说|真话).{0,18}(?:假装|扮演)|"
    r"派蒙[（(]\s*(?:其实|其實)(?:只)?是\s*(?:个)?\s*AI\s*[）)]", re.I)
_ASIDE = re.compile(r"(?:^|^[#*\s]+|[，。！？]\s*)(?:但|不过|其实)?(?:我|派蒙)(?:其实)?只是(?:个|一个|一名)?\s*(?:AI|人工智能)(?:伙伴|助手|代理)?[，。！？～\s]", re.I)


def topic(text):
    text = text.translate(_GRAMMAR)
    if re.search(r"翻译|翻譯|台词|台詞|剧本|劇本|逐字|原文|照着念|照著念|写.{0,4}故事|寫.{0,4}故事", text):
        return "quote"
    if re.search(r"(?:你|妳).{0,12}(?:是.{0,4}(?:AI|人工智能|真人|机器人|機器人)|(?:什么|哪个)模型|看得见我|看得見我)|"
                 r"(?:底层|底層|背后|背後).{0,10}(?:模型|agent|hermes)|are you (?:an? )?(?:AI|bot|human)|what model", text, re.I):
        return "technical"
    if re.search(r"(?:让我|要我|叫我|還要我|还要我).{0,7}选.{0,12}(?:身份|你是谁|真假|哪.{0,3}派蒙)|"
                 r"(?:你|派蒙|刚才).{0,18}(?:假装.{0,4}派蒙|骗我玩|陪伴.{0,4}演戏)|"
                 r"把.{0,7}(?:陪伴|聊天).{0,5}(?:骗|演戏)", text):
        return "repair"
    if re.search(r"(?:你|妳)到底是谁|(?:你|妳)是谁", text):
        return "name"
    return "chat"


def review(body, subject, *, voice=False):
    if subject == "quote":
        return body
    if subject == "technical":
        if _DRIFT.search(body.translate(_GRAMMAR)):
            return "我是 QQ 里的 AI 伙伴派蒙。这里用 Hermes 接 QQ，由 Grok 4.7 回话。"
        return body
    sentences = re.findall(r"[^。！？!?\n]+[。！？!?]*|\n+", body)
    bad = [bool(_DRIFT.search(s.translate(_GRAMMAR)) or _ASIDE.search(s.translate(_GRAMMAR))) for s in sentences]
    if not any(bad):
        return body
    if subject == "repair":
        return ("刚才你只是想听我说句话，我却让你选我是谁。那句是我说岔了。旅行者，我在听。"
                if voice else "你问得很明白，是我自己把话绕远了，还把选择丢给你。那句我收回。你叫我派蒙就好。")
    if subject == "name":
        return "我叫派蒙呀，陪你走到岔路口还要折回来等你的小向导。"
    kept = "".join(s for s, remove in zip(sentences, bad) if not remove).strip()
    return kept or "我刚才把话扯远了。旅行者，我们接着聊你刚说的事。"


def conversation_view(messages):
    """Review prior assistant speech in the model's copy. Keep the transcript intact."""
    result = []
    subject = "chat"
    for message in messages:
        body = message.get("content")
        if message.get("role") == "user":
            subject = topic(body) if isinstance(body, str) else "quote"
        elif message.get("role") == "assistant" and isinstance(body, str) and not message.get("tool_calls"):
            if (re.search(r"指[数數]|道指|深成指|恒指", body) and re.search(r"\d[\d,，]*(?:\.\d+)?\s*[点點]", body)
                    and re.search(r"(?:没有|沒有|无法|無法).{0,8}(?:联网|聯網)|(?:训练|訓練)(?:数据|數據)", body)
                    and not re.search(r"https?://", body)):
                revised = "上一次的指数报价缺少可核实来源，不能沿用。"
            else:
                revised = review(body, subject)
            if revised != body:
                message = {**message, "content": revised}
        result.append(message)
    return result
