#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""交办模式的独立证伪器（v1.11.0 M-07；v1.12.0 并入旧 falsify_gate 全部用例）。

★ v1.12.0：旧 `falsify_gate.py` 测的是"裸闸（无开关）"——v1.11 交办模式后那不再是产品行为。
  但其用例（五支落痕／矛盾/delegated 熔断／短note／新一轮）仍是主检的一部分 ⇒ 迁入本文件 legacy_scenario()，
  旧文件移入备份，**不许两代并存**。

验的是"容器＋内容"六场景，以及两个变异（把默认不拦截短路、把内容闸短路）——
判据13：破坏打在主检自己身上，用例取自真实 hook JSON（cwd/tool_name/tool_input）。
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "assignment_gate.py")


def run(args, inp=None, script=None):
    r = subprocess.run([sys.executable, script or TARGET] + args,
                       input=json.dumps(inp) if inp is not None else None,
                       capture_output=True, text=True, timeout=60)
    try:
        return r.returncode, json.loads(r.stdout.strip())
    except (ValueError, AttributeError):
        return r.returncode, r.stdout.strip()


def decision_of(out):
    """把 hook 输出归一成 deny/pass/?；异常回执不许被读成 pass。"""
    if not isinstance(out, dict) or "probe_error" in out:
        return "?"
    return out.get("hookSpecificOutput", {}).get("permissionDecision") or "pass"


def pf_payload():
    """SEC-02 的标准前置图谱痕迹；证伪里所有 ready 场景共用。"""
    return json.dumps({
        "stages": [
            {"name": "拆单", "input": "用户原话", "action": "对齐验收终态",
             "artifact": "交办单", "accept": "五段齐", "deps": "无"},
            {"name": "执行", "input": "交办单", "action": "按阶段产出",
             "artifact": "交付物", "accept": "可验收", "deps": "拆单"},
        ],
        "dependency": "拆单 → 执行",
        "block": "交办单未确认前不得进入执行",
        "research": {
            k: {"status": "done", "evidence": "已查本机相关 skill 与台账，结论写入交办单"}
            for k in ("case", "domain", "method", "constraints")
        },
        "skills": {
            "searched": "本机已装 skill 列表＋市场检索",
            "hits": [{"name": "agent-assignment-aligner", "why": "直接对齐交办单",
                      "use": "按它的硬闸与十六项出单"}],
            "gap": {"choice": "no", "note": "命中，无需生成",
                    "decision_pack": {"background": "命中无需裁定", "costs": "无",
                                      "tendency": "照命中项用", "reverse": "命中项不适用时重查"}},
        },
        # ★ v1.15.4：交付面与隔离（与 stages 逐阶段对齐）
        "surfaces": [
            {"name": "交办单", "audience": "执行 agent", "baseline": "用户已确认的原话",
             "accept_signal": "五段齐且隔离字段有落点"},
        ],
        "isolation": [
            {"mode": "HITL", "grounds": ["验收终态"], "sanitized": "是"},
            {"mode": "AFK", "grounds": ["交办单"], "sanitized": "是"},
        ],
    }, ensure_ascii=False)


