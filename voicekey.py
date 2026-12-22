#!/usr/bin/env python3
"""CMCC voice remote -> clipboard dictation daemon (BlueZ GATT, Wayland)."""
import os, sys, time, threading, subprocess, tempfile
import dbus, dbus.service, dbus.mainloop.glib
from gi.repository import GLib

MAC_ARG = (sys.argv[1].upper()
           if len(sys.argv) > 1 and sys.argv[1].count(":") == 5 else "")
MAC = MAC_ARG
MODEL = sys.argv[2] if len(sys.argv) > 2 else "/mnt/e/opt/whisper/models/ggml-small.bin"
DECODE = os.path.expanduser("~/opt/voicekey/decode")
WHISPER = os.path.expanduser("~/opt/whisper.cpp/build/bin/whisper-cli")
WORK = os.path.expanduser("~/.local/share/voicekey")
WLCOPY = (os.path.expanduser("~/.local/bin/wl-copy")
          if os.path.exists(os.path.expanduser("~/.local/bin/wl-copy")) else "wl-copy")
os.makedirs(WORK, exist_ok=True)
CONF = os.path.expanduser("~/.config/voicekey/keymap.json")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import keyinject
import commands

DEFAULT_MAP = {
    "keyboard": {"0x52": 103, "0x51": 108, "0x50": 105, "0x4F": 106,
                 "0x28": 28, "0x29": 1},
    "consumer": {"0x41": 28, "0x224": 1, "0x223": 102, "0xf0": 139,
                 "0xe9": 115, "0xea": 114, "0xe2": 113, "0xcd": 164,
                 "0xb5": 163, "0xb6": 165, "0xb0": 207, "0xb1": 119,
                 "0xb7": 166},
    "repeat": [103, 105, 106, 108],
    "keyboard_combo": {},
    "keyboard_action": {"0x4b": "win_next", "0x4e": "win_prev"},
}


def load_keymap():
    import json
    os.makedirs(os.path.dirname(CONF), exist_ok=True)
    if not os.path.exists(CONF):
        with open(CONF, "w") as f:
            json.dump(DEFAULT_MAP, f, indent=2)
        return dict(DEFAULT_MAP)
    try:
        with open(CONF) as f:
            m = json.load(f)
    except Exception:
        return dict(DEFAULT_MAP)
    for k, v in DEFAULT_MAP.items():
        m.setdefault(k, v)
    m["keyboard"] = {int(k, 16): v for k, v in m["keyboard"].items() if v is not None}
    m["consumer"] = {int(k, 16): v for k, v in m["consumer"].items() if v is not None}
    m["repeat"] = list(m["repeat"])
    m["keyboard_combo"] = {int(k, 16): [int(x) for x in v]
                           for k, v in (m.get("keyboard_combo") or {}).items() if v}
    m["keyboard_action"] = {int(k, 16): v
                            for k, v in (m.get("keyboard_action") or {}).items() if v}
    return m


SV_WORKER = os.path.expanduser("~/opt/sherpa-onnx/bin/sv_worker")
SV_TOKENS = "/mnt/e/opt/sherpa-onnx/sense-voice/tokens.txt"
SV_MODEL = "/mnt/e/opt/sherpa-onnx/sense-voice/model.int8.onnx"
CFG = os.path.expanduser("~/.config/voicekey/config.json")


def load_cfg():
    import json
    try:
        with open(CFG) as f:
            return json.load(f)
    except Exception:
        return {}


_CFG = load_cfg()
if "asr" not in _CFG:
    _CFG["asr"] = "auto"
    try:
        os.makedirs(os.path.dirname(CFG), exist_ok=True)
        import json
        with open(CFG, "w") as f:
            json.dump(_CFG, f, indent=2)
    except Exception:
        pass
