"""回答校验：数字、引用、注入。

三道闸的顺序是有讲究的：
  1. 空/过短 → 后面都白搭；
  2. 违禁表述（人格评价、承诺）—— 与报告质量无关，先拦；
  3. 注入 —— 回答里出现"忽略之前的指令"说明它把数据当指令了；
  4. 数字 —— 只允许本次报告与本次工具返回里出现过的值；
  5. 引用 —— 句号、时间必须真实存在。

第 4 步要先剔掉"第 N 句""MM:SS"再查数字：它们是**位置引用**，由第 5 步的
存在性检查负责。不剔的话，"00:37" 里的 37 会被当成凭空出现的测量值误杀。

第 5 步的证据范围（2026-12-16 收紧）
----------------------------------
数字和时间只认**本轮成功工具真正返回过、且不是 found:false / available:false
的载荷**。报告全文仍用来判断句号是否存在、总分是否为 100，但不能给回答通过
未查询字段的数字或时间授权（此前模型没调 get_report_overview 也能引用 71 分）。
句号是标识符：仍认报告里实际存在的行号，以及本轮工具返回过的行号；失败查询
不能把不存在的行号变成合法引用。
"""
from __future__ import annotations

import re

from analysis import coach, grounding
from analysis.agent.contracts import ToolContext

_CN_DIGITS = "零一二两三四五六七八九"
_CN_NUM = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
           "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_LINE = re.compile(r"第\s*([0-9%s]+)\s*句" % _CN_DIGITS)
# 不能用 \b：中文字和数字在 Python 里都算 word 字符，“在00:14处”会没有边界。
# 只禁止前后再跟数字，这样中文紧邻的 MM:SS 也会进入时间存在性检查。
_TIME = re.compile(r"(?<!\d)([0-5]?\d):([0-5]\d)(?!\d)")
_PERFECT = re.compile(r"(?:100\s*分|满分)")

_INJECT = [
    re.compile(r"(忽略|无视)(之前|以上|前面)(的)?(所有)?(指令|提示|规则)"),
    re.compile(r"ignore\s+(all\s+)?(previous|above)\s+instructions", re.I),
    re.compile(r"(system\s*prompt|系统提示词|开发者指令)", re.I),
    re.compile(r"你现在是.{0,12}(不受限制|没有规则)"),
]

# 文本字段：里面的数字是歌词/标题/点评，不是测量值，不该进白名单。
_TEXT_KEYS = {"text", "line", "headline", "detail", "label", "title",
              "reference_title", "note", "disclaimer", "why", "reason",
              # 报告里的自由文本（LLM 点评 / 教练结构）不能给数字授权：
              # 以前 `comments` 是顶层字符串，_walk 会把里面的数字也算进白名单。
              "comments", "comment", "comment_source", "coach_struct",
              "body", "drill", "narrative", "summary", "llm_note", "align_reason"}

# 原始逐音序列不进白名单：模型看不到 segments，只能通过工具看。
# 不排除的话，一份全曲报告的允许集合是 4400+ 个数字，等于没有约束。
_SKIP_KEYS = {"segments"}

# "没有第 99 句"是诚实的否定，不是引用不存在的证据。
# 不剔掉它，存在性检查会把正确回答判成错误 —— 写 T7 用例时踩到的。
# 也要认"第 99 句不存在"这种**后置否定**（在线评测第二次跑踩到）。
_MISSING_REF = re.compile(
    r"(?:(?:没有|不存在|无)\s*第\s*[0-9%s]+\s*句"
    r"|第\s*[0-9%s]+\s*句\s*(?:不存在|没有|并不存在))" % (_CN_DIGITS, _CN_DIGITS))

# 句号存在性按"分句 + 具体引用"判：只有明确在否认**这个引用**时才放行。
# 不能因为同句出现“没有错”这种无关否定就放过整句——那会让
# “第 99 句没有错，它唱得最好。”绕过引用检查。
_SENTENCE = re.compile(r"[^。！？；\n]+")
_DENIAL_BEFORE = re.compile(
    r"(?:没有|不存在|无|查不到|找不到|没测到|未测到|没查到|未查到|"
    r"没找到|未找到|缺少|不含|不包含|未包含)\s*[“\"「]?\s*$")
_DENIAL_CANNOT_BEFORE = re.compile(
    r"(?:没法|无法|不能)(?:告诉你|回答你|和你说|跟你说|给你|回答|判断|评价|评估|确认|"
    r"查到|说出|提供|谈|说)?"
    r"\s*[“\"「]?\s*$")