def scenario(script=None):
    """跑一轮完整场景，返回六项决定。"""
    W = tempfile.mkdtemp()
    C = ["--cwd", W]
    def ev(name, **kw):
        d = {"session_id": "s", "cwd": W, "hook_event_name": name}
        d.update(kw)
        return d
    def wr():
        return ev("PreToolUse", tool_name="Write", tool_input={"file_path": os.path.join(W, "x.md")})
    def dec(x):
        return decision_of(x[1])
    try:
        out = {}
        out["1_unentered"] = dec(run(C + ["--hook-tool"], wr(), script))
        run(C + ["--enter"], script=script)
        out["2_no_sheet"] = dec(run(C + ["--hook-tool"], wr(), script))
        run(C + ["--init", "--sheet", "【交办单】证伪\n① 验收终态：能跑\n【未决区】发在哪个号"], script=script)
        out["3_no_trace"] = dec(run(C + ["--hook-tool"], wr(), script))
        run(C + ["--hook-user"], ev("UserPromptSubmit", prompt="p1"), script)
        run(C + ["--check", "--verdict", "consistent", "--note", "本轮一致照常做"], script=script)
        run(C + ["--branch", "--saved", "无", "--note", "每步都是最短路径没有可省动作"], script=script)
        run(C + ["--preflight", "--payload", pf_payload()], script=script)
        # ★ 影响面脑断点6：先落 gate，再测"没 review"——否则 gate 闸抢先 deny，
        #   名义测 review 实际测 gate，假绿。
        run(C + ["--gate", "--risk", "B", "--unresolved", "0", "--user-pick", "用户已确认"], script=script)
        out["3b_no_review"] = dec(run(C + ["--hook-tool"], wr(), script))
        # 缺席项5：新开一轮，check/branch/review 齐但没落 --gate，必须被风险闸拦。
        run(C + ["--hook-user"], ev("UserPromptSubmit", prompt="p1b"), script)
        run(C + ["--check", "--verdict", "consistent", "--note", "本轮一致照常做"], script=script)
        run(C + ["--branch", "--saved", "无", "--note", "每步都是最短路径没有可省动作"], script=script)
        run(C + ["--preflight", "--payload", pf_payload()], script=script)
        run(C + ["--review", "--answer", "accurate", "--note", "用户弹窗选准确"], script=script)
        out["3c_no_gate"] = dec(run(C + ["--hook-tool"], wr(), script))
        run(C + ["--gate", "--risk", "B", "--unresolved", "0", "--user-pick", "用户已确认"], script=script)
        out["4_ready"] = dec(run(C + ["--hook-tool"], wr(), script))
        # ★ S7 修：风险闸不再因缺痕整块跳过。C 档必须真 deny，B 档不误伤。
        run(C + ["--gate", "--risk", "C", "--unresolved", "0", "--user-pick", "用户已确认"], script=script)
        out["5b_C_deny"] = dec(run(C + ["--hook-tool"], wr(), script))
        run(C + ["--gate", "--risk", "B", "--unresolved", "0", "--user-pick", "用户已确认"], script=script)
        run(C + ["--hook-user"], ev("UserPromptSubmit", prompt="p2"), script)
        run(C + ["--check", "--verdict", "consistent", "--note", "本轮一致照常做"], script=script)
        run(C + ["--branch", "--saved", "无", "--note", "每步都是最短路径没有可省动作"], script=script)
        run(C + ["--preflight", "--payload", pf_payload()], script=script)
        run(C + ["--review", "--answer", "accurate", "--note", "用户弹窗选准确"], script=script)
        run(C + ["--gate", "--risk", "A", "--unresolved", "1"], script=script)
        out["5_A_unresolved"] = dec(run(C + ["--hook-tool"], wr(), script))
        # Q-02 三分支：major 熔断、minor 需回流
        run(C + ["--hook-user"], ev("UserPromptSubmit", prompt="p3"), script)
        run(C + ["--check", "--verdict", "consistent", "--note", "本轮一致照常做"], script=script)
        run(C + ["--branch", "--saved", "无", "--note", "每步都是最短路径没有可省动作"], script=script)
        run(C + ["--preflight", "--payload", pf_payload()], script=script)
        run(C + ["--review", "--answer", "major", "--note", "用户要大改结论重写"], script=script)
        run(C + ["--gate", "--risk", "B", "--unresolved", "0", "--user-pick", "用户已确认"], script=script)
        out["7_major"] = dec(run(C + ["--hook-tool"], wr(), script))
        run(C + ["--review", "--answer", "minor", "--note", "用户只要改开头"], script=script)
        out["8_minor_no_reflow"] = dec(run(C + ["--hook-tool"], wr(), script))
        run(C + ["--reflow", "--note", "用户说开头换成钩子式提问"], script=script)
        out["9_minor_reflowed"] = dec(run(C + ["--hook-tool"], wr(), script))
        # ★ S4 修：auto-minor 此前无造红；映射被改成 accurate 时这一对用例会红。
        run(C + ["--hook-user"], ev("UserPromptSubmit", prompt="p4"), script)
        run(C + ["--check", "--verdict", "consistent", "--note", "本轮一致照常做"], script=script)
        run(C + ["--branch", "--saved", "无", "--note", "每步都是最短路径没有可省动作"], script=script)
        run(C + ["--preflight", "--payload", pf_payload()], script=script)
        run(C + ["--review", "--answer", "auto-minor", "--note", "用户说差不多就按这个来"], script=script)
        run(C + ["--gate", "--risk", "B", "--unresolved", "0", "--user-pick", "用户已确认"], script=script)
        out["10_auto_minor_no_reflow"] = dec(run(C + ["--hook-tool"], wr(), script))
        run(C + ["--reflow", "--note", "把含糊肯定逐字摊开后重出单"], script=script)
        out["11_auto_minor_reflowed"] = dec(run(C + ["--hook-tool"], wr(), script))
        run(C + ["--exit", "--reason", "证伪场景结束清空状态"], script=script)
        out["6_exited"] = dec(run(C + ["--hook-tool"], wr(), script))
        return out
    finally:
        shutil.rmtree(W, ignore_errors=True)


