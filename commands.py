"""Voice command router: match recognized text to actions.

Edit ~/.config/voicekey/commands.json to customize.
Entry fields:
  say      list of substrings (punctuation-insensitive)
  regex    Python regex; capture groups -> {0},{1}... in run
  run      shell command (sh -c)
  key      single linux keycode, tap via uinput
  combo    list of keycodes pressed in order, released in reverse
  reply    text for the desktop notification
"""
import json, os, re, subprocess, urllib.parse

CONF = os.path.expanduser("~/.config/voicekey/commands.json")

K = dict(ctrl=29, shift=42, alt=56, meta=125, f4=62, tab=15, enter=28,
         esc=1, delete=111, backspace=14, c=46, v=47, x=45, z=44, a=30,
         playpause=164, next=163, prev=165)

DEFAULT = [
    {"say": ["锁屏", "锁定屏幕", "锁平", "锁频"], "reply": "锁屏", "run": "loginctl lock-session"},
    {"say": ["截屏", "截图", "屏幕截图", "截平", "接屏", "接平", "截屛", "截频", "结屏", "接频", "接频"], "reply": "截屏",
     "run": 'mkdir -p "$HOME/Pictures"; spectacle -b -n -f '
            '-o "$HOME/Pictures/voice-$(date +%Y%m%d-%H%M%S).png"'},
    {"regex": r"(?:音量|声音|计量|音响|应量).*?(\d{1,3})", "reply": "音量 {0}%",
     "run": "wpctl set-volume @DEFAULT_AUDIO_SINK@ {0}%"},
    {"say": ["音量最大", "最大音量"], "reply": "音量 100%",
     "run": "wpctl set-volume @DEFAULT_AUDIO_SINK@ 100%"},
    {"say": ["音量加", "大点声", "大声点", "声音大", "提高音量", "音量调高"],
     "reply": "音量 +5%", "run": "wpctl set-volume @DEFAULT_AUDIO_SINK@ 5%+"},
    {"say": ["音量减", "小点声", "小声点", "声音小", "降低音量", "音量调低"],
     "reply": "音量 -5%", "run": "wpctl set-volume @DEFAULT_AUDIO_SINK@ 5%-"},
    {"say": ["静音", "取消静音"], "reply": "静音切换",
     "run": "wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle"},
    {"say": ["播放暂停", "暂停", "播放", "继续播放"], "reply": "播放/暂停",
     "key": K["playpause"]},
    {"say": ["下一首", "下一曲", "切歌"], "reply": "下一首", "key": K["next"]},
    {"say": ["上一首", "上一曲"], "reply": "上一首", "key": K["prev"]},
    {"say": ["关闭窗口", "关掉窗口", "关窗口"], "reply": "关闭窗口",
     "combo": [K["alt"], K["f4"]]},
    {"say": ["切换窗口", "下一个窗口"], "reply": "切换窗口",
     "combo": [K["alt"], K["tab"]]},
    {"say": ["复制", "赋制"], "reply": "复制", "combo": [K["ctrl"], K["c"]]},
    {"say": ["粘贴", "粘帖"], "reply": "粘贴", "combo": [K["ctrl"], K["v"]]},
    {"say": ["剪切"], "reply": "剪切", "combo": [K["ctrl"], K["x"]]},
    {"say": ["撤销"], "reply": "撤销", "combo": [K["ctrl"], K["z"]]},
    {"say": ["全选"], "reply": "全选", "combo": [K["ctrl"], K["a"]]},
    {"say": ["回车", "确认"], "reply": "回车", "key": K["enter"]},
    {"say": ["删除"], "reply": "删除", "key": K["delete"]},
    {"say": ["退格"], "reply": "退格", "key": K["backspace"]},
    {"regex": r"^(?:搜索|百度一下|查一下|收索|搜所)(.{1,30})", "reply": "搜索 {0}",
     "websearch": "{0}"},
]

_cache = {"mtime": 0, "cmds": None}


def _norm(s):
    return re.sub(r"[\s，。、,.!?！？：:；;\"'“”‘’（）()]+", "", s).lower()


_CN = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
       "六": 6, "七": 7, "八": 8, "九": 9}


