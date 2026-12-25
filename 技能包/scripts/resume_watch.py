#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""resume_watch.py — 续接：上次那单还没闭，下次开口先说一句。

★ 为什么要有它（2026-11-28，用户要求"自动续接"）：
  aligner 里所有"防忘记"的机制——开工闸、当场留一行、异主体复验、未决区四格——
  **全都要求"我记得启动它"**。而病根恰恰是「我会忘」。
  ⇒ **用「记得要做」去防「忘记要做」，是同一个东西防同一个东西。**
  ⇒ 唯一出路：**启动不需要我**。hook 挂在用户每次发言上，就是这么个东西。

它做什么（毫秒级，不跑重脚本）：
  1. 读包外 `~/.agent-assignment-aligner/<包名>/last_session.json`（上次交办的摘要）
  2. 若里面有**未决区 / 待裁项**且未被标闭 ⇒ 下次开口先提一句「上次那单还有 N 项没定」
  3. 若距今超过 STALE_DAYS 天且仍未闭 ⇒ 改口径为「可能已经不需要了，确认一下」
  4. 状态全清 ⇒ **完全静默**

怎么写入（出单后调一次，不需要人记）：
  python scripts/resume_watch.py --save --item "便函格式调整" --unresolved 2 --awaited 5 --path "<交办单路径>"
  python scripts/resume_watch.py --close          # 单子已完工/作废，清空
  python scripts/resume_watch.py                  # 人读
  python scripts/resume_watch.py --hook           # 自动触发（挂 UserPromptSubmit）

纪律：
  * 退出码恒 0；任何异常一律优雅降级，绝不阻断。
  * 同一状态只提醒一次（notified_key 记忆），不重复打扰。
  * 完全关闭：环境变量 ALN_NO_RESUME_WATCH=1。
