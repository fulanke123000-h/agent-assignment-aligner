# -*- coding: utf-8 -*-
"""check_update.py — 检查 skillhub 上的发布产物是否比本机安装的更新。

为什么「不看版本号」：
  hub 的发布版本号（如 v1.0.47）与包内开发版本号（v3.6.x）是**两套独立编号**，而且维护者
  并非每次迭代都上传——hub 版本号更新频率远低于包内迭代。两套编号不可比对，比了会误报。
  所以本检查只问一个问题：**远端那个包，是否还等于本机这份包所对应的发布产物？**
  → 只比对**发布产物身份（ETag / Last-Modified）**，与版本号无关，对「上传频率低」免疫。

实现（零依赖、省流量）：
  GET <download_api>，带 `Range: bytes=0-0` 只读响应头（不下载整包），取 ETag / Last-Modified，
  与包外缓存 `~/.agent-assignment-aligner/<包名>/.update_check.json` 的基线比较（非 `skill_meta.json`）：一致＝远端未变；不同＝远端已更新，建议重新安装。
  发布新版本后，维护者运行 `--remember` 把当前远端身份记为新基线。

用法：
  python check_update.py                    # 检查并打印（人读）
  python check_update.py --json             # 机器可读
  python check_update.py --remember         # 把当前远端身份记为基线（发布后维护者用）
  python check_update.py --deep             # 额外下载远端包读取其 SKILL.md 版本（较重）
  python check_update.py --quiet --cache-hours 24   # 静默：N 小时内查过不联网，只在有新版时输出一行
  python check_update.py --hook --cache-hours 24    # 自动触发入口（挂 harness 的 UserPromptSubmit）

自动触发（回应「用户不会主动查」）：
  「用户不会主动跑检查」是常态，故本脚本提供 --hook 模式挂到 harness 的 UserPromptSubmit 事件——
  每个用户回合自动跑一次，用 --cache-hours 24 把网络压到「每台机每天最多一次」，其余走本地状态文件；
  **仅当发现新版本、且该版本尚未提示过时才输出 systemMessage**（notified_etag 记忆已提示版本），
  其余一律静默 `{"continue": true}`。无 hook 的 harness 则由 SKILL.md 指令让 agent 代跑同一命令。
  彻底关闭：设环境变量 `ALN_NO_UPDATE_CHECK=1`（合规/离线环境）。
退出码恒为 0：网络失败等一律优雅降级，绝不因检查而阻断。
"""
import sys, os, json, re, time, argparse, datetime, urllib.request, urllib.error

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
META = os.path.join(HERE, "skill_meta.json")
SKILL = os.path.join(SKILL_ROOT, "SKILL.md")
UA = {"User-Agent": "Mozilla/5.0 (compatible; agent-assignment-aligner-update-check)"}


def _load_meta():
    with open(META, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_meta(meta):
    with open(META, "w", encoding="utf-8", newline="\n") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
        f.write("\n")


def _extract_version(head):
    """从 SKILL.md 头部提取包内版本号。优先 frontmatter 的 version: 字段（v3.6.97 起＝单一真源）；
    回退旧版 description 内的 vX.Y.Z（兼容未加 version 字段的旧包）。"""
    m = re.search(r"^version:\s*v?(\d+(?:\.\d+)+)", head, re.M)
    if m:
        return "v" + m.group(1)
    m = re.search(r"description:\s*v(\d+(?:\.\d+)+)", head)
    if m:
        return "v" + m.group(1)
    return None


def internal_version():
    """包内开发版本号（读 SKILL.md frontmatter 的 version 字段，单一真源；回退 description）。"""
    try:
        with open(SKILL, "r", encoding="utf-8") as f:
            head = f.read(4000)
        v = _extract_version(head)
        if v:
            return v
    except Exception:
        pass
    return "未知"


def _skill_name():
    """包名（SKILL.md 的 name），用于状态目录隔离。"""
    p = os.path.join(SKILL_ROOT, "SKILL.md")
    try:
        with open(p, "r", encoding="utf-8") as f:
            head = f.read(4000)
        m = re.search(r"^name:\s*(\S+)", head, re.M)
        return m.group(1).strip() if m else os.path.basename(SKILL_ROOT)
    except OSError:
        return os.path.basename(SKILL_ROOT)


def _cache_path():
    """更新检查缓存落点：`~/.agent-assignment-aligner/<包名>/.update_check.json`。

    ★★★ 2026-11-20 修（#10，作者方异主体审查）：旧版**优先 `<cwd>/memory/`**，两个后果——
      ① `--cache-hours 24` 变成「每个项目目录各算一次」，SKILL.md §八·补二 承诺的「每台机器每天最多联网一次」不成立；
      ② 会往**用户的项目目录**写状态文件，与本包「状态放包外自有目录」的原则相反。
      ⇒ 统一放技能自有目录、按包名隔离（两份副本也不会互相覆盖 `notified_etag`）。
    """
    d = os.path.join(os.path.expanduser("~"), ".agent-assignment-aligner", _skill_name())
    try:
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, ".update_check.json")
    except OSError:
        return None