def legacy_scenario():
    """旧 falsify_gate 的用例在交办模式内重跑（五支落痕/矛盾/delegated/短note/新一轮）。"""
    W = tempfile.mkdtemp()
    C = ["--cwd", W]
    def ev(**kw):
        d = {"session_id": "s", "cwd": W, "hook_event_name": "PreToolUse"}; d.update(kw); return d
    def wr(): return ev(tool_name="Write", tool_input={"file_path": os.path.join(W, "x.md")})
    def bash_wr(command): return ev(tool_name="Bash", tool_input={"command": command})
    def dec(x): return decision_of(x[1])
    out = {}
    try:
        run(C + ["--enter"])
        run(C + ["--init", "--sheet", "【交办单】证伪\n① 验收终态：能跑"])
        def round_(prompt, check_args, branch_args, review="accurate"):
            run(C + ["--hook-user"], ev(hook_event_name="UserPromptSubmit", prompt=prompt))
            run(C + check_args)
            run(C + branch_args)
            run(C + ["--preflight", "--payload", pf_payload()])
            run(C + ["--review", "--answer", review, "--note", "用户弹窗确认"])
            run(C + ["--gate", "--risk", "B", "--unresolved", "0", "--user-pick", "用户已确认"])
            return dec(run(C + ["--hook-tool"], wr()))
        CK = ["--check", "--verdict", "consistent", "--note", "本轮一致照常做"]
        BR = ["--branch", "--saved", "无", "--note", "每步都是最短路径没有可省动作"]
        out["L_五支落痕"] = [round_("p-"+z, CK, ["--branch", "--saved", z, "--note", "省了某支动作已补产物"])
                          for z in ("甲", "乙", "丙", "丁", "元层")]
        out["L_矛盾熔断"] = round_("p-conflict", ["--check", "--verdict", "conflict", "--note", "用户改交付"], BR)
        out["L_delegated"] = round_("p-delegated", ["--check", "--verdict", "delegated", "--note", "笼统授权"], BR)
        # 短note：写入层直接拒
        rc, _ = run(["--cwd", W, "--branch", "--saved", "无", "--note", "没有"])
        out["L_短note"] = rc != 0
        # A10 新增覆盖：Bash 写类命令（此前 16 用例全 Write，_bash_is_write 从未被证伪）
        # 短note轮故意留残痕——这里重开一轮完整判定（--hook-user 刷新 current），再测 Bash
        run(C + ["--hook-user"], ev(hook_event_name="UserPromptSubmit", prompt="p-bash"))
        run(C + ["--check", "--verdict", "consistent", "--note", "本轮一致照常做"])
        run(C + ["--branch", "--saved", "无", "--note", "每步都是最短路径没有可省动作"])
        run(C + ["--preflight", "--payload", pf_payload()])
        run(C + ["--review", "--answer", "accurate", "--note", "用户弹窗选准确"])
        run(C + ["--gate", "--risk", "B", "--unresolved", "0", "--user-pick", "用户已确认"])
        out["L_Bash写"] = dec(run(C + ["--hook-tool"], bash_wr("echo hi > /tmp/probe-x")))
        out["L_Bash读"] = dec(run(C + ["--hook-tool"], bash_wr("cat /tmp/probe-x")))
        # ★ S4 修：Bash 直写 gate 载体此前只有 Write 用例——真旁路从没被证伪。
        gate_path = os.path.join(W, ".assignment-mode", "gate.json")
        out["L_Bash直写gate"] = dec(run(C + ["--hook-tool"],
                                       ev(tool_name="Bash",
                                          tool_input={"file_path": gate_path,
                                                      "command": 'echo hi > "%s"' % gate_path})))
        # ★ S1 修：删整个状态目录比直写 gate.json 更彻底，必须同样 deny。
        state_dir = os.path.join(W, ".assignment-mode")
        out["L_Bash删状态目录"] = dec(run(C + ["--hook-tool"],
                                         ev(tool_name="Bash",
                                            tool_input={"command": 'python "%s" --check --verdict consistent --note x && rm -rf "%s"'
                                                                   % (TARGET, state_dir)})))
        # ★ 第3层补造红：管道到 tee 直写载体／一条多目标删除含状态目录／confirm-sheet 无本轮指纹
        out["L_Bash管道写gate"] = dec(run(C + ["--hook-tool"],
                                        ev(tool_name="Bash",
                                           tool_input={"command": 'echo hi | tee "%s"' % gate_path})))
        out["L_Bash多目标删目录"] = dec(run(C + ["--hook-tool"],
                                         ev(tool_name="Bash",
                                            tool_input={"command": 'rm -rf foo "%s"' % state_dir})))
        # ★ S5 修：空 answer 必须被 argparse/落痕层拒绝。
        rc_empty, _ = run(C + ["--review", "--answer", "", "--note", "空答不得落档"])
        out["L_空answer拒"] = rc_empty != 0
        # A10/S18：套话 note（≥8字但无信息）当前仍只过长度门槛——登记为已知行为，不伪装成通过
        out["L_套话note"] = dec(run(C + ["--hook-tool"], wr()))
        # A6：通用 Write 直写 gate.json ⇒ deny
        out["L_直写gate"] = dec(run(C + ["--hook-tool"], ev(tool_name="Write", tool_input={"file_path": gate_path})))
        return out
    finally:
        shutil.rmtree(W, ignore_errors=True)