MAC = MAC_ARG or str(_CFG.get("mac", "")).upper()
AUTOPASTE = bool(_CFG.get("autopaste", True))
if _CFG.get("sv_worker"):
    SV_WORKER = _CFG["sv_worker"]
if _CFG.get("sv_tokens"):
    SV_TOKENS = _CFG["sv_tokens"]
if _CFG.get("sv_model"):
    SV_MODEL = _CFG["sv_model"]
if _CFG.get("decode"):
    DECODE = _CFG["decode"]
if _CFG.get("whisper"):
    WHISPER = _CFG["whisper"]
if _CFG.get("whisper_model"):
    MODEL = _CFG["whisper_model"]
ASR_BACKEND = _CFG.get("asr", "auto")
if ASR_BACKEND == "auto":
    ASR_BACKEND = "sherpa" if (os.path.exists(SV_WORKER) and os.path.exists(SV_MODEL)) else "whisper"

_sv = {"p": None}

# ---- active window tracking (KWin script -> our D-Bus service) ----
KWIN_JS = os.path.expanduser("~/.local/share/voicekey/kwin_active.js")
ACTIVE = {"cls": None, "pid": None}
try:
    sbus = dbus.SessionBus(mainloop=dbus.mainloop.glib.DBusGMainLoop())
except Exception:
    sbus = None


class _WKReport(dbus.service.Object):
    @dbus.service.method("org.tiger.VoiceKey", in_signature="sss", out_signature="")
    def ActiveWindow(self, cls, cap, pid):
        cls = str(cls)
        if cls != ACTIVE["cls"]:
            log("active window: %s" % cls)
        ACTIVE["cls"] = cls
        ACTIVE["pid"] = str(pid)


_wk = {"name": None, "obj": None, "tried": False}


def load_kwin_script():
    if _wk["obj"] is None:
        return
    try:
        iface = dbus.Interface(sbus.get_object("org.kde.KWin", "/Scripting"),
                               "org.kde.kwin.Scripting")
        for old in (KWIN_JS, "voicekey"):
            try:
                if iface.isScriptLoaded(old):
                    iface.unloadScript(old)
            except Exception:
                pass
        iface.loadScript(KWIN_JS)
        iface.start()
        log("kwin active-window script loaded")
    except Exception as e:
        log("kwin script load failed: %r" % e)


def init_active_window():
    if _wk["tried"]:
        return
    _wk["tried"] = True
    if sbus is None:
        log("no session bus; autopaste will use ctrl+v fallback")
        return
    try:
        _wk["name"] = dbus.service.BusName("org.tiger.VoiceKey", sbus)
        _wk["obj"] = _WKReport(sbus, "/wk")
    except Exception as e:
        log("active-window dbus service unavailable: %r" % e)
        return
    load_kwin_script()