def _cache_fresh(hours):
    p = _cache_path()
    if not p or not os.path.isfile(p):
        return None
    try:
        d = json.load(open(p, encoding="utf-8"))
        t = datetime.datetime.fromisoformat(d["checked_at"])
        if (datetime.datetime.now() - t).total_seconds() < hours * 3600:
            return d
    except Exception:
        pass
    return None


def _state_read():
    p = _cache_path()
    if not p or not os.path.isfile(p):
        return {}
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return {}


def _cache_write(rec):
    """合并写（保留 notified_etag 等既有键），不整体覆盖——否则「已提示过」会被清掉、每轮重复提示。"""
    p = _cache_path()
    if not p:
        return
    try:
        cur = _state_read()
        cur.update(rec)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            json.dump(cur, f, ensure_ascii=False)
    except Exception:
        pass


def fetch_remote(api, timeout=15, retries=2):
    """只读响应头（Range: bytes=0-0），返回 dict；失败返回 {'error': ...}。

    ★ 2026-11-26 加退避重试（台账 CE5；TRACE 评测「运行稳定性 4.6：遇到网络波动不会
      反复重试，偶尔需要手动再执行一次」）：**2 次退避重试**，仍失败才返回 error。
      不抛异常 —— 调用方一律 fail-open（hook 不该打断用户）。
    ★ 同时把"重试过几次、最后为什么失败"写进 error 串（台账 CE4：别让它悄无声息）。
    """
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(api, headers=dict(UA, Range="bytes=0-0"))
            with urllib.request.urlopen(req, timeout=timeout) as r:
                h = r.headers
                return {
                    "status": r.status,
                    "etag": h.get("ETag"),
                    "last_modified": h.get("Last-Modified"),
                    "content_length": h.get("Content-Length"),
                    "content_type": h.get("Content-Type"),
                }
        except Exception as e:
            last = e
            if attempt < retries:
                time.sleep(1.2 * (attempt + 1))
    return {"error": "%s: %s（已重试 %d 次）" % (type(last).__name__, last, retries)}


def _norm_etag(e):
    return (e or "").strip().strip('"').replace("W/", "")


def verdict(remote):
    """返回 ('same'|'changed'|'unknown'|'first_run', 说明)。

    ★ 2026-11-27 修（台账 PUB3-m）：基线改从**包外**缓存读。
      原先把基线记在包内的 `skill_meta.json`（published_etag 等），而那个文件本身就在包里
      ⇒ **一个包不可能装下自己的 ETag** ⇒ 新装用户拿到的基线永远是"打包那一刻"的旧值
      ⇒ 每次检查都判「有新版本」，重装还是同一份，永远修不好。
      现在：**包外没有基线 ＝ 首次运行** ⇒ 用当前远端建立基线、不报（下面 main 里处理）。
    """
    st = _state_read()
    base = st.get("baseline_etag")
    if not base:
        return "first_run", "本机尚无发布基线（首次运行，将自动记录）"
    if remote.get("etag"):
        if _norm_etag(remote["etag"]) == _norm_etag(base):
            return "same", "远端 ETag 与本包基线一致"
        return "changed", "远端 ETag 已变（%s → %s）" % (_norm_etag(base)[:12], _norm_etag(remote["etag"])[:12])
    if remote.get("last_modified") and st.get("baseline_last_modified"):
        if remote["last_modified"] == st["baseline_last_modified"]:
            return "same", "远端 Last-Modified 与基线一致（ETag 不可用，退化比对）"
        return "changed", "远端 Last-Modified 已变（%s → %s）" % (
            st["baseline_last_modified"], remote["last_modified"])
    return "unknown", "远端未返回可比对的 ETag/Last-Modified"


