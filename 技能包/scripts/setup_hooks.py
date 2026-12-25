#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""setup_hooks.py — 把本 skill 的四条提醒 hook 挂到 UserPromptSubmit 事件，并接线交办闸两事件（UserPromptSubmit＋PreToolUse）。

挂**四件事**（2026-11-26 补全，台账 PUB1 终验：原枚举只列两条却写「三者」，正是本包要抓的"注释改了、内容没改全"）：
  ① `check_update.py`——每个用户回合查一次新版本（自带缓存 + fail-open + 静默）；
  ② `feedback_watch.py`——有未处置的反馈就提醒一次（同一批只说一次，没有则完全静默）；
  ③ `resume_watch.py`——上次那单还有未决／待裁项没闭就提一句（同一状态只提一次）。
  ④ `pair_check.py`——对偶包（checker）装没装；缺了只说一次，给安装线索，**不擅自下载**。
四条提醒都不阻断；交办闸两事件按显式进入/退出状态 fail-closed，不是全局常拦。

纪律（照抄 unified-matrix 的接线助手）：
  * 幂等：重复 --write 不会叠加条目，先移除本技能旧条目再写。
  * 先备份：目标 settings.json 存在时，写入前生成带时间戳的 .bak。
  * 只碰自己的：_touches_ours 按本脚本所在目录识别条目，不删别人的 hook。
  * 跨 harness：不穷举各家 schema；未知 harness 用 --print 拿配方自行粘贴。
  * --uninstall 可完整移除本技能的 hook（也先备份）。

用法：
  python scripts/setup_hooks.py              # 打印配方（默认）
  python scripts/setup_hooks.py --where      # 探测常见 harness 配置路径
  python scripts/setup_hooks.py --write <settings.json>   # 幂等写入（先备份）
  python scripts/setup_hooks.py --uninstall <settings.json>