def _sv_start():
    p = subprocess.Popen([SV_WORKER, SV_TOKENS, SV_MODEL, "4"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, bufsize=1)
    line = p.stderr.readline()
    if "READY" not in line:
        p.kill()
        raise RuntimeError("sherpa worker failed to start")
    _sv["p"] = p


def asr_sherpa(wav):
    import select
    p = _sv["p"]
    if p is None or p.poll() is not None:
        _sv_start()
        p = _sv["p"]
    p.stdin.write(wav + "\n")
    p.stdin.flush()
    r, _, _ = select.select([p.stdout], [], [], 30)
    if not r:
        raise TimeoutError("sherpa timeout")
    line = p.stdout.readline().strip()
    if line == "ERR":
        raise RuntimeError("wave read failed")
    return line


def asr_whisper(wav):
    r = subprocess.run([WHISPER, "-m", MODEL, "-f", wav, "-l", "zh",
                        "-t", "4", "-nt", "-np", "-bs", "1",
                        "--prompt", PROMPT],
                       capture_output=True, text=True)
    return " ".join(l.strip() for l in r.stdout.splitlines() if l.strip()).strip()


KEYMAP = load_keymap()
try:
    _kbkeys = set(range(1, 256))
    _kbkeys.update(KEYMAP["keyboard"].values())
    _kbkeys.update(KEYMAP["consumer"].values())
    KB = keyinject.UInputKeyboard(sorted(_kbkeys))
except Exception as e:
    KB = None
    print("uinput keyboard unavailable (%s) - buttons disabled" % e, flush=True)
PROMPT = ("语音指令：打开计算器，打开浏览器，打开终端，文件管理器，系统设置，"
          "截屏，音量调到百分之五十，音量加大，音量减小，静音，搜索，锁屏，"
          "播放暂停，下一首，上一首，复制，粘贴，撤销，关闭窗口，切换窗口。")
T0 = time.monotonic()

import fcntl
_lock = open("/tmp/voicekey.lock", "w")
try:
    fcntl.flock(_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    print("another voicekey instance is already running", flush=True)
    sys.exit(0)

REPORT = "00002A4D-0000-1000-8000-00805F9B34FB"
REPORT_REF = "00002908-0000-1000-8000-00805F9B34FB"
IV = [4, 16, 9, 8, 3, 11, 2, 6, 18, 7, 13, 17]

dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
bus = dbus.SystemBus()


def log(m):
    print("%8.2f %s" % (time.monotonic() - T0, m), flush=True)


def P(p):
    return dbus.Interface(bus.get_object("org.bluez", p),
                          "org.freedesktop.DBus.Properties")


def G(p):
    return dbus.Interface(bus.get_object("org.bluez", p),
                          "org.bluez.GattCharacteristic1")


om = dbus.Interface(bus.get_object("org.bluez", "/"),
                    "org.freedesktop.DBus.ObjectManager")


def find_dev():
    for p, i in om.GetManagedObjects().items():
        d = i.get("org.bluez.Device1")
        if not d:
            continue
        if MAC:
            if d.get("Address", "").upper() == MAC:
                return p
        else:
            name = (d.get("Name") or d.get("Alias") or "")
            if "CMCC" in name or "Voice_Remote" in name:
                return p
    return None


DP = find_dev()
if not DP:
    log("device not in BlueZ cache"); sys.exit(2)

S = {"ids": {}, "subs": {}, "fb": None, "active": False, "frames": [],
     "slots": {}, "last_seq": None, "gaps": 0, "down_at": 0.0, "finalizing": False,
     "kb_pressed": set(), "cs_pressed": 0, "reps": {}}


def dewhite(f48):
    w = [f48[i * 2] | (f48[i * 2 + 1] << 8) for i in range(20)]
    for g in range(4):
        a, b, c = IV[3 * g], IV[3 * g + 1], IV[3 * g + 2]
        oa, ob, oc = w[a], w[b], w[c]
        w[a], w[b], w[c] = oc, oa, ob
    w = [x ^ 0x0416 for x in w]
    out = bytearray(40)
    for i, x in enumerate(w):
        out[i * 2] = (x >> 8) & 0xFF
        out[i * 2 + 1] = x & 0xFF
    return bytes(out)


def discover():
    objs = om.GetManagedObjects()
    rid = {}
    descs = []
    for p, i in objs.items():
        d = i.get("org.bluez.GattDescriptor1")
        if d and p.startswith(DP + "/") and d.get("UUID", "").upper() == REPORT_REF:
            descs.append(p)
    for p in descs:
        try:
            v = bytes(dbus.Interface(bus.get_object("org.bluez", p),
                                     "org.bluez.GattDescriptor1").ReadValue({}))
            rid[p.rsplit("/", 1)[0]] = v[0]
        except dbus.exceptions.DBusException:
            pass
    chs = {}
    for p, i in objs.items():
        c = i.get("org.bluez.GattCharacteristic1")
        if (c and p.startswith(DP + "/")
                and c.get("UUID", "").upper() == REPORT and p in rid
                and "notify" in c.get("Flags", [])):
            chs[p] = rid[p]
    S["ids"] = chs
    S["fb"] = next((p for p, r in rid.items()
                    if r == 0xFB and "write" in objs[p]["org.bluez.GattCharacteristic1"].get("Flags", [])), None)
    log("reports: %s  FB=%s" % ({p.split('/')[-1]: hex(r) for p, r in chs.items()},
                                S["fb"].split("/")[-1] if S["fb"] else None))
    return rid


def subscribe():
    discover()
    for p, r in S["ids"].items():
        try:
            G(p).StartNotify()
            S["subs"][p] = r
        except dbus.exceptions.DBusException as e:
            log("subscribe %s fail %s" % (p.split("/")[-1], e.get_dbus_name()))
    log("subscribed %d reports" % len(S["subs"]))


def fb_write(val):
    if not S["fb"]:
        return
    try:
        G(S["fb"]).WriteValue(dbus.Array([val], signature="y"), {})
        log("mic %s" % ("OPEN" if val else "closed"))
    except dbus.exceptions.DBusException as e:
        log("mic write %d FAIL %s" % (val, e.get_dbus_name()))


def reset_capture():
    S["frames"] = []
    S["slots"] = {}
    S.setdefault("kb_pressed", set())
    S.setdefault("cs_pressed", 0)
    S.setdefault("reps", {})
    S["last_seq"] = None
    S["gaps"] = 0


def feed_fc(d):
    if len(d) < 20 or d[3] != 0 or d[2] > 2:
        return
    if d[0] == 0x82 and d[1] == 0x03:
        return
    seq = d[0] | (d[1] << 8)
    idx = d[2]
    if idx == 0:
        if S["last_seq"] is not None and ((seq - S["last_seq"]) & 0xFFFF) > 1:
            S["gaps"] += 1
        S["last_seq"] = seq
    slots = S["slots"]
    if seq not in slots:
        if len(slots) >= 8:
            del slots[min(slots)]
        slots[seq] = [None, None, None]
    slots[seq][idx] = bytes(d[4:20])
    if all(x is not None for x in slots[seq]):
        f48 = b"".join(slots.pop(seq))
        S["frames"].append(dewhite(f48))


MAX_AGE = 10.0
HALLUCINATION = ["请不吝", "点赞", "订阅", "转发", "打赏", "字幕", "谢谢观看",
                 "感谢观看", "下期再见", "明镜与点点"]


def notify(title, body, timeout=2000):
    try:
        subprocess.Popen(["notify-send", "-a", "语音遥控", "-t", str(timeout),
                          title, body], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def prune_work():
    try:
        files = [os.path.join(WORK, f) for f in os.listdir(WORK)
                 if f.endswith((".wav", ".raw"))]
        files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        now = time.time()
        for i, f in enumerate(files):
            if i >= 200 or now - os.path.getmtime(f) > 3 * 86400:
                os.unlink(f)
    except Exception:
        pass


def audio_level(wav):
    import wave
    import struct
    try:
        w = wave.open(wav)
        n = w.getnframes()
        d = w.readframes(n)
        w.close()
        if n <= 0 or not d:
            return 0, 0
        import array
        a = array.array("h")
        a.frombytes(d)
        rms = (sum(x * x for x in a) / len(a)) ** 0.5
        peak = max(abs(x) for x in a)
        return rms, peak
    except Exception:
        return 0, 0


TERMINALS = {"org.kde.konsole", "konsole", "Alacritty", "alacritty", "kitty",
             "org.gnome.Console", "org.gnome.Terminal", "gnome-terminal-server",
             "xterm", "org.wezfurlong.wezterm", "foot", "com.raggesilver.BlackBox"}
K_CTRL, K_SHIFT, K_V, K_INSERT = 29, 42, 47, 110


def set_clipboard(txt):
    if sbus is not None:
        try:
            k = dbus.Interface(sbus.get_object("org.kde.klipper", "/klipper"),
                               "org.kde.klipper.klipper")
            k.setClipboardContents(txt)
            return True
        except Exception as e:
            log("klipper set failed (%r), fallback wl-copy" % e)
    try:
        import tempfile
        errf = tempfile.TemporaryFile()
        r = subprocess.run([WLCOPY], input=txt.encode(),
                           stdout=subprocess.DEVNULL, stderr=errf)
        if r.returncode != 0:
            errf.seek(0)
            log("wl-copy failed rc=%d err=%r" % (r.returncode, errf.read()[:200]))
            errf.close()
            return False
        errf.close()
        return True
    except Exception as e:
        log("clipboard set failed: %r" % e)
        return False


def paste_focused(cls=None):
    if KB is None:
        return False
    if cls is None:
        cls = ACTIVE.get("cls") or ""
    try:
        if cls in ("xterm",):
            combo = [K_SHIFT, K_INSERT]
        elif cls in TERMINALS:
            combo = [K_CTRL, K_SHIFT, K_V]
        else:
            combo = [K_CTRL, K_V]
        time.sleep(0.15)
        for c in combo:
            KB.key_down(c)
            time.sleep(0.01)
        time.sleep(0.01)
        for c in reversed(combo):
            KB.key_up(c)
            time.sleep(0.005)
        log("autopaste %s -> class=%s" % ("+".join(map(str, combo)), cls or "?"))
        return True
    except Exception as e:
        log("autopaste failed: %r" % e)
        return False


def pipeline(frames, gaps, t_capture):
    n = len(frames)
    raw = b"".join(frames)
    stamp = "%s%03d" % (time.strftime("%H%M%S"), int(time.time() * 1000) % 1000)
    rp = os.path.join(WORK, "v%s.raw" % stamp)
    wp = os.path.join(WORK, "v%s.wav" % stamp)
    if time.monotonic() - t_capture > MAX_AGE:
        log("drop stale capture (age %.1fs)" % (time.monotonic() - t_capture))
        notify("语音已丢弃", "识别排队太久（>%.0fs）" % MAX_AGE)
        S["finalizing"] = False
        return
    with open(rp, "wb") as f:
        f.write(raw)
    subprocess.run([DECODE, rp, wp, "16000"], capture_output=True)
    t1 = time.monotonic()
    used = ASR_BACKEND
    try:
        if used == "sherpa":
            txt = asr_sherpa(wp)
        else:
            txt = asr_whisper(wp)
    except Exception as e:
        log("asr %s failed (%r), fallback whisper" % (used, e))
        used = "whisper"
        txt = asr_whisper(wp)
    dur = time.monotonic() - t1
    log("asr[%s] %.2fs audio -> %.2fs: %r" % (used, n * 0.02, dur, txt))

    rms, peak = audio_level(wp)
    import re as _re
    flat = _re.sub(r"[\s，。、,.!?！？：:；;\"'“”‘’（）()]+", "", txt)
    reason = None
    if time.monotonic() - t_capture > MAX_AGE:
        reason = "结果太旧"
    elif rms < 120 or peak < 800:
        reason = "声音太轻(静音)"
    elif not flat:
        reason = "无有效内容"
    elif n * 0.02 < 4 and any(h in txt for h in HALLUCINATION):
        reason = "疑似幻觉"
    elif gaps > max(3, n // 3):
        reason = "丢包严重(%d帧)" % gaps
    if reason:
        log("drop result: %s rms=%.0f peak=%d txt=%r" % (reason, rms, peak, txt))
        notify("语音未采用", reason, 1500)
        S["finalizing"] = False
        prune_work()
        return
    if txt:
        hit = commands.match(txt)
        if hit:
            entry, params = hit
            commands.run(entry, params, KB, log)
            kind = "CMD"
        else:
            cls = ACTIVE.get("cls") or ""
            ok = set_clipboard(txt)
            kind = "TXT"
            if AUTOPASTE and ok and paste_focused(cls):
                notify("已输入到当前窗口", txt[:60], 1500)
            else:
                notify("已复制到剪贴板", txt[:60], 1800)
        with open(os.path.join(WORK, "history.txt"), "a") as f:
            f.write("%s\t%s\t%s\n" % (time.strftime("%F %T"), kind, txt))
    prune_work()
    S["finalizing"] = False


from queue import Queue
_tasks = Queue()


def _worker():
    while True:
        frames, gaps, t_capture = _tasks.get()
        try:
            pipeline(frames, gaps, t_capture)
        except Exception as e:
            log("pipeline error: %r" % e)
            S["finalizing"] = False


threading.Thread(target=_worker, daemon=True).start()


def finalize():
    frames = S["frames"]
    gaps = S["gaps"]
    reset_capture()
    if len(frames) < 20:
        log("discard short capture (%d frames)" % len(frames))
        S["finalizing"] = False
        return
    log("capture done: %d frames (%.2fs) gaps=%d queue=%d"
        % (len(frames), len(frames) * 0.02, gaps, _tasks.qsize()))
    if _tasks.qsize() >= 2:
        log("asr backlog, dropping oldest")
        try:
            _tasks.get_nowait()
        except Exception:
            pass
    _tasks.put((frames, gaps, time.monotonic()))


def start_voice():
    if S["active"]:
        return
    reset_capture()
    S["active"] = True
    S["down_at"] = time.monotonic()
    log("voice key DOWN")
    fb_write(1)
    GLib.timeout_add_seconds(25, lambda: (stop_voice() if S["active"] else None, False)[1])


def stop_voice():
    if not S["active"]:
        return
    S["active"] = False
    log("voice key UP")
    fb_write(0)
    S["finalizing"] = True
    GLib.timeout_add(250, lambda: (finalize(), False)[1])


def start_repeat(code):
    def rep():
        if KB is None:
            return False
        if code not in KB.held:
            S["reps"].pop(code, None)
            return False
        KB.repeat(code)
        return True
    S["reps"][code] = GLib.timeout_add(50, rep)
    return False


def kb_press(code):
    if KB is None:
        return
    KB.key_down(code)
    if code in KEYMAP["repeat"] and code not in S["reps"]:
        GLib.timeout_add(400, lambda: start_repeat(code) if code in KB.held else False)


def kb_release(code):
    rid = S["reps"].pop(code, None)
    if rid is not None:
        GLib.source_remove(rid)
    if KB is not None:
        KB.key_up(code)


CYC = {"alt": False, "shift": False, "tid": None, "n": 0}
K_ALT, K_SHIFT, K_TAB = 56, 42, 15


def _cyc_release():
    if CYC["tid"] is not None:
        GLib.source_remove(CYC["tid"])
        CYC["tid"] = None
    if KB is None:
        return False
    if CYC["shift"] and CYC["alt"]:
        KB.key_up(K_SHIFT)
        CYC["shift"] = False
    if CYC["alt"]:
        KB.key_up(K_ALT)
        CYC["alt"] = False
    if CYC["n"]:
        log("window cycle finished after %d step(s)" % CYC["n"])
    CYC["n"] = 0
    return False


def _cyc_timer():
    CYC["tid"] = GLib.timeout_add(900, _cyc_release)
    return False


def window_cycle(forward=True):
    if KB is None:
        return
    if not CYC["alt"]:
        KB.key_down(K_ALT)
        CYC["alt"] = True
        CYC["n"] = 0
    if forward:
        if CYC["shift"]:
            KB.key_up(K_SHIFT)
            CYC["shift"] = False
    else:
        if not CYC["shift"]:
            KB.key_down(K_SHIFT)
            CYC["shift"] = True
    KB.key_down(K_TAB)
    KB.key_up(K_TAB)
    CYC["n"] += 1
    if CYC["tid"] is not None:
        GLib.source_remove(CYC["tid"])
    CYC["tid"] = GLib.timeout_add(900, _cyc_release)


def tap_combo(codes):
    if KB is None:
        return
    for c in codes:
        KB.key_down(c)
    for c in reversed(codes):
        KB.key_up(c)


def handle_kb_report(d):
    usages = {b for b in d[2:8] if b}
    cur = S["kb_pressed"]
    S["kb_pressed"] = usages
    for u in cur - usages:
        code = KEYMAP["keyboard"].get(u)
        if code is not None:
            kb_release(code)
    combos = KEYMAP.get("keyboard_combo") or {}
    actions = KEYMAP.get("keyboard_action") or {}
    for u in usages - cur:
        if u == 0x3E:
            continue
        act = actions.get(u)
        if act == "win_next":
            window_cycle(True)
            continue
        if act == "win_prev":
            window_cycle(False)
            continue
        if u in combos:
            tap_combo(combos[u])
            log("combo usage 0x%02X -> %s" % (u, combos[u]))
            continue
        code = KEYMAP["keyboard"].get(u)
        if code is not None:
            kb_press(code)
        else:
            log("unmapped keyboard usage 0x%02X" % u)


def handle_consumer_report(d):
    usage = d[0] | (d[1] << 8) if len(d) >= 2 else 0
    prev = S["cs_pressed"]
    S["cs_pressed"] = usage
    if prev == usage:
        return
    if prev:
        code = KEYMAP["consumer"].get(prev)
        if code is not None:
            kb_release(code)
    if usage:
        code = KEYMAP["consumer"].get(usage)
        if code is not None:
            kb_press(code)
        else:
            log("unmapped consumer usage 0x%04X" % usage)


def release_all_keys():
    if KB is None:
        return
    for code in list(KB.held):
        kb_release(code)
    S["kb_pressed"] = set()
    S["cs_pressed"] = 0


def on_props(iface, changed, invalidated, path=None):
    if iface == "org.bluez.Device1" and path == DP and "Connected" in changed:
        c = bool(changed["Connected"])
        log("Connected=%s" % c)
        if c:
            GLib.timeout_add(600, lambda: (subscribe(), False)[1])
        else:
            S["subs"] = {}
            release_all_keys()
            if S["active"]:
                S["active"] = False
                S["finalizing"] = True
                GLib.timeout_add(100, lambda: (finalize(), False)[1])
        return
    if iface != "org.bluez.GattCharacteristic1" or "Value" not in changed:
        return
    rid = S["subs"].get(path)
    if rid is None:
        return
    d = bytes(changed["Value"])
    if rid == 0xF8 and len(d) >= 3 and d[0] == 0x82 and d[1] == 0x03:
        if d[2] == 1:
            start_voice()
        elif d[2] == 0:
            stop_voice()
        return
    if rid == 0x01:
        handle_kb_report(d)
        return
    if rid == 0x03:
        handle_consumer_report(d)
        return
    if rid == 0xFC and (S["active"] or S["finalizing"]):
        feed_fc(d)


bus.add_signal_receiver(on_props, dbus_interface="org.freedesktop.DBus.Properties",
                        signal_name="PropertiesChanged", path_keyword="path")


def nudge():
    try:
        if not P(DP).Get("org.bluez.Device1", "Connected"):
            dbus.Interface(bus.get_object("org.bluez", DP),
                           "org.bluez.Device1").Connect()
    except Exception:
        pass
    return True


if P(DP).Get("org.bluez.Device1", "Connected"):
    subscribe()
else:
    log("waiting for remote (press a key)")
GLib.timeout_add_seconds(6, nudge)
init_active_window()
log("voicekey up. Hold the voice key, speak, release. Text goes to clipboard.")
GLib.MainLoop().run()
