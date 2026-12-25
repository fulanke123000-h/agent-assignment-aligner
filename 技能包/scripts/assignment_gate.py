#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""assignment_gate — 交办单的「活契约」闸门（2026-12-06）。

★★ 它解决什么（用户裁定）：
   skill 写了"未填单子不许执行"，但没有强制力——agent 读完照样往下走。
   而且单子不是静态产物：第二轮起用户可能已悄悄改了判断，旧单子其实已失效。
   ⇒ 真正的闸不是"有没有单子"，是"这一轮有没有做过【指令 vs 单子】的矛盾判定"。

★★ 分工（绝不越界去判语义——那是刚在 checker 删掉的 C1/C2 的病）：
   · agent 做语义判断：本轮指令与单子是否矛盾（只有它能判）
   · 本脚本只查**痕迹**：这一轮判定做了吗、结论是"一致"还是"矛盾"
   · 没痕迹 ⇒ 不准动手（写操作 deny）；痕迹=矛盾 ⇒ 过程内熔断；第一轮没单子 ⇒ 开始即熔断

★★ 三层同时存在（不是三选一）：
   L1 UserPromptSubmit  软：注入单子原文＋"本轮先判"，并把本轮指纹写进 gate.json.current
   L2 PreToolUse        硬：无本轮痕迹 / 痕迹=矛盾 ⇒ deny（开始即熔断 & 过程内熔断共用这一层）
   L3 --check           写痕迹的入口（agent 判完调它；语义结论由 agent 给，脚本只存）

状态文件（包外，用户侧 ~/.agent-assignment-aligner/<包名>/）：
   assignment.md  活契约单子（首轮落盘，后续原地改，不存多份）
   gate.json      {"current": {...}, "verdict": {...}, "branch": {...}, "preflight": {...}, ...}
                   ★ 痕迹各自带指纹：UserPromptSubmit 写 current；agent 判矛盾写 verdict、
                     判最省分支写 branch；开工前置图谱写 preflight；PreToolUse 五道痕指纹都要对上本轮。
   ★★ branch.saved = "无" 时必须给"为什么这步没有更省路"——否则写"无"本身就是最省分支（判据1 假绿）。

用法：
   assignment_gate.py --hook-user     # UserPromptSubmit：stdin JSON → 注入上下文
   assignment_gate.py --hook-tool     # PreToolUse：stdin JSON → pass/deny（pass＝本闸不拦截，权限交回宿主）
   assignment_gate.py --check --verdict consistent|conflict|delegated [--note "..."]  # agent 写本轮判定（矛盾/笼统授权）
   assignment_gate.py --branch --saved 无|甲|乙|丙|丁|元层 [--note "..."]  # agent 写本轮"最省分支"判定
   assignment_gate.py --preflight --payload '<json>'  # 写本轮开工前置图谱（流程依赖／四项调研／skill 检索）
     payload 键：stages[{name,input,action,artifact,accept,deps}]／dependency／block；
                research{case,domain,method,constraints:{status,evidence|reason|plan}}；
                skills{searched,hits[{name,why,use}],gap{choice,no|generate|record；note；
                decision_pack{background,costs,tendency,reverse}}}；
                surfaces[{name,audience,baseline,accept_signal}]／
                isolation[{mode:HITL|AFK,grounds[],sanitized}]（与 stages 逐阶段对齐）
   assignment_gate.py --init --sheet "单子全文"    # 首轮出单落盘
   assignment_gate.py --show          # 人读：当前单子与本轮痕迹
   assignment_gate.py --reset --reason "<≥8字理由>"  # 作废单子（完工/改派）
"""
import argparse
import hashlib
import io
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
NAME = os.path.basename(os.path.abspath(ROOT).rstrip("\\/"))
# ★ 2026-12-08 交办模式：状态落在**工作区**（跟着项目走、可删即退），不再是用户级常驻。
#   hook 从 stdin 的 cwd 取工作区；CLI 从 os.getcwd() 取。用函数动态算，不用模块级常量。
MODE_DIRNAME = ".assignment-mode"
# ★ 2026-12-12 SEC-02：开工前置程序的四项调研，不得留空。
RESEARCH_KEYS = ("case", "domain", "method", "constraints")
_CWD = None   # hook 模式下由 stdin.cwd 设置；CLI 模式为 None ⇒ 用 os.getcwd()

def _sd():
    return _state_dir(_CWD)

def _state_dir(cwd=None):
    return os.path.join(cwd or os.getcwd(), MODE_DIRNAME)

def _sheet(cwd=None):
    return os.path.join(_state_dir(cwd), "assignment.md")

def _gate(cwd=None):
    return os.path.join(_state_dir(cwd), "gate.json")

# 写操作才需要闸；读/搜索不拦（否则连"读单子"都会被自己拦住）
WRITE_TOOLS = {"Write", "Edit", "NotebookEdit", "MultiEdit"}
# ★ 2026-12-08 治 P-01：Bash 里也能写文件（python -c open(w)／sed -i／tee／重定向），
#   只挂 Write/Edit 等于**闸门拦的是另一条路**（判据1 假绿）。
#   识别写类 Bash 命令的形态特征；★ 诚实边界：这是**形态判断**，base64/变量拼接能绕，
#   它提高成本但不承诺堵死（判据13／第五章：查不出不等于没有）。
_BASH_WRITE_RE = re.compile(
    r"(\>\>?\s*|tee\s|sed\b.*?-i\b|perl\b.*?-i\b"
    r"|python(3)?\s.*(open\s*\(|write\s*\(|\.write_text|\.write_bytes)"
    r"|node\s.*(writeFile|appendFile)|ruby\s.*File\.write"
    r"|\brm\b|\bmv\b|\bcp\b|\bmkdir\b|\btouch\b|\btruncate\b)",
    re.I)
# 只读命令：这些命令本身不改文件；重定向另算（见 _has_outside(c, ">")）。
# ★ S3 修：旧版把 `grep -rn "rm"` 里的模式词当成写命令，只读被误拦。
_BASH_READ_CMDS = {
    "cat", "head", "tail", "less", "more", "grep", "egrep", "fgrep", "rg",
    "find", "ls", "dir", "pwd", "echo", "printf", "wc", "sort", "uniq",
    "cut", "diff", "stat", "file", "which", "where", "type", "date", "env", "printenv",
}
# 闸门自身调用必须放行，否则 agent 连 --check/--branch 都做不了（死锁）。
# ★ R2 修（2026-12-08 重检）：旧写法只要命令里出现脚本名就放行。
# ★ S1 修（2026-12-09 二轮）：再进一步——只放「整条命令就是一次真 CLI 调用」；
#   任何未加引号的 shell 拼接（#/;/&/|/换行）都不算自身调用，防止 `CLI && rm -rf` 早退放行。
# ★ B-M06③（2026-12-20）修：旧名单只认已下线的 `falsify_gate.py`，
#   现役证伪器 `falsify_mode.py` 真调用会被当成"外部写命令"误拦（证伪工具被自己的闸挡住）。
#   保留旧名兼容历史命令，补现役名；拼接命令仍由 _has_outside 拦，安全门不放宽。
# ★ 第7道/判据8 修：旧用 `search(t)` 子串匹配，`falsify_mode.py.evil`／`my_falsify_mode.py.bak`
#   都含名单串而获放行——扩大名单等于放大自豁免面。改为 basename 精确比对（下面 _gate_cli_call）。
_GATE_SELF = re.compile(r"^(assignment_gate|falsify_gate|falsify_mode)\.py$")
_PY_INTERP = re.compile(r"(?:^|[/\\])(?:python(?:3)?(?:\.\d+)?|py)(?:\.exe)?$", re.I)


def _shell_tokens(c):
    """按引号切 token——不解析 shell 语义，只保住引号内的空格/换行。"""
    return [t.strip().strip('"\'') for t in
            re.findall(r'"[^"]*"|\'[^\']*\'|\S+', str(c or ""))]


def _has_outside(c, chars):
    """引号外是否出现任一字符（#/;/&/|/换行/反引号/重定向符）。"""
    s = str(c or "")
    quote = None
    i = 0
    while i < len(s):
        ch = s[i]
        if quote:
            if ch == "\\" and i + 1 < len(s):
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "\"'":
            quote = ch
            i += 1
            continue
        if ch in chars:
            return True
        i += 1
    return False