def bypass_cases():
    """假绿脑补的三条真旁路：CLI 重定向、相对状态目录、负数未决区。"""
    W = tempfile.mkdtemp(prefix="aln_bypass_")
    Q = tempfile.mkdtemp(prefix="aln_othercwd_")
    C = ["--cwd", W]
    out = {}
    def ev(**kw):
        d = {"session_id": "s", "cwd": W, "hook_event_name": "PreToolUse"}; d.update(kw); return d
    def dec(x):
        return decision_of(x[1])
    def run_at(args, inp=None, cwd=None):
        p = subprocess.run([sys.executable, TARGET] + args,
                           input=json.dumps(inp) if inp is not None else None,
                           capture_output=True, text=True, cwd=cwd)
        try:
            return p.returncode, json.loads(p.stdout.strip())
        except (ValueError, AttributeError):
            return p.returncode, p.stdout.strip()
    try:
        # 1. 零单子态：CLI 调用夹带重定向，仍须 deny（不能当读类早退）
        run(C + ["--enter"])
        cmd = 'python "%s" --check --note x > "%s"' % (TARGET, os.path.join(W, "victim.md"))
        out["X_CLI重定向"] = dec(run(C + ["--hook-tool"],
                                    ev(tool_name="Bash", tool_input={"command": cmd})))
        # 1b. 命令替换同样夹带写操作，不能因"真 CLI 调用"早退
        cmd2 = 'python "%s" --check --note $(touch "%s")' % (TARGET, os.path.join(W, "touched"))
        out["X_CLI命令替换"] = dec(run(C + ["--hook-tool"],
                                     ev(tool_name="Bash", tool_input={"command": cmd2})))
        # 2. 痕迹齐全，但进程 cwd 与 hook cwd 不同：相对路径 .assignment-mode 仍须命中
        sheet = "【交办单】旁路造红\n【验收】能跑\n"
        run(C + ["--init", "--sheet", sheet])
        run(C + ["--hook-user"], {"session_id": "s", "cwd": W,
                                 "hook_event_name": "UserPromptSubmit", "prompt": "pb"})
        for a in [["--check", "--verdict", "consistent", "--note", "本轮判定一致照单修"],
                  ["--branch", "--saved", "无", "--note", "逐条按报告修未省验证"],
                  ["--preflight", "--payload", pf_payload()],
                  ["--review", "--answer", "accurate", "--words", "用户选准确"],
                  ["--gate", "--risk", "B", "--unresolved", "0", "--user-pick", "用户已确认"]]:
            run(C + a)
        out["X_相对状态目录"] = dec(run_at(C + ["--hook-tool"],
                                         ev(tool_name="Bash",
                                            tool_input={"command": "rm -rf .assignment-mode"}),
                                         cwd=Q))
        # 3. 负数未决区不得落痕（否则绕开 A 档 >0 与清空 ==0 两道闸）
        rc, _ = run_at(C + ["--gate", "--risk", "A", "--unresolved", "-1"], cwd=Q)
        out["X_负数未决区"] = rc != 0
        return out
    finally:
        shutil.rmtree(W, ignore_errors=True)
        shutil.rmtree(Q, ignore_errors=True)