"""
import sys, os, json, re, argparse, datetime

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
SKILL_MD = os.path.join(SKILL_ROOT, "SKILL.md")
STALE_DAYS = 7


def _skill_name():
    try:
        with open(SKILL_MD, "r", encoding="utf-8", errors="replace") as f:
            head = f.read(4000)
        m = re.search(r"^name:\s*(\S+)", head, re.M)
        return m.group(1).strip() if m else os.path.basename(SKILL_ROOT)
    except OSError:
        return os.path.basename(SKILL_ROOT)


def _state_dir():
    return os.path.join(os.path.expanduser("~"), ".agent-assignment-aligner", _skill_name())


def _state_path():
    return os.path.join(_state_dir(), "last_session.json")


def _read_state():
    try:
        with open(_state_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(d):
    try:
        os.makedirs(_state_dir(), exist_ok=True)
        with open(_state_path(), "w", encoding="utf-8", newline="\n") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
            f.write("\n")
        return True
    except OSError:
        return False


def _pending(state):
    """还有几项没定：未决区 + 未闭的待裁。"""
    def _int(v):
        try:
            return max(0, int(v))
        except (TypeError, ValueError):
            return 0
    return _int(state.get("unresolved")) + _int(state.get("awaited"))


def _age_days(state):
    d = state.get("saved_at") or ""
    try:
        return (datetime.date.today() - datetime.date.fromisoformat(d[:10])).days
    except (ValueError, TypeError):
        return None


def _message(state):
    """返回要提醒的那一句；无需提醒则 None。"""
    n = _pending(state)
    if n <= 0:
        return None
    item = (state.get("item") or "上次那单").strip() or "上次那单"
    # ★ R9 修（2026-12-08 重检）：旧版 --save 存了 path，_message 从不读它
    #   ⇒ 提醒只说"上次那单"，用户指不到那张单（30-cases 两轮自检 A 已记，一直没修）。
    #   path 不存在时不写这段（兼容老 state），不报错。
    p = (state.get("path") or "").strip()
    where = "（单子在 %s）" % p if p and os.path.exists(p) else ""
    age = _age_days(state)
    if age is not None and age >= STALE_DAYS:
        return ("上次的交办「%s」还有 %d 项没定%s，已经放了 %d 天——可能已经不需要了，"
                "确认一下再往下走（或 `resume_watch.py --close` 关掉）。" % (item, n, where, age))
    tail = ""
    if 0 < age:
        tail = "（%d 天前）" % age
    return ("上次的交办「%s」还有 %d 项没定%s%s——先看一眼要不要续上：未决项定掉，或确认作废。"
            % (item, n, tail, where))


def main():
    ap = argparse.ArgumentParser(description="agent-assignment-aligner 续接提醒")
    ap.add_argument("--save", action="store_true", help="记下本次交办摘要（出单后调）")
    ap.add_argument("--item", default="", help="交办一句话题名")
    ap.add_argument("--unresolved", type=int, default=0, help="未决区条数")
    ap.add_argument("--assumed", type=int, default=0, help="假设区条数（仅记录，不阻塞）")
    ap.add_argument("--awaited", type=int, default=0, help="待裁项条数（四格齐但还没裁定）")
    ap.add_argument("--path", default="", help="交办单文件路径（可选）")
    ap.add_argument("--close", action="store_true", help="单子已完工/作废，清空状态")
    ap.add_argument("--hook", action="store_true", help="hook 模式：输出 harness 契约 JSON")
    ap.add_argument("--quiet", action="store_true", help="仅在需要提醒时输出")
    args = ap.parse_args()

    if os.environ.get("ALN_NO_RESUME_WATCH", "").strip().lower() in ("1", "true", "yes", "on"):
        if args.hook:
            print(json.dumps({"continue": True}))
        elif not args.quiet:
            print("· 续接提醒已由环境变量 ALN_NO_RESUME_WATCH 关闭。")
        return

    if args.close:
        ok = _write_state({})
        if args.hook:
            print(json.dumps({"continue": True}))
        elif not args.quiet:
            print("已清空上次交办状态——下次不再提醒。" if ok else "· 状态文件写不进去（不影响使用）。")
        return

    if args.save:
        # ★ 2026-11-29 修（自检 R1 实测）：原实现**整体新建 dict 覆盖**，且照样打印"下次开头会提"
        #   ⇒ 上一单的未决项一个字不剩，那句承诺是假的（静默覆盖最坏的一种：还给了安慰）。
        #   ⇒ 现改为：① 上一单若还有未闭项，**归档进 history（最近 5 条）**；② 明说"上一单已被替换"。
        prev = _read_state()
        history = prev.get("history") or []
        if isinstance(history, list) and prev.get("item"):
            history.append({k: prev.get(k) for k in
                            ("item", "unresolved", "assumed", "awaited", "path", "saved_at")})
            history = history[-5:]
        state = {
            "item": args.item,
            "unresolved": max(0, args.unresolved),
            "assumed": max(0, args.assumed),
            "awaited": max(0, args.awaited),
            "path": args.path,
            "saved_at": datetime.date.today().isoformat(),
            "notified_key": "",
            "history": history,
        }
        prev_pending = (prev.get("unresolved") or 0) + (prev.get("awaited") or 0)
        ok = _write_state(state)
        if args.hook:
            print(json.dumps({"continue": True}))
        elif not args.quiet:
            if not ok:
                print("· 状态写不进去（不影响使用）。")
            elif prev_pending > 0:
                print("已记下本次交办（未决 %d／待裁 %d）——下次开头会提。" % (state["unresolved"], state["awaited"]))
                print("⚠ 上一单「%s」还有 %d 项没定，已归档（最近 5 条留痕）——若还要续它，用 --close 前先看一眼。" % (prev.get("item", "?"), prev_pending))
            else:
                print("已记下本次交办（未决 %d／待裁 %d）——下次开头会提。" % (state["unresolved"], state["awaited"]))
        return

    # 读模式
    try:
        state = _read_state()
        msg = _message(state)
    except Exception:
        msg = None

    if args.hook:
        if msg:
            key = "%s|%s|%s" % (state.get("item", ""), _pending(state), state.get("saved_at", ""))
            if state.get("notified_key") == key:
                print(json.dumps({"continue": True}))
                return
            state["notified_key"] = key
            _write_state(state)
            print(json.dumps({
                "continue": True,
                "systemMessage": "【续接】" + msg,
            }, ensure_ascii=False))
        else:
            print(json.dumps({"continue": True}))
        return

    if msg:
        print("🔔 " + msg)
    elif not args.quiet:
        print("· 没有未闭的交办——无需续接。")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # hook 模式下任何异常都必须放行
        if "--hook" in sys.argv:
            print(json.dumps({"continue": True}))
    sys.exit(0)