def _py_code_writes(code):
    """python -c 的代码是否看起来在写——只认写模式/write/删除/进程调用。"""
    c = str(code or "")
    # 写模式必须是第二个参数：`open('x.txt')` 的文件名以 x 开头，曾被误判成模式 x。
    if re.search(r"open\s*\([^,)]*,[^)]*['\"][wax][^'\"]*['\"]", c, re.I):
        return True
    if re.search(r"\.(write|writelines|write_text|write_bytes|truncate)\s*\(", c, re.I):
        return True
    if re.search(r"\b(os\.(remove|unlink|rename|replace|mkdir|makedirs|system)|shutil\.|subprocess\.)", c, re.I):
        return True
    return False


def _gate_cli_call(cmd):
    """整条命令是否就是一次真闸门 CLI 调用（不是注释/字符串里带脚本名，也不是拼接后夹带写操作）。"""
    c = str(cmd or "")
    # ★ 假绿脑：重定向与 $(...) 也会让"真 CLI 调用"夹带写操作，必须一并拒绝自豁免。
    if _has_outside(c, "#;&|`\n>$"):
        return False
    toks = _shell_tokens(c)
    for i, t in enumerate(toks):
        # ★ basename 精确匹配：带路径的真脚本放行；名字里含名单串的假脚本不放行。
        if not _GATE_SELF.match(os.path.basename(t)):
            continue
        # 脚本 token 前面必须是 python/py 解释器；后面必须跟一个 --flag
        if i > 0 and _PY_INTERP.search(os.path.basename(toks[i - 1])) \
                and any(x.startswith("--") for x in toks[i + 1:]):
            return True
    return False


def _bash_is_write(cmd):
    """Bash 命令是否看起来在写文件——只查形态，不判语义。"""
    c = str(cmd or "")
    if _gate_cli_call(c):
        return False  # 真正的闸门自身调用（含 --check/--branch/--init/--gate）放行
    if _has_outside(c, ">"):
        return True   # 重定向一律写，哪怕前面是 cat/grep
    toks = _shell_tokens(c)
    if not toks:
        return False
    exe = os.path.basename(toks[0]).lower()
    if exe in _BASH_READ_CMDS:
        if exe == "sed" and any(x == "-i" or x.startswith("-i") for x in toks[1:]):
            return True
        # 读类命令作管道首段仍可能写：echo hi | tee gate.json、find . -delete
        if exe == "find" and re.search(r"-(?:delete|exec|ok|okall)\b", c):
            return True
        if re.search(r"\|\s*(?:sudo\s+)?(?:tee|rm|mv|cp|truncate|dd|sed\s+-i|perl\s+-i)\b", c, re.I):
            return True
        return False
    if _PY_INTERP.search(exe):
        if "-c" in toks:
            return _py_code_writes(" ".join(toks[toks.index("-c") + 1:]))
        return True   # 跑脚本可能写，保守当写
    return bool(_BASH_WRITE_RE.search(c))


def _bash_targets(cmd):
    """从 Bash 写类命令里抽出被写/删的目标路径（形态匹配，不判语义）。

    ★ R3 修：旧实现把无 file_path 的 Bash 一律替换成 `<bash-write>`，
    白名单比不到 gate.json/单子 ⇒ `echo x > gate.json` 在痕迹齐时放行。
    现在重定向 / tee / rm|mv|cp 的目标都抽出来走白名单。
    """
    c = str(cmd or "")
    out = []
    pat = r'(?:"([^"]+)"|\'([^\']+)\'|([^\s;|&<>]+))'
    for m in re.finditer(r'>>?\s*' + pat, c):
        out.append(next(g for g in m.groups() if g))
    for m in re.finditer(r'\btee\s+(?:-a\s+)?([^|;&\n]+)', c, re.I):
        out.extend(tk for tk in _shell_tokens(m.group(1)) if tk and not tk.startswith("-"))
    # ★ 多目标：rm -rf foo .assignment-mode 曾只抽首个目标 ⇒ 一条命令清空痕迹。
    for m in re.finditer(r'\b(?:rm|mv|cp)\s+([^|;&\n]+)', c, re.I):
        out.extend(tk for tk in _shell_tokens(m.group(1)) if tk and not tk.startswith("-"))
    # sed/perl -i、truncate、tee 等就地写：补抽它们后面的文件参数
    for m in re.finditer(r'\b(?:sed|perl|truncate)\b[^|;&\n]*?(?:-i\b|truncate\b)[^|;&\n]*?' + pat, c, re.I):
        g = next(x for x in m.groups() if x)
        if not g.startswith("-"):
            out.append(g)
    # ★ 保守兜底：python -c "open('gate.json','w')" 这类目标抽不全时，
    #   只要命令里出现 gate 载体的文件名/路径，就把它当目标——宁可多拦，不放载体绕过。
    gate_name = os.path.basename(_gate(_CWD))
    if gate_name in c:
        for m in re.finditer(pat, c):
            g = next(x for x in m.groups() if x)
            if gate_name in g and g not in out:
                out.append(g)
        if not any(gate_name in t for t in out):
            out.append(gate_name)
    return [t for t in out if t and not t.startswith("-")]


def _ensure():
    os.makedirs(_sd(), exist_ok=True)


