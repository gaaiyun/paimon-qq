"""Paimon's pocket-lantern game, saved with the traveler's existing journal."""
import re


# The silhouette, tactile hint and reveal refer to the same object for a whole round.
CARDS = (
    (("伞", "雨伞", "油纸伞", "阳伞"), "灯后那团影子像一顶小屋顶，底下偏偏垂着一枚弯钩。",
     "收起来细细一根，撑开的时候，里面的小骨架会一起伸直。", "雨伞一撑开，派蒙连最后一根伞骨都藏不住了。"),
    (("勺", "勺子", "汤匙", "汤勺", "调羹"), "一头是个月牙似的小窝，另一头拖着细长的尾巴。",
     "端平它能盛一点汤，侧过来嘛……我的袖口已经尝到了。", "是汤勺！那声叮是勺柄碰了碗沿，被你听出来啦。"),
    (("钥匙", "铜钥匙", "门钥匙"), "一端是个透光的小圆圈，另一端像缺了两颗牙。",
     "那几颗牙的位置可不能乱，得跟门上的小孔对上。", "是钥匙！少一颗齿，我们今晚都得在营地数星星。"),
    (("梳子", "木梳", "梳"), "扁扁的一小片，沿着一边排着密密的尖齿。", "不拿来咬东西。风一吹乱头发，它就该出场啦。",
     "是木梳！这回轮到你拿灯，派蒙自己把头发梳好。"),
)
_TR = str.maketrans("謎輪廓燈個來繼續給點猜錯傘鑰匙湯還記題開揭曉頭髮暫停", "谜轮廓灯个来继续给点猜错伞钥匙汤还记题开揭晓头发暂停")
_START = re.compile(r"(?:我们|咱们|咱倆|我们俩|陪我|来|一起|想|我要|我想|玩|玩个|玩一局|一局|再来|再玩|一个|个|玩玩|一下|来玩)*(?:猜(?:个|一个)?(?:轮廓|剪影|影子)|剪影谜)(?:的?游戏|吧|呀|嘛|呗|好了)*")
_GUESS = re.compile(r"(?:我猜(?:猜)?(?:谜底)?(?:应该|可能)?(?:是|会是)?|谜底是)([\u3400-\u9fff]{1,7})(?:吗|吧)?")
_FOLLOW = {"再给个线索":"hint","再给我一个线索":"hint","给我一点提示":"hint","再给点提示":"hint",
           "再提示一下":"hint","揭晓谜底":"reveal","谜底是什么":"reveal","我猜不出来":"reveal",
           "先把谜留着":"pause","这道谜先放一放":"pause","猜谜暂停":"pause","接着猜":"resume",
           "接着猜刚才那道":"resume","我们刚才猜到哪了":"resume","继续刚才那道谜":"resume",
           "上次的谜底是什么":"last","刚才那道谜底是什么":"last"}


def intent(message):
    if not isinstance(message, str) or len(message) > 42:
        return ""
    text = message.strip().translate(_TR).strip("，,。.!！?？～~ ")
    text = re.sub(r"^派蒙[，,、 ]*", "", text)
    if _START.fullmatch(text):
        return "start"
    if text in _FOLLOW:
        return _FOLLOW[text]
    guess = _GUESS.fullmatch(text)
    if guess and not re.search(r"我|你|他|她|同事|主管|同学|明天|工作|培训|觉得|应该|可能|因为|怎么|不是", guess[1]):
        return "guess:" + guess[1].rstrip("吗吧")
    return ""


def accepts(state, action):
    if action == "start":
        return True
    if action == "last":
        return state.get("shadow_rounds", 0) > 0
    if state.get("shadow_active") and (action == "resume" or not state.get("shadow_paused")):
        return bool(action)
    return False


def respond(journal, action):
    # The caller owns the journal transaction and message-id receipt.
    round_no = journal.shadow_rounds
    names, silhouette, hint, reveal = CARDS[round_no % len(CARDS)]
    if action == "last" and round_no:
        return "上次灯后面藏着的是" + CARDS[(round_no-1) % len(CARDS)][0][0] + "，这一笔我留在手账上啦。"
    if action == "start" and not journal.shadow_active:
        journal.shadow_active, journal.shadow_hint, journal.shadow_paused = True, False, False
        return "派蒙把营地的小灯往身后一藏。你看，" + silhouette + " 你猜是什么？"
    if not journal.shadow_active:
        return "刚才那盏灯已经收起来啦。"
    if action == "pause":
        journal.shadow_paused = True
        return "好，我拿碗把那东西扣住。咱们先说你的，等你想猜我再掀开。"
    if action in {"start", "resume"}:
        journal.shadow_paused = False
        return "灯还亮着，藏的还是刚才那样东西。" + (hint if journal.shadow_hint else silhouette)
    if journal.shadow_paused:
        return "我还给你留着那道谜呢。"
    if action == "reveal" or action.removeprefix("guess:") in names:
        correct = action != "reveal"
        journal.shadow_rounds += 1
        journal.shadow_wins += int(correct)
        journal.shadow_active = journal.shadow_hint = journal.shadow_paused = False
        return ("猜中了！" if correct else "好，派蒙把灯移开啦。") + reveal
    journal.shadow_hint = True
    return ("先别急着定答案，换个角度看。" if action.startswith("guess:") else "把灯稍微往旁边挪一点。") + hint
