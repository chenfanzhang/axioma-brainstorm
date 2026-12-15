"""Scripted, offline walkthrough. No source enumeration, client discovery or model calls."""
import json
import uuid

DELAY_SECONDS = 1.8

_OPEN = {
    "codex": (
        "Invite ten testers on Friday. We can watch where they get stuck before we widen access. A public link would make a broken sign-up flow much harder to contain.",
        "建议周五先邀请十位测试者。我们可以看看他们在哪一步卡住。公开链接一旦传开，注册流程出了问题就很难控制影响范围。"),
    "claude": (
        "Ten hand-picked testers could all be power users. Include five people who have never seen the product, and let them try it without a walkthrough.",
        "如果十个人都是熟手，试点结果会偏乐观。请选五位从未见过产品的用户，让他们在没有讲解的情况下自己试。"),
    "gemini": (
        "Set the release criteria before the invitations go out. Count how many people finish the first task independently and log every blocker.",
        "发邀请前先定好开放标准。记录有多少人独立完成第一项任务，以及每个阻碍他们的问题。"),
}


def reply(agent, folder, prompt, sid, src, stop, *, model=None, report=None):
    if src is not None or model is not None:
        raise RuntimeError("This demo does not connect to a client.")
    if stop.wait(DELAY_SECONDS):
        raise RuntimeError("Stopped")
    info = json.loads(prompt.split("\n", 1)[1])
    zh = info["language"] == "zh"
    phase = info["发言阶段"]
    if report:
        report("demo", "configured")
    if phase == "chair":
        more = info["讨论轮次"] == 1 and not info["结束条件"]
        if more:
            data = dict(verdict="continue", speakers=["gemini"], next_step="", disagreement="",
                        summary="先小范围试用，开放标准还未定。" if zh else "The pilot has support. The release threshold is still open.",
                        reasons="需要可观察的指标。" if zh else "We need an observable threshold.",
                        question="哪些条件全部满足后才可以扩大邀请？" if zh else "What must be true before we expand the pilot?")
        else:
            data = dict(verdict="resolved", speakers=[], question="", disagreement="",
                        summary="周五先邀请十位测试者，暂缓公测。" if zh else "Invite ten testers on Friday and hold the public launch.",
                        reasons="先验证新用户能否独立完成任务，也让团队有时间修复问题。" if zh else "This tests onboarding with newcomers while the team can still fix problems quickly.",
                        next_step="邀请五位新手和五位熟手。至少八人独立完成任务、所有严重问题解决后，再评估是否公测。" if zh else "Recruit five newcomers and five experienced users. Revisit public access after eight finish unaided and all critical issues are fixed.")
        answer = json.dumps(data, ensure_ascii=False)
    elif phase == "debate":
        answer = ("十人中至少八人无需帮助完成任务，而且严重问题全部解决后再扩大范围。样本很小，仍需继续跟踪。"
                  if zh else "Expand only after at least eight of ten finish unaided and every critical issue is resolved. Keep monitoring because the sample is small.")
    elif phase == "review":
        answer = ("复核时也要记录新手和熟手分别花了多久。" if zh else "Also compare completion time for newcomers and experienced testers.")
    else:
        answer = _OPEN[agent][int(zh)]
    return sid or str(uuid.uuid4()), answer