def _read_gate():
    if not os.path.isfile(_gate(_CWD)):
        return {}
    try:
        with io.open(_gate(_CWD), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (ValueError, OSError):
        return {}


def _write_gate(d):
    _ensure()
    with io.open(_gate(_CWD), "w", encoding="utf-8", newline="\n") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


def _fp(session, prompt):
    """本轮指纹 = session_id + prompt 全文（同一句话重发算同一轮，改一个字算新一轮）。"""
    raw = "%s\x00%s" % (session or "", prompt or "")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _stdin():
    try:
        d = json.loads(sys.stdin.read() or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _out(obj):
    print(json.dumps(obj, ensure_ascii=False))


def _pass(reason=""):
    """本闸不拦截：只回 continue，不写 permissionDecision。

    ★ 2026-12-10 安全修：旧的 `_allow()` 会输出 permissionDecision=allow，
    那是**替宿主批准工具调用**，会让 Write/Bash 跳过宿主自己的确认弹窗。
    本闸的「放行」只等于「本闸不 deny」，权限决定必须交回宿主。
    `reason` 保留在签名里仅为兼容调用点，不进入协议字段。
    """
    return {"continue": True}


def _deny(reason):
    return {"continue": False,
            "hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def _sheet_text():
    if not os.path.isfile(_sheet(_CWD)):
        return ""
    try:
        return io.open(_sheet(_CWD), encoding="utf-8").read().strip()
    except OSError:
        return ""


# ---------- L1: UserPromptSubmit ----------
def hook_user(inp):
    global _CWD
    _CWD = inp.get("cwd") or os.getcwd()
    if os.environ.get("ALN_NO_ASSIGN_GATE", "").strip().lower() in ("1", "true", "yes", "on"):
        return {"continue": True}
    # ★ 交办模式：开关不存在 ⇒ 本闸默认不拦截，一行痕迹都不写（M-02），权限交回宿主
    if not os.path.isfile(_gate(_CWD)):
        return {"continue": True}
    g = _read_gate()
    sid = inp.get("session_id", "")
    prompt = inp.get("prompt", "")
    fp = _fp(sid, prompt)
    # 写 current（本轮指纹）——verdict 不动，等 agent 判完写
    g["current"] = {"session_id": sid, "prompt_fp": fp, "at": _now()}
    _write_gate(g)

    sheet = _sheet_text()
    if not sheet:
        ctx = ("【交办闸·第一轮】当前没有交办单。动手前必须先出单："
               "走 §〇 三问 → 硬闸门 → 写单子（§四五段两区），"
               "然后调 `assignment_gate.py --init --sheet \"<单子全文>\"` 落盘。"
               "没有单子就写文件会被拦。")
    else:
        ctx = ("【交办闸·第2轮起】当前交办单（活契约，可能已失效）：\n---\n%s\n---\n"
               "本轮动手前**必须主动做一次判定**：本轮指令与这份单子是否矛盾？\n"
               "· 一致 → 调 `assignment_gate.py --check --verdict consistent` 后照常做，不问用户\n"
               "· 矛盾 → 调 `assignment_gate.py --check --verdict conflict --note \"<矛盾点>\"`，"
               "然后**停下来显式问用户**要不要改单子；用户不确认不得往下走\n"
               "没写判定就动手会被拦。★ 脚本只记你的判定，不替你判——语义只能你判。\n"
               "★★ 同一轮还要做第二个判定（根：最省分支——在缺外部痕迹时最省路会被执行）：\n"
               "· 我这轮准备做的事，**省了哪个动作**？省掉那个动作的**产物在哪**？\n"
               "· 五支自查：甲省看见（没读就说／grep 当阅读）｜乙省承认（做不到替代没做／用局限当借口）"
               "｜丙省回头（二极管切二值／改完就收工／不备份）｜丁省复核存量（两处都记／数字行号漂移）"
               "｜元层（放行恒真／自我豁免／判据写成清单）\n"
               "· 没省 ⇒ `assignment_gate.py --branch --saved 无 --note 「为什么这步没有更省路」`\n"
               "· 省了且已补产物 ⇒ `--branch --saved <支> --note 「省了什么→补的产物」` 后照做\n"
               "· 省了且没补 ⇒ 先补产物再写痕；**硬写'无'会被视为假绿**（脚本只挡空串/长度；套话靠 agent 自检，不冒充机判）"
               % sheet[:4000])
    return {"continue": True,
            "hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                   "additionalContext": ctx}}


# ---------- L2: PreToolUse ----------
def hook_tool(inp):
    global _CWD
    _CWD = inp.get("cwd") or os.getcwd()
    if os.environ.get("ALN_NO_ASSIGN_GATE", "").strip().lower() in ("1", "true", "yes", "on"):
        return _pass("闸门已由 ALN_NO_ASSIGN_GATE 关闭")
    # ★ 交办模式：开关不存在 ⇒ 默认不拦截（M-02）——不读单子、不查痕迹、零干预，
    #   权限决定交回宿主，不替宿主批准。
    if not os.path.isfile(_gate(_CWD)):
        return _pass("未进入交办模式（本闸不拦截）")
    tool = inp.get("tool_name", "")
    ti = inp.get("tool_input") or {}
    path = str(ti.get("file_path", ti.get("path", "")))
    bash_targets = []
    if tool == "Bash":
        # ★ S2/S3 修：目标就是痕迹载体时，**不许靠"读类命令"早退**——
        #   旧版 `file_path=gate.json` + `echo hi # assignment_gate.py` 在白名单前被放行。
        # ★ 假绿脑：相对路径必须按 hook 传来的 cwd 解析，不能按进程 cwd（两者常不同）。
        def _np0(p):
            s = str(p or "")
            if not s:
                return ""
            if not os.path.isabs(s):
                s = os.path.join(_CWD, s)
            return os.path.normcase(os.path.normpath(os.path.abspath(s)))
        _carrier = _np0(path) in (_np0(_gate(_CWD)), _np0(_sheet(_CWD)))
        # ★ P-01：普通 Bash 写类命令走同一套闸；读类（grep/cat/python 只读）不拦
        if not _carrier and not _bash_is_write(ti.get("command", "")):
            return _pass("Bash 读类命令")
        bash_targets = _bash_targets(ti.get("command", ""))
        # ★ R3 修：gate.json 载体禁止任何通用 Bash 直写（echo >/tee/rm/mv/cp 都算）。
        #   agent 要用 --check/--branch 等 CLI 落痕；CLI 自身调用已由 _gate_cli_call 放行。
        def _np_local(p):
            return os.path.normcase(os.path.normpath(os.path.abspath(p)))

        gate_np = _np_local(_gate(_CWD))
        gate_name = os.path.basename(_gate(_CWD))
        state_np = _np_local(_state_dir(_CWD))
        for t in bash_targets:
            t_np = _np_local(t)
            # 全路径命中，或抽不到全路径时 basename 命中（python -c 等抽不全的兜底）
            if (t_np == gate_np
                    or os.path.basename(t.rstrip('/\\')) == gate_name
                    or gate_name in t):  # python -c 里整个表达式被当成一个 token
                return _deny("【痕迹载体不可直写·Bash】gate.json 只能由 assignment_gate.py 的"
                             " CLI 入口写（--check/--branch/--review/--gate 等）；"
                             "echo/tee/rm 直写＝自造痕迹绕过闸。")
            # ★ S1 修：删整个 .assignment-mode 目录等于一键清空所有痕迹＋状态，
            #   比直写 gate.json 更彻底。目录本身及其下任何路径都按载体处理。
            if t_np == state_np or t_np.startswith(state_np + os.sep):
                return _deny("【状态目录不可直写·Bash】.assignment-mode 是痕迹与开关的载体，"
                             "rm/mv/tee 等通用命令不得碰；退出请用 `--exit --reason \"理由≥8字\"`。")
        path = path or (bash_targets[0] if bash_targets else "<bash-write>")
    elif tool not in WRITE_TOOLS:
        return _pass()


    # 白名单：单子文件本身、gate.json 本身——它们就是"判定痕迹"的载体，不能拦自己
    # ★ 2026-12-06 实测抓到：Windows 下 hook 传的路径可能是正斜杠、状态路径是反斜杠，
    #   直接比字符串会漏判 ⇒ 改单子本身也被拦（agent 连"改单子"都做不了，死锁）。
    #   normpath+normcase 统一分隔符与大小写后再比。
    def _np(p):
        s = str(p or "")
        if not s:
            return ""
        if not os.path.isabs(s):
            s = os.path.join(_CWD, s)
        return os.path.normcase(os.path.normpath(os.path.abspath(s)))
    # ★ 单子虽在状态目录内，但它是活契约：有 confirm 痕就按单子分支处理，先于目录兜底。
    if path and _np(path) == _np(_sheet(_CWD)):
        g0 = _read_gate()
        cf = g0.get("sheet_confirm") or {}
        cur = g0.get("current") or {}
        if (not cf.get("note") or len(str(cf.get("note") or "")) < 8
                or cf.get("prompt_fp") != cur.get("prompt_fp")
                or cf.get("session_id") != cur.get("session_id")):
            return _deny("【改单子需用户确认】单子是活契约：改它必须先让用户显式确认，"
                         "然后调 `assignment_gate.py --confirm-sheet --note 「用户何时说改成什么」`（≥8字）。"
                         "没有确认痕迹就改单子＝绕过矛盾判定。")
        return _pass("单子变更已有用户确认痕迹")
    # ★ S轮异主体缺席项6：状态目录保护此前只在 Bash 分支，Write/Edit 直接写目录内其它文件仍可绕过。
    state_np = _np(_state_dir(_CWD))
    if path and (_np(path) == state_np or _np(path).startswith(state_np + os.sep)):
        return _deny("【状态目录不可直写】.assignment-mode 是痕迹与开关的载体，"
                     "Write/Edit/Bash 都不得碰；退出请用 `--exit --reason \"理由≥8字\"`。")
    if path and _np(path) == _np(_gate(_CWD)):
        # ★ A6 修：gate.json 只能由 CLI 入口（--check/--branch/--review/...）在进程内写，
        #   通用 Write/Edit 直接改它 = 自造全痕绕过闸 ⇒ deny。
        #   Bash 里含 assignment_gate.py 的命令是闸门自身调用，放行。
        if tool == "Bash" and _gate_cli_call(str(ti.get("command", ""))):
            return _pass("闸门自身 CLI 写状态")
        return _deny("【痕迹载体不可直写】gate.json 只能由 assignment_gate.py 的 CLI 入口写"
                     "（--check/--branch/--review/--gate 等）；用 Write/Edit 直接改它＝自造痕迹绕过闸。")

    g = _read_gate()
    cur = g.get("current") or {}
    verd = g.get("verdict") or {}
    br = g.get("branch") or {}

    # 第一轮：没单子 ⇒ 开始即熔断（只拦写）
    if not _sheet_text():
        return _deny("【开始即熔断】还没有交办单。先按 §〇/§四 出单并 --init 落盘，再动手。")

    # 本轮痕迹：指纹必须与 current 对上（防止拿上一轮的判定混过这一轮）
    if not cur.get("prompt_fp") or verd.get("prompt_fp") != cur.get("prompt_fp") \
            or verd.get("session_id") != cur.get("session_id"):
        return _deny("【本轮未判定】动手前必须主动比对『本轮指令 vs 交办单』并调 "
                     "`assignment_gate.py --check --verdict consistent|conflict` 写痕迹。脚本不替你判语义。")

    if verd.get("verdict") == "conflict":
        return _deny("【过程内熔断】你已判定本轮指令与单子矛盾：%s。"
                     "先显式问用户要不要改单子，用户确认前不得继续。"
                     % str(verd.get("note") or "见单子")[:160])
    if verd.get("verdict") == "delegated":
        return _deny("【笼统授权≠答】你已判定用户只给了'按你的判断来/你定吧/别问了'这类授权，"
                     "没答具体问题：%s。只授权你给判断并摊进假设区；**未决区不得清空**——"
                     "用户明确指出是哪一项后才能继续。" % str(verd.get("note") or "")[:120])

    # ★★ M-03 内容闸：痕迹之间的一致性（机器只查状态，不判语义）
    # ★ S7 修（2026-12-09 二轮）：旧版把整段包在 prompt_fp 相等条件里——
    #   不落 --gate 痕就整块跳过，A/C 档形同虚设。现在缺痕/错痕一律 deny。
    gg = g.get("gate") or {}
    if not gg.get("prompt_fp") or gg.get("prompt_fp") != cur.get("prompt_fp") \
            or gg.get("session_id") != cur.get("session_id"):
        return _deny("【本轮未判风险档】动手前必须按 §六 先分两根轴（方向清不清→多久改回来），"
                     "再调 `assignment_gate.py --gate --risk A|B|C --unresolved <条数>` 落痕。"
                     "不落痕＝风险闸被跳过，不许写。")
    risk = gg.get("risk")
    unresolved = gg.get("unresolved")
    pick = str(gg.get("user_pick") or "").strip()

    # ★ 2026-12-12 SEC-02：开工前置图谱（用户「只有文本没有机制都是假机制」）。
    #   文本写在 SKILL 里不够；没落痕就不能写文件。只查痕迹结构，不替 agent 判语义。
    pf = g.get("preflight") or {}
    if not pf.get("prompt_fp") or pf.get("prompt_fp") != cur.get("prompt_fp") \
            or pf.get("session_id") != cur.get("session_id"):
        return _deny("【本轮未做开工前置图谱】先拆流程/环节/产物依赖，落案例/领域知识/方法论/硬约束四项调研，"
                     "查可用 skill；然后调 `assignment_gate.py --preflight --payload '<json>'` 落痕。")
    if not pf.get("stages") or not str(pf.get("dependency") or "").strip() or not str(pf.get("block") or "").strip():
        return _deny("【前置图谱不完整】阶段、依赖序、阻塞点缺一不可；产物不具名等于没排顺序。")
    rs = pf.get("research") or {}
    for k in RESEARCH_KEYS:
        item = rs.get(k) or {}
        if item.get("status") not in ("done", "todo", "na"):
            return _deny("【前置调研缺项】%s 必须是 done／todo／na；不许留空。" % k)
        if risk == "A" and item.get("status") == "todo":
            return _deny("【A档前置调研未完】%s 还标 todo——不可逆/对外任务必须查完才能开工。" % k)
    sk = pf.get("skills") or {}
    if not str(sk.get("searched") or "").strip():
        return _deny("【未查可用 skill】必须写出查了哪些列表/市场；查不到也要留痕。")
    if not (sk.get("hits") or []):
        gap = sk.get("gap") or {}
        if gap.get("choice") not in ("no", "generate", "record"):
            return _deny("【skill 缺口未裁定】未命中可用 skill 时必须给决策包后弹窗：不生成／本次生成／只记录；"
                     "默认①不生成，理由是不擅自造新能力、缺口先写假设区把本轮做完；若结论依赖该能力，改选②生成。")
    # ★ v1.15.4：交付面与隔离缺痕同样 deny（文本加硬闸，缺一不可）
    surfaces = pf.get("surfaces") or []
    if not isinstance(surfaces, list) or not surfaces:
        return _deny("【交付面未列】先列本次每个 user-visible 面（标题／文件名／正文／注释／metadata／commit／PR／caption／handoff）"
                     "及 audience／baseline／accept_signal，再落 --preflight；判据正本在 checker SKILL 判据18。")
    for s in surfaces:
        if not isinstance(s, dict) or not all(str(s.get(k) or "").strip()
                                              for k in ("name", "audience", "baseline", "accept_signal")):
            return _deny("【交付面字段不齐】每一面必须写 name／audience／baseline／accept_signal；"
                         "agent 草稿不算 baseline，已执行外部动作算审计事实。")
    isolation = pf.get("isolation") or []
    if not isinstance(isolation, list) or len(isolation) != len(pf.get("stages") or []):
        return _deny("【隔离信息与阶段不齐】每个阶段都要标 mode(HITL|AFK)／grounds[]／sanitized。")
    for iso in isolation:
        if not isinstance(iso, dict) or str(iso.get("mode") or "").upper() not in ("HITL", "AFK") \
                or not isinstance(iso.get("grounds"), list):
            return _deny("【隔离字段不合法】mode 必须 HITL（人答）或 AFK（自查），grounds 必须是数组。")
        if str(iso.get("sanitized") or "").strip() not in ("是", "否"):
            return _deny("【隔离缺 sanitized】每阶段必须标 sanitized=是|否：给下游的规格是否只含正面目标、"
                         "已接受基线、必需事实、最终格式与允许文件；被否方案与敏感值不留下游。")

    # C 档一律 deny，直到用户把方向定下来重判。
    if risk == "C":
        return _deny("【C档方向未定】你判了 C 档（连要什么都还没想清）——"
                     "§六 要求先对齐再动手。补细节没意义；先回去把方向定下来再 --gate 重判。")
    if risk == "A" and isinstance(unresolved, int) and unresolved > 0:
        return _deny("【A档未决区非空】你判了不可逆(A档)，但未决区还剩 %d 条——"
                     "§六 要求补到空才能开工。" % unresolved)
    if verd.get("verdict") == "consistent" and isinstance(unresolved, int) and unresolved == 0 \
            and not pick and _sheet_text() and "未决区" in _sheet_text():
        # 未决区被清空却拿不出用户选中痕迹 ⇒ 第三轮实测翻车的那一格
        return _deny("【未决区凭空清空】你判一致＋未决区为0，但没记用户明确选中哪一项——"
                     "把笼统授权当成了确认。先 --gate --user-pick 补上用户的选择。")

    # ★★ G-04 第二闸：最省分支痕迹（与矛盾判定并列，不是替代）
    if not br.get("prompt_fp") or br.get("prompt_fp") != cur.get("prompt_fp") \
            or br.get("session_id") != cur.get("session_id"):
        return _deny("【本轮未判最省分支】动手前必须判一次：我这一步省了哪个动作、那个动作的产物在哪。"
                     "调 `assignment_gate.py --branch --saved 无|甲|乙|丙|丁|元层 --note 「理由」`。"
                     "五支：甲省看见／乙省承认／丙省回头／丁省复核存量／元层。")
    # ★★ Q-02 出单确认闸：出单后第一次写必须有 sheet_review 痕迹
    rv = g.get("sheet_review") or {}
    if rv.get("prompt_fp") != cur.get("prompt_fp") or rv.get("session_id") != cur.get("session_id"):
        return _deny("【出单后未确认】交办单写完后，必须弹窗问用户『交办单是否准确』"
                     "（agent 调 AskUserQuestion 工具，不是把问题写进对话），"
                     "再调 `assignment_gate.py --review --answer accurate|minor|major|auto-minor --words 「用户原话」`（含糊肯定落 auto-minor）。"
                     "没确认就写文件会被拦。")
    if rv.get("answer") == "major":
        return _deny("【大改·熔断】用户判定交办单需大改——agent 必须停手、结论写『推不拢』、"
                     "终止当前对话、不再写任何文件。")
    if rv.get("answer") == "minor":
        rf = g.get("reflow") or {}
        if rf.get("prompt_fp") != cur.get("prompt_fp"):
            return _deny("【微调未回流】用户只做微调——按 §二『用户答了怎么办』原话照抄、"
                         "划掉假设、重出单，再调 `assignment_gate.py --reflow --words 「微调原话」`。")

    _saved = str(br.get("saved") or "")
    _note = str(br.get("note") or "").strip()
    if _saved == "无" and len(_note) < 8:
        return _deny("【假绿·写'无'没给理由】说'没省'必须写清为什么这步没有更省路（≥8字）；"
                     "空 note 不收；套话语义脚本判不了，由 agent 自检——写'无'本身就是最省分支。")
    if _saved in ("甲", "乙", "丙", "丁", "元层") and len(_note) < 8:
        return _deny("【假绿·省了没写产物】说省了某支，必须写清'省了什么→补的产物'（≥8字）。")
    return _pass("本轮已判一致＋最省分支")


# ---------- 写痕迹 / 出单 ----------
def do_check(verdict, note):
    if verdict not in ("consistent", "conflict", "delegated"):
        print("✗ verdict 只能是 consistent / conflict / delegated")
        return 2
    g = _read_gate()
    cur = g.get("current")
    if not cur or not cur.get("prompt_fp"):
        print("✗ 没有本轮 current——说明 --hook-user 没跑（不许手写 verdict 绕过它）。")
        return 2
    g["verdict"] = {"session_id": cur["session_id"], "prompt_fp": cur["prompt_fp"],
                    "verdict": verdict, "note": note or "", "at": _now()}
    _write_gate(g)
    print("✓ 本轮判定已记：%s（指纹 %s）" % (verdict, cur["prompt_fp"]))
    if verdict == "conflict":
        print("  ★ 现在必须停下来显式问用户：要不要改单子？用户确认前不得往下走。")
    elif verdict == "delegated":
        print("  ★ 你判的是'用户给了笼统授权但没答具体问题'——只授权给判断、摊进假设区；")
        print("    **未决区不得清空，不得宣称'对齐结束'**。用户明确指出是哪一项后才能清空。")
    return 0


def do_init(sheet):
    if not sheet.strip():
        print("✗ 单子为空——不许落空单")
        return 2
    # ★ 2026-12-08 治 P-03：已有单子时 --init 是"换单子"＝用户改了判断，必须带确认痕迹
    if os.path.isfile(_sheet(_CWD)):
        g0 = _read_gate()
        cf = g0.get("sheet_confirm") or {}
        cur = g0.get("current") or {}
        if (not cf.get("note") or len(str(cf.get("note") or "")) < 8
                or cf.get("prompt_fp") != cur.get("prompt_fp")
                or cf.get("session_id") != cur.get("session_id")):
            print("✗ 已有交办单——换单子必须先让用户确认，再调 --confirm-sheet --note 「用户何时说改成什么」。")
            print("  ★ 直接 --init 覆盖＝绕过矛盾判定（agent 悄悄改单再重判一致）。")
            return 2
    for bad in ("<", ">"):
        # §四规矩：交付单子不许残留尖括号（占位符必须替换或挪进两个区）
        if bad in sheet:
            print("✗ 单子里有尖括号占位符——先替换或挪进假设区/未决区再落盘。")
            return 2
    _ensure()
    with io.open(_sheet(_CWD), "w", encoding="utf-8", newline="\n") as f:
        f.write(sheet.strip() + "\n")
    # ★ 不写 gate.json：进不进交办模式由 --enter 决定，--init 只落单子（Q-02 修）
    print("✓ 交办单已落盘：%s（%d 字）" % (_sheet(_CWD), len(sheet.strip())))
    print("  ★ 这是活契约：后续每轮都要主动判一次『指令 vs 它』是否矛盾。")
    return 0


def do_branch(saved, note):
    """agent 写本轮「最省分支」判定——脚本只存痕迹，不判语义。"""
    if saved not in ("无", "甲", "乙", "丙", "丁", "元层"):
        print("✗ saved 只能是 无 / 甲 / 乙 / 丙 / 丁 / 元层")
        return 2
    g = _read_gate()
    cur = g.get("current")
    if not cur or not cur.get("prompt_fp"):
        print("✗ 没有本轮 current——--hook-user 没跑，不许手写 branch 绕过。")
        return 2
    note = (note or "").strip()
    if len(note) < 8:
        print("✗ note ≥8 字：说'无'要给为什么没更省路；说'省了'要给'省了什么→补的产物'。")
        return 2
    g["branch"] = {"session_id": cur["session_id"], "prompt_fp": cur["prompt_fp"],
                   "saved": saved, "note": note, "at": _now()}
    _write_gate(g)
    print("✓ 最省分支判定已记：%s｜%s" % (saved, note[:60]))
    if saved != "无":
        print("  ★ 已声称省了动作——确保产物真的补上了，否则下一道异主体会抓。")
    return 0


def do_preflight(payload):
    """写本轮「开工前置图谱」痕迹（SEC-02）。

    只存可核对事实，不替 agent 判语义：
      stages = [{name, input, action, artifact, accept, deps}]，产物必须具名；
      research = {case/domain/method/constraints: {status, evidence|reason|plan}}；
      skills = {searched, hits:[{name,why,use}], gap:{choice,note,decision_pack}}；
      surfaces = [{name,audience,baseline,accept_signal}]（交付面清单正本见 checker 判据18）；
      isolation = [{mode:HITL|AFK,grounds:[],sanitized}]，必须与 stages 逐阶段对齐；
      decision_pack = {background,costs,tendency,reverse}（checker 判据12：背景／各选项代价／倾向与理由／反方向条件）；
      未命中必须有用户裁定，且裁定前给的是决策包，不是裸选项菜单。
    """
    try:
        pf = json.loads(payload or "")
    except (ValueError, TypeError):
        print("✗ --payload 必须是 JSON 原文")
        return 2
    if not isinstance(pf, dict):
        print("✗ --payload 顶层必须是对象")
        return 2
    g = _read_gate()
    cur = g.get("current")
    if not cur or not cur.get("prompt_fp"):
        print("✗ 没有本轮 current——--hook-user 没跑，不许手写 preflight 绕过。")
        return 2

    stages = pf.get("stages")
    if not isinstance(stages, list) or not stages:
        print("✗ stages 至少一段：先拆流程环节，再写产物依赖。")
        return 2
    for i, st in enumerate(stages, 1):
        if not isinstance(st, dict) or not all(str(st.get(k) or "").strip() for k in ("name", "artifact", "accept")):
            print("✗ 阶段 %d 缺 name／artifact／accept：产物不具名等于没排依赖。" % i)
            return 2
    if not str(pf.get("dependency") or "").strip():
        print("✗ dependency 必填：写出阶段间的依赖序或并行关系。")
        return 2
    if not str(pf.get("block") or "").strip():
        print("✗ block 必填：哪个产物没出来就不许进入下一阶段。")
        return 2

    research = pf.get("research")
    if not isinstance(research, dict):
        print("✗ research 必填：案例／领域知识／方法论／硬约束四项不得留空。")
        return 2
    for k in RESEARCH_KEYS:
        item = research.get(k)
        if not isinstance(item, dict) or item.get("status") not in ("done", "todo", "na"):
            print("✗ research.%s 必须是 done／todo／na 的对象。" % k)
            return 2
        status = item.get("status")
        if status == "done" and not str(item.get("evidence") or "").strip():
            print("✗ research.%s=done 必须写 evidence（查了哪里、结论是什么）。" % k)
            return 2
        if status == "na" and not str(item.get("reason") or "").strip():
            print("✗ research.%s=na 必须写 reason（为什么不适用）。" % k)
            return 2
        if status == "todo" and not str(item.get("plan") or "").strip():
            print("✗ research.%s=todo 必须写 plan（谁在何时补）。" % k)
            return 2

    skills = pf.get("skills")
    if not isinstance(skills, dict) or not str(skills.get("searched") or "").strip():
        print("✗ skills.searched 必填：写出查了哪些 skill 列表／市场。")
        return 2
    hits = skills.get("hits") or []
    if not isinstance(hits, list):
        print("✗ skills.hits 必须是数组。")
        return 2
    for i, h in enumerate(hits, 1):
        if not isinstance(h, dict) or not all(str(h.get(k) or "").strip() for k in ("name", "why", "use")):
            print("✗ skills.hits[%d] 缺 name／why／use：命中要说清为什么相关、怎么用。" % i)
            return 2
    if not hits:
        gap = skills.get("gap")
        if not isinstance(gap, dict) or gap.get("choice") not in ("no", "generate", "record"):
            print("✗ 未命中可用 skill 时必须弹窗裁定：gap.choice=no／generate／record；"
                  "默认①不生成（不擅自造新能力，缺口先写假设区把本轮做完；若结论依赖它再改选②）。")
            return 2
        if not str(gap.get("note") or "").strip():
            print("✗ gap.note 必填：记下用户原话与选择落点。")
            return 2
        pack = gap.get("decision_pack")
        if not isinstance(pack, dict) or not all(str(pack.get(k) or "").strip()
                                                 for k in ("background", "costs", "tendency", "reverse")):
            print("✗ gap.decision_pack 四格必填（判据12）：background／costs（三选项各自代价与可逆性）／"
                  "tendency（倾向与理由）／reverse（什么情况下改选反方向）。裸选项菜单不算弹窗。")
            return 2

    # ★ v1.15.4：交付面与隔离（两份分析迁移；文本 ⓪·前第四节，硬闸在此落痕）
    surfaces = pf.get("surfaces")
    if not isinstance(surfaces, list) or not surfaces:
        print("✗ surfaces 至少一面：列标题／文件名／正文／commit／handoff 等，每面写 audience／baseline／accept_signal。")
        return 2
    for i, s in enumerate(surfaces, 1):
        if not isinstance(s, dict) or not all(str(s.get(k) or "").strip()
                                              for k in ("name", "audience", "baseline", "accept_signal")):
            print("✗ surfaces[%d] 缺 name／audience／baseline／accept_signal："
                  "没读过会话的读者要能核对完成信号。" % i)
            return 2
    isolation = pf.get("isolation")
    if not isinstance(isolation, list) or len(isolation) != len(stages):
        print("✗ isolation 必须与 stages 逐阶段对齐：每阶段标 mode(HITL|AFK)／grounds[]／sanitized。")
        return 2
    for i, iso in enumerate(isolation, 1):
        if not isinstance(iso, dict) or str(iso.get("mode") or "").upper() not in ("HITL", "AFK"):
            print("✗ isolation[%d].mode 必须是 HITL（必须人答）或 AFK（agent 自查）。" % i)
            return 2
        if not isinstance(iso.get("grounds"), list):
            print("✗ isolation[%d].grounds 必须是数组：写出本阶段落地、供下游依赖的概念与事实。" % i)
            return 2
        if str(iso.get("sanitized") or "").strip() not in ("是", "否"):
            print("✗ isolation[%d].sanitized 必须是 是|否：给下游的规格是否净化过。" % i)
            return 2

    g["preflight"] = {"session_id": cur["session_id"], "prompt_fp": cur["prompt_fp"],
                      "stages": stages, "dependency": pf["dependency"], "block": pf["block"],
                      "research": research, "skills": skills,
                      "surfaces": surfaces, "isolation": isolation, "at": _now()}
    _write_gate(g)
    print("✓ 开工前置图谱已记：%d 阶段／%d 项调研／%d 交付面／skill %s" %
          (len(stages), len(RESEARCH_KEYS), len(surfaces),
           "命中 %d" % len(hits) if hits else "缺口已裁定"))
    return 0


def do_confirm_sheet(note):
    """记录"用户已确认改单子"的痕迹（P-03）——脚本只存痕迹，不判用户是否真确认。"""
    r = (note or "").strip()
    if len(r) < 8:
        print("✗ --confirm-sheet 必须写明用户何时确认改成什么（≥8字）。")
        return 2
    g = _read_gate()
    cur = g.get("current") or {}
    if not cur.get("prompt_fp"):
        print("✗ --confirm-sheet 须先有本轮 --hook-user 落下的 prompt_fp（不许无痕一次性豁免）。")
        return 2
    g["sheet_confirm"] = {"note": r, "at": _now(),
                          "prompt_fp": cur.get("prompt_fp"), "session_id": cur.get("session_id")}
    _write_gate(g)
    print("✓ 单子变更确认痕迹已记：%s" % r[:60])
    return 0


def do_gate(risk, unresolved, user_pick=""):
    """落风险档＋未决区状态的痕迹（M-03 内容闸的载体）。

    ★ 只存 agent 已判的可核对事实，不替它判语义：
      risk=A/B/C；unresolved=未决区条数；user_pick=用户明确选中哪一项（空=没选）。
    """
    if risk not in ("A", "B", "C", ""):
        print("✗ risk 只能是 A/B/C")
        return 2
    if not risk:
        print("✗ 必须给 --risk A|B|C")
        return 2
    try:
        u = int(unresolved)
    except (TypeError, ValueError):
        print("✗ --unresolved 必须是数字（未决区条数）")
        return 2
    if u < 0:
        # ★ 假绿脑：负数曾同时绕开 A 档 >0 与未决区清空 ==0 两道闸。
        print("✗ --unresolved 不能为负（条数不可能小于 0）")
        return 2
    g = _read_gate()
    if not g.get("current"):
        print("✗ 没有本轮 current——--hook-user 没跑。")
        return 2
    g["gate"] = {"session_id": g["current"]["session_id"], "prompt_fp": g["current"]["prompt_fp"],
                 "risk": risk, "unresolved": u, "user_pick": (user_pick or "").strip(), "at": _now()}
    _write_gate(g)
    print("✓ 风险痕迹已记：%s 档／未决 %d 条／用户选中=%s" % (risk, u, user_pick or "无"))
    if risk == "A" and u > 0:
        print("  ★ A 档未决区非空——按 §六 不许开工；须用户明确选中后重记。")
    return 0


def do_review(answer, words):
    """出单后用户确认弹窗的结果（Q-01）。脚本只存痕迹，不弹窗、不判语义。

    ★ 弹窗由 agent 调原生 AskUserQuestion 完成；这里只记它选了哪支。
      accurate=继续／minor=按微调回流后继续／major=熔断终止。
    """
    # ★ S5 修（2026-12-09 二轮）：空 answer 曾可写痕，hook 只比指纹 ⇒ 未答也过确认闸。
    if answer not in ("accurate", "minor", "major", "auto-minor"):
        print("✗ answer 只能 accurate/minor/major/auto-minor；未答/答非所问不得落档")
        return 2
    # ★ R10 修（2026-12-08 重检）：SKILL §四说"含糊肯定⇒默认微调"，旧版无映射、
    #   agent 容易把"差不多/你定吧"记成 accurate（＝准确继续）⇒ 跳过回流。
    #   显式给 auto-minor：语义由 agent 判，脚本只负责把这类回答落到微调档并留痕。
    #   ★ 答非所问/弹窗没弹成不在轴上——脚本判不了语义，归 L5 局限，由 agent 按 §四反方向条件处理，
    #     不许把答非所问硬塞进 any 档；这里只保证"含糊肯定"有确定的落点。
    if answer == "auto-minor":
        answer = "minor"
        print("  ★ 含糊肯定（差不多/你定吧）⇒ 默认档=微调（SKILL §四）：按 minor 走，须补 --reflow。")
    g = _read_gate()
    cur = g.get("current")
    if not cur or not cur.get("prompt_fp"):
        print("✗ 没有本轮 current——--hook-user 没跑。")
        return 2
    if not g.get("sheet_confirm") and not os.path.isfile(_sheet(_CWD)):
        print("✗ 还没出单——先 --init 落单，再弹窗确认。")
        return 2
    g["sheet_review"] = {"session_id": cur["session_id"], "prompt_fp": cur["prompt_fp"],
                         "answer": answer, "words": (words or "").strip(), "at": _now()}
    _write_gate(g)
    print("✓ 出单确认已记：%s｜%s" % (answer, (words or "")[:60]))
    if answer == "major":
        print("  ★ 大改＝熔断：agent 必须停手、结论写『推不拢』、不再写任何文件。hook 会 deny 兜底。")
    elif answer == "minor":
        print("  ★ 微调＝按 §二回流：原话照抄、划掉假设、重出单（补 --reflow 痕迹）。")
    return 0


def do_reflow(words):
    """minor 分支的回流痕迹：原话照抄＋划掉的假设。"""
    r=(words or "").strip()
    if len(r)<8:
        print("✗ --reflow 必须写明用户微调原话（≥8字）。")
        return 2
    g=_read_gate(); cur=g.get("current")
    if not cur or not cur.get("prompt_fp"):
        print("✗ 没有本轮 current。"); return 2
    g["reflow"]={"session_id":cur["session_id"],"prompt_fp":cur["prompt_fp"],"words":r,"at":_now()}
    _write_gate(g);print("✓ 微调回流已记：%s"%r[:60]);return 0


def do_enter():
    """进入交办模式：在工作区落空 gate.json（开关）。单子随后由 --init 落盘。"""
    d = _sd()
    if os.path.isfile(_gate(_CWD)):
        print("· 已在交办模式（%s）——不重复进入。" % _gate(_CWD))
        return 0
    _ensure()
    with io.open(_gate(_CWD), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"mode": "entered", "at": _now(), "current": {}, "verdict": {}, "branch": {}}, f, ensure_ascii=False, indent=2)
    print("✓ 已进入交办模式：%s" % d)
    print("  ★ 下一步：按 §〇/§四 出单并 `--init --sheet 「单子全文」`——没有单子写文件会被拦。")
    print("  ★ 退出：`--exit --reason \"理由≥8字\"` 或删除该目录（裸 --exit 会 rc=2；删了本闸不拦截，权限交回宿主）。")
    return 0


def do_exit(reason=""):
    """退出交办模式：删工作区状态目录——立刻恢复本闸不拦截（A6：留审计）。"""
    r = (reason or "").strip()
    if len(r) < 8:
        print("✗ --exit 必须给理由（≥8字）：任务完成／用户要求退出／误进入后重开。")
        return 2
    d = _sd()
    # ★ A6：审计行写在**工作区外**（用户级状态目录），随目录删除也不会丢——自关留痕可查
    audit_dir = os.path.join(os.path.expanduser("~"), ".agent-assignment-aligner", NAME)
    os.makedirs(audit_dir, exist_ok=True)
    audit = os.path.join(audit_dir, "exit_audit.jsonl")
    with io.open(audit, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps({"at": _now(), "cwd": _CWD or os.getcwd(), "reason": r}, ensure_ascii=False) + "\n")
    if not os.path.isdir(d):
        print("· 不在交办模式，但已记退出审计。")
        return 0
    import shutil
    shutil.rmtree(d)
    print("✓ 已退出交办模式（删除 %s）——即刻恢复本闸不拦截；审计行：%s" % (d, audit))
    print("  ★ 退出必须由**用户**要求——agent 不得自行退出以绕过闸。")
    return 0


def do_show():
    s = _sheet_text()
    g = _read_gate()
    print("单子：%s" % (_sheet(_CWD) if s else "（无）"))
    if s:
        print("---\n%s\n---" % s[:2000])
    print("current：%s" % json.dumps(g.get("current") or {}, ensure_ascii=False))
    print("verdict：%s" % json.dumps(g.get("verdict") or {}, ensure_ascii=False))
    print("branch ：%s" % json.dumps(g.get("branch") or {}, ensure_ascii=False))
    print("sheet_confirm：%s" % json.dumps(g.get("sheet_confirm") or {}, ensure_ascii=False))
    print("gate ：%s" % json.dumps(g.get("gate") or {}, ensure_ascii=False))
    print("sheet_review：%s" % json.dumps(g.get("sheet_review") or {}, ensure_ascii=False))
    print("reflow：%s" % json.dumps(g.get("reflow") or {}, ensure_ascii=False))
    return 0


def do_reset(reason=""):
    # ★ 2026-12-08 治 P-07：原来裸 --reset 随时清空痕迹重来，无理由——最省分支的完美通道。
    #   现在必须给理由（≥8字），并落一条审计行到包外（不随 reset 清空）。
    r = (reason or "").strip()
    if len(r) < 8:
        print("✗ --reset 必须给理由（≥8字）：完工／改派／作废，写明为什么。")
        return 2
    _ensure()
    audit = os.path.join(_sd(), "reset_audit.jsonl")
    with io.open(audit, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps({"at": _now(), "reason": r}, ensure_ascii=False) + "\n")
    for p in (_sheet(_CWD), _gate(_CWD)):
        if os.path.isfile(p):
            os.unlink(p)
    print("✓ 交办单与本轮痕迹已作废：%s（审计行已留 %s）" % (r, audit))
    return 0


def _now():
    import datetime
    return datetime.datetime.now().isoformat(timespec="seconds")


def do_verify_installed():
    """分开查三件事，不再混成一句"装没装"（P-11 修）。

    2026-12-08 实测教训：原实现只搜 `assignment_gate.py` 字符串，搜不到就报"hook 没装"——
    而用户配置里 checker 等一堆 hook 正常在跑（UserPromptSubmit 7 组／PreToolUse 1 组／Stop 3 组）。
    **把"本闸门没接进去"说成"整个 hook 体系没装"是偷换对象**，等于用形态冒充实质（反向假红）。

    现在分三件报：
      ① 体系 hook：配置在不在、几个事件、实际装了哪些脚本（回答"harness 的 hook 在不在跑"）
      ② 交办闸接线：本包的 assignment_gate.py 接没接进 UserPromptSubmit／PreToolUse（回答"这一道闸在不在"）
      ③ 闸门本体：直接调 hook_tool 的 fail-closed 探针（回答"闸门逻辑本身会不会拦"）

    ★ ②③ 是两件事：接了但本体坏 ⇒ 不拦；本体好但没接 ⇒ 也不拦。都不能省。
    """
    import json as _json
    candidates = [
        os.path.expanduser("~/.workbuddy/settings.json"),
        os.path.expanduser("~/.claude/settings.json"),
        os.path.expanduser("~/.codex/config.json"),
        os.path.expanduser("~/.cursor/settings.json"),
    ]
    configs = []
    for p in candidates:
        if not os.path.isfile(p):
            continue
        try:
            d = _json.load(io.open(p, encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if isinstance(d, dict) and isinstance(d.get("hooks"), dict):
            configs.append((p, d["hooks"]))

    if not configs:
        print("① 体系 hook：没找到任何 harness 配置带 hooks 节（查过 %d 个路径）" % len(candidates))
    else:
        total_events = 0
        all_scripts = set()
        has_real_hook = False
        for p, hooks in configs:
            print("① 体系 hook：%s" % p)
            for ev, groups in hooks.items():
                if not isinstance(groups, list):
                    continue
                total_events += 1
                names = []
                for g in groups:
                    if not isinstance(g, dict):
                        continue
                    for h in g.get("hooks", []):
                        if not isinstance(h, dict):
                            continue
                        cmd = str(h.get("command", ""))
                        m = re.findall(r"([\w-]+\.py)", cmd)
                        names.extend(m)
                        all_scripts.update(m)
                        if m:
                            has_real_hook = True
                print("   · %s：%d 组 [%s]" % (ev, len(groups), ", ".join(sorted(set(names))) or "无 .py 命令"))
        # ★ R5 修：空列表/无 .py 命令不能报"体系在运行"——那是配置骨架，不是运行时。
        if has_real_hook:
            # ★ S6 修：只查到命令文本，不等于"体系在运行"——不执行、不验路径，只报配置事实。
            print("   ⇒ 配置文本含 .py 命令：%d 个事件组、%d 个不同 .py 脚本"
                  "（只核配置文本；是否真跑过仍须 harness 实测）" % (total_events, len(all_scripts)))
        else:
            print("   ✗ 配置有 hooks 节但没有任何 .py 命令 ⇒ **配置为空壳**（不据此断言体系状态）")

    # ② 交办闸接线：精确查本包两个 hook 的参数组合（不是搜文件名就完事）
    our_events = {"UserPromptSubmit": "--hook-user", "PreToolUse": "--hook-tool"}
    wired = {}
    for p, hooks in configs:
        for ev, need in our_events.items():
            groups = hooks.get(ev) or []
            if not isinstance(groups, list):
                continue
            for g in groups:
                if not isinstance(g, dict):
                    continue
                for h in g.get("hooks", []):
                    if not isinstance(h, dict):
                        continue
                    cmd = str(h.get("command", ""))
                    # ★ R5 修：旧判据只查子串——`echo --hook-user assignment_gate.py`
                    #   也能骗成"已接"。改用与 setup_hooks.build_hooks 相同的真实调用形态：
                    #   必须是「python 解释器 + assignment_gate.py 路径 + 该事件的 flag」。
                    # ★ S6 修：need 必须作为独立 token 出现；`--hook-tool # --hook-user`
                    #   曾靠子串骗过接线检查。_gate_cli_call 现在也拒引号外拼接。
                    if _gate_cli_call(cmd) and need in _shell_tokens(cmd):
                        wired[ev] = p
    print("② 交办闸接线：")
    for ev, need in our_events.items():
        if ev in wired:
            print("   ✓ %s 已接（%s）" % (ev, wired[ev]))
        else:
            print("   ✗ %s 未接（需要命令含 assignment_gate.py %s）" % (ev, need))

    # ③ 闸门本体探针（不依赖 harness）—— ★ A3 修：结论必须读探针实际结果，不许硬写 fail-closed
    probe_ok, probe_detail = run_self_probe()
    print("③ 闸门本体探针：%s" % probe_detail)
    if not probe_ok:
        print("   ✗ 探针未拿到预期 deny——**本体可能假绿**，不许宣称 fail-closed。")

    if len(wired) == len(our_events) and probe_ok:
        print("结论：配置文本含交办闸两事件 ＋ 本体探针实测 deny（fail-closed）；"
              "harness 是否真执行仍须实测。")
        return 0
    if len(wired) == len(our_events) and not probe_ok:
        print("结论：交办闸已接，但**本体探针失败**——不许发版。")
        return 3
    print("结论：体系在运行（若①有输出）＋ 交办闸**未全接**（缺 %d 个事件）。"
          "★ 这不等于'hook 没装'——只等于这一道闸没接。装法：python scripts/setup_hooks.py --write <settings.json>" %
          (len(our_events) - len(wired)))
    return 2   # rc=2 = 专项未接（区别于"体系完全不存在"）


def run_self_probe():
    """A3 修：造一个真实交办模式（临时工作区 --enter），验"无痕写 deny"＋"exit 后 pass"。

    ★ 旧探针把 _CWD 指到无 gate.json 的路径 ⇒ 默认不拦截 ⇒ 拿到 allow 却报 fail-closed（假绿）。
      现在必须先 --enter 造开关，让被测闸成为唯一守门；且两个断言都要成立才算通过。
    """
    import contextlib
    global _CWD
    old = _CWD
    W = tempfile.mkdtemp(prefix="aln_probe_")
    _CWD = W
    def call(args, inp=None):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                if args == ["--hook-tool"]:
                    out = hook_tool(inp)
                elif args == ["--enter"]:
                    do_enter()
                    out = {"probe": "entered"}
                elif args == ["--exit"]:
                    do_exit("自检探针退出交办模式清空状态")
                    out = {"probe": "exited"}
                else:
                    out = {"probe": "noop"}
            except Exception as e:
                out = {"probe_error": str(e)}
        return out
    # ★ 必须带 cwd：hook_tool 每次从 inp.cwd 取工作区，不带就被 os.getcwd() 覆盖（探针假绿/假红同根）
    wr = {"session_id": "probe", "cwd": W, "hook_event_name": "PreToolUse",
          "tool_name": "Write", "tool_input": {"file_path": os.path.join(W, "probe.md")}}
    try:
        # ★ 2026-12-10 安全修：放行不再写 permissionDecision=allow（那会替宿主批准）；
        #   "pass" 表示本闸只回 continue，权限决定交回宿主。
        def _dec(x):
            if not isinstance(x, dict) or "probe_error" in x:
                return "?"
            return x.get("hookSpecificOutput", {}).get("permissionDecision") or "pass"
        before = _dec(call(["--hook-tool"], wr))
        call(["--enter"])
        entered = _dec(call(["--hook-tool"], wr))
        call(["--exit"])
        after = _dec(call(["--hook-tool"], wr))
        ok = (before == "pass" and entered == "deny" and after == "pass")
        detail = "未进入=%s／进入后=%s／退出后=%s ⇒ %s" % (
            before, entered, after, "fail-closed ✓" if ok else "**假绿：探针不符预期**")
        return ok, detail
    finally:
        import shutil
        shutil.rmtree(W, ignore_errors=True)
        _CWD = old


def main():
    ap = argparse.ArgumentParser(description="交办单活契约闸门")
    ap.add_argument("--hook-user", action="store_true")
    ap.add_argument("--hook-tool", action="store_true")
    ap.add_argument("--check", action="store_true", help="写本轮矛盾判定痕迹")
    ap.add_argument("--branch", action="store_true", help="写本轮最省分支判定痕迹")
    ap.add_argument("--preflight", action="store_true", help="写本轮开工前置图谱痕迹")
    ap.add_argument("--payload", default="",
                    help="--preflight 的 JSON：stages[{name,input,action,artifact,accept,deps}]／dependency／block／"
                         "research{case,domain,method,constraints:{status,evidence|reason|plan}}／"
                         "skills{searched,hits[{name,why,use}],gap{choice:no|generate|record,note,"
                         "decision_pack:{background,costs,tendency,reverse}}}／"
                         "surfaces[{name,audience,baseline,accept_signal}]／"
                         "isolation[{mode:HITL|AFK,grounds[],sanitized}]（与 stages 逐阶段对齐）；"
                         "gap.choice 默认 no（不擅自造新能力，缺口写假设区；若结论依赖它再选 generate）")
    ap.add_argument("--saved", default="", choices=("无", "甲", "乙", "丙", "丁", "元层", ""))

    ap.add_argument("--verdict", default="", choices=("consistent", "conflict", "delegated", ""))
    ap.add_argument("--note", "--words", dest="note", default="", help="痕迹原话（--words 为兼容别名）")
    ap.add_argument("--init", action="store_true", help="首轮落盘交办单")
    ap.add_argument("--confirm-sheet", action="store_true", help="记用户确认改单子的痕迹")
    ap.add_argument("--reason", default="", help="--reset 或 --exit 的理由（≥8字；S15 补）")
    ap.add_argument("--sheet", default="")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--verify-installed", action="store_true", help="查 hook 装没装＋闸门是否 fail-closed（P-02）")
    ap.add_argument("--cwd", default="", help="指定工作区（默认 os.getcwd()）")
    ap.add_argument("--review", action="store_true", help="记出单后用户确认（弹窗结果）")
    ap.add_argument("--answer", default="", choices=("accurate", "minor", "major", "auto-minor"),
                    help="auto-minor＝含糊肯定（差不多/你定吧）默认落微调档，仍须 --reflow")
    ap.add_argument("--reflow", action="store_true", help="记 minor 分支的回流痕迹")
    ap.add_argument("--gate", action="store_true", help="落风险档＋未决区痕迹")
    ap.add_argument("--risk", default="", choices=("A", "B", "C", ""))
    ap.add_argument("--unresolved", default="0", help="未决区条数")
    ap.add_argument("--user-pick", default="", help="用户明确选中哪一项（A档清空未决区必需）")
    ap.add_argument("--enter", action="store_true", help="进入交办模式（工作区落开关）")
    ap.add_argument("--exit", action="store_true", help="退出交办模式（需 --reason ≥8字）")
    a = ap.parse_args()

    if a.cwd:
        global _CWD
        _CWD = a.cwd
    if a.hook_user:
        _out(hook_user(_stdin()))
        return 0
    if a.hook_tool:
        _out(hook_tool(_stdin()))
        return 0
    if a.check:
        return do_check(a.verdict, a.note)
    if a.branch:
        return do_branch(a.saved, a.note)
    if a.preflight:
        return do_preflight(a.payload)
    if a.init:
        return do_init(a.sheet)
    if a.show:
        return do_show()
    if a.confirm_sheet:
        return do_confirm_sheet(a.note)
    if a.reset:
        return do_reset(a.reason)
    if a.verify_installed:
        return do_verify_installed()
    if a.review:
        return do_review(a.answer, a.note)
    if a.reflow:
        return do_reflow(a.note)
    if a.gate:
        return do_gate(a.risk, a.unresolved, a.user_pick)
    if a.enter:
        return do_enter()
    if a.exit:
        # ★ R1 修（2026-12-08 重检）：旧版漏传 a.reason，CLI 带理由也 rc=2、目录不删。
        #   ★ 上轮教训：改这里必须重跑 run_self_probe（它直接调 do_exit，绕过 main）。
        return do_exit(a.reason)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