def _cn2num(s):
    if not s:
        return None
    if s.isdigit():
        return int(s)
    try:
        if "百" in s:
            a, _, b = s.partition("百")
            h = _CN.get(a, 1) if a else 1
            rest = 0
            if b:
                rest = _cn2num(b.replace("零", "")) or 0
            return h * 100 + rest
        if "十" in s:
            a, _, b = s.partition("十")
            tens = _CN.get(a, 1) if a else 1
            ones = _CN.get(b, 0) if b else 0
            return tens * 10 + ones
        v = 0
        for ch in s:
            if ch in _CN:
                v = v * 10 + _CN[ch]
        return v
    except Exception:
        return None


def _cn_digits(text):
    def rep1(m):
        v = _cn2num(m.group(1))
        return str(v) if v is not None else m.group(0)
    def rep0(m):
        v = _cn2num(m.group(0))
        return str(v) if v is not None else m.group(0)
    text = re.sub(r"百分之([零一二两三四五六七八九十百]+)", rep1, text)
    return re.sub(r"[零一二两三四五六七八九十百]+", rep0, text)


APP_ALIAS = {"计算机": "计算器", "鸡蛋器": "计算器", "计数机": "计算器",
             "中端": "终端", "中断": "终端", "中短": "终端",
             "浏览起": "浏览器", "刘览器": "浏览器", "流览器": "浏览器",
             "文管": "文件管理器", "锁频": "锁屏",
             "沃克巴迪": "workbuddy", "沃尔巴迪": "workbuddy", "工作伙伴": "workbuddy",
             "workbody": "workbuddy", "werkbuddy": "workbuddy", "workbudyy": "workbuddy",
             "乌克巴黎": "workbuddy", "乌克巴迪": "workbuddy", "沃克巴黎": "workbuddy"}


