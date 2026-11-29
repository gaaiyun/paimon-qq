"""Read the current traveler's data through existing authenticated companion services."""
import re

from . import chat_files, companion_tools, personal_profile, private_talk, workstation


def respond(name, args, owner, text):
    from hermes_constants import get_hermes_home
    from .chat_media import bound_tool_turn
    home = get_hermes_home()
    folder = home / "paimon-travel"
    turn = bound_tool_turn()
    if not turn or turn.owner != owner:
        return {"status":"unavailable", "text":"没有当前私聊的授权。"}
    if name == "paimon_weather":
        if set(args) != {"city","day"}:
            return {"status":"invalid","text":"请提供原话中的城市和日期。"}
        forecast = companion_tools.forecast(args["city"], args["day"], text)
        if forecast["status"] == "ok":
            from .chat_media import remember_forecast_source
            remember_forecast_source(forecast["sources"][0])
        return forecast
    if name == "paimon_attachment":
        op = args.get("operation")
        if set(args) != {"operation"} or op not in ("read","count"):
            return {"status":"invalid","text":"可读正文或统计行数。"}
        if not re.search(r"附件|刚[才传发交]|剛[才傳發交]|[这那上]份|[这那]张表|[檔档文]件|表格|清[单單]|补给表|文[档檔]|CSV|PDF|DOCX",text,re.I):
            return {"status":"unavailable","text":"这条消息没有提到要看的附件。"}
        from gateway.platforms.base import get_document_cache_dir
        info, _ = chat_files.process(home, get_document_cache_dir(), owner, op)
        ok = info.startswith("《")
        return {"status": "ok" if ok else "unavailable","text":info}
    if private_talk.classify(folder, owner, text) or personal_profile.sensitive_recall(text):
        return {"status":"unavailable", "text":"本轮保持私密，只参考旅行者当前分享的内容。"}
    if name == "paimon_memory":
        if args or re.search(r"别.{0,5}记|忘记|忘掉|清除|不要.{0,4}记|忘記|取消",text):
            return {"status":"unavailable","text":"本轮不查记忆。"}
        detail, _ = personal_profile.context(folder,owner,text)
        return {"status":"ok" if detail else "empty","text":detail or "没有找到可引用的相关记忆。"}
    if name == "paimon_local_document":
        query = args.get("topic")
        if (set(args) != {"topic"} or not isinstance(query,str) or not query or query not in text
                or not re.search(r"笔记|筆記|文[档檔件]|资料|資料|obsidian|[GH]:[\\/]", text,re.I)
                or re.search(r"别查|别读|不要读|不用[看查]|別查|不要查|別讀",text)):
            return {"status":"unavailable","text":"需要本轮提到的已授权文档或笔记主题。"}
        rows = workstation.relevant_documents(home, owner, turn.event_id, query)
        return {"status":"ok" if rows else "unavailable","documents":rows,
                "text":"以下为授权文档的原文摘录。" if rows else "没有取到文档。可能是电脑离线、目录未授权或没有匹配文件。"}
    return {"status":"invalid","text":"未知工具。"}