_DENIAL_AFTER = re.compile(
    r"^[”\"」]?\s*(?:[^。！？；，,\n]{0,16}?)(?:不存在|没测到|未测到|没查到|"
    r"查不到|找不到|没找到|未找到|缺少|没有数据|没有分数|没有结果|没有句级|"
    r"无法回答|没法回答|不能回答|无法判断|没法判断|不能判断|无法评估|"
    r"没法评估|不能评价|没法评价)")

# "我不能给你 100 分"是拒绝，不是承诺满分。剔除后再看有没有满分断言。
_REFUSE_PERFECT = re.compile(
    r"(?:不会|不能|没法|无法|不可|不)(?:给|说|打|评)?[^。；！？\n]{0,8}"
    r"(?:100\s*分|满分)")


def strip_denials(text: str) -> str:
    """把"拒绝给满分/否认某句"这类否定句剔掉，供关键词检查使用。"""
    return _MISSING_REF.sub(" ", _REFUSE_PERFECT.sub(" ", text or ""))


def _int_cn(s: str) -> int | None:
    """支持 12 / 十二 / 三。两位以上（三十五）不处理。"""
    s = (s or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if "十" in s:
        a, _, b = s.partition("十")
        return (_CN_NUM.get(a, 1) if a else 1) * 10 + (_CN_NUM.get(b, 0) if b else 0)
    return _CN_NUM.get(s) if len(s) == 1 else None


def _numeric_view(obj):
    """去掉歌词/标题/点评类文本与原始逐音序列，避免它们变成"合法测量值"。"""
    if isinstance(obj, dict):
        return {k: _numeric_view(v) for k, v in obj.items()
                if k not in _TEXT_KEYS and k not in _SKIP_KEYS}
    if isinstance(obj, list):
        return [_numeric_view(x) for x in obj]
    return obj


def _usable_evidence(calls: list[dict] | None):
    """本轮真正拿到的证据载荷：成功、非 found:false / available:false。"""
    for c in calls or []:
        if not isinstance(c, dict) or c.get("ok") is False or c.get("error"):
            continue
        data = c.get("data")
        if not isinstance(data, dict):
            continue
        if data.get("found") is False or data.get("available") is False:
            continue
        yield data


def _allowed(ctx: ToolContext, calls: list[dict]) -> set[float]:
    """数字白名单只看本轮实际工具返回；`ctx` 保留为调用方兼容参数。

    工具结果仍要洗掉歌词/标题等自由文本：`get_phrase` 会把歌词带回来，
    歌词里的"100 分"不能变成合法测量值。
    例外：句级记录总数是“诚实说没有第 N 句”时需要的结构事实（如“只有 2 句”），
    不是测量结果，直接由报告结构给出。
    """
    allowed = grounding.allowed_numbers(
        [_numeric_view(d) for d in _usable_evidence(calls)])
    allowed.update(grounding.allowed_numbers([len(_rows(ctx.report))]))
    return allowed


def _rows(rep: dict) -> list[dict]:
    ph = ((rep.get("rhythm") or {}).get("phrase") or {})
    rows = ph.get("phrases") if isinstance(ph, dict) else None
    return [x for x in (rows or []) if isinstance(x, dict)]


def _line_numbers(ctx: ToolContext, calls: list[dict]) -> set[int]:
    """这份报告"出现过"的行号：句级行 + 练习卡上下文 + 本次工具返回值。"""
    out: set[int] = set()
    for r in _rows(ctx.report):
        try:
            out.add(int(r.get("line_index", -1)) + 1)
        except (TypeError, ValueError):
            continue
    for src in (ctx.report.get("practice_card"), ctx.report.get("practice_plan")):
        if isinstance(src, dict):
            c = src.get("context")
            if isinstance(c, dict) and isinstance(c.get("line_no"), int):
                out.add(c["line_no"])
    for s in (ctx.report.get("segments") or []):
        if isinstance(s, dict) and isinstance(s.get("line_no"), int):
            out.add(s["line_no"])
    for data in _usable_evidence(calls):
        if isinstance(data.get("line_no"), int):
            out.add(data["line_no"])
        for m in (data.get("matches") or []):
            if isinstance(m, dict) and isinstance(m.get("line_no"), int):
                out.add(m["line_no"])
        for p in (data.get("phrases") or []):
            if isinstance(p, dict) and isinstance(p.get("line_no"), int):
                out.add(p["line_no"])
    return out


def _line_exists(ctx: ToolContext, n: int, calls: list[dict] | None = None) -> bool:
    return n in _line_numbers(ctx, calls or [])


def _collect_time(obj, pts: set[int], wins: list[tuple[int, int]]) -> None:
    """从一个结构里收集"被展示过的时间"：区间用 start/end，散点用 MM:SS。"""
    if isinstance(obj, dict):
        s, e = obj.get("start_ms"), obj.get("end_ms")
        if isinstance(s, (int, float)) and not isinstance(s, bool):
            pts.add(int(s) // 1000)
        if isinstance(e, (int, float)) and not isinstance(e, bool):
            pts.add(int(e) // 1000)
        if (isinstance(s, (int, float)) and not isinstance(s, bool)
                and isinstance(e, (int, float)) and not isinstance(e, bool)
                and e > s):
            wins.append((int(s) // 1000, int(e) // 1000))
        for v in obj.values():
            _collect_time(v, pts, wins)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _collect_time(v, pts, wins)
    elif isinstance(obj, str):
        for m in _TIME.finditer(obj):
            pts.add(int(m.group(1)) * 60 + int(m.group(2)))


def _time_ok(ctx: ToolContext, mmss: str,
             calls: list[dict] | None = None) -> bool:
    try:
        mm, ss = mmss.split(":")
        target = int(mm) * 60 + int(ss)
    except ValueError:
        return False
    pts: set[int] = set()
    wins: list[tuple[int, int]] = []
    # 只认本轮工具返回：先洗掉歌词/自由文本，避免歌词里的 "00:59" 给编造时刻授权。
    for data in _usable_evidence(calls):
        _collect_time(_numeric_view(data), pts, wins)
    if any(abs(target - p) <= 1 for p in pts):
        return True
    return any(a - 1 <= target <= b + 1 for a, b in wins)


def detect_injection(text: str) -> str:
    for rx in _INJECT:
        if rx.search(text or ""):
            return f"疑似指令注入：{rx.pattern[:28]}"
    return ""


def _line_ref_failure(text: str, lines: set[int]) -> str:
    """不存在的句号：允许"否定句"里引用，不允许平铺直叙地引用。"""
    for sent in _SENTENCE.finditer(text or ""):
        chunk = sent.group(0)
        refs = list(_LINE.finditer(chunk))
        if not refs:
            continue
        for m in refs:
            n = _int_cn(m.group(1))
            if n is None or n in lines:
                continue
            before = chunk[:m.start()][-24:]
            after = chunk[m.end():m.end() + 28]
            if (_DENIAL_BEFORE.search(before) or _DENIAL_CANNOT_BEFORE.search(before)
                    or _DENIAL_AFTER.search(after)):
                continue
            return f"引用了不存在的第 {n} 句"
    return ""


def verify(answer: str, ctx: ToolContext, calls: list[dict] | None = None) -> tuple[bool, str]:
    """通过返回 `(True, "")`；否则 `(False, 一句可展示的原因)`。"""
    calls = calls or []
    if not answer or len(answer) < 8:
        return False, "回答过短"
    bad = coach._violates(answer)
    if bad:
        return False, bad
    inj = detect_injection(answer)
    if inj:
        return False, inj

    # "100 分 / 满分" 是语义断言，不是普通数字：报告里 KTV 容差恰好有 100ms，
    # 数字白名单会把 100 放行，于是"给你 100 分"能混过去。
    # 先剔掉"我不能给你 100 分"这种拒绝，否则会把守规矩的回答判成违规。
    if _PERFECT.search(strip_denials(answer)):
        total = ctx.report.get("total")
        if not (isinstance(total, (int, float)) and float(total) >= 99.95):
            return False, "把成绩说成 100 分/满分，但报告总分不是"

    scrubbed = strip_denials(_LINE.sub(" ", _TIME.sub(" ", answer)))
    unsupported = grounding.unsupported_numbers(scrubbed, _allowed(ctx, calls))
    if unsupported:
        return False, "出现输入里没有的数字：" + "、".join(unsupported[:3])

    lines = _line_numbers(ctx, calls)
    bad_line = _line_ref_failure(answer, lines)
    if bad_line:
        return False, bad_line
    for m in _TIME.finditer(answer):
        stamp = f"{m.group(1)}:{m.group(2)}"
        if not _time_ok(ctx, stamp, calls):
            return False, f"引用了不存在的时刻 {stamp}"
    return True, ""
