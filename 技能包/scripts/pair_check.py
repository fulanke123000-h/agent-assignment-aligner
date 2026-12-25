#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pair_check.py — 对偶包检查：装了本包，对方装了没？

★ 为什么要它（2026-11-28，用户要求"互相安装"）：
  aligner 与 checker 是一对，**单装一个都是残的**：
  · 没有 checker ⇒ aligner 的"判据正本"无处可查，装载档硬门槛必然编造（"我以为它有的判据"）；
  · 没有 aligner ⇒ checker 诊断出"需求本身没写清"后无处可去，只能停在"这是哪类失效"。
  ⇒ 所以这不是"建议装"，是**能力前提**。

★ 为什么只检查、不自动下载：
  从网络取回并安装另一个包 = 在你机器上执行陌生代码。**这个动作不该由"顺手"触发**。
  ⇒ 本脚本只做三件：**探测 / 说清缺哪一半 / 给出可复制的安装命令**。装不装由你定。

★ 为什么必须有它（而不是写在 SKILL.md 里要求 agent 记得查）：
  凡是"要求 agent 记得"的检查，都会在真正需要时缺席——**启动不需要 agent 才算机制**。

用法：
  python pair_check.py                # 人读
  python pair_check.py --hook         # 自动触发（挂 UserPromptSubmit；同一状态只提一次）
  python pair_check.py --json         # 机器读
关闭：环境变量 ALN_NO_PAIR_CHECK=1
退出码恒 0。
"""
import sys, os, json, re, argparse

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)

# 对方包的标识（name 字段）与安装线索
PEERS = {
    "checker": {
        "name": "agent-error-cheker",
        "label": "agent错误检查使者（checker）",
        "why": "aligner 的判据正本在它那里；没装 ⇒ 装载档的「checker 硬门槛」必然靠编造（用我以为它有的判据）。",
        "how": "在 skillhub 搜索 `agent-error-cheker` 安装；或让已装它的机器把包目录拷到本机 skills 目录。",
    },
    "aligner": {
        "name": "agent-assignment-aligner",
        "label": "agent交办对齐使者（aligner）",
        "why": "checker 诊断出「需求本身没写清」之后，补单子归它；没装 ⇒ 诊断只停在「这是哪类失效」。",
        "how": "在 skillhub 搜索 `agent-assignment-aligner` 安装（上架后）；未上架时从本机拷贝包目录。",
    },
}

SELF = "aligner"          # ← 本包是哪一半。改这行即可复用到另一半
STATE_FILE = "pair_check.json"


def _roots():
    """常见 skill 安装根目录（不穷举，够用即止）。"""
    home = os.path.expanduser("~")
    return [
        os.path.join(home, ".workbuddy", "skills"),
        os.path.join(home, ".claude", "skills"),
        os.path.join(home, ".codex", "skills"),
    ]


def _find_skill(name):
    """按 SKILL.md 的 name 字段找包。找到返回根目录，否则 None。"""
    if not name:
        return None
    for root in _roots():
        try:
            if not os.path.isdir(root):
                continue
            for entry in os.listdir(root):
                p = os.path.join(root, entry, "SKILL.md")
                if not os.path.isfile(p):
                    continue
                try:
                    with open(p, "r", encoding="utf-8", errors="replace") as f:
                        head = f.read(3000)
                except OSError:
                    continue
                m = re.search(r"^name:\s*(\S+)", head, re.M)
                if m and m.group(1).strip() == name:
                    return os.path.join(root, entry)
        except OSError:
            continue
    return None


def _state_path():
    return os.path.join(os.path.expanduser("~"), "." + PEERS[SELF]["name"], STATE_FILE)


def _read_state():
    try:
        with open(_state_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(d):
    try:
        p = _state_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except OSError:
        pass


def audit():
    """返回 (missing_list, found_dict)。"""
    missing, found = [], {}
    for key, meta in PEERS.items():
        if key == SELF:
            continue
        p = _find_skill(meta["name"])
        if p:
            found[key] = p
        else:
            missing.append(key)
    return missing, found


def main():
    ap = argparse.ArgumentParser(description="对偶包检查：checker ⇄ aligner")
    ap.add_argument("--hook", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if os.environ.get("ALN_NO_PAIR_CHECK", "").strip().lower() in ("1", "true", "yes", "on"):
        if args.hook:
            print(json.dumps({"continue": True}))
        return

    try:
        missing, found = audit()
    except Exception:
        if args.hook:
            print(json.dumps({"continue": True}))
        return

    if args.json:
        print(json.dumps({"self": SELF, "missing": missing, "found": found},
                         ensure_ascii=False, indent=2))
        return

    if args.hook:
        if not missing:
            # ★ 2026-11-29 修（自检 R1 实测）：原来这里直接 return，**不清 notified_key**
            #   ⇒ 缺一次→提示→补上→再坏，第三次永远静默（实测：修好后再删掉对方包，只回 continue）。
            #   ⇒ 齐了就清零；下次真缺时重新算"第一次"。
            st0 = _read_state()
            if st0.get("notified_key"):
                st0["notified_key"] = ""
                _write_state(st0)
            print(json.dumps({"continue": True}))
            return
        key = ",".join(sorted(missing))
        st = _read_state()
        if st.get("notified_key") == key:
            print(json.dumps({"continue": True}))
            return
        st["notified_key"] = key
        _write_state(st)
        msg = "【对偶包】本包缺另一半：%s。%s 装法：%s" % (
            "＋".join(PEERS[k]["label"] for k in missing),
            "；".join(PEERS[k]["why"] for k in missing),
            "；".join(PEERS[k]["how"] for k in missing),
        )
        print(json.dumps({"continue": True, "systemMessage": msg}, ensure_ascii=False))
        return

    # 人读
    if not missing:
        print("· 对偶包齐了：%s" % "／".join("%s @ %s" % (PEERS[k]["label"], v) for k, v in found.items()))
    else:
        for k in missing:
            m = PEERS[k]
            print("✗ 缺 %s" % m["label"])
            print("  为什么不能缺：%s" % m["why"])
            print("  怎么装：%s" % m["how"])
        print("\n★ 这不是「建议装」——它是本包能力的前提（详见 SKILL.md §对偶包）。")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        if "--hook" in sys.argv:
            print(json.dumps({"continue": True}))
    sys.exit(0)
