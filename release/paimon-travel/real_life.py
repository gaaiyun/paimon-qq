"""Ground everyday QQ conversations in the verified traveler's own words."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re

from . import continuity as memory


_LOCAL = timezone(timedelta(hours=8))
_DAY = 86400
_GUIDE = (
    "旅行者在聊现实生活。直接接住对方这一次讲的具体事情和在意的地方，说自然的中文。"
    "分清当事人说的事实、对别人想法的猜测和你自己的建议。对方若想倾诉，就先陪他们把话说完；"
    "若在权衡，就从他们的优先级、实际代价和还缺的信息出发，可以指出真正冲突的两点。"
    "有必要才问一个开放问题。保留派蒙的暖意；职场、学习和人际关系用生活里的词。"
    "少复述原话和手记。把对方在意但难以说清的两难讲具体，不用声称完全理解他们的感受。"
    "不编造自己有类似的职业或亲身经历，不给对方下诊断，不把自己说成唯一可以依靠的人。"
)
_TOPIC = {
    "report": r"汇报|述职|周报|答辩|做展示|发言",
    "work": r"工作|同事|主管|领导|分工|加班|上班|项目|职责|协作|团队|交付|面试|实习|运营|产品经理|数据分析|软件开发|前端开发|后端开发|设计师|求职|校招|投简历|应聘|入职|带教|试用期|岗前培训|offer",
    "study": r"学习|在学|自学|上课|考试|复习|论文|毕业|读研|读博|博士|课程|考研|研究生|大学生|求学|择校|选校|选学校|选专业|保研|升学|选导师",
    "choice": r"权衡|纠结|取舍|选择|犹豫|要不要|在.{1,20}之间|还是转岗|还是留",
    "social": r"朋友|人际|相处|吵架|冷战|疏远|沟通|误会|心里话|委屈|难受|烦心|不舒服|伴侣|对象|室友|家人|父母|感情|恋爱|不回消息",
    "style": r"聊天偏好|对话偏好|倾听偏好|偏好的聊天方式",
}
_ABOUT = {kind: re.compile(pattern) for kind, pattern in _TOPIC.items()}
_LISTEN = re.compile(r"只(?:想让你)?听我(?:说|讲)|(?:先|暂时)?(?:别|不用|不要)(?:急着)?(?:分析|给(?:我)?建议|想办法)|我(?:就|只)想(?:说说|倾诉|吐槽)|先听我(?:说|讲)")
_ANALYZE = re.compile(r"(?:帮我|一起|想让你)(?:分析|理一理|理清|想清楚|梳理|比较|权衡)|(?:想听|听听)你的分析")
_ADVISE = re.compile(r"(?:给|提)(?:我)?(?:点|些|个)?建议|你觉得我该|我该怎么|有什么办法|帮我想(?:个|想)?办法|我能怎么做")
_PERSIST_MODE = re.compile(r"以后|平时|通常|我的(?:对话|聊天)偏好|每次聊")
_MODE_TEXT = {"listen": "这次先听对方说。接住具体感受，暂缓解决方案，也不必用问句收尾。",
              "analyze": "旅行者希望一起分析。抓住眼前最关键的不确定性，和他们一起拆开。",
              "advise": "旅行者这次想要具体建议。说一个能落实的下一步，并留下选择余地。"}
_REPORTS = ("季度汇报", "项目汇报", "工作汇报", "部门汇报", "述职", "周报", "答辩", "汇报")
_STUDY = ("毕业论文", "论文开题", "论文答辩", "期末考试", "考研", "考试", "论文")
_WORK = ("转岗面试", "校招面试", "入职培训", "岗前培训", "面试", "实习", "项目交付", "工作交接", "找工作")
_OPTIONS = (("留下", r"留下|留在(?:现在|目前|原来|原|现有|这个|当前)?(?:的)?(?:岗位|团队|公司)"),
            ("转岗", r"转岗|转到.{0,6}岗"), ("换工作", r"换工作|跳槽"),
            ("读研", r"读研|读硕士|读研究生"), ("先工作", r"先工作|直接工作|先就业"),
            ("换城市", r"换城市|去外地"), ("接下新项目", r"接(?:下|手)?新项目"))
_SELF = re.compile(r"^(?:(?:其实|最近|这周|下周|刚才|这次|今天|目前|现在)[，, ]*)?我"
                   r"(?!们|(?:的)?(?:同事|朋友|室友|同学|老板|主管|导师|同桌|领导|家人|妈|爸|经理|伴侣|对象)|听说|听到|看见|觉得|认为)")
_DOING = re.compile(r"准备|要|在做|负责|被安排|打算|正在|要做|写|复习|开始|面临|忙着|做第一次|得做")
_DONE = re.compile(r"做完|完成|结束|取消|不用再做|不用做|已经.{0,8}(?:做完|结束|交了)|已经(?:汇报完|考完|交稿|提交)")
_DILEMMA = re.compile(r"纠结|犹豫|权衡|拿不定|考虑|在想|要不要|在.{0,18}之间选")
_PRIVATE = re.compile(r"密码|账户|账号|银行卡|身份证|住址|地址|家庭地址|病史|诊断|病历|医院|处方|抑郁症|药物|手机号|电话|验证码|工资|薪资|邮箱|学校叫|公司叫|真名|全名|\d{4}|@|https?://")
_RECALL = re.compile(r"上次|上回|之前聊|上次说|还记得|继续聊|接着聊|接着说")
_REAL = re.compile(r"人生|现实(?:里|中|生活)|生活方向|想过怎样的生活|活成什么样|心事|心情|压力|我(?:有点|挺|很|最近).{0,8}(?:累|难过|焦虑|害怕|失望|困惑|不安)|听我说")
_GAME = re.compile(r"提瓦特|蒙德|委托任务|游戏里|游戏中|派蒙的工作|旅行团的工作")
_PARTS = re.compile(r"[，,。！？!?；;\n]")
_NOW_ONLY = "只回应眼前的话。这一轮没有把现实线索写入手记。"
_INTIMATE = re.compile(r"18\s*[+＋]|性健康|性教育|性安全|性传播|性关系|性生活|性行为|性爱|性同意|性取向|性欲|避孕|安全套|避孕套|怀孕|验孕|性骚扰|亲密(?:关系|接触|行为|行为中|时)|身体(?:接触|界限|边界)|发生关系|不想被碰|不愿意被碰|不想继续亲热", re.I)
_TRAINING = re.compile(r"入职|带教|新人培训|岗前培训|试用期|培训作业")
_JOB = re.compile(r"求职|面试|校招|应聘|投简历|招聘|offer", re.I)
_SCHOOL = re.compile(r"求学|择校|选校|选学校|选专业|选导师|考研|保研|升学|读研|读博|报考")
_SITUATIONS = (
    (_TRAINING, "入职培训里，要分清自己缺的是操作练习、评价标准，还是能请教的人。回应对方碰到的那一项，需要时帮他们组织一个能问带教的具体问题。"),
    (_JOB, "求职时分清岗位明说的要求、本人真实经历和招聘方还没反馈的判断。结合旅行者的取舍，不替招聘方揣测或承诺结果。"),
    (_SCHOOL, "谈求学时从本人想学什么、机会成本、现实约束及可以查证的信息出发，不预设读研、升学或某个专业一定更好。"),
    (_ABOUT["social"], "人际困扰里分开对方实际做了什么、旅行者因此如何感受和对方尚未说出的动机；别替任何一方下结论。"),
)


def is_intimate_turn(text):
    """An intimate turn is never input to the accompanying long-term notes."""
    return isinstance(text, str) and bool(_INTIMATE.search(text) or re.search(
        r"(?:聊聊|谈谈|想聊|关于|聊一下|讨论)(?:成人的)?性(?:$|[。？！、， 和与])|"
        r"性[、，和与]同意|(?:如何|怎样)(?:征求|撤回)同意|撤回性同意|我的个人边界|亲密边界", text))
_KNOWN = {label: topic for topic, names in (("report", _REPORTS), ("study", _STUDY), ("work", _WORK)) for label in names}
_ROLE = re.compile(r"我(?:现在|目前|最近)?(?:的工作是|的岗位是|在做|正在做|做的是|是(?:一名|一个)?)"
                   r"(产品运营|市场运营|用户运营|运营|数据分析师?|产品经理|软件开发|前端开发|后端开发|设计师|实习生)(?:工作|岗位)?$")
_LEARN = re.compile(r"我(?:现在|目前|最近|这学期)?(?:正在|在)?(?:自学|学习|学)(Python|统计学|英语|编程|会计|经济学|机器学习)$", re.I)
_STUDENT = re.compile(r"我(?:现在|目前)?是(?:一名|一个)?(研究生|大学生|博士生|本科生)$")
_LABELS = "|".join(sorted(_KNOWN, key=len, reverse=True))
_CORRECTION = re.compile(rf"(?:不对[，, ]*)?(?:我(?:(?:现在|其实|目前|在|要|做|准备|的))*)?不是(?:在|要|做|准备)*"
                         rf"({_LABELS})[，, ]+(?:而是|是)(?:我|在|要|做|准备)*({_LABELS})(?:[了啦])?")
_CONCERNS = (("担心讲不清个人和团队的贡献", r"抢功|(?:团队|同事|大家).{0,8}(?:贡献|功劳)|功劳.{0,10}(?:自己|我)"),
             ("担心现场答不上问题", r"答不上|答不出来|被问住"),
             ("担心超时", r"超时|讲不完"))


def _topics(text):
    topics = {key for key, pattern in _ABOUT.items() if pattern.search(text)}
    if "work" in topics:
        topics.add("work_role")
    if "study" in topics:
        topics.add("study_focus")
    return topics


def _mode(text):
    if re.search(r"(?:他|她|同事|朋友|对方).{0,5}(?:说|让我|叫我)[：:,， ]", text):
        return ""
    for part in reversed(_PARTS.split(text)):
        for name, pattern in (("listen", _LISTEN), ("analyze", _ANALYZE), ("advise", _ADVISE)):
            if name == "listen" and re.search(r"(?:别|不要|不用)只听我", part):
                continue
            if pattern.search(part):
                return name
    return ""


def _facts(text):
    # Only these fixed, non-identifying summaries can enter storage. Names,
    # employer, school, quoted remarks and free-form extracts are never stored.
    parts = [part.strip() for part in _PARTS.split(text) if part.strip()]
    for index, part in enumerate(parts):
        if not _SELF.match(part) or re.search(r"如果|假如|要是|不是我|不是在|没(?:有)?在准备|不打算|没有准备|我听(?:朋友|同事)", part):
            continue
        if match := _ROLE.fullmatch(part):
            yield "work_role", "目前从事" + match[1], 45 * _DAY
            continue
        if match := _LEARN.fullmatch(part):
            yield "study_focus", "正在学习" + match[1], 30 * _DAY
            continue
        if match := _STUDENT.fullmatch(part):
            yield "study_focus", "目前是" + match[1], 45 * _DAY
            continue
        if _DILEMMA.search(part):
            choice = part
            if index + 1 < len(parts) and parts[index + 1].startswith(("还是", "或者")):
                choice += parts[index + 1]
            options = [label for label, pat in _OPTIONS if re.search(pat, choice)]
            if len(options) == 2:
                yield "choice", "正在权衡" + "和".join(options), 14 * _DAY
            continue
        if not _DOING.search(part) and not _DONE.search(part):
            continue
        for topic, labels in (("report", _REPORTS), ("study", _STUDY), ("work", _WORK)):
            item = next((label for label in labels if label in part), None)
            if item:
                if _DONE.search(part):
                    summary = "此前准备的" + item + "已告一段落"
                else:
                    summary = "正在准备" + item
                    if "第一次" in part or "首次" in part:
                        summary += "，这是第一次"
                    if topic == "report":
                        for candidate in parts[index:index + 2]:
                            if not re.search(r"(?:我|^)(?:最|也|很|有点)?(?:怕|担心)", candidate):
                                continue
                            reason = next((fact for fact, keywords in _CONCERNS if re.search(keywords, candidate)), "")
                            if reason:
                                summary += "，" + reason
                                break
                yield topic, summary, (21 if topic == "study" else 10) * _DAY
                break


def _controls(line):
    direct = len(line) <= 220 and not memory._UNRELIABLE.search(line) and not memory._QUESTION.search(line)
    if not direct:
        return "", set(), False
    if memory._START.fullmatch(line):
        return "start", set(), True
    stop, forget = memory._STOP.fullmatch(line), memory._FORGET.fullmatch(line)
    if not stop:
        stop = re.fullmatch(r"(?:派蒙[，, ]*)?(?:请)?(?:别再|不要再)(?:记住|记录|保存|记下|记)(.+)", line)
    if stop or forget:
        target = ((stop[1] if stop else forget[1] or forget[2]) or "").strip()
        targets = _topics(target)
        if "work" in targets and "工作" in target:
            targets.update(("report", "choice"))
        if "style" in targets:
            targets.add("mode")
        return ("stop" if stop else "forget"), targets, bool(memory._ALL.fullmatch(target))
    return "", set(), False


def _schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS life_notes (owner TEXT, session TEXT, topic TEXT, summary TEXT, "
               "source_event TEXT, observed REAL, expires REAL, PRIMARY KEY(owner,session,topic))")
    db.execute("CREATE TABLE IF NOT EXISTS life_events (owner TEXT, event TEXT, session TEXT, PRIMARY KEY(owner,event))")
    db.execute("CREATE TABLE IF NOT EXISTS life_stops (owner TEXT, topic TEXT, PRIMARY KEY(owner,topic))")


def real_life_context(state_dir, owner, message_id, text, *, session_id, now=None):
    """Call only after binding the raw QQ event, current text and gateway session.

    Each profile owns its SQLite directory. Transient preferences live for one
    hour; an explicitly ongoing preference lives for 45 days. Return context
    for the current model call; never send a separate QQ message.
    """
    if (not all(isinstance(v, str) and v.strip() for v in (owner, message_id, text, session_id))
            or re.search(r"[,;*\s]", owner) or owner != os.getenv("QQ_ALLOWED_USERS", "").strip()):
        return ""
    text = text.strip()
    if memory._NON_CHAT.match(text):
        return ""
    line = text.rstrip("。！! ").strip()
    action, targets, all_topics = _controls(line)
    relevant = _topics(text)
    requested = _mode(text)
    if not action and is_intimate_turn(text):
        return "\n".join(filter(None, (_GUIDE, _MODE_TEXT.get(requested, ""),
            "这是私密话题，就事论事，只使用这次明确说过的情况。可以自然讨论亲密关系、双方同意、随时改变主意、避孕和性健康。"
            "不要猜年龄、性别、取向、经历或伴侣想法，不追问可识别身份。谈界限时优先让当事人能自在表达愿意、不愿意或暂停；"
            "已经答应也可以直接改变主意、立即停止，不需要伴侣批准，也不承诺待会儿继续。"
            "若问怎样开口，可以直说‘我现在想停下来，请先停。之后要不要继续，到时候我再告诉你。’"
            "不要让他们用亲密行为来证明感情。问健康问题时只给有依据的一般信息，个人风险或症状需要时建议专业咨询。"
            "回复用成年人的日常语言，避免羞耻化、角色扮演和未经请求的说教。", _NOW_ONLY)))
    if not action and (not (requested or relevant or _REAL.search(text)) or (_GAME.search(text) and not requested)):
        return ""
    clock = now if now is not None else datetime.now(_LOCAL)
    if clock.utcoffset() is None:
        raise ValueError("Expected a timezone-aware clock")
    stamp = clock.timestamp()
    owner, session, event = (memory._digest(v) for v in (owner, session_id, message_id))
    guidance = [_GUIDE]
    guidance.extend(note for pattern, note in _SITUATIONS if pattern.search(text))
    if re.search(r"开头.{0,6}句|怎么开口|怎么措辞|该怎么说|替我想一句|能直接说|怎么回复", text):
        guidance.append("对方要能直接说出口的话。按所问长度给一版，再用一句话说明理由。"
                        "不知道谁做了哪一步，就在那一处用[我实际负责的部分]一类占位。"
                        "所有人名、金额、指标、听众心里的评价都不能替对方填，连举例也省去。")
        if "report" in relevant and re.search(r"分工|团队.{0,5}贡献", text):
            guidance.append("这个场景可从两句话改起：‘这一季我们一起做的是[团队共同承担的事项]。"
                            "其中我负责[本人承担的部分]，接下来我先讲这部分怎样和[团队负责的部分]衔接。’"
                            "尊重对方担心抢功的原意，不替听众猜相反的担忧。")
    with memory._transaction(Path(state_dir)) as db:
        _schema(db)
        db.execute("DELETE FROM life_notes WHERE owner=? AND expires<=?", (owner, stamp))
        seen = db.execute("SELECT session FROM life_events WHERE owner=? AND event=?", (owner, event)).fetchone()
        if seen and seen[0] != session:
            return ""
        if not seen:
            db.execute("INSERT INTO life_events VALUES(?,?,?)", (owner, event, session))
        if action == "start":
            if not seen:
                db.execute("DELETE FROM life_stops WHERE owner=?", (owner,))
            return "现实生活手记从现在起可重新记录，之前清除的内容不会恢复。"
        if action and (all_topics or targets):
            if not seen:
                if all_topics:
                    db.execute("DELETE FROM life_notes WHERE owner=?", (owner,))
                else:
                    db.executemany("DELETE FROM life_notes WHERE owner=? AND topic=?", [(owner, t) for t in targets])
                if action == "stop":
                    db.executemany("INSERT OR IGNORE INTO life_stops VALUES(?,?)",
                                   [(owner, t) for t in ({"*"} if all_topics else targets)])
            return "已按旅行者的请求清除指定范围的现实生活手记。不要复述内容。" + ("该范围已停记。" if action == "stop" else "")
        if action:
            return ""
        blocked = {row[0] for row in db.execute("SELECT topic FROM life_stops WHERE owner=?", (owner,))}
        if db.execute("SELECT 1 FROM blocked WHERE owner=? AND topic='*'", (owner,)).fetchone():
            blocked.add("*")
        private = bool(memory._PRIVATE.search(text) or _PRIVATE.search(text) or memory._UNRELIABLE.search(text))
        if private or "*" in blocked:
            return "\n".join(filter(None, (*guidance, _MODE_TEXT.get(requested, ""), _NOW_ONLY)))
        if not seen:
            notes = list(_facts(text)) if len(text) <= 600 else []
            if corrected := _CORRECTION.fullmatch(line):
                old, new = corrected.groups()
                old_topic = _KNOWN[old]
                notes = []
                removed = db.execute("DELETE FROM life_notes WHERE owner=? AND topic=? "
                                     "AND instr(summary,?)>0 AND observed<=?", (owner, old_topic, old, stamp)).rowcount
                if removed:
                    notes.append((_KNOWN[new], "正在准备" + new, 10 * _DAY))
            if requested:
                persistent = _PERSIST_MODE.search(text)
                if persistent:
                    db.execute("DELETE FROM life_notes WHERE owner=? AND session=? AND topic='mode'", (owner, session))
                notes.append(("style" if persistent else "mode", requested, 45 * _DAY if persistent else 3600))
            for topic, summary, duration in notes:
                if topic in blocked:
                    continue
                # Hermes may rotate a gateway session for the same private
                # owner. Only "this time" listening mode ends at that boundary.
                scope = session if topic == "mode" else "profile"
                db.execute("INSERT INTO life_notes VALUES(?,?,?,?,?,?,?) ON CONFLICT(owner,session,topic) DO UPDATE SET "
                           "summary=excluded.summary,source_event=excluded.source_event,observed=excluded.observed,expires=excluded.expires "
                           "WHERE life_notes.observed<=excluded.observed", (owner, scope, topic, summary, event, stamp, stamp + duration))
        notes = db.execute("SELECT topic,summary,observed FROM life_notes WHERE owner=? AND "
                           "(session='profile' OR (topic='mode' AND session=?)) AND expires>? ORDER BY observed DESC",
                           (owner, session, stamp)).fetchall()
        modes = {topic: summary for topic, summary, _ in notes if topic in {"style", "mode"} and topic not in blocked}
        mode = requested or modes.get("mode") or modes.get("style")
        if mode:
            guidance.append(_MODE_TEXT[mode])
        matched = [{"本人自述": summary, "记录日": datetime.fromtimestamp(observed, _LOCAL).date().isoformat()}
                   for topic, summary, observed in notes if topic != "style" and topic in relevant and topic not in blocked]
        if matched:
            guidance.append("只在与这次话题相关时接回以下本人自述；记录日不是事情发生日。以本轮更正为准。"
                            + json.dumps(matched[:2], ensure_ascii=False))
        elif _RECALL.search(text):
            guidance.append("生活手记没有可核实的对应条目。如果本轮另有带来源的个人档案，可以使用；仍缺的细节请本人确认。")
    return "\n".join(guidance)