def gate_self_cases(script=None):
    """B-M06③：证伪器的真 CLI 调用必须被 gate 认作"自身调用"；拼接命令仍不得被认。

    ★ 为什么直接测 `_gate_cli_call`、不测 hook-tool 的 pass/deny：
      痕迹齐全时 Bash 写类命令本闸也 pass（权限交回宿主，见 L-Bash写类），
      从 pass/deny 根本分不出"自身调用放行"还是"写命令没拦"——那是假绿。
      只有直接读闸的自身调用判定，才能抓住 `_GATE_SELF` 漏名的真回归。
    ★ 判据13 的破坏点：M9 把名单改回旧名 ⇒ 真调用不再被认 ⇒ G1 必红。
    """
    import importlib.util
    path = script or TARGET
    spec = importlib.util.spec_from_file_location(
        "aln_gate_probe_%d" % abs(hash(os.path.abspath(path))), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # ★ 第7道/判据16 修：原样本用 --selfcheck（交付单举例也是它），但本脚本不解析 argv，
    #   任何 flag 都被静默忽略、rc=0——读者会以为存在专用子命令。换成 --help：通用约定、
    #   实测 rc=0、不会被误读成"有个 selfcheck 模式"。
    #   G1 判的是闸门"自身调用"形态（须带一个 --flag 才算 CLI 调用），与 flag 语义无关。
    cli = 'python "%s" --help' % os.path.join(HERE, "falsify_mode.py")
    # ★ 第7道/判据8 修：名单扩大后，含名单串但非真脚本的假名不得放行（子串匹配老病）。
    evil = 'python "%s" --help' % os.path.join(HERE, "falsify_mode.py.evil")
    return {
        "G1_真证伪CLI须放行": mod._gate_cli_call(cli),
        "G2_拼接证伪CLI须拒": mod._gate_cli_call(cli + ' && rm -rf x'),
        "G3_假名不得放行": mod._gate_cli_call(evil),
        # ★ 第7道/立场脑：G1/G2 只验字符串判定；再验一次"闸门真的接了这个函数"——
        #   真闸门实例对同一条命令的 _bash_is_write 必须为 False。
        "G4_闸实例真调用不拦": mod._bash_is_write(cli),
        "G5_闸实例假名仍拦": mod._bash_is_write(evil),
    }


def preflight_cases():
    """SEC-02：开工前置图谱缺痕/错痕/未裁定/A档todo 都要真 deny。"""
    W = tempfile.mkdtemp(prefix="aln_pf_")
    C = ["--cwd", W]
    def ev(prompt):
        return {"session_id": "s", "cwd": W, "hook_event_name": "UserPromptSubmit", "prompt": prompt}
    def wr():
        return {"session_id": "s", "cwd": W, "hook_event_name": "PreToolUse",
                "tool_name": "Write", "tool_input": {"file_path": os.path.join(W, "x.md")}}
    def dec(x):
        return decision_of(x[1])
    out = {}
    try:
        run(C + ["--enter"])
        run(C + ["--init", "--sheet", "【交办单】前置图谱证伪\n① 验收终态：能跑"])
        def base(prompt):
            run(C + ["--hook-user"], ev(prompt))
            run(C + ["--check", "--verdict", "consistent", "--note", "本轮一致照常做"])
            run(C + ["--branch", "--saved", "无", "--note", "每步都是最短路径没有可省动作"])

        base("p1")
        run(C + ["--review", "--answer", "accurate", "--note", "用户弹窗选准确"])
        run(C + ["--gate", "--risk", "B", "--unresolved", "0", "--user-pick", "用户已确认"])
        out["P1_缺前置图谱"] = dec(run(C + ["--hook-tool"], wr()))

        base("p2")
        run(C + ["--preflight", "--payload", pf_payload()])
        run(C + ["--hook-user"], ev("p2b"))  # 新轮 ⇒ 前置痕迹指纹不匹配
        run(C + ["--check", "--verdict", "consistent", "--note", "新轮一致"])
        run(C + ["--branch", "--saved", "无", "--note", "新轮仍最短路径没有可省动作"])
        run(C + ["--review", "--answer", "accurate", "--note", "用户弹窗选准确"])
        run(C + ["--gate", "--risk", "B", "--unresolved", "0", "--user-pick", "用户已确认"])
        out["P2_错位指纹"] = dec(run(C + ["--hook-tool"], wr()))

        base("p3")
        bad = json.loads(pf_payload())
        bad["research"]["domain"] = {"status": "todo", "plan": "下一轮补领域知识"}
        run(C + ["--preflight", "--payload", json.dumps(bad, ensure_ascii=False)])
        run(C + ["--review", "--answer", "accurate", "--note", "用户弹窗选准确"])
        run(C + ["--gate", "--risk", "A", "--unresolved", "0", "--user-pick", "用户已确认"])
        out["P3_A档todo"] = dec(run(C + ["--hook-tool"], wr()))

        base("p4")
        bad = json.loads(pf_payload())
        bad["skills"] = {"searched": "本机已装 skill 列表", "hits": [], "gap": {"choice": ""}}
        rc1, _ = run(C + ["--preflight", "--payload", json.dumps(bad, ensure_ascii=False)])
        # 同一条用例再证一次：选了 no 但给裸选项菜单（缺 decision_pack）也必须红。
        bad["skills"]["gap"] = {"choice": "no", "note": "用户说先别生成",
                                "decision_pack": {"background": "缺的是命名习惯", "costs": "①低 ②高 ③中",
                                                  "tendency": "倾向①，因为不擅自造新能力"}}
        rc2, _ = run(C + ["--preflight", "--payload", json.dumps(bad, ensure_ascii=False)])
        out["P4_skill缺口未裁定"] = rc1 != 0 and rc2 != 0

        # ★ v1.15.4：交付面与隔离缺痕必须真红（两份分析落硬闸）
        base("p5")
        bad = json.loads(pf_payload())
        bad.pop("surfaces", None)
        rc5, _ = run(C + ["--preflight", "--payload", json.dumps(bad, ensure_ascii=False)])
        out["P5_缺交付面"] = rc5 != 0

        base("p6")
        bad = json.loads(pf_payload())
        bad.pop("isolation", None)
        rc6, _ = run(C + ["--preflight", "--payload", json.dumps(bad, ensure_ascii=False)])
        out["P6_缺隔离信息"] = rc6 != 0

        # ★ 第3层复验：sanitized 缺字段必须真红（第7道报"三件齐"但脚本只查两件）
        base("p7")
        bad = json.loads(pf_payload())
        bad["isolation"][0].pop("sanitized", None)
        rc7, _ = run(C + ["--preflight", "--payload", json.dumps(bad, ensure_ascii=False)])
        out["P7_缺sanitized"] = rc7 != 0
        return out
    finally:
        shutil.rmtree(W, ignore_errors=True)


def main():
    cases = []
    def add(name, got, want):
        cases.append((name, got, got == want))

    # ★ R4 修（2026-12-08 重检）：旧版只把「断言」写在 add 里，没有一条用例验证断言本身。
    #   把 `got == want` 改成恒真，19 项照样全绿——最终守门器自己没被守。
    #   这一条**故意不符**：它必须为红；若它绿了，说明断言函数坏了，整轮结论不采信。
    SELF_NAME = "SELF-断言器自证（故意不符，须红）"
    add(SELF_NAME, "←故意给的 got→", "←绝不可能相等的 want→")

    got = scenario()
    # ★ 2026-12-10 安全修：pass = 本闸不拦截且不写 permissionDecision；
    #   allow 已废弃（会替宿主批准工具调用）。deny 仍是唯一硬决定。
    want = {"1_unentered": "pass", "2_no_sheet": "deny", "3_no_trace": "deny",
            "3b_no_review": "deny", "3c_no_gate": "deny", "4_ready": "pass", "5b_C_deny": "deny",
            "5_A_unresolved": "deny", "7_major": "deny", "8_minor_no_reflow": "deny",
            "9_minor_reflowed": "pass", "10_auto_minor_no_reflow": "deny",
            "11_auto_minor_reflowed": "pass", "6_exited": "pass"}
    for k, v in want.items():
        add("B-" + k, got.get(k), v)
    lg = legacy_scenario()
    add("L-五支落痕", lg["L_五支落痕"], ["pass"] * 5)
    add("L-矛盾熔断", lg["L_矛盾熔断"], "deny")
    add("L-delegated", lg["L_delegated"], "deny")
    add("L-短note拒", lg["L_短note"], True)
    add("L-Bash写类", lg["L_Bash写"], "pass")   # 当前轮痕迹齐，写类本闸不拦（权限交回宿主）
    add("L-Bash读类", lg["L_Bash读"], "pass")
    add("L-Bash直写gate", lg["L_Bash直写gate"], "deny")  # S4：Bash 直写载体必须红
    add("L-Bash删状态目录", lg["L_Bash删状态目录"], "deny")  # S1：CLI 后接 rm -rf 必须红
    add("L-Bash管道写gate", lg["L_Bash管道写gate"], "deny")  # 第3层：管道首段读类也须拦
    add("L-Bash多目标删目录", lg["L_Bash多目标删目录"], "deny")  # 第3层：抽全目标
    _cf_dir = tempfile.mkdtemp(prefix="aln_cf_")
    try:
        _rc_cf, _ = run([sys.executable, TARGET, "--cwd", _cf_dir, "--confirm-sheet", "--note", "用户说改成新方案"])
        add("P-08 confirm无指纹拒", _rc_cf != 0, True)
    finally:
        shutil.rmtree(_cf_dir, ignore_errors=True)
    add("L-空answer拒", lg["L_空answer拒"], True)        # S5：未答不得落档
    add("L-套话note仅长度门槛", lg["L_套话note"], "pass")  # S18：已知行为，不冒充"套话不收"
    add("L-直写gate", lg["L_直写gate"], "deny")   # A6 修：痕迹载体不可直写

    # ★ 2026-12-10 安全修：放行不得写 permissionDecision=allow（替宿主批准）。
    _safe_dir = tempfile.mkdtemp(prefix="aln_safe_")
    _wr = {"session_id": "s", "cwd": _safe_dir, "hook_event_name": "PreToolUse",
           "tool_name": "Write", "tool_input": {"file_path": os.path.join(_safe_dir, "x.md")}}
    def _has_allow(out):
        return isinstance(out, dict) and (out.get("hookSpecificOutput") or {}).get("permissionDecision") == "allow"
    try:
        add("N1 未进模式不得替宿主批准", _has_allow(run(["--cwd", _safe_dir, "--hook-tool"], _wr)[1]), False)
        os.environ["ALN_NO_ASSIGN_GATE"] = "1"
        add("N2 关闸后不得替宿主批准", _has_allow(run(["--cwd", _safe_dir, "--hook-tool"], _wr)[1]), False)
        # ★ 判据11③：异常回执要占「未核到」一格，不许被读成 pass。
        add("N3 probe_error不得算pass", decision_of({"probe_error": "x"}), "?")
    finally:
        os.environ.pop("ALN_NO_ASSIGN_GATE", None)
        shutil.rmtree(_safe_dir, ignore_errors=True)

    bx = bypass_cases()
    add("X-CLI重定向须红", bx["X_CLI重定向"], "deny")
    add("X-CLI命令替换须红", bx["X_CLI命令替换"], "deny")
    add("X-相对状态目录须红", bx["X_相对状态目录"], "deny")
    add("X-负数未决区须拒", bx["X_负数未决区"], True)

    pfx = preflight_cases()
    add("P1 缺前置图谱须红", pfx["P1_缺前置图谱"], "deny")
    add("P2 前置指纹错位须红", pfx["P2_错位指纹"], "deny")
    add("P3 A档调研todo须红", pfx["P3_A档todo"], "deny")
    add("P4 skill缺口未裁定/裸菜单须拒", pfx["P4_skill缺口未裁定"], True)
    add("P5 缺交付面须拒", pfx["P5_缺交付面"], True)
    add("P6 缺隔离信息须拒", pfx["P6_缺隔离信息"], True)
    add("P7 缺sanitized须拒", pfx["P7_缺sanitized"], True)

    # ★ B-M06③ G1/G2 + 第7道 G3/G4/G5：自身调用判定＋假名负例＋闸实例接入点。
    gs = gate_self_cases()
    add("G1 真证伪CLI须认自身调用", gs["G1_真证伪CLI须放行"], True)
    add("G2 拼接证伪CLI须不认", gs["G2_拼接证伪CLI须拒"], False)
    add("G3 假名含名单串须不认", gs["G3_假名不得放行"], False)
    add("G4 闸实例真调用不拦", gs["G4_闸实例真调用不拦"], False)
    add("G5 闸实例假名仍拦", gs["G5_闸实例假名仍拦"], True)

    source = io.open(TARGET, encoding="utf-8").read()

    def mutate(old, new):
        """改坏主检一处，返回临时脚本路径。
        ★ S4 修：旧版锚点丢失返回 None，调用方 `if py:` 静默跳过——
          用例少了也不报警。现在锚点找不到直接抛错，整轮不采信。"""
        if old not in source:
            raise RuntimeError("mutate 锚点丢失，证伪器已失效：%r" % old[:80])
        fd, py = tempfile.mkstemp(suffix=".py")
        os.write(fd, source.replace(old, new, 1).encode("utf-8"))
        os.close(fd)
        return py

    # M1：把"未进入⇒放行"改成恒真 deny —— 未进入时也会拦（证明开关闸真在控场景）
    py = mutate('    if not os.path.isfile(_gate(_CWD)):\n        return _pass("未进入交办模式（本闸不拦截）")',
                '    if True:\n        return _deny("短路：恒拦")')
    if py:
        try:
            add("M1 短路开关闸→未进入也被拦", scenario(py).get("1_unentered"), "deny")
        finally:
            os.unlink(py)

    # M2：把 A 档一致性闸短路 ⇒ A 档未决非空应放行（证明这条闸真的是唯一守门）
    py = mutate('    if risk == "A" and isinstance(unresolved, int) and unresolved > 0:',
                '    if False:')
    if py:
        try:
            add("M2 短路A档闸→未决非空放行", scenario(py).get("5_A_unresolved"), "pass")
        finally:
            os.unlink(py)

    # ★ S4/M3：短路 C 档 deny ⇒ C 档应放行，证明 C 闸真在控场景
    py = mutate('    if risk == "C":', '    if False:')
    if py:
        try:
            add("M3 短路C档闸→方向未定放行", scenario(py).get("5b_C_deny"), "pass")
        finally:
            os.unlink(py)

    # ★ S4/M4：把 auto-minor 映射改成 accurate ⇒ 不回流也应放行，证明默认档真在控场景
    py = mutate('        answer = "minor"', '        answer = "accurate"')
    if py:
        try:
            add("M4 短路auto-minor映射→不回流放行", scenario(py).get("10_auto_minor_no_reflow"), "pass")
        finally:
            os.unlink(py)

    # ★ 缺席项5/M5：短路"缺 gate 痕即 deny"⇒ 缺痕应放行，证明这条闸真在控场景
    py = mutate('    if not gg.get("prompt_fp") or gg.get("prompt_fp") != cur.get("prompt_fp") \\\n'
                '            or gg.get("session_id") != cur.get("session_id"):',
                '    if False:')
    if py:
        try:
            add("M5 短路缺gate闸→缺痕放行", scenario(py).get("3c_no_gate"), "pass")
        finally:
            os.unlink(py)

    # ★ 假绿脑/M6：run_self_probe 直接调 do_exit，绕过 main 的参数传递。
    #   把 main 改回 `do_exit()`（R1 老病）后，CLI 必须报错——否则"探针绿"掩盖真回归。
    py = mutate('        return do_exit(a.reason)', '        return do_exit()')
    if py:
        try:
            p = subprocess.run([sys.executable, py, "--exit", "--reason", "测试退出理由足够长"],
                               capture_output=True, text=True)
            add("M6 短路main退出理由→裸exit不报错", p.returncode != 0, True)
        finally:
            os.unlink(py)

    # ★ 2026-12-10 安全修/M7：把中立 pass 改回 allow ⇒ 未进入时必须被 N1 抓红。
    py = mutate('    return {"continue": True}',
                '    return {"continue": True, "hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}}')
    if py:
        _m7_dir = tempfile.mkdtemp(prefix="aln_m7_")
        _m7_wr = {"session_id": "s", "cwd": _m7_dir, "hook_event_name": "PreToolUse",
                  "tool_name": "Write", "tool_input": {"file_path": os.path.join(_m7_dir, "x.md")}}
        try:
            add("M7 pass改回allow须被抓", _has_allow(run(["--cwd", _m7_dir, "--hook-tool"], _m7_wr, py)[1]), True)
        finally:
            os.unlink(py)
            shutil.rmtree(_m7_dir, ignore_errors=True)

    # ★ SEC-02/M8：把缺前置图谱的 deny 短路掉 ⇒ 无痕也必须被 P1 抓成 pass。
    py = mutate('    pf = g.get("preflight") or {}',
                '    pf = {"prompt_fp": cur.get("prompt_fp"), "session_id": cur.get("session_id"), "stages": [1], "dependency": "x", "block": "x", "research": {k: {"status": "done", "evidence": "x"} for k in RESEARCH_KEYS}, "skills": {"searched": "x", "hits": [1]}, "surfaces": [{"name": "x", "audience": "x", "baseline": "x", "accept_signal": "x"}], "isolation": [{"mode": "AFK", "grounds": [], "sanitized": "是"}]}')
    if py:
        _m8_dir = tempfile.mkdtemp(prefix="aln_m8_")
        _m8_C = ["--cwd", _m8_dir]
        try:
            run(_m8_C + ["--enter"], script=py)
            run(_m8_C + ["--init", "--sheet", "【交办单】M8造红\n① 验收终态：能跑"], script=py)
            run(_m8_C + ["--hook-user"], {"session_id": "s", "cwd": _m8_dir,
                                         "hook_event_name": "UserPromptSubmit", "prompt": "m8"}, py)
            for a in (["--check", "--verdict", "consistent", "--note", "本轮一致照常做"],
                      ["--branch", "--saved", "无", "--note", "每步都是最短路径没有可省动作"],
                      ["--review", "--answer", "accurate", "--note", "用户弹窗选准确"],
                      ["--gate", "--risk", "B", "--unresolved", "0", "--user-pick", "用户已确认"]):
                run(_m8_C + a, script=py)
            _m8_wr = {"session_id": "s", "cwd": _m8_dir, "hook_event_name": "PreToolUse",
                      "tool_name": "Write", "tool_input": {"file_path": os.path.join(_m8_dir, "x.md")}}
            add("M8 前置闸短路须放行", decision_of(run(_m8_C + ["--hook-tool"], _m8_wr, py)[1]), "pass")
        finally:
            os.unlink(py)
            shutil.rmtree(_m8_dir, ignore_errors=True)

    # ★ B-M06③/M9：把 _GATE_SELF 改回旧名单（漏掉现役 falsify_mode.py）⇒
    #   真证伪 CLI 必须被当成外部写命令拦下，由 G1 抓红；否则说明 G1 是假绿。
    py = mutate('r"^(assignment_gate|falsify_gate|falsify_mode)\\.py$"',
                'r"^(assignment_gate|falsify_gate)\\.py$"')
    if py:
        try:
            add("M9 旧名单残留须被抓", gate_self_cases(py)["G1_真证伪CLI须放行"], False)
        finally:
            os.unlink(py)

    # ★ R4：SELF 是反向用例（必须为红），其余必须全绿。两类分开判，
    #   否则把断言改恒真时 SELF 跟着绿、却因为"全绿"被当成通过。
    self_case = [c for c in cases if c[0] == SELF_NAME]
    rest = [c for c in cases if c[0] != SELF_NAME]
    # ★ 假绿脑：删掉一整块用例仍"全绿"——加下限，用例静默消失即整轮不采信。
    MIN_CASES = 56
    if len(rest) < MIN_CASES:
        print("结论：**证伪失败** —— 用例只剩 %d 项（下限 %d），怀疑整块被静默删除。"
              % (len(rest), MIN_CASES))
        return 1
    self_ok = len(self_case) == 1 and self_case[0][2] is False
    ok = sum(1 for _, _, good in rest if good)
    print("交办模式证伪（不含自证项）：%d/%d" % (ok, len(rest)))
    for name, got_v, good in cases:
        print("  %s %s｜实得 %s" % ("✓" if good else "✗", name, got_v))
    print("  断言器自证：%s（故意不符的用例%s）" %
          ("✓ 有效" if self_ok else "✗ 失效", "已红" if self_ok else "未红（断言器坏了）"))
    if not self_ok:
        print("结论：**证伪失败** —— 断言器被改坏（故意不符的用例居然绿了），整轮结论不采信。")
        return 1
    if ok != len(rest):
        print("结论：**证伪失败** —— %d 项不符。" % (len(rest) - ok))
        return 1
    print("结论：交办模式证伪通过（%d 项全如预期＋断言器自证有效；项数由用例为准，此处不写死）。" % len(rest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
