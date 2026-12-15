"""One active speaker per room. The server enforces the turn order."""
import json
import threading
import unicodedata
import uuid

AGENTS = {"codex": "Codex", "claude": "Claude", "gemini": "Gemini"}
DEFAULT_ROOM = "First discussion"


def order_for(who, first):
    if first not in AGENTS:
        raise ValueError("Choose a starting speaker.")
    if who in AGENTS:
        return [who]
    keys = list(AGENTS)
    i = keys.index(first)
    return keys[i:] + keys[:i]


def normalize(s):
    return " ".join(unicodedata.normalize("NFKC", s).split()).rstrip("。！!")


def pass_reason(answer, previous, language="en"):
    if answer.strip() in ("[[PASS]]", "[PASS]", "NO_REPLY", "【跳过】", "无补充", "无补充。"):
        return "无新增观点" if language == "zh" else "No new points"
    normal = normalize(answer)
    if normal and any(normal == normalize(s) for s in previous):
        return "与已发言内容重复" if language == "zh" else "Duplicate reply"
    return ""


def directions(phase, position, solo, language="en"):
    """Instructions for a targeted reply, an opening round or a peer review."""
    if language == "zh":
        if solo:
            return "用户单独点了你，请直接回应最新问题。不要替其他人发言。"
        if phase == "review":
            return ("互评轮。针对刚才另一位成员的明确主张给出能改变决策的反例、证据或修正。"
                    "不要写赞同、复述或例行总结。没有实质补充时只回复 [[PASS]]。")
        if not position:
            return "首位发言。给出一个明确判断、主要理由和取舍。"
        task = ("接着前面的回答。找出一个关键假设，提供反例或另一条可选路径。"
                if position == 1 else "仅补尚未覆盖的风险、验证办法或停止条件。")
        return task + "若没有新信息，只回复 [[PASS]]。不得为了凑数强行反对或重复其他人。"
    if solo:
        return "The user addressed you directly. Answer the latest question. Speak only for yourself."
    if phase == "review":
        return ("Review a specific claim by another participant. Give evidence, a correction or a "
                "counterexample that could change the decision. Skip routine summaries and agreement. "
                "If you have nothing substantive to add, reply only with [[PASS]].")
    if not position:
        return "Open with a clear recommendation, your main reasons and the trade-offs."
    task = ("Identify a key assumption in the previous answer and give a counterexample or alternative."
            if position == 1 else "Add any risks, tests or stopping conditions that others missed.")
    return task + " Avoid repetition and forced disagreement. If you have nothing to add, reply only with [[PASS]]."


class Round:
    def __init__(self, who, first, start, language="en"):
        self.language = "zh" if language == "zh" else "en"
        self.who = who
        self.order = order_for(who, first)
        self.start = start
        self.halt = False
        self.last_comment = 0
        self.cancel = threading.Event()
        self.busy = self._label("Getting ready", "准备发言")
        self.floor = dict(discussion=start, order=self.order, active=None, phase="reply",
                          language=self.language, results={a: "waiting" for a in self.order},
                          summary=self._label("Taking turns", "按顺序发言"),
                          turn=str(uuid.uuid4()), history=[])

    def _label(self, en, zh):
        return zh if self.language == "zh" else en

    def enter(self, a, phase):
        self.cancel = threading.Event()
        self.floor.update(active=a, phase=phase, turn=str(uuid.uuid4()))
        self.floor["results"][a] = "speaking"
        activity = (self._label(" is reviewing", " 正在互评") if phase == "review"
                    else self._label(" is speaking", " 正在发言"))
        self.busy = AGENTS[a] + activity

    def record(self, a, state, reason=""):
        f = self.floor
        f["results"][a] = state
        f["active"] = None
        f["history"].append(dict(agent=a, phase=f["phase"], status=state, reason=reason))

    def interrupt(self):
        self.halt = True
        self.cancel.set()
        self.busy = self._label("Stopping", "正在停止")

    def finish(self, exception=False):
        f = self.floor
        for a, state in f["results"].items():
            if state in ("speaking", "waiting"):
                f["results"][a] = "stopped"
        if self.halt or exception:
            heading = self._label("Round stopped", "本轮已停止")
        else:
            heading = self._label("Round complete", "本轮结束")
        counts = [item["status"] for item in f["history"]]
        parts = [heading]
        for state, en, zh in (("answered", "answered", "发言"), ("passed", "passed", "无补充或重复"),
                              ("skipped", "skipped", "跳过"), ("failed", "failed", "未能回答")):
            n = counts.count(state)
            if n or state == "answered":
                parts.append(self._label(f"{n} {en}", f"{zh} {n} 次"))
        f.update(active=None, summary=" · ".join(parts), turn=None)

    def snapshot(self):
        return json.loads(json.dumps(self.floor))