def _find_desktop(term, exact_only=False):
    term = term.strip()
    term = APP_ALIAS.get(term, term)
    nt = _norm(term)
    if not nt:
        return None
    dirs = ["/usr/share/applications", os.path.expanduser("~/.local/share/applications")]
    best = None
    best_score = 0
    for d in dirs:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for fn in names:
            if not fn.endswith(".desktop"):
                continue
            p = os.path.join(d, fn)
            try:
                txt = open(p, encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            if re.search(r"^(NoDisplay|Hidden)=true", txt, re.M):
                continue
            fields = {"name": [], "generic": [], "keywords": [], "exec": []}
            for line in txt.splitlines():
                if line.startswith(("Name=", "Name[zh_CN]=")):
                    fields["name"].append(line.split("=", 1)[1])
                elif line.startswith(("GenericName=", "GenericName[zh_CN]=")):
                    fields["generic"].append(line.split("=", 1)[1])
                elif line.startswith("Keywords="):
                    fields["keywords"].append(line.split("=", 1)[1])
                elif line.startswith("Exec="):
                    fields["exec"].append(line.split("=", 1)[1])
            score = 0
            for v in fields["name"]:
                nv = _norm(v)
                if nv == nt:
                    score = max(score, 100)
                elif nt and nt in nv:
                    score = max(score, 80)
            for v in fields["generic"]:
                nv = _norm(v)
                if nv == nt:
                    score = max(score, 70)
                elif nt and nt in nv:
                    score = max(score, 60)
            if any(nt in _norm(v) for v in fields["keywords"]):
                score = max(score, 50)
            if any(nt in v.lower() for v in fields["exec"]):
                score = max(score, 40)
            if exact_only and score < 70:
                score = 0
            if score > best_score:
                best_score = score
                best = fn[:-len(".desktop")]
    if best_score == 0 and len(nt) >= 4:
        import difflib
        best_ratio = 0.0
        best_fn = None
        for d in dirs:
            try:
                names = os.listdir(d)
            except OSError:
                continue
            for fn in names:
                if not fn.endswith(".desktop"):
                    continue
                p = os.path.join(d, fn)
                try:
                    txt = open(p, encoding="utf-8", errors="ignore").read()
                except OSError:
                    continue
                if re.search(r"^(NoDisplay|Hidden)=true", txt, re.M):
                    continue
                cand = [fn[:-len(".desktop")].lower()]
                for line in txt.splitlines():
                    if line.startswith(("Name=", "Name[zh_CN]=", "Exec=")):
                        cand.append(_norm(line.split("=", 1)[1]) or line.split("=", 1)[1].lower())
                for v in cand:
                    if not v:
                        continue
                    r = difflib.SequenceMatcher(None, nt, v).ratio()
                    if r > best_ratio:
                        best_ratio = r
                        best_fn = fn[:-len(".desktop")]
        if best_ratio >= 0.8:
            best = best_fn
    return best


def _default_browser_cmd():
    return ('b=$(xdg-settings get default-web-browser 2>/dev/null); '
            'if [ -n "$b" ]; then exec gtk-launch "${b%%.desktop}"; fi; '
            'exec xdg-open https://www.bing.com')


def load():
    os.makedirs(os.path.dirname(CONF), exist_ok=True)
    if not os.path.exists(CONF):
        with open(CONF, "w", encoding="utf-8") as f:
            json.dump(DEFAULT, f, ensure_ascii=False, indent=2)
        _cache["cmds"] = DEFAULT
        return DEFAULT
    st = os.stat(CONF)
    if _cache["cmds"] is not None and st.st_mtime == _cache["mtime"]:
        return _cache["cmds"]
    try:
        with open(CONF, encoding="utf-8") as f:
            cmds = json.load(f)
    except Exception:
        cmds = DEFAULT
    _cache["cmds"] = cmds
    _cache["mtime"] = st.st_mtime
    return cmds


def match(text):
    cmds = load()
    n = _norm(text)
    best = None
    best_len = 0
    for e in cmds:
        for phrase in e.get("say", []):
            p = _norm(phrase)
            if p and p in n and len(p) > best_len:
                best, best_len = (e, []), len(p)
        rx = e.get("regex")
        if rx:
            m = re.search(rx, text) or re.search(rx, _cn_digits(text))
            if m:
                score = len(m.group(0))
                if score > best_len:
                    best, best_len = (e, [g.strip() if g else g for g in m.groups()]), score
    if best is None and 2 <= len(n) <= 10:
        import difflib
        cands = []
        for e in cmds:
            for phrase in e.get("say", []):
                p = _norm(phrase)
                if not p:
                    continue
                ratio = difflib.SequenceMatcher(None, n, p).ratio()
                if ratio >= 0.8:
                    cands.append((ratio, e, p))
        if cands:
            cands.sort(key=lambda x: -x[0])
            return cands[0][1], []
    if best is None:
        m = re.match(r"^打开(.{1,12})$", n)
        if m:
            app = m.group(1)
            if app in ("浏览器", "网页浏览器", "上网", "网页"):
                return {"reply": "打开默认浏览器", "run": _default_browser_cmd()}, []
            did = _find_desktop(app)
            if did:
                return {"reply": "打开 %s" % app, "run": "gtk-launch %s" % did}, []
    if best is None and 2 <= len(n) <= 12:
        if n in ("浏览器", "网页浏览器", "上网", "网页"):
            return {"reply": "打开默认浏览器", "run": _default_browser_cmd()}, []
        did = _find_desktop(n, exact_only=True)
        if did:
            return {"reply": "打开 %s" % n, "run": "gtk-launch %s" % did}, []
    return best


def run(entry, params, keyboard, log):
    reply = entry.get("reply", "")
    for i, p in enumerate(params):
        reply = reply.replace("{%d}" % i, p or "")
    if entry.get("run"):
        cmd = entry["run"]
        for i, p in enumerate(params):
            cmd = cmd.replace("{%d}" % i, p or "")
        subprocess.Popen(["sh", "-c", cmd], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    elif entry.get("websearch"):
        q = entry["websearch"]
        for i, p in enumerate(params):
            q = q.replace("{%d}" % i, p or "")
        url = "https://www.bing.com/search?q=" + urllib.parse.quote(q)
        subprocess.Popen(["xdg-open", url], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    elif entry.get("combo"):
        codes = entry["combo"]
        if keyboard is not None:
            for c in codes:
                keyboard.key_down(c)
            for c in reversed(codes):
                keyboard.key_up(c)
    elif entry.get("key") is not None:
        if keyboard is not None:
            keyboard.tap(entry["key"])
    else:
        return False
    try:
        subprocess.Popen(["notify-send", "-a", "语音遥控", "-t", "1500",
                          "语音指令", reply or "已执行"],
                         stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    log("command: %r -> %s" % (entry.get("reply", ""), reply))
    return True