"""
import argparse
import datetime
import json
import os
import shutil
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
PY = sys.executable or "python3"
CHECK_UPDATE = os.path.join(HERE, "check_update.py")
FEEDBACK_WATCH = os.path.join(HERE, "feedback_watch.py")
RESUME_WATCH = os.path.join(HERE, "resume_watch.py")
PAIR_CHECK = os.path.join(HERE, "pair_check.py")
ASSIGN_GATE = os.path.join(HERE, "assignment_gate.py")  # 交办单活契约闸门（2026-12-06）
FALSIFY_GATE = os.path.join(HERE, "falsify_mode.py")  # 交办模式证伪器（v1.12.0 并入旧 falsify_gate 全部用例）
HOOK_ARGS = "--hook --cache-hours 24"
FEEDBACK_ARGS = "--hook"
RESUME_ARGS = "--hook"

CANDIDATES = [
    ("WorkBuddy / CodeBuddy", os.path.join(os.path.expanduser("~"), ".workbuddy", "settings.json")),
    ("Claude Code", os.path.join(os.path.expanduser("~"), ".claude", "settings.json")),
    ("Codex CLI", os.path.join(os.path.expanduser("~"), ".codex", "config.json")),
    ("Cursor", os.path.join(os.path.expanduser("~"), ".cursor", "settings.json")),
]


def _q(p):
    # ★ 2026-11-28 修：原实现只在含空格时加引号 ⇒ Windows 路径自带反斜杠，
    #   在 POSIX shell（bash）下 `\U` 被当转义、命令串变成 `C:Users15302...` ⇒ rc=127、
    #   且**不输出 {"continue": true}**（等于 hook 静默失效，正是判据 1「假绿」）。
    #   ⇒ 一律加引号：双引号内的反斜杠在 bash 中保留，在 cmd 中同样合法。
    return '"%s"' % p


def _cmd(script, extra=""):
    base = "%s %s" % (_q(PY), _q(script))
    return (base + " " + extra).strip() if extra else base


def build_hooks():
    """两个事件：UserPromptSubmit（软注入＋记本轮指纹）＋ PreToolUse（硬闸：无判定/矛盾则 deny）。

    ★ 2026-12-06 用户裁定：原来四条 hook 全 fail-open、不阻断 ⇒ "未填单子不许执行"没有强制力。
      新闸门**故意 fail-closed**，但只拦写操作（Write/Edit/...），读/搜索不拦。
      ★ 语义判断仍由 agent 做（脚本判不了"指令 vs 单子矛不矛盾"）——脚本只查判定痕迹在不在。
    """
    return {"UserPromptSubmit": [
        # 更新检查（24h 缓存，有新版本才吭声）
        {"hooks": [{"type": "command", "command": _cmd(CHECK_UPDATE, HOOK_ARGS)}]},
        # 未处置反馈提醒（同一批只提示一次；没有反馈时完全静默）
        # ★ 2026-11-20 加（#19-A）：第七章「改动前必过」原本零机制，靠 agent 记性 ⇒ 必被跳过
        {"hooks": [{"type": "command", "command": _cmd(FEEDBACK_WATCH, FEEDBACK_ARGS)}]},
        # 续接提醒（上次那单还有未决/待裁项没闭）——同一状态只说一次，靠 notified_key 去重（2026-11-28）
        # ★ 2026-11-28 加（用户要求"自动续接"）：本包所有"防忘记"机制都要求"我记得启动它"，而病根是我会忘。
        #   这一条是唯一**启动不需要 agent** 的：挂在用户每次发言上。
        {"hooks": [{"type": "command", "command": _cmd(RESUME_WATCH, RESUME_ARGS)}]},
        # 对偶包检查（checker ⇄ aligner）——缺另一半只提一次，给安装线索，不擅自下载安装
        {"hooks": [{"type": "command", "command": _cmd(PAIR_CHECK, "--hook")}]},
        # ★ 交办闸 L1（软）：注入当前单子原文＋"本轮先判矛盾"，并写本轮指纹到 gate.json.current
        {"hooks": [{"type": "command", "command": _cmd(ASSIGN_GATE, "--hook-user")}]},
    ],
    # ★ 交办闸 L2（硬）：写操作前查本轮判定痕迹——无痕迹/矛盾 ⇒ deny（开始即熔断 & 过程内熔断）
    #   matcher 挂写工具＋Bash；Bash 内部再按命令形态过滤，读/搜索不拦（A4 已补 Bash）。
    #   ★ 2026-12-10：通过时只回 continue、不写 permissionDecision=allow——本闸不替代宿主确认。
    "PreToolUse": [
        {"matcher": "Write|Edit|NotebookEdit|MultiEdit|Bash",
         "hooks": [{"type": "command", "command": _cmd(ASSIGN_GATE, "--hook-tool")}]},
    ]}


def print_recipe():
    print("=" * 68)
    print("agent交办对齐使者 — hook 接线配方（四条提醒：更新检查 ＋ 未处置反馈提醒 ＋ 续接提醒 ＋ 对偶包检查；＋交办闸两事件）")
    print("=" * 68)
    print("技能根目录 : %s" % SKILL_ROOT)
    print("解释器     : %s" % PY)
    print()
    print("【T0】无需接线：任何 harness 里直接问「怎么用」即可触发；更新检查手动跑：")
    print("  python scripts/check_update.py")
    print()
    print("【T1】手动核验：python scripts/check_update.py --json（不联网超限）")
    print()
    print("【T2】原生 hook：把下面 JSON 合并进 harness 的 settings.json")
    print("      或：python scripts/setup_hooks.py --write <settings.json>")
    print()
    print(json.dumps({"hooks": build_hooks()}, ensure_ascii=False, indent=2))
    print()
    print("关闭（可单关，也可全关）：")
    for var in ("ALN_NO_UPDATE_CHECK", "ALN_NO_FEEDBACK_WATCH", "ALN_NO_RESUME_WATCH", "ALN_NO_PAIR_CHECK", "ALN_NO_ASSIGN_GATE"):
        print("  %s=1" % var)
    print("  （合规/离线环境全设 1 即可；设了只是本闸不干预，宿主自己的权限确认照常，不影响任务。）")


def _loader(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _touches_ours(cmd):
    if not isinstance(cmd, str):
        return False
    norm = cmd.replace("\\", "/")
    # ★ 2026-11-20 修：原先只认 check_update 路径 ⇒ 新挂的 feedback_watch **卸载时漏删**。
    #   凡本技能挂上去的脚本都要在这里登记——新增一条 hook 就必须回来加一行（判据 4：两处都记必有一处落后）。
    # ★ A5 修：ASSIGN_GATE 两条 hook 必须登记，否则 --uninstall 删不掉、fail-closed 闸残留。
    return any(p.replace("\\", "/") in norm for p in (CHECK_UPDATE, FEEDBACK_WATCH, RESUME_WATCH, PAIR_CHECK, ASSIGN_GATE))


def _bak_path(path):
    """给备份一个**绝不覆盖**的名字。

    ★ 2026-11-29 修（自检 R1 实测）：原用 `strftime("%Y%m%d-%H%M%S")`，同秒连写三次
      ⇒ 三次都指向同一个 .bak 名，后两次把 pristine 原件覆盖掉
      ⇒ 实测残留的 .bak 里已是"改过的版本"，**原始状态不可恢复**。
      ⇒ 加微秒 + 同名时递增序号；**备份的意义是"能回到原始"**，覆盖它就等于没备份。
    """
    base = "%s.bak.%s" % (path, datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    if not os.path.exists(base):
        return base
    i = 1
    while True:
        cand = "%s.%d" % (base, i)
        if not os.path.exists(cand):
            return cand
        i += 1

def _strip_ours(groups):
    """移除指向本技能的条目，返回（保留项, 移除数）。

    ★★★ 2026-11-20 修（#8，作者方异主体审查）：原实现**按「组」判断、按「组」丢弃**——
      判据是「组里只要有任意一条是我们的」，动作是「整组扔掉」。
      于是用户若把多条 command 挂在同一个 group 里（常见写法），**别人那条会连带被删**，
      而本脚本承诺的是「只碰自己的」。⇒ 改成**按 command 级过滤**：
      组里既有我们的又有别人的 ⇒ 只摘掉我们那条、保留这个组。
    """
    kept, removed = [], 0
    for g in groups if isinstance(groups, list) else []:
        if not isinstance(g, dict):
            kept.append(g)
            continue
        hs = g.get("hooks", [])
        if not isinstance(hs, list):
            kept.append(g)
            continue
        ours = [h for h in hs if isinstance(h, dict) and _touches_ours(h.get("command", ""))]
        others = [h for h in hs if not (isinstance(h, dict) and _touches_ours(h.get("command", "")))]
        if not ours:
            kept.append(g)
        elif others:
            kept.append(dict(g, hooks=others))   # 只摘掉我们的，组保留
            removed += len(ours)
        else:
            removed += 1                          # 整组都是我们的 ⇒ 丢弃
    return kept, removed


def do_write(path):
    desired = build_hooks()
    if os.path.isfile(path):
        try:
            cfg = _loader(path)
        except Exception as e:
            print("✗ 目标不是合法 JSON，未改动：%s (%s)" % (path, e))
            sys.exit(1)
        bak = _bak_path(path)
        shutil.copyfile(path, bak)
        print("已备份原文件 -> %s" % bak)
    else:
        cfg = {}
    hooks = cfg.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
        cfg["hooks"] = hooks
    total_removed = 0
    skipped_events = []          # ★ 台账 F13：跳过的不算"已装"
    for ev, groups in desired.items():
        # ★★★ 2026-11-21 修（台账 D5）：`_strip_ours` 对**非 list** 返回 `[]`，原样
        #   直接 `hooks[ev] = [] + groups` ⇒ **静默覆盖别人的 dict/str 结构**，还打印"清理 0 条"。
        #   ⇒ 遇到非 list 一律**跳过并告警**——「只碰自己的」意味着**看不懂就不碰**。
        existing = hooks.get(ev)
        if existing is not None and not isinstance(existing, list):
            print("⚠ 跳过事件 %s：现有配置不是 list（%s），不覆盖也不删除 —— 请人工处理" %
                  (ev, type(existing).__name__))
            skipped_events.append(ev)
            continue
        kept, removed = _strip_ours(existing or [])
        total_removed += removed
        hooks[ev] = kept + groups
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    _added = len(desired) - len(skipped_events)
    print("已写入 %s（清理旧条目 %d 条、实际新增 %d 事件、跳过 %d）" %
          (path, total_removed, _added, len(skipped_events)))
    # ★ 台账 F13／S6 二轮：一条都没装上却 rc=0，是"跳过却报平安"——hook 会以为装好了
    if skipped_events:
        print("✗ 本次有 %d 个事件被跳过（%s）—— **不要以为全装好了**，请人工处理"
              % (len(skipped_events), "、".join(skipped_events)))
        return 1
    return 0


def do_uninstall(path):
    if not os.path.isfile(path):
        print("目标不存在，无需卸载：%s" % path)
        return
    # ★★★ 2026-11-21 修（台账 H4）：写入侧对坏 JSON 有 try（拒绝并退出），
    #   卸载侧裸 `_loader(path)` ⇒ 坏 JSON 时 traceback rc=1。
    #   ⇒ 一致处理：读不出就明确报"没动过"并退出 1（卸载是显式动作，不静默吞）。
    try:
        cfg = _loader(path)
    except (OSError, ValueError) as e:
        print("✗ 读不出 %s（%s）—— **未卸载、文件未改动**" % (path, e))
        return 1
    hooks = cfg.get("hooks", {})
    if not isinstance(hooks, dict):
        print("✗ hooks 结构不是对象 —— **未卸载、文件未改动**")
        return 1
    removed = 0
    for ev in list(hooks.keys()):
        # ★★★ 2026-11-21 修（台账 D6）：原样对非 list 也 `_strip_ours` ⇒ `kept=[]` ⇒
        #   **`del hooks[ev]` 删掉整个事件**，还打印"移除 0 条本技能 hook"。
        #   ⇒ 非 list 一律跳过：不是我们的结构，就没有"卸载我们"这回事。
        groups = hooks.get(ev)
        if not isinstance(groups, list):
            print("⚠ 跳过事件 %s：现有配置不是 list（%s），不删除 —— 请人工处理" %
                  (ev, type(groups).__name__))
            continue
        kept, r = _strip_ours(groups)
        removed += r
        if kept:
            hooks[ev] = kept
        else:
            del hooks[ev]
    bak = _bak_path(path)
    shutil.copyfile(path, bak)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("已卸载（移除 %d 条本技能 hook），备份 -> %s" % (removed, bak))


def do_where():
    print("探测常见 harness 配置路径：")
    for name, p in CANDIDATES:
        print("  [%s] %-22s %s" % ("存在" if os.path.isfile(p) else "  - ", name, p))
    print("\n未列出你的 harness？用默认输出拿配方，按它的 schema 贴进去即可。")


def main():
    ap = argparse.ArgumentParser(description="agent交办对齐使者 — 更新检查接线助手")
    ap.add_argument("--where", action="store_true", help="探测常见 harness 配置路径")
    ap.add_argument("--write", metavar="PATH", help="幂等合并进指定 settings.json（先备份）")
    ap.add_argument("--uninstall", metavar="PATH", help="移除本技能的 hook（先备份）")
    args = ap.parse_args()
    # ★★★ 2026-11-21 修（台账 J2 的真形态）：三个分支都把 `do_*()` 的返回值丢了
    #   ⇒ 即便改成 `sys.exit(main())` 也没用，`return N` 到不了进程退出码。
    #   ⇒ 三个都要 return。
    if args.where:
        return do_where()
    if args.write:
        return do_write(args.write)
    if args.uninstall:
        return do_uninstall(args.uninstall)
    return print_recipe()


if __name__ == "__main__":
    # ★★★ 2026-11-21 修（台账 J2）：原来是 `main()`，**所有 `return N` 被丢弃**
    #   ⇒ 退出码恒 0，`--uninstall` 坏 JSON 打印"未卸载"却 rc=0。
    #   ⇒ 必须 `sys.exit(main())` 才把返回值变成进程退出码。
    sys.exit(main())