def deep_version(api):
    """下载远端包、读出其 SKILL.md 的版本号（重型，仅 --deep）。"""
    import tempfile, zipfile
    try:
        req = urllib.request.Request(api, headers=UA)
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tf:
            tf.write(data); tmp = tf.name
        try:
            with zipfile.ZipFile(tmp) as z:
                # ★ 2026-11-27 修（PUB3-q·E5）：原 `endswith("SKILL.md")` 会先取到
                #   `template/SKILL.md`（那是 v0.1.0 骨架），读出假版本号。⇒ 只取**顶层**那一份。
                cands = [n for n in z.namelist() if n.endswith("SKILL.md")]
                top = [n for n in cands if n.count("/") <= 1]
                name = (top or cands or [None])[0]
                if not name:
                    return None
                head = z.read(name)[:4000].decode("utf-8", "replace")
                return _extract_version(head)
        finally:
            try: os.unlink(tmp)
            except Exception: pass
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(description="agent-assignment-aligner 更新检查（基于发布产物身份，不比版本号）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--remember", action="store_true", help="把当前远端身份记为新基线（维护者发布后用）")
    ap.add_argument("--cache-hours", type=float, default=0.0, help="N 小时内查过则跳过网络")
    ap.add_argument("--deep", action="store_true", help="额外下载远端包读取其版本号")
    ap.add_argument("--quiet", action="store_true", help="仅在发现更新时输出（供静默调用）")
    ap.add_argument("--hook", action="store_true",
                    help='hook 模式：输出 harness 契约 JSON（{"continue": true}）；发现新版本才附 systemMessage，绝不阻断')
    args = ap.parse_args()

    # kill switch：用户可彻底关掉自动更新检查（合规/离线环境用）
    if os.environ.get("ALN_NO_UPDATE_CHECK", "").strip().lower() in ("1", "true", "yes", "on"):
        if args.hook:
            print(json.dumps({"continue": True}))
        elif not args.quiet:
            print("· 更新检查已由环境变量 ALN_NO_UPDATE_CHECK 关闭。")
        return

    # ★★★ 2026-11-21 修（台账 F5）：原样 `_load_meta()` 遇坏 JSON / `meta["download_api"]`
    #   缺键都裸崩，违反本文件「退出码恒为 0、hook 绝不阻断」的承诺。
    #   ⇒ 坏 meta 一律当「没有基线」：hook 吐 continue，非 hook 报一句后返回。
    # ★★★ 2026-11-21 修（台账 G1）：上版 `except (OSError, ValueError, KeyError)`
    #   漏了 TypeError——合法 JSON 但不是 dict（如 `[]`）时 `meta["download_api"]`
    #   裸崩 rc=1，违背"hook 退出码恒 0、绝不阻断"。⇒ 显式类型检查 + 补 TypeError。
    try:
        meta = _load_meta()
        if not isinstance(meta, dict):
            raise TypeError("版本元数据不是对象（%s）" % type(meta).__name__)
        api = meta["download_api"]
        # ★ 2026-11-28：未上架时 download_api 为空——显式报"未配置"，不冒充"网络失败"。
        if not str(api or "").strip():
            raise ValueError("尚未配置发布地址（skill_meta.json 的 download_api 为空 ⇒ 本包还没上架）")
    except (OSError, ValueError, KeyError, TypeError) as e:
        # ★ 2026-11-27 修（PUB6）：原 hook 分支**完全静默**，而网络失败路径(:299)会写 stderr——
        #   同一份文件两种口径。meta 坏掉 ⇒ 每回合不查且零痕迹。⇒ stdout 保持干净 JSON，stderr 留痕。
        if args.hook:
            print(json.dumps({"continue": True}))
            sys.stderr.write("· 更新检查跳过（版本元数据读不出：%s）——不影响本次任务。\n" % e)
        elif not args.quiet:
            print("· 版本元数据读不出（%s）——本次跳过更新检查，不阻断。" % e)
        return
    local_v = internal_version()

    if args.remember:
        remote = fetch_remote(api)
        if remote.get("error"):
            print("无法联网，基线未更新：%s" % remote["error"])
            return
        # ★ 2026-11-27（PUB3-m）：基线写**包外**缓存，不再写包内 skill_meta.json。
        _cache_write({
            "baseline_etag": remote.get("etag") or remote.get("last_modified") or "",
            "baseline_last_modified": remote.get("last_modified") or "",
            "baseline_recorded_at": datetime.date.today().isoformat(),
        })
        print("已记住新基线（写在包外：%s）" % _cache_path())
        print("  ETag=%s  Last-Modified=%s" % (remote.get("etag"), remote.get("last_modified")))
        return

    cached = _cache_fresh(args.cache_hours) if args.cache_hours > 0 else None
    if cached:
        remote = {"etag": cached.get("remote_etag"), "last_modified": cached.get("remote_last_modified")}
        used_cache = True
    else:
        remote = fetch_remote(api)
        used_cache = False

    if remote.get("error"):
        # ★ 2026-11-28 修：原失败路径直接 return、**不写 checked_at** ⇒ hook 每回合重试一次
        #   （实测约 10s/回合，黑洞网络下更久），而 SKILL.md §八·补二 承诺"每台机每天最多联网一次"。
        #   ⇒ 失败也记一次"查过"，同时留下 last_error 备查。想立刻重试：--cache-hours 0。
        try:
            _cache_write({"checked_at": datetime.datetime.now().isoformat(),
                          "last_error": str(remote.get("error"))[:200],
                          "last_error_at": datetime.datetime.now().isoformat()})
        except Exception:
            pass
        if args.hook:
            print(json.dumps({"continue": True}))   # 网络不可用：放行，绝不阻断
            # ★ 2026-11-26 加（台账 CE4；TRACE 评测「异常处理 4.8：少数网络错误提示较笼统，
            #   需要用户自行再次尝试」）：**静默是对的（不许打断），但"完全不留痕"让人不知道它跳过过**。
            #   ⇒ stdout 保持干净 JSON（harness 不受影响），把原因写进 stderr —— 日志里查得到。
            sys.stderr.write("· 更新检查跳过（网络不可用：%s）——不影响本次任务。\n" % remote["error"])
            return
        out = {"ok": False, "reason": "network", "detail": remote["error"], "local_version": local_v}
        if args.json:
            print(json.dumps(out, ensure_ascii=False))
        elif not args.quiet:
            print("· 更新检查：无法联网（%s）——不影响使用，跳过。" % remote["error"])
        return  # exit 0，绝不阻断

    st, why = verdict(remote)

    # ★ 2026-11-27（PUB3-m）：首次运行 ⇒ 用当前远端建立基线，**不报"有新版本"**。
    #   不建立的话，每回合都会 first_run，等于永远不检查。
    if st == "first_run":
        # ★ 2026-11-28 修（N1）：失败落缓存后，下一次命中缓存 ⇒ remote 身份为空 ⇒ 仍判 first_run
        #   ⇒ 把 baseline_etag="" 写盘并对外说"已把当前远端记为基线"——**那是个假动作**，
        #   而且每 24h 重报一次"首次运行"。⇒ 只有**真拿到远端身份**时才建基线。
        if not (remote.get("etag") or remote.get("last_modified")):
            if args.hook:
                print(json.dumps({"continue": True}))
                return
            if args.json:
                print(json.dumps({"ok": False, "reason": "no_identity",
                                  "detail": "这一轮没拿到远端身份（走缓存或上次失败），本轮不建基线",
                                  "local_version": local_v}, ensure_ascii=False))
            elif not args.quiet:
                print("· 更新检查：本轮无远端身份（走缓存/上次失败）——不建基线，下次联网时再建。")
            return
        _cache_write({
            "baseline_etag": remote.get("etag") or remote.get("last_modified") or "",
            "baseline_last_modified": remote.get("last_modified") or "",
            "baseline_recorded_at": datetime.date.today().isoformat(),
        })
        if args.hook:
            print(json.dumps({"continue": True}))
            return
        if args.json:
            print(json.dumps({"ok": True, "status": "first_run",
                              "detail": "已把当前远端记为基线（首次运行，不算新版本）",
                              "local_version": local_v}, ensure_ascii=False))
        elif not args.quiet:
            print("· 首次运行：已把当前远端记为基线（不算「有新版本」）。之后远端一变就会提示。")
        return

    # ★★★ 2026-11-20 修（#9，作者方异主体审查）：只比 ETag 会把「平台重打包」误报成新版本——
    #   压缩参数／构建时间一变，ETag 就变，内容却没变。天天误报的出路是全体关掉检查（判据 8 门禁反噬）。
    #   ⇒ `--deep` 现在**参与裁决**（原来只下载读版本、不参与判断）：
    #     ETag 变了但**包内版本没变** ⇒ 判为「重打包」，不算新版本。
    # ★★ 2026-11-27 修（PUB3-m·F1）：原先只在 `--deep` 时才比版本号 ⇒
    #   **ETag 一变就报"有新版本"，哪怕远端比本地旧**（实测：本地 1.2.94、远端 1.2.86，
    #   照样提示"远端已有更新版本"）。而 `--deep` 又不跟着 hook 走 ⇒ 每回合都误报。
    #   ⇒ 现在 ETag 一变**自动**比版本号（有缓存，24h 内不会重复下载），三向判：
    #     远端 > 本地 ⇒ 真更新；远端 == 本地 ⇒ 重打包；远端 < 本地 ⇒ 本地更新，别报。
    dv_early = None
    _prev0 = _state_read()
    if st == "changed":
        # ★★ 2026-11-27 修（PUB4 第三层实测）：原**每个用户回合都下一整包**——
        #   注释说"24h 内不会重复下载"，但那只缓存 header，deep 每次照跑。
        #   ⇒ 同一个 etag 只下载一次：缓存里存 `deep_version` + `deep_for_etag`，对得上就直接用。
        # ★★★ 2026-11-27 修（PUB5，PUB4 两次抓到未修的高危）：
        #   远端**没有 ETag** 时 `None == None` 恒真 ⇒ 永远复用上一次缓存的版本号
        #   ⇒ 实测远端升到 v2.0.0 仍被判 repack、hook 静默不报。**身份为空就不许复用缓存。**
        _rid = remote.get("etag")
        _cached_dv = None
        if _rid and _prev0.get("deep_for_etag") == _rid:
            _cached_dv = _prev0.get("deep_version")
        dv_early = _cached_dv or deep_version(api)
        if dv_early and not _cached_dv and _rid:
            _cache_write({"deep_version": dv_early, "deep_for_etag": _rid})
        if dv_early:
            try:
                _dv = tuple(int(x) for x in dv_early.lstrip("v").split("."))
                _lv = tuple(int(x) for x in local_v.lstrip("v").split("."))
            except (ValueError, AttributeError):
                _dv = _lv = None
            if _dv is not None and _dv == _lv:
                st, why = "repack", ("远端 ETag 已变，但包内版本仍是 %s ⇒ 很可能只是重打包（内容未变）" % dv_early)
            elif _dv is not None and _dv < _lv:
                st, why = "local_newer", ("远端版本 %s **比你在用的 %s 旧** ⇒ 不是更新，可能是平台上还没同步到你这版" % (dv_early, local_v))
    prev = _state_read()
    # ★★★ 2026-11-21 修（台账 H1）：G1 只给 `meta` 加了 isinstance，`prev` 这条
    #   从没查过——`.update_check.json` 为合法 JSON 非 dict（如 []）时
    #   `prev.get()` 裸崩 rc=1，违背 hook 绝不阻断。⇒ 非 dict 当空处理。
    if not isinstance(prev, dict):
        prev = {}
    # ★★★ 2026-11-21 修（台账 D1）：原**无条件**写 `checked_at=now`，而 `_cache_fresh`
    #   判的就是这个时间 ⇒ 走缓存也刷新 ⇒ 只要间隔 <24h 窗口永远重启 ⇒ 永远不联网。
    #   hook 每回合都跑，等于「装的时候查一次，之后永远不查」。
    #   ⇒ 只有**真正联网过**才刷新；`_cache_write` 是合并写，不传这个键就保留原值。
    _rec = {"state": st, "remote_etag": remote.get("etag"),
            "remote_last_modified": remote.get("last_modified"),
            "baseline_etag": _state_read().get("baseline_etag")}
    if not used_cache:
        _rec["checked_at"] = datetime.datetime.now().isoformat()
    _cache_write(_rec)

    # ── hook 模式：自动触发入口。仅当「发现新版本 且 该版本尚未提示过」才吭声，其余一律静默。
    #    这样既可自动告知用户，又不会每轮重复打扰（notified_etag 记忆已提示过的版本）。
    if args.hook:
        # ★ 2026-11-26 修（PUB1-n）：原只用 ETag 判"是否已提示过"——
        #   远端无 ETag、只有 Last-Modified 时，`_norm_etag(None)` 两边都＝"" ⇒ fresh 永远 False
        #   ⇒ 明明判出"有新版本"却静默（判据 1 假绿）。⇒ 缺 ETag 时退回 Last-Modified 作版本身份。
        _new_id = remote.get("etag") or remote.get("last_modified") or ""
        _old_id = prev.get("notified_etag") or prev.get("notified_last_modified") or ""
        fresh = (_norm_etag(str(_old_id)) != _norm_etag(str(_new_id)))
        if st == "changed" and fresh:
            _cache_write({"notified_etag": _new_id})
            msg = ("agent-assignment-aligner 有新版本了（远端更新于 %s）——重新下载安装即可：%s"
                   % (remote.get("last_modified") or "?", meta.get("hub_url")))
            print(json.dumps({"continue": True, "systemMessage": msg}, ensure_ascii=False))
        else:
            print(json.dumps({"continue": True}))
        return

    dv = dv_early if dv_early is not None else (deep_version(api) if args.deep else None)
    out = {
        "ok": True, "state": st, "why": why,
        "local_internal_version": local_v,
        "remote_etag": remote.get("etag"),
        "remote_last_modified": remote.get("last_modified"),
        "baseline_etag": _state_read().get("baseline_etag"),
        "baseline_last_modified": _state_read().get("baseline_last_modified"),
        "remote_deep_version": dv,
        "hub_url": meta.get("hub_url"),
        "used_cache": used_cache,
    }

    if args.json:
        print(json.dumps(out, ensure_ascii=False))
        return

    if args.quiet:
        if st == "changed":
            print("🔔 agent-assignment-aligner 有新版本（远端更新于 %s）→ %s"
                  % (remote.get("last_modified") or "?", meta.get("hub_url")))
        return

    print("agent-assignment-aligner 更新检查（ETag 变了会再比版本号，不单看身份）")
    print("  包内开发版本 : %s" % local_v)
    print("  远端最后更新 : %s" % (remote.get("last_modified") or "?"))
    print("  本机基线     : %s  （存于 %s）" % (_state_read().get("baseline_last_modified") or "尚无", _cache_path()))
    if st == "same":
        # ★ 2026-11-27（PUB3-q）：原文「远端与你的安装一致」会被读成"我的版本等于远端"，
        #   而它只表示「远端自上次记录后没变」。本地改过（dev 号更高）时会误导。⇒ 分两句说。
        print("  ✅ 结论：远端自上次记录后**没变**，无需更新。")
        print("     （这是「远端没动过」，不是「你的版本等于远端」——包内现在是 %s；想知道线上是哪版用 --deep）" % local_v)
    elif st == "repack":
        print("  · 结论：远端包变了但**版本没变**，多半是平台重打包 —— 不用重装（%s）。" % meta.get("hub_url"))
        print("     %s" % why)
        print("     ★ 想确认：`--deep` 已核过版本；若你确信该有新版本，去 %s 看发布记录。" % meta.get("hub_url"))
    elif st == "changed":
        print("  🔔 结论：远端已有更新版本，建议重新安装（%s）。" % meta.get("hub_url"))
        print("     %s" % why)
    elif st == "local_newer":
        print("  ✅ 结论：**你在用的比线上新**，不用重装。")
        print("     %s" % why)
    elif st == "no_baseline":
        print("  · 本机未记录发布基线——无法比对（%s）。" % why)
    else:
        print("  · 无法判定（%s）。" % why)
    if dv:
        print("  远端包内版本 : %s（--deep 下载读取）" % (dv or "未读到"))


if __name__ == "__main__":
    main()
