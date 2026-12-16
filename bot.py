import os, asyncio, json, base64, hashlib, subprocess, threading, time, urllib.request, urllib.parse, uuid, tempfile, io

import sys
import re as _re_em
OSS_DIR = "/tmp/oss"
HFR = "https://huggingface.co/"
OSS_VOICES = {
 "kareem": ("Kareem (رجل - أردني)", "p", "rhasspy/piper-voices/resolve/main/ar/ar_JO/kareem/medium/ar_JO-kareem-medium", "Kareem: Piper (Rhasspy)"),
 "clartts": ("clartts (رجل - فصحى، قارئ كتاب صوتي)", "p", "rhasspy/piper-voices/resolve/main/ar/ar_JO/clartts/medium/ar_JO-clartts-medium", "clartts: Piper (Rhasspy)، بيانات CLArTTS (CC BY 4.0)"),
 "emirati": ("Emirati female (امرأة - إماراتي)", "p", "vadimbelsky/arabic-emirati-female-piper/resolve/main/arabic-emirati-female-model", "Emirati female: vadimbelsky (MIT)"),
 "mms": ("MMS Arabic (من Meta - فصحى)", "m", "Xenova/mms-tts-ara/resolve/main", "MMS Arabic: Meta AI (CC BY-NC 4.0)، نسخة ONNX من Xenova"),
}
def _oss_get(url, dest):
    if os.path.exists(dest) and os.path.getsize(dest) > 1000: return dest
    os.makedirs(OSS_DIR, exist_ok=True)
    tmp = dest + ".part%d" % os.getpid()
    r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "futuretts/1.0"}), timeout=120)
    with open(tmp, "wb") as f:
        while True:
            b = r.read(1 << 20)
            if not b: break
            f.write(b)
    os.replace(tmp, dest); return dest
def _oss_child(voice, text):
    import wave, json as _j
    kind, base = OSS_VOICES[voice][1], OSS_VOICES[voice][2]
    out = io.BytesIO()
    if kind == "p":
        m = _oss_get(HFR + base + ".onnx", os.path.join(OSS_DIR, voice + ".onnx"))
        _oss_get(HFR + base + ".onnx.json", m + ".json")
        from piper import PiperVoice
        v = PiperVoice.load(m)
        with wave.open(out, "wb") as w: v.synthesize_wav(text, w)
    else:
        import numpy as np, onnxruntime as ort
        m = _oss_get(HFR + base + "/onnx/model.onnx", os.path.join(OSS_DIR, "mms.onnx"))
        vp = _oss_get(HFR + base + "/vocab.json", os.path.join(OSS_DIR, "mms_vocab.json"))
        V = _j.load(open(vp)); allowed = set("انكعإغذةسرطختجظيد–صثأىضحه ءآبوملشقزؤف_ئ")
        t = "".join(c for c in text.lower() if c in allowed).strip()
        ids = []
        for c in t: ids += [0, V[c]]
        if not ids: raise RuntimeError("no arabic text")
        ids.append(0)
        so = ort.SessionOptions(); so.intra_op_num_threads = 1
        sess = ort.InferenceSession(m, so, providers=["CPUExecutionProvider"])
        a = np.array([ids], dtype=np.int64)
        wav = sess.run(None, {"input_ids": a, "attention_mask": np.ones_like(a)})[0].reshape(-1)
        pcm = (np.clip(wav, -1, 1) * 32767).astype(np.int16)
        with wave.open(out, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm.tobytes())
    return out.getvalue()
if __name__ == "__main__" and len(sys.argv) > 2 and sys.argv[1] == "--oss":
    sys.stdout.buffer.write(_oss_child(sys.argv[2], sys.stdin.buffer.read().decode("utf-8"))); sys.stdout.flush(); os._exit(0)
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections import defaultdict, deque

TOKEN = os.environ["BOT_TOKEN"]
GKEYS = [k.strip() for k in os.environ.get("GEMINI_API_KEY", "").split(",") if k.strip()]
SECRET = os.environ.get("WEBHOOK_SECRET", "hook")
CHANNELS = [c.strip() for c in os.environ.get("REQUIRED_CHANNELS", "").split(",") if c.strip()]  # @name or -100id
CH_LINKS = [c.strip() for c in os.environ.get("CHANNEL_LINKS", "").split(",") if c.strip()]
BRAND = "تقنيات المستقبل"
MODELS = ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"]
API = f"https://api.telegram.org/bot{TOKEN}/"
MAXCH = 900
PER_MIN = 6

VOICES = {
 "Zephyr":"مشرق","Puck":"حماسي","Charon":"إخباري","Kore":"حازم","Fenrir":"متحمس","Leda":"شبابي",
 "Orus":"حازم","Aoede":"خفيف","Callirrhoe":"مريح","Autonoe":"مشرق","Enceladus":"هامس","Iapetus":"واضح",
 "Umbriel":"هادئ","Algieba":"ناعم","Despina":"ناعم","Erinome":"واضح","Algenib":"خشن","Rasalgethi":"إخباري",
 "Laomedeia":"حماسي","Achernar":"رقيق","Alnilam":"حازم","Schedar":"متزن","Gacrux":"ناضج","Pulcherrima":"مباشر",
 "Achird":"ودود","Zubenelgenubi":"عفوي","Vindemiatrix":"لطيف","Sadachbia":"نشيط","Sadaltager":"عالم","Sulafat":"دافئ"}
STYLES = {"normal":("عادي",""),"slow":("بطيء","speaking slowly"),"fast":("سريع","speaking quickly"),
 "news":("نشرة أخبار","like a professional news anchor"),"warm":("دافئ","warm and friendly"),
 "calm":("هادئ","calm and relaxed"),"happy":("مبسوط","cheerful and excited")}

state = {}  # uid -> {"voice","style"}
SF = "state.json"
SB_URL = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
SB_KEY = os.environ.get("SUPABASE_KEY") or ""
def sb_req(method, path, body=None, prefer=None):
    if not SB_URL or not SB_KEY: return None
    h = {"apikey": SB_KEY, "Content-Type": "application/json"}
    if not SB_KEY.startswith("sb_"): h["Authorization"] = "Bearer " + SB_KEY  # v108: new-style sb_ keys go in apikey only
    if prefer: h["Prefer"] = prefer
    r = urllib.request.Request(SB_URL + path, json.dumps(body).encode() if body is not None else None, h, method=method)
    return urllib.request.urlopen(r, timeout=20)
SB_LOADED = [False]  # v108: never write to the database unless the state was read from it first (a failed load must not overwrite it with an empty state)
def load_state():
    global state
    if SB_URL and SB_KEY:
        try:
            r = sb_req("GET", "/rest/v1/kv?k=eq.state&select=v")
            rows = json.loads(r.read().decode())
            SB_LOADED[0] = True
            if rows and rows[0].get("v"):
                state = json.loads(rows[0]["v"]); return
        except Exception: pass
    try: state = json.load(open(SF))
    except Exception: pass
load_state()
_save_lock = threading.Lock()
def save():
    try: json.dump(state, open(SF, "w"))
    except Exception: pass
    if SB_URL and SB_KEY and SB_LOADED[0]:
        try:
            with _save_lock:
                sb_req("POST", "/rest/v1/kv", {"k": "state", "v": json.dumps(state)}, prefer="resolution=merge-duplicates,return=minimal")
        except Exception: pass
def st(uid):
    return state.setdefault(str(uid), {"voice":"g:Kore","style":"normal"})
# ---- per-user API keys: encrypted at rest, bound to one user ----
def _sk():
    return hashlib.sha256((TOKEN + "|uk|v1").encode()).digest()
def _ks(b):
    k = _sk(); out = bytearray(); i = 0
    while len(out) < len(b):
        out += hashlib.sha256(k + i.to_bytes(4, "big")).digest(); i += 1
    return bytes(x ^ y for x, y in zip(b, out))
def enc(s):
    return base64.b64encode(_ks(s.encode())).decode()
def dec(s):
    try: return _ks(base64.b64decode(s)).decode()
    except Exception: return ""
MAXKEYS = 5
def ukey(uid, eng):
    v = (state.get(str(uid)) or {}).get("keys", {}).get(eng)
    if not v: return []
    if isinstance(v, str): v = [v]
    return [k for k in (dec(x) for x in v) if k]
def add_ukey(uid, eng, key):
    s = st(uid); ks = s.setdefault("keys", {})
    cur = ks.get(eng) or []
    if isinstance(cur, str): cur = [cur]
    if enc(key) in cur or key in ukey(uid, eng): return "dup"
    if len(cur) >= MAXKEYS: return "full"
    cur.append(enc(key)); ks[eng] = cur; save(); return "ok"
def set_ukey(uid, eng, key):
    s = st(uid); ks = s.setdefault("keys", {})
    if key: ks[eng] = [enc(key)]
    else: ks.pop(eng, None)
    save()
def mask(k):
    return (k[:4] + "\u2026" + k[-4:]) if len(k) > 12 else "\u2026" + k[-2:]
def check_key(eng, key):
    try:
        if eng == "g":
            r = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", headers={"x-goog-api-key": key, "User-Agent": "futuretts/1.0"})
        elif eng == "q":
            r = urllib.request.Request("https://api.groq.com/openai/v1/models", headers={"Authorization": "Bearer " + key, "User-Agent": "futuretts/1.0"})
        else:
            r = urllib.request.Request("https://api.elevenlabs.io/v1/user", headers={"xi-api-key": key, "User-Agent": "futuretts/1.0"})
        return urllib.request.urlopen(r, timeout=20).status == 200
    except Exception:
        return False
await_key = {}
def _kline(name, lst):
    return name + ": " + (("" + str(len(lst)) + " من " + str(MAXKEYS) + " (" + "، ".join(mask(k) for k in lst) + ")") if lst else "مش متسجل")
def keys_text(uid):
    return ("مفاتيحي\n\n"
      "لو عندك مفاتيح API خاصة بيك، ضيفها هنا (لحد 5 مفاتيح لكل محرك). البوت هيستخدمها بالتبادل، ولو واحد خلص أو وقف بيكمل بالتاني.\n"
      "المفاتيح بتتخزن مشفرة ولك انت بس، ومستخدمة بدون رصيد يومي من البوت.\n\n"
      + _kline("Gemini", ukey(uid, "g")) + "\n" + _kline("Groq", ukey(uid, "q")) + "\n" + _kline("ElevenLabs", ukey(uid, "x")) + "\n\n"
      "أصوات Gemini وGroq وElevenLabs بتشتغل بمفاتيحك انت بس. من غير مفتاح، البوت بيستخدم أصوات ViSCO-Ai وEdge. لمسح مفاتيح محرك، استخدم زر المسح تحت.")
def keys_kb(uid):
    def lab(n, e): return f"إضافة مفتاح {n} ({len(ukey(uid, e))}/{MAXKEYS})"
    rows = [[{"text": lab("Gemini", "g"), "callback_data": "kg"}], [{"text": lab("Groq", "q"), "callback_data": "kq"}], [{"text": lab("ElevenLabs", "x"), "callback_data": "kx"}]]
    if ukey(uid, "g"): rows.append([{"text": "مسح كل مفاتيح Gemini", "callback_data": "dg"}])
    if ukey(uid, "q"): rows.append([{"text": "مسح كل مفاتيح Groq", "callback_data": "dq"}])
    if ukey(uid, "x"): rows.append([{"text": "مسح كل مفاتيح ElevenLabs", "callback_data": "dx"}])
    return {"inline_keyboard": rows}

_EMOJI_RE = _re_em.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u2190-\u21FF\u2300-\u23FF\u25A0-\u25FF]+ ?")
def _noemoji(x):
    if isinstance(x, str): return _EMOJI_RE.sub("", x)
    if isinstance(x, list): return [_noemoji(i) for i in x]
    if isinstance(x, dict): return {k: (_noemoji(v) if k in ("text", "caption", "inline_keyboard", "keyboard", "reply_markup", "title", "description") or isinstance(v, (list, dict)) else v) for k, v in x.items()}
    return x
def tg(method, **p):
    p = _noemoji(p) if method not in ("setWebhook",) else p
    data = json.dumps(p).encode()
    r = urllib.request.Request(API+method, data, {"Content-Type":"application/json"})
    try:
        _r = json.load(urllib.request.urlopen(r, timeout=30))
        if method == "sendMessage" and _r.get("ok") and p.get("reply_markup") and p.get("chat_id"):
            try:
                p["__mid"] = (_r.get("result") or {}).get("message_id") or 0
                clean_track(p)
            except Exception: pass
        return _r
    except urllib.error.HTTPError as e:
        try: return json.load(e)
        except Exception: return {"ok":False}
    except Exception:
        return {"ok":False}

# ---- auto-clean of choice menus (results, user messages, keys and settings stay) ----
CLEAN_LOCK = threading.Lock()
CLEAN = {}
CLEAN_SKIP_PRE = ("dsv", "tsv", "tsr", "mu", "me")
CLEAN_SKIP_EQ = ("mk", "kd", "kg", "kq", "kx", "dg", "dq", "dx")
def clean_track(p):
    rm = p.get("reply_markup") or {}
    cbs = [str(b.get("callback_data", "")) for row in (rm.get("inline_keyboard") or []) for b in row]
    if not cbs: return
    if any(c.startswith(CLEAN_SKIP_PRE) or c in CLEAN_SKIP_EQ for c in cbs): return
    r_mid = (p.get("__mid") or 0)
    with CLEAN_LOCK:
        arr = CLEAN.setdefault(str(p["chat_id"]), [])
        arr.append([r_mid, time.time()])
        del arr[:-400]
    clean_save()
def clean_load():
    global CLEAN
    try: CLEAN = json.load(open(SF + ".clean"))
    except Exception: CLEAN = {}
    if SB_URL and SB_KEY:
        try:
            r = sb_req("GET", "/rest/v1/kv?k=eq.clean&select=v")
            j = json.load(r)
            if j: CLEAN = json.loads(j[0]["v"])
        except Exception: pass
def clean_save():
    try: json.dump(CLEAN, open(SF + ".clean", "w"))
    except Exception: pass
    if SB_URL and SB_KEY:
        try: sb_req("POST", "/rest/v1/kv", {"k": "clean", "v": json.dumps(CLEAN)}, prefer="resolution=merge-duplicates,return=minimal")
        except Exception: pass
CLEAN_AGE = int(os.environ.get("CLEAN_AGE_S", "3600") or 3600)
CLEAN_LAST = [0.0]
def clean_sweep():
    now = time.time()
    CLEAN_LAST[0] = now
    with CLEAN_LOCK:
        items = [(cid, mid) for cid, arr in CLEAN.items() for mid, ts in arr if now - ts >= CLEAN_AGE]
    for cid, mid in items:
        try:
            _r = tg("deleteMessage", chat_id=int(cid), message_id=mid)
            if not _r.get("ok"): print("CLEAN_DEL_FAIL", cid, mid, str(_r)[:120])
        except Exception: pass
        time.sleep(0.3)
    with CLEAN_LOCK:
        for cid in list(CLEAN.keys()):
            CLEAN[cid] = [[m, t] for m, t in CLEAN[cid] if now - t < CLEAN_AGE]
            if not CLEAN[cid]: CLEAN.pop(cid)
    clean_save()
def clean_tick():
    if time.time() - CLEAN_LAST[0] > CLEAN_AGE:
        threading.Thread(target=clean_sweep, daemon=True).start()
def clean_loop():
    while True:
        time.sleep(min(3600, CLEAN_AGE))
        try: clean_sweep()
        except Exception as e:
            print("CLEAN_ERR", str(e)[:200])

# ---- v139: stale temp-file sweep on its own timer, independent of Telegram updates ----
TMP_AGE_S = int(os.environ.get("TMP_AGE_S", "1800") or 1800)
TMP_SWEEP_S = int(os.environ.get("TMP_SWEEP_S", "300") or 300)
def tmp_sweep():
    """Remove temp-dir entries older than TMP_AGE_S. Recent entries are kept so in-flight jobs are never touched."""
    base = tempfile.gettempdir()
    now = time.time()
    n = 0; freed = 0
    try: names = os.listdir(base)
    except Exception: return 0, 0
    for name in names:
        p = os.path.join(base, name)
        try: st = os.lstat(p)
        except Exception: continue
        if now - st.st_mtime < TMP_AGE_S: continue
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                sz = 0
                for _r, _d, _fs in os.walk(p):
                    for _f in _fs:
                        try: sz += os.path.getsize(os.path.join(_r, _f))
                        except Exception: pass
                import shutil as _sht
                _sht.rmtree(p, True)
            else:
                sz = st.st_size
                os.remove(p)
            n += 1; freed += sz
        except Exception: continue
    return n, freed // 1048576
def tmp_loop():
    while True:
        time.sleep(TMP_SWEEP_S)
        try:
            n, mb = tmp_sweep()
            tm, tn = _tmp_mb()
            print("TMPSWEEP removed=%d freed=%dMB now=%dMB/%d age=%ds" % (n, mb, tm, tn, TMP_AGE_S), flush=True)
        except Exception as e:
            print("TMPSWEEP_ERR", str(e)[:200], flush=True)

_NH = threading.local()
def _NH_words():
    t = getattr(_NH, "text", "") or ""
    w = _re_em.sub(r"[^\w\s]", " ", t).split()[:5]
    return [x[:20] for x in w]

def tg_voice(chat_id, ogg, caption, reply_to, ext="ogg", ct="audio/ogg"):
    method, field = "sendVoice", "voice"
    try:
        _br = "64k" if len(ogg) > 3500000 else "96k"
        _p = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-vn", "-c:a", "libmp3lame", "-b:a", _br, "-ar", "44100", "-f", "mp3", "pipe:1"], input=ogg, capture_output=True, timeout=300, check=True)
        if len(_p.stdout) > 1000: ogg = _p.stdout; ext = "mp3"; ct = "audio/mpeg"; method, field = "sendAudio", "audio"
    except Exception:
        import traceback as _tb; _tb.print_exc()
    try:
        _hd = "/tmp/tts_hist"; os.makedirs(_hd, exist_ok=True)
        _fn = os.path.join(_hd, time.strftime("%H%M%S") + "_" + uuid.uuid4().hex[:6] + "." + str(ext))
        open(_fn, "wb").write(ogg)
        _all = sorted(f for f in os.listdir(_hd) if f.endswith((".mp3", ".ogg")))
        for _old in _all[:-8]:
            try: os.remove(os.path.join(_hd, _old))
            except Exception: pass
    except Exception:
        pass
    def _send(fname, title):
        b = uuid.uuid4().hex
        parts = []
        def f(n, v): parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n{v}\r\n'.encode())
        f("chat_id", chat_id); f("caption", _noemoji(caption)); f("reply_to_message_id", reply_to); f("allow_sending_without_reply","true")
        if method == "sendAudio": f("title", title); f("performer", BRAND)
        parts.append((f'--{b}\r\nContent-Disposition: form-data; name="{field}"; filename="{fname}"\r\nContent-Type: {ct}\r\n\r\n').encode()+ogg+b"\r\n")
        parts.append(f"--{b}--\r\n".encode())
        r = urllib.request.Request(API+method, b"".join(parts), {"Content-Type":f"multipart/form-data; boundary={b}"})
        try: return json.load(urllib.request.urlopen(r, timeout=180))
        except Exception as e: return {"ok":False,"err":str(e)}
    _w = _NH_words()
    if method == "sendAudio" and _w:
        _res = _send("%s_%s.%s" % ("_".join(_w), time.strftime("%m%d_%H%M"), ext), " ".join(_w)[:60])
        if _res.get("ok"): return _res
        print("TGVOICE named upload failed, retrying plain", str(_res)[:120])
    return _send("tts." + ext, BRAND)

import edge_tts
EDGE = {}
def load_edge():
    try:
        for v in asyncio.run(edge_tts.list_voices()):
            EDGE[v["ShortName"]] = v
    except Exception: pass
RATES = {"slow":"-25%","fast":"+30%"}
def edge_tts_run(text, voice, style):
    async def go():
        c = edge_tts.Communicate(text, voice, rate=RATES.get(style,"+0%"))
        b = b""
        async for ch in c.stream():
            if ch["type"] == "audio": b += ch["data"]
        return b
    b = b""
    for _ in range(3):
        try: b = asyncio.run(go())
        except Exception: b = b""
        if b: break
        time.sleep(1)
    if not b: raise RuntimeError("empty")
    return b, "audio/mpeg"
LANGNAMES = {"ar":"العربية","en":"English","fr":"Français","de":"Deutsch","es":"Español","tr":"Türkçe","it":"Italiano","ru":"Русский","fa":"فارسی","ur":"اردو","hi":"हिन्दी","pt":"Português","id":"Indonesia","zh":"中文","ja":"日本語","ko":"한국어"}
_ki = [0]
_MS_SHAPE = [0]
def _gbody(text, voice, style, speech, turns, shape):
    if turns:
        parts = []
        for lab, t, stl in turns:
            md = {"speaker": lab}
            if stl: md["style"] = stl
            parts.append({"text": t, "speech_metadata": md})
        sc = speech
        if shape == 1:
            sc = {"multiSpeakerVoiceConfig": {"speakerVoiceConfigs": [{"speaker": c["speaker"], "voiceConfig": {"voice": c["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"]}} for c in speech["multiSpeakerVoiceConfig"]["speakerVoiceConfigs"]]}}
    else:
        part = {"text": text}
        if style: part["speech_metadata"] = {"style": style}
        parts = [part]
        sc = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}
    return {"contents": [{"role": "user", "parts": parts}], "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": sc}}
def gemini_tts(text, voice, style, own=None, speech=None, turns=None):
    pool = own if (isinstance(own, list) and own) else [own] if (own and not isinstance(own, list)) else GKEYS
    last = None
    for model in MODELS:
        for _ in range(len(pool)):
            key = pool[_ki[0] % len(pool)]
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            shapes = [_MS_SHAPE[0], 1 - _MS_SHAPE[0]] if turns else [0]
            for sh in shapes:
                body = _gbody(text, voice, style, speech, turns, sh)
                r = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type":"application/json","x-goog-api-key":key})
                try:
                    j = json.load(urllib.request.urlopen(r, timeout=90))
                    for p in j["candidates"][0]["content"]["parts"]:
                        if "inlineData" in p:
                            if own and len(pool) > 1: _ki[0] += 1
                            if turns: _MS_SHAPE[0] = sh
                            return base64.b64decode(p["inlineData"]["data"]), p["inlineData"].get("mimeType","")
                    last = "no audio"; break
                except urllib.error.HTTPError as e:
                    try: _b = e.read().decode("utf-8","replace")[:300]
                    except Exception: _b = ""
                    last = f"{e.code}"
                    print("GEMINI_ERR", model, e.code, "shape", sh, _b.replace("\n"," "))
                    if e.code == 400 and turns and sh == shapes[0]: continue
                    _ki[0] += 1; break
                except Exception as e:
                    last = str(e); break
    raise RuntimeError(last)

def to_ogg(raw, mime):
    if raw[:4] == b"OggS": return raw
    if "mpeg" in mime: args = ["-f","mp3"]
    elif raw[:4] == b"RIFF": args = ["-f","wav"]
    else:
        rate = "24000"
        if "rate=" in mime: rate = mime.split("rate=")[1].split(";")[0]
        args = ["-f","s16le","-ar",rate,"-ac","1"]
    p = subprocess.run(["ffmpeg","-v","error","-i","pipe:0","-c:a","libopus","-b:a","48k","-f","ogg","pipe:1"][:2]+[] , input=raw, capture_output=True) if False else \
        subprocess.run(["ffmpeg","-v","error"]+args+["-i","pipe:0","-c:a","libopus","-b:a","48k","-ar","48000","-f","ogg","pipe:1"], input=raw, capture_output=True)
    if p.returncode: raise RuntimeError("ffmpeg")
    return p.stdout

def chunks(t, MAXCH=MAXCH):
    out, cur = [], ""
    for para in t.replace("\r","").split("\n"):
        while len(para) > MAXCH:
            cut = max(para.rfind(".",0,MAXCH), para.rfind("،",0,MAXCH), para.rfind(" ",0,MAXCH))
            cut = cut if cut > 100 else MAXCH
            out.append(para[:cut+1]); para = para[cut+1:]
        if len(cur)+len(para)+1 > MAXCH and cur: out.append(cur); cur = ""
        cur += (("\n" if cur else "")+para)
    if cur.strip(): out.append(cur)
    return [c for c in out if c.strip()]

def is_member(uid):
    for c in CHANNELS:
        r = tg("getChatMember", chat_id=c, user_id=uid)
        if not r.get("ok"): return None
        if r["result"]["status"] in ("left","kicked"): return False
    return True

def gate_msg(chat_id):
    rows = [[{"text":f"اشترك في قناة {i+1}" if len(CH_LINKS)>1 else "اشترك في القناة","url":l}] for i,l in enumerate(CH_LINKS)]
    rows.append([{"text":"تم الاشتراك، تحقق","callback_data":"chk"}])
    tg("sendMessage", chat_id=chat_id, text=f"أهلاً بك في بوت تحويل النص إلى صوت من {BRAND}.\nعشان تستخدم البوت لازم تشترك في القناة الأول، وبعدها اضغط زر التحقق.", reply_markup={"inline_keyboard":rows})

C_WA = "https://wa.me/201025750695"
C_TG = "https://t.me/+201025750695"
G_WA = "https://chat.whatsapp.com/Lc80q70aLPTGel7wv8G0dh?s=cl&p=a&iam=2"
G_TG = "https://t.me/euvsugxaj"
def contact_kb():
    return {"inline_keyboard":[
        [{"text":"تقنيات المستقبل تليجرام","url":G_TG}],
        [{"text":"تقنيات المستقبل واتساب","url":G_WA}],
        [{"text":"تواصل مع المطور","url":C_TG}],
    ]}
CONTACT_TEXT = "تواصل\n\nاختار من الأزرار:"
WELCOME_NAME = "Technology Future | Text to Speech & AI"
WELCOME_DESC = "بوت تحويل النص إلى كلام بأكتر من محرك صوت: Gemini وElevenLabs وGroq وMicrosoft Edge وViSCO-Ai وAether Voices، بلغات ولهجات كثيرة، مع اختيار طريقة الإلقاء وموسيقى ومؤثرات صوتية. وفي قسم الذكاء الاصطناعي: دردشة نصية وصوتية مع Gemini، توليد صور، توليد موسيقى بـ Lyria، وصف الصور والفيديو، تفريغ الكلام إلى نص، ترجمة الفيديو مع ملف SRT، وكتابة اسم على شهادة. والنتيجة بصيغة MP3."
_NAME_RE = _re_em.compile(r"^[A-Za-z\u0621-\u064A][A-Za-z\u0621-\u064A\u064B-\u0652' -]{0,29}$")
def welcome_text(m):
    n = ((m.get("from") or {}).get("first_name") or "").strip()
    n = n if _NAME_RE.match(n) else ""
    return "مرحبا بك" + ((" " + n) if n else "") + "، مرحبا بك في بوت " + WELCOME_NAME + "\n\n" + WELCOME_DESC
HELP = ("أهلاً بك في بوت Technology Future | Text to Speech & AI لتحويل النص إلى كلام\n\n"
 "ابعت أي نص بالعربي أو أي لغة، وهرجعه لك رسالة صوتية.\n\n"
 "/voice اختيار اللغة والصوت (أكتر من 340 صوت عربي وعالمي)\n"
 "/style اختيار طريقة الإلقاء\n"
 "/contact أو زر «تواصل» تحت: واتساب وتيليجرام ورقم الهاتف\n"
 "/keys أو زر «مفاتيحي» تحت: تحط مفتاحك الخاص لـ Gemini أو Groq أو ElevenLabs (اختياري، بيتخزن مشفر وبس ليك)\n"
 "/multi وضع الحوار: كل شخصية بصوت مختلف (اختياري)\n" 
 "/music موسيقى خلفية، و /effects مؤثرات مثل [باب] (اختياري)\n" 
 "/help المساعدة\n\n"
 "انضم لمجتمع تقنيات المستقبل:\n"
 "تيليجرام: https://t.me/euvsugxaj\n"
 "واتساب: https://chat.whatsapp.com/Lc80q70aLPTGel7wv8G0dh?s=cl&p=a&iam=2")

GEM_F = {"Achernar","Aoede","Autonoe","Callirrhoe","Despina","Erinome","Gacrux","Kore","Laomedeia","Leda","Pulcherrima","Sulafat","Vindemiatrix","Zephyr"}
def gwho(n): return "بنت" if n in GEM_F else "ولد"
VOXA_G = {"sarah":"بنت","adrian":"ولد","yiyi":"بنت","issam":"ولد","huda":"بنت","ads":"","amr":"ولد","ghla":"","egyptianm":"ولد","yemenm":"ولد"}
OSS_G = {"kareem":"ولد","clartts":"ولد","emirati":"بنت","mms":"غير محدد"}
def disp(vid):
    if vid.startswith("q:"):
        lg, vn = vid[2:].split("-", 1); return "Groq " + vn
    if vid.startswith("g:"): return "Gemini "+vid[2:]
    if vid.startswith("v:"):
        _v = vid[2:]; return "ViSCO-Ai " + _v + " (" + (VOXA_G.get(_v) or "غير محدد") + ")"
    if vid.startswith("i:"):
        _i = ICE_V.get(vid[2:]); return ("ICE-012 " + _i[1] + " (" + _i[3] + ")") if _i else vid
    if vid.startswith("r:"): return "OpenAI " + RLY_VOICES.get(vid[2:], vid[2:]) + " (" + RLY_G.get(vid[2:], "غير محدد") + ")"
    if vid.startswith("o:"):
        _o = vid[2:]; return OSS_VOICES[_o][0].split(" (")[0] + (" - Meta MMS (CC BY-NC 4.0)" if _o == "mms" else " - Aether Voices") + " (" + OSS_G.get(_o, "غير محدد") + ")"
    if vid.startswith("x:"): return "ElevenLabs " + ELEVEN_VOICES.get(vid[2:], "").split(" ")[0]
    v = EDGE.get(vid[2:]); return (v["ShortName"] if v else vid[2:])
ARC = {"EG":"مصر","SA":"السعودية","AE":"الإمارات","KW":"الكويت","QA":"قطر","BH":"البحرين","OM":"عمان","JO":"الأردن","LB":"لبنان","SY":"سوريا","IQ":"العراق","YE":"اليمن","LY":"ليبيا","TN":"تونس","DZ":"الجزائر","MA":"المغرب","PS":"فلسطين","SD":"السودان"}
def kb_rows(items, per=2):
    return [items[i:i+per] for i in range(0,len(items),per)]
def lang_codes():
    codes = sorted({k.split("-")[0] for k in EDGE})
    main = [c for c in LANGNAMES if c in codes]
    rest = [c for c in codes if c not in LANGNAMES]
    return main, rest
def lang_kb(page=0):
    main, rest = lang_codes()
    if page == 0:
        its=[{"text":LANGNAMES[c],"callback_data":"L:"+c} for c in main]
        if rest: its.append({"text":"لغات أخرى","callback_data":"lp:1"})
        return {"inline_keyboard":kb_rows(its)+[[{"text":"الدردشة مع الذكاء الاصطناعي","callback_data":"aie"}],[{"text":"قسم الذكاء الاصطناعي","callback_data":"ai"}],[{"text":"مفاتيحي (API keys)","callback_data":"mk"},{"text":"تواصل","callback_data":"ct"}]]}
    its=[{"text":c,"callback_data":"L:"+c} for c in rest]
    return {"inline_keyboard":kb_rows(its,3)+[[{"text":"رجوع للغات الأساسية","callback_data":"lp:0"}]]}
def edge_label(k,v):
    p=k.split("-"); name=p[2].replace("Neural","") if len(p)>2 else k
    who="رجل" if v["Gender"]=="Male" else "امرأة"
    if p[0]=="ar": return f"{name} - {ARC.get(p[1],p[1])} - {who}"
    return f"{name} ({p[1]}) - {who}"
def voice_kb(lang, uid=None):
    its=[{"text":"أصوات Gemini الطبيعية","callback_data":"G:"+lang}]
    its.append({"text":"Aether Voices (4 أصوات)","callback_data":"O:"+lang})
    if time.time() >= rbrk["until"]: its.append({"text":"OpenAI","callback_data":"R:"+lang})
    if lang == "ar" and ice_on(): its.append({"text":"ICE-012 (13 \u0644\u0647\u062c\u0629 \u0639\u0631\u0628\u064a\u0629)","callback_data":"I:ar"})
    if VOXA_KEY: its.append({"text":"ViSCO-Ai (10 أصوات)","callback_data":"V:"+lang})
    if lang in GROQ_VOICES: its.append({"text":"أصوات Groq" + (" (لهجة سعودية)" if lang=="ar" else ""),"callback_data":"Q:"+lang})
    if True: its.append({"text":"أصوات ElevenLabs (إنجليزي أساسًا)","callback_data":"X:"+lang})
    if any(k.startswith(lang+"-") for k in EDGE): its.append({"text":"أصوات Microsoft","callback_data":"M:"+lang})
    return {"inline_keyboard":kb_rows(its,1)+[[{"text":"رجوع لاختيار اللغة","callback_data":"lp:0"}]]}
def edge_kb(lang):
    its=[{"text":edge_label(k,v),"callback_data":"v:e:"+k} for k,v in EDGE.items() if k.startswith(lang+"-")]
    return {"inline_keyboard":kb_rows(its[:90],1)+[[{"text":"رجوع لأصوات اللغة","callback_data":"L:"+lang}]]}
def gem_kb(lang):
    its=[{"text":f"{n} - {VOICES[n]} ({gwho(n)})","callback_data":"v:g:"+n} for n in VOICES]
    return {"inline_keyboard":kb_rows(its,2)+[[{"text":"رجوع لأصوات اللغة","callback_data":"L:"+lang}]]}
def groq_kb(lang):
    its=[{"text":lab,"callback_data":f"v:q:{lang}-{k}"} for k,lab in GROQ_VOICES[lang][1].items()]
    return {"inline_keyboard":kb_rows(its,2)+[[{"text":"رجوع لأصوات اللغة","callback_data":"L:"+lang}]]}
def cur_lang(uid):
    s = st(uid); v = s.get("voice", "")
    if v.startswith("q:") or v.startswith("e:"):
        return v[2:].split("-")[0]
    return s.get("lang") or "ar"
def after_kb():
    return {"inline_keyboard":[[{"text":"تغيير الصوت","callback_data":"chv"},{"text":"تغيير اللغة","callback_data":"lp:0"}],
                               [{"text":"الدردشة مع الذكاء الاصطناعي","callback_data":"aie"}],[{"text":"قسم الذكاء الاصطناعي","callback_data":"ai"}],
                               [{"text":"مفاتيحي (API keys)","callback_data":"mk"},{"text":"تواصل","callback_data":"ct"}]]}
def show(q_or_chat, text, kb, q=None):
    if q:
        r = tg("editMessageText", chat_id=q["message"]["chat"]["id"], message_id=q["message"]["message_id"], text=text, reply_markup=kb)
        if r.get("ok"): return
    tg("sendMessage", chat_id=q_or_chat, text=text, reply_markup=kb)
LANG_PROMPT = "اختار اللغة اللي عايز تحول بيها النص لصوت:"
def style_kb():
    return {"inline_keyboard":[[{"text":v[0],"callback_data":"s:"+k}] for k,v in STYLES.items()]}

hist = defaultdict(deque)
def limited(uid):
    now = time.time(); d = hist[uid]
    while d and now-d[0] > 60: d.popleft()
    if len(d) >= PER_MIN: return True
    d.append(now); return False

MAXTOTAL = 15000
USER_Q = int(os.environ.get("GEMINI_USER_DAILY_CHARS", "3000"))      # Gemini chars per user per day (0 = unlimited)
GLOBAL_Q = int(os.environ.get("GEMINI_GLOBAL_DAILY_CHARS", "12000"))  # Gemini chars for all users per day (0 = unlimited)
GROQ_KEYS = [k.strip() for k in os.environ.get("GROQ_API_KEY", "").split(",") if k.strip()]
GROQ_USER_Q = int(os.environ.get("GROQ_USER_DAILY_CHARS", "600"))
GROQ_GLOBAL_Q = int(os.environ.get("GROQ_GLOBAL_DAILY_CHARS", "3000"))
GROQ_VOICES = {"ar": ("canopylabs/orpheus-arabic-saudi", {"abdullah":"عبدالله (رجل)","fahad":"فهد (رجل)","sultan":"سلطان (رجل)","lulwa":"لولوة (امرأة)","noura":"نورة (امرأة)","aisha":"عائشة (امرأة)"}),
               # English Orpheus needs the org admin to accept Groq's terms before the API accepts it.
               # Re-enable this line once that is done: the voices are ready.
               # "en": ("canopylabs/orpheus-v1-english", {"autumn":"Autumn (F)","diana":"Diana (F)","hannah":"Hannah (F)","austin":"Austin (M)","daniel":"Daniel (M)","troy":"Troy (M)"}),
               }
_gi = [0]
def groq_tts(text, lang, voice, own=None):
    model = GROQ_VOICES[lang][0]
    pool = own if (isinstance(own, list) and own) else [own] if (own and not isinstance(own, list)) else GROQ_KEYS
    last = None
    for _ in range(len(pool)):
        key = pool[_gi[0] % len(pool)]
        body = {"model": model, "input": text, "voice": voice, "response_format": "wav"}
        r = urllib.request.Request("https://api.groq.com/openai/v1/audio/speech", json.dumps(body).encode(),
                                   {"Content-Type": "application/json", "Authorization": "Bearer " + key, "User-Agent": "futuretts/1.0"})
        try:
            _o = urllib.request.urlopen(r, timeout=90).read()
            if own and len(pool) > 1: _gi[0] += 1
            return _o, "audio/wav"
        except urllib.error.HTTPError as e:
            try: last = str(e.code) + ":" + e.read().decode()[:160]
            except Exception: last = str(e.code)
            if e.code in (429, 403, 401): _gi[0] += 1
        except Exception as e:
            last = str(e)
    raise RuntimeError(last)
ELEVEN_KEYS = [k.strip() for k in os.environ.get("ELEVEN_API_KEY", "").split(",") if k.strip()]
ELEVEN_USER_Q = int(os.environ.get("ELEVEN_USER_DAILY_CHARS", "200"))
ELEVEN_GLOBAL_Q = int(os.environ.get("ELEVEN_GLOBAL_DAILY_CHARS", "330"))
ELEVEN_VOICES = {"CwhRBWXzGAHq8TQ4Fs17":"Roger (رجل)","JBFqnCBsd6RMkjVDRZzb":"George (رجل)","nPczCjzI2devNBz1zQrb":"Brian (رجل)","onwK4e9ZLuTAKqWW03F9":"Daniel (رجل)","cjVigY5qzO86Huf0OWal":"Eric (رجل)","pqHfZKP75CvOlQylNhV4":"Bill (رجل)","EXAVITQu4vr4xnSDxMaL":"Sarah (امرأة)","XrExE9yKIg1WjnnlVkGX":"Matilda (امرأة)","pFZP5JQG7iQjIQuC4Bku":"Lily (امرأة)","Xb7hH8MSUJpSbSDYk0k2":"Alice (امرأة)","cgSgspJ2msm6clMCkdW9":"Jessica (امرأة)","hpp4J3VqNfWAUOO0d1Us":"Bella (امرأة)",
 "FGY2WhTYpPnrIDTdsKH5":"Laura (امرأة)","IKne3meq5aSn9XLyUdCD":"Charlie (رجل)","N2lVS1w4EtoT3dr4eOWO":"Callum (رجل)","SAz9YHcvj6GT2YYXdXww":"River (محايد)","SOYHLrjzK2X1ezoPC6cr":"Harry (رجل)","TX3LPaxmHKxFdv7VOQHJ":"Liam (رجل)","bIHbv24MWmeRgasZH58o":"Will (رجل)","iP95p4xoKVk53GoZ742B":"Chris (رجل)","pNInz6obpgDQGcFmaJgB":"Adam (رجل)"}
_ei = [0]
eusage = {"day": "", "u": {}, "g": 0}
def eleven_tts(text, vid, own=None):
    pool = own if (isinstance(own, list) and own) else [own] if (own and not isinstance(own, list)) else ELEVEN_KEYS
    last = None
    for _ in range(len(pool)):
        key = pool[_ei[0] % len(pool)]
        body = {"text": text, "model_id": "eleven_multilingual_v2"}
        r = urllib.request.Request(f"https://api.elevenlabs.io/v1/text-to-speech/{vid}?output_format=mp3_44100_64", json.dumps(body).encode(),
                                   {"Content-Type": "application/json", "xi-api-key": key, "User-Agent": "futuretts/1.0"})
        try:
            _o = urllib.request.urlopen(r, timeout=90).read()
            if own and len(pool) > 1: _ei[0] += 1
            return _o, "audio/mpeg"
        except urllib.error.HTTPError as e:
            last = str(e.code)
            if e.code in (401, 402, 403, 429): _ei[0] += 1
        except Exception as e:
            last = str(e)
    raise RuntimeError(last)
def eleven_ok(uid, n):
    d = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 7200))
    if eusage["day"] != d: eusage.update(day=d, u={}, g=0)
    if not ELEVEN_KEYS: return "off"
    if ELEVEN_USER_Q and eusage["u"].get(uid, 0) + n > ELEVEN_USER_Q: return "user"
    if ELEVEN_GLOBAL_Q and eusage["g"] + n > ELEVEN_GLOBAL_Q*len(ELEVEN_KEYS): return "global"
    return None
def eleven_add(uid, n): eusage["u"][uid] = eusage["u"].get(uid, 0) + n; eusage["g"] += n
def eleven_kb(lang):
    its=[{"text":lab,"callback_data":"v:x:"+k} for k,lab in ELEVEN_VOICES.items()]
    return {"inline_keyboard":kb_rows(its,2)+[[{"text":"رجوع لأصوات اللغة","callback_data":"L:"+lang}]]}
gusage = {"day": "", "u": {}, "g": 0}

VOXA_URL = os.environ.get("VOXA_URL", "https://viscodev.x10.mx/live-speech/api.php")
VOXA_KEY = os.environ.get("VOXA_KEY", "")
VOXA_USER_Q = int(os.environ.get("VOXA_USER_DAILY_CHARS", "4000"))
VOXA_VOICES = {"sarah":"sarah (كل اللغات)","adrian":"adrian (كل اللغات)","yiyi":"yiyi","issam":"issam","huda":"huda","ads":"ads","amr":"amr","ghla":"ghla","egyptianm":"egyptianm (مصري)","yemenm":"yemenm (يمني)"}
vusage = {"day": "", "u": {}}

# ---- v133: owner-only batch TTS endpoint (ViSCO-Ai voices, one audio file per line) ----
BATCH_KEY_SHA = "0d1d5c121b0a5fde1c1c3d1374001d30b2e97f8f4dec5ed33572f569e6eced1f"
BATCH_DAILY = int(os.environ.get("BATCH_DAILY_CHARS", "80000"))
BATCH_DAILY_GEM = int(os.environ.get("BATCH_DAILY_GEM_CHARS", "60000"))
GEM_NAMES = {}
for _gn in ["Puck","Charon","Fenrir","Orus","Kore","Zephyr","Aoede","Leda","Callirrhoe","Autonoe","Despina","Erinome","Laomedeia","Achernar","Gacrux","Pulcherrima","Vindemiatrix","Sulafat","Algieba"]:
    GEM_NAMES[_gn.lower()] = _gn
def gem_tts_exact(text, voice):
    """v136: exactly the same request the owner's speak tool makes - model MODELS[0] only, plain text, no style"""
    last = None
    n = len(GKEYS)
    if not n: raise RuntimeError("no gemini key")
    for _ in range(n):
        key = GKEYS[_ki[0] % n]
        url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % MODELS[0]
        body = _gbody(text, voice, "", None, None, 0)
        r = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            j = json.load(urllib.request.urlopen(r, timeout=90))
            for p in j["candidates"][0]["content"]["parts"]:
                if "inlineData" in p:
                    return base64.b64decode(p["inlineData"]["data"]), p["inlineData"].get("mimeType", "")
            last = "no audio"; _ki[0] += 1
        except urllib.error.HTTPError as e:
            try: _b = e.read().decode("utf-8", "replace")[:160]
            except Exception: _b = ""
            print("GEM_BATCH_ERR", e.code, _b.replace("\n", " "), flush=True)
            last = "gemini %s" % e.code; _ki[0] += 1
        except Exception as e:
            last = "gemini " + type(e).__name__; _ki[0] += 1
    raise RuntimeError(last or "gemini failed")
def to_ogg_48k(raw, mime):
    """v136: same container/rate as the ViSCO clips (ogg/opus, 48 kHz, mono), 64k to match their bitrate"""
    if raw[:4] == b"OggS": return raw
    if "mpeg" in mime: args = ["-f", "mp3"]
    elif raw[:4] == b"RIFF": args = ["-f", "wav"]
    else:
        rate = "24000"
        if "rate=" in mime: rate = mime.split("rate=")[1].split(";")[0]
        args = ["-f", "s16le", "-ar", rate, "-ac", "1"]
    p = subprocess.run(["ffmpeg", "-v", "error"] + args + ["-i", "pipe:0", "-ac", "1", "-ar", "48000", "-c:a", "libopus", "-b:a", "64k", "-f", "ogg", "pipe:1"], input=raw, capture_output=True, timeout=120)
    if p.returncode: raise RuntimeError("ffmpeg")
    return p.stdout
busage = {"day": "", "chars": 0}
def _day_b():
    d = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 7200))
    if busage["day"] != d: busage.update(day=d, chars=0)

# ---- v134: memory watchdog, guards and trimming ----
_BOOT = time.time()
def _mem_mb():
    rss = 0; cg = 0
    try:
        for _ln in open("/proc/self/status"):
            if _ln.startswith("VmRSS:"): rss = int(_ln.split()[1]) // 1024; break
    except Exception: pass
    try: cg = int(open("/sys/fs/cgroup/memory.current").read().strip()) // 1048576
    except Exception:
        try: cg = int(open("/sys/fs/cgroup/memory/memory.usage_in_bytes").read().strip()) // 1048576
        except Exception: pass
    return rss, cg
def _mem_cap_mb():
    try: return int(open("/sys/fs/cgroup/memory.max").read().strip()) // 1048576
    except Exception: return 512
def _trim():
    try:
        import gc as _gc, ctypes as _ct
        _gc.collect()
        try: _ct.CDLL("libc.so.6").malloc_trim(0)
        except Exception: pass
    except Exception: pass
def _mem_heavy():
    """True when this process is already big enough that a long mix could push the container over its cap"""
    try:
        rss, cg = _mem_mb(); cap = _mem_cap_mb()
        return (rss > 300) or (cg > cap - 40)
    except Exception: return False
def _mem_busy(need_mb=150):
    try:
        rss, cg = _mem_mb(); cap = _mem_cap_mb()
        return (cg > (cap - need_mb)), rss, cg, cap
    except Exception: return False, 0, 0, 512
def _tmp_mb():
    tot = 0; n = 0
    try:
        for root, dirs, files in os.walk(tempfile.gettempdir()):
            for f in files:
                try: tot += os.path.getsize(os.path.join(root, f)); n += 1
                except Exception: pass
            if n > 4000: break
    except Exception: pass
    return tot // 1048576, n
def memwatch():
    i = 0
    while True:
        try:
            rss, cg = _mem_mb(); cap = _mem_cap_mb()
            users = len([k for k in state if not k.startswith("__")])
            if i % 12 == 0 or cg > cap * 0.7:
                tm, tn = _tmp_mb()
                print("MEMWATCH rss=%dMB cg=%dMB/%dMB thr=%d users=%d fxlog=%d tmp=%dMB/%d uptime=%dh" % (rss, cg, cap, threading.active_count(), users, len(FXLOG), tm, tn, int((time.time() - _BOOT) // 3600)), flush=True)
            if len(FXLOG) > 400: del FXLOG[:len(FXLOG) - 100]
            if cg > cap * 0.72: _trim()
        except Exception as e:
            print("MEMWATCH_ERR", str(e)[:120], flush=True)
        i += 1
        time.sleep(300)

OSS_USER_Q = int(os.environ.get("OSS_USER_DAILY_CHARS", "3000"))
ousage = {"day": "", "u": {}}
osem = threading.Semaphore(1)
def oss_ok(uid, n):
    d = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 7200))
    if ousage["day"] != d: ousage.update(day=d, u={})
    if OSS_USER_Q and ousage["u"].get(uid, 0) + n > OSS_USER_Q: return "user"
    return None
def oss_add(uid, n): ousage["u"][uid] = ousage["u"].get(uid, 0) + n
def oss_tts(text, voice):
    if not osem.acquire(timeout=45): raise RuntimeError("busy")
    try:
        p = subprocess.run([sys.executable, os.path.abspath(__file__), "--oss", voice], input=text.encode("utf-8"), capture_output=True, timeout=150)
        if p.returncode or p.stdout[:4] != b"RIFF": raise RuntimeError("oss failed")
        return p.stdout, "audio/wav"
    finally: osem.release()
def oss_kb(lang):
    its=[{"text":v[0] + ("" if ("رجل" in v[0] or "امرأة" in v[0]) else " (" + OSS_G.get(k, "غير محدد") + ")"),"callback_data":"v:o:"+k} for k,v in OSS_VOICES.items()]
    return {"inline_keyboard":kb_rows(its,1)+[[{"text":"رجوع لأصوات اللغة","callback_data":"L:"+lang}]]}
OSS_CREDITS = "المصادر:\n" + "\n".join("• "+v[3] for v in OSS_VOICES.values())

# ---- v109: experimental unofficial OpenAI-voice relay (gptrealtime2.ai). Remove this whole block + hooks if the relay dies. ----
RLY_URL = "https://gptrealtime2.ai/api/generate"
RLY_VOICES = {k: k.capitalize() for k in ("alloy","ash","ballad","coral","echo","fable","nova","onyx","sage","shimmer","verse","marin","cedar")}
RLY_G = {"alloy":"بنت","ash":"ولد","ballad":"ولد","coral":"بنت","echo":"ولد","fable":"ولد","nova":"بنت","onyx":"ولد","sage":"بنت","shimmer":"بنت","verse":"ولد","marin":"بنت","cedar":"ولد"}
RLY_USER_Q = int(os.environ.get("RLY_USER_DAILY_CHARS", "5000"))
RLY_GLOBAL_Q = int(os.environ.get("RLY_GLOBAL_DAILY_CHARS", "30000"))
rusage = {"day": "", "u": {}, "g": 0}
rsem = threading.Semaphore(2)
rbrk = {"fails": 0, "until": 0.0}
def _rnorm(t):
    t = _re.sub(r"[\u064B-\u0652\u0640]", "", t or "")
    t = _re.sub(r"[أإآٱ]", "ا", t).replace("ى", "ي").replace("ة", "ه")
    return _re.sub(r"[^\w]+", "", t.lower())
def rly_ok(uid, n):
    d = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 7200))
    if rusage["day"] != d: rusage.update(day=d, u={}, g=0)
    if time.time() < rbrk["until"]: return "off"
    if srv_pool_ok(uid): return None  # v125: owner has no daily limit on OpenAI voices
    if RLY_GLOBAL_Q and rusage["g"] + n > RLY_GLOBAL_Q: return "off"
    if RLY_USER_Q and rusage["u"].get(uid, 0) + n > RLY_USER_Q: return "user"
    return None
def rly_add(uid, n): rusage["u"][uid] = rusage["u"].get(uid, 0) + n; rusage["g"] += n
def rly_tts(text, voice):
    import difflib
    body = json.dumps({"prompt": "Read the following text aloud exactly, word for word, in its own language, adding nothing:\n" + text, "voice": voice, "format": "wav", "stream": False}).encode()
    if not rsem.acquire(timeout=20): raise RuntimeError("busy")
    try:
        r = urllib.request.Request(RLY_URL, body, {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
        j = json.loads(urllib.request.urlopen(r, timeout=15).read().decode("utf-8", "replace"))
        raw = base64.b64decode(j.get("audioBase64") or "")
        if raw[:4] != b"RIFF" or len(raw) < 4000: raise RuntimeError("rly empty")
        a, b = _rnorm(text), _rnorm(j.get("transcript"))
        if not b or difflib.SequenceMatcher(None, a, b).ratio() < 0.8: raise RuntimeError("rly transcript mismatch")
        rbrk["fails"] = 0
        return raw, "audio/wav"
    except Exception:
        rbrk["fails"] += 1
        if rbrk["fails"] >= 4: rbrk["until"] = time.time() + 600; rbrk["fails"] = 0
        raise
    finally: rsem.release()
def rly_kb(lang):
    its = [{"text": RLY_VOICES[k] + " (" + RLY_G[k] + ")", "callback_data": "v:r:" + k} for k in RLY_VOICES]
    return {"inline_keyboard": kb_rows(its, 2) + [[{"text": "رجوع لأصوات اللغة", "callback_data": "L:" + lang}]]}
RLY_NOTE = "أصوات OpenAI (13 صوت، بتشتغل بكل اللغات). لو الخدمة وقفت بحول تلقائي لصوت Edge المجاني. فيه حد يومي لكل مستخدم."

# ---- v111: experimental ICE-012 Arabic dialect voices (free routes: HF ZeroGPU with a free token, then a free Modal CPU endpoint). Remove this whole block + hooks if it dies. ----
ICE_URL = os.environ.get("ICE_URL", "https://templerunapp--ice-tts-ice-tts.us-east.modal.run")
ICE_KEY = os.environ.get("ICE_KEY", "")
ICE_HFTOK = os.environ.get("ICE_HF_TOKEN", "")
ICE_STEPS = int(os.environ.get("ICE_STEPS", "12"))
ICE_USER_Q = int(os.environ.get("ICE_USER_DAILY", "3"))
ICE_GLOBAL_Q = int(os.environ.get("ICE_GLOBAL_DAILY", "12"))
ICE_MAX = 250
ICE_DIAL = [("eg","egyptian lahgtna","\u0645\u0635\u0631\u064a"),("sa","saudi lahgtna","\u0633\u0639\u0648\u062f\u064a"),("ma","moroccan lahgtna","\u0645\u063a\u0631\u0628\u064a"),("bh","bahraini lahgtna","\u0628\u062d\u0631\u064a\u0646\u064a"),("sd","sudanese lahgtna","\u0633\u0648\u062f\u0627\u0646\u064a"),("iq","iraqi lahgtna","\u0639\u0631\u0627\u0642\u064a"),("lb","lebanese lahgtna","\u0644\u0628\u0646\u0627\u0646\u064a"),("sy","syrian lahgtna","\u0633\u0648\u0631\u064a"),("ly","libyan lahgtna","\u0644\u064a\u0628\u064a"),("ps","palestinian lahgtna","\u0641\u0644\u0633\u0637\u064a\u0646\u064a"),("tn","tunisian lahgtna","\u062a\u0648\u0646\u0633\u064a"),("dz","algerian lahgtna","\u062c\u0632\u0627\u0626\u0631\u064a"),("ye","yemeni lahgtna","\u064a\u0645\u0646\u064a")]
ICE_V = {}
for _c, _n, _a in ICE_DIAL:
    ICE_V[_c + "-f"] = (_n, _a, "female", "\u0628\u0646\u062a")
    ICE_V[_c + "-m"] = (_n, _a, "male", "\u0648\u0644\u062f")
iusage = {"day": "", "u": {}, "g": 0}
isem = threading.Semaphore(1)
ibrk = {"fails": 0, "until": 0.0}
ihf = {"until": 0.0}
def ice_on(): return bool(ICE_HFTOK or ICE_KEY) and time.time() >= ibrk["until"]
def ice_ok(uid, n):
    d = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 7200))
    if iusage["day"] != d: iusage.update(day=d, u={}, g=0)
    if not ice_on(): return "off"
    if ICE_GLOBAL_Q and iusage["g"] >= ICE_GLOBAL_Q: return "off"
    if ICE_USER_Q and iusage["u"].get(uid, 0) >= ICE_USER_Q: return "user"
    return None
def ice_add(uid): iusage["u"][uid] = iusage["u"].get(uid, 0) + 1; iusage["g"] += 1
def _ice_chk(raw, text):
    if raw[:4] != b"RIFF" or len(raw) < 8000: raise RuntimeError("ice empty")
    if (len(raw) - 44) / 48000.0 < 0.02 * len(text): raise RuntimeError("ice too short")
    return raw
def _ice_hf(text, lang, gender):
    base = "https://hugging-apps-ice-012-audio-tts.hf.space/gradio_api"
    h = {"Authorization": "Bearer " + ICE_HFTOK, "Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}
    body = json.dumps({"data": [text, lang, gender, "young adult", "none", False, "none", 1.0, None, "", 32, 2.0, 7, False]}).encode()
    eid = json.loads(urllib.request.urlopen(urllib.request.Request(base + "/call/synthesize", body, h), timeout=20).read())["event_id"]
    sse = urllib.request.urlopen(urllib.request.Request(base + "/call/synthesize/" + eid, headers=h), timeout=60).read().decode("utf-8", "replace")
    m = _re.search(r'"url": ?"([^"]+)"', sse)
    if not m:
        if "ZeroGPU" in sse or "quota" in sse.lower() or "limit" in sse.lower(): ihf["until"] = time.time() + 4 * 3600
        raise RuntimeError("hf none")
    return urllib.request.urlopen(urllib.request.Request(m.group(1), headers=h), timeout=30).read()
def _ice_modal(text, lang, gender):
    body = json.dumps({"key": ICE_KEY, "text": text, "language": lang, "gender": gender, "num_step": ICE_STEPS}).encode()
    r = urllib.request.Request(ICE_URL, body, {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(r, timeout=115).read()
def ice_tts(text, vkey):
    n, a, gen, ga = ICE_V[vkey]
    text = text.strip()
    if len(text) > ICE_MAX: raise RuntimeError("long")
    try:
        if ICE_HFTOK and time.time() >= ihf["until"]:
            try: return _ice_chk(_ice_hf(text, n, gen), text), "audio/wav"
            except Exception: pass
        if not ICE_KEY: raise RuntimeError("no backend")
        if not isem.acquire(timeout=60): raise RuntimeError("busy")
        try: raw = _ice_modal(text, n, gen)
        finally: isem.release()
        raw = _ice_chk(raw, text)
        ibrk["fails"] = 0
        return raw, "audio/wav"
    except Exception:
        ibrk["fails"] += 1
        if ibrk["fails"] >= 3: ibrk["until"] = time.time() + 900; ibrk["fails"] = 0
        raise
def ice_kb(lang):
    its = []
    for c, n, a in ICE_DIAL:
        its.append({"text": a + " (" + "\u0628\u0646\u062a" + ")", "callback_data": "v:i:" + c + "-f"})
        its.append({"text": a + " (" + "\u0648\u0644\u062f" + ")", "callback_data": "v:i:" + c + "-m"})
    return {"inline_keyboard": kb_rows(its, 2) + [[{"text": "\u0631\u062c\u0648\u0639 \u0644\u0623\u0635\u0648\u0627\u062a \u0627\u0644\u0644\u063a\u0629", "callback_data": "L:" + lang}]]}
ICE_NOTE = "ICE-012: \u0661\u0663 \u0644\u0647\u062c\u0629 \u0639\u0631\u0628\u064a\u0629 \u0628\u0635\u0648\u062a \u0648\u0644\u062f \u0648\u0628\u0646\u062a. \u062a\u062c\u0631\u064a\u0628\u064a\u0629 \u0648\u0628\u062a\u0634\u062a\u063a\u0644 \u0639\u0644\u0649 \u062e\u062f\u0645\u0627\u062a \u0645\u062c\u0627\u0646\u064a\u0629 \u0635\u063a\u064a\u0631\u0629: \u0627\u0644\u0646\u0635 \u062d\u062a\u0649 %d \u062d\u0631\u0641\u060c \u0648\u0627\u0644\u062a\u062d\u0648\u064a\u0644 \u0645\u0645\u0643\u0646 \u064a\u0627\u062e\u062f \u0645\u0646 \u062b\u0648\u0627\u0646\u064a \u0644\u062d\u062f \u062f\u0642\u064a\u0642\u0629 \u0648\u0646\u0635\u060c \u0648\u0641\u064a\u0647 \u062d\u062f \u064a\u0648\u0645\u064a %d \u0645\u0642\u0627\u0637\u0639 \u0644\u0643\u0644 \u0645\u0633\u062a\u062e\u062f\u0645. \u0644\u0648 \u0648\u0642\u0641\u062a \u0623\u0648 \u062e\u0644\u0635 \u0627\u0644\u062d\u062f \u0628\u062d\u0648\u0644 \u062a\u0644\u0642\u0627\u0626\u064a \u0644\u0635\u0648\u062a Edge \u0627\u0644\u0645\u062c\u0627\u0646\u064a." % (ICE_MAX, ICE_USER_Q)
vsem = threading.Semaphore(2)
FVOXA_N = max(1, int(os.environ.get("VOXA_CONCURRENCY", "4")))
fsem = threading.Semaphore(FVOXA_N)
def voxa_ok(uid, n):
    d = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 7200))
    if vusage["day"] != d: vusage.update(day=d, u={})
    if not VOXA_KEY: return "off"
    if VOXA_USER_Q and vusage["u"].get(uid, 0) + n > VOXA_USER_Q: return "user"
    return None
def voxa_add(uid, n): vusage["u"][uid] = vusage["u"].get(uid, 0) + n
def voxa_tts(text, voice, sem=None):
    q = VOXA_URL + "?" + urllib.parse.urlencode({"text": text, "voice": voice, "key": VOXA_KEY})
    last = None
    with (sem or vsem):
        for a in range(3):
            try:
                r = urllib.request.urlopen(urllib.request.Request(q, headers={"User-Agent": "futuretts/1.0"}), timeout=90).read().decode("utf-8", "replace")
                out = b""
                for line in r.splitlines():
                    if line.startswith("data:"):
                        try: j = json.loads(line[5:].strip())
                        except Exception: continue
                        if j.get("audio_base64"): out += base64.b64decode(j["audio_base64"])
                if len(out) > 500 and out[:4] == b"OggS":
                    # v76: a clip far shorter than its text means the host cut the speech off; retry instead of keeping the gap
                    try:
                        _tf = tempfile.mktemp(suffix=".ogg"); open(_tf, "wb").write(out)
                        _pr = subprocess.run(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",_tf], capture_output=True, timeout=20)
                        try: os.remove(_tf)
                        except Exception: pass
                        _du = float(_pr.stdout.decode().strip())
                    except Exception: _du = 99.0
                    if _du >= 0.055 * len(text) or a == 2: return out, "audio/ogg"
                    last = "short %.1fs for %d chars" % (_du, len(text))
                else: last = "empty"
            except Exception as e: last = str(e)
            time.sleep(1.5)
    raise RuntimeError(last)
def vox_kb(lang):
    its=[{"text":lab + " - " + (VOXA_G.get(k) or "غير محدد"),"callback_data":"v:v:"+k} for k,lab in VOXA_VOICES.items()]
    return {"inline_keyboard":kb_rows(its,2)+[[{"text":"رجوع لأصوات اللغة","callback_data":"L:"+lang}]]}
def groq_ok(uid, n):
    d = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 7200))
    if gusage["day"] != d: gusage.update(day=d, u={}, g=0)
    if not GROQ_KEYS: return "off"
    if GROQ_USER_Q and gusage["u"].get(uid, 0) + n > GROQ_USER_Q: return "user"
    if GROQ_GLOBAL_Q and gusage["g"] + n > GROQ_GLOBAL_Q*len(GROQ_KEYS): return "global"
    return None
def groq_add(uid, n): gusage["u"][uid] = gusage["u"].get(uid, 0) + n; gusage["g"] += n
usage = {"day": "", "u": {}, "g": 0}
def _day():
    d = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 7200))
    if usage["day"] != d: usage.update(day=d, u={}, g=0)
def srv_pool_ok(uid):
    return bool(OWNER_IDS) and str(uid) in OWNER_IDS
NOKEY_MSG = "أصوات Gemini بتشتغل بمفتاحك انت بس. ضيف مفتاح Gemini مجاني من /keys وهتشتغل عادي. دلوقتي هحول بصوت Edge المجاني."
def gem_ok(uid, n):
    _day()
    if not srv_pool_ok(uid): return "nokey"  # v106: the server Gemini keys serve the owner only; everyone else uses their own key
    if USER_Q and usage["u"].get(uid, 0) + n > USER_Q: return "user"
    if GLOBAL_Q and usage["g"] + n > GLOBAL_Q*len(GKEYS): return "global"
    return None
def gem_add(uid, n):
    _day(); usage["u"][uid] = usage["u"].get(uid, 0) + n; usage["g"] += n
def edge_fallback(s):
    l = s.get("lang") or "ar"
    if l == "ar": return "e:ar-EG-SalmaNeural"
    for k in EDGE:
        if k.startswith(l + "-"): return "e:" + k
    return "e:ar-EG-SalmaNeural"
OWNER_IDS = [x.strip() for x in os.environ.get("OWNER_IDS", "").split(",") if x.strip()]
def is_owner(uid):
    return (not OWNER_IDS) or (str(uid) in OWNER_IDS)
GSTAT_LOG = {"429": 0, "other": 0, "ok": 0}
def _gtest(k, model):
    body = {"contents":[{"parts":[{"text":"ok"}]}],"generationConfig":{"responseModalities":["AUDIO"],"speechConfig":{"voiceConfig":{"prebuiltVoiceConfig":{"voiceName":"Kore"}}}}}
    r = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % model, json.dumps(body).encode(), {"Content-Type":"application/json","x-goog-api-key":k})
    try:
        urllib.request.urlopen(r, timeout=30).read(); return "شغال (صوت اتولد)"
    except urllib.error.HTTPError as e:
        try: j = json.loads(e.read().decode("utf-8","replace")).get("error", {})
        except Exception: j = {}
        det = []
        for d in j.get("details", []):
            if d.get("retryDelay"): det.append("retry " + str(d["retryDelay"]))
            for v in d.get("violations", []): det.append(str(v.get("quotaId") or v.get("quotaMetric") or "")[:70])
        return "HTTP %s %s %s | %s" % (e.code, j.get("status",""), " ".join(det), (lambda m: m[m.find("Quota exceeded"):][:380] if "Quota exceeded" in m else m[:160])(str(j.get("message",""))).replace("\n"," "))
    except Exception as e: return "خطأ " + type(e).__name__ + " " + str(e)[:60]
def gstatus_text(uid=None):
    from concurrent.futures import ThreadPoolExecutor
    _own = ukey(uid, "g") if uid else []
    items = [("مفتاحك %d (%s)" % (n, mask(k)), k) for n, k in enumerate(_own, 1)]
    out = ["Gemini: %d مفتاح مشترك + %d مفتاح خاص بيك" % (len(GKEYS), len(_own)), "حروف اليوم: %s | مستخدمين نشطين: %s" % (gusage.get("g"), len(gusage.get("u", {})))]
    jobs = [(lab, k, m) for lab, k in items for m in MODELS] + [("مشترك %d" % n, k, MODELS[0]) for n, k in enumerate(GKEYS[:3], 1)]
    with ThreadPoolExecutor(8) as ex: res = list(ex.map(lambda j: _gtest(j[1], j[2]), jobs))
    for (lab, k, m), r in zip(jobs, res): out.append("%s [%s]: %s" % (lab, m, r))
    return "\n".join(out)
def _gproj(k):
    try:
        r = urllib.request.Request("https://youtube.googleapis.com/youtube/v3/videoCategories?part=snippet&regionCode=US&key=" + k, headers={"User-Agent":"futuretts/1.0"})
        urllib.request.urlopen(r, timeout=25).read(); return "مفتوح (مفيش رقم)"
    except urllib.error.HTTPError as e:
        b = e.read().decode("utf-8","replace")
        m = _re.search(r"project[ =:/]+(\d{6,15})", b)
        return ("project " + m.group(1)) if m else "HTTP %s بدون رقم مشروع: %s" % (e.code, _re.sub(r"\s+", " ", b)[:120])
    except Exception as e: return "خطأ " + type(e).__name__
def gproj_text(uid):
    from concurrent.futures import ThreadPoolExecutor
    own = ukey(uid, "g")
    items = [("مفتاحك %d (%s)" % (n, mask(k)), k) for n, k in enumerate(own, 1)] + [("مشترك %d (%s)" % (n, mask(k)), k) for n, k in enumerate(GKEYS, 1)]
    with ThreadPoolExecutor(8) as ex: res = list(ex.map(lambda it: _gproj(it[1]), items))
    groups = {}
    for (lab, k), r in zip(items, res): groups.setdefault(r, []).append(lab)
    out = ["%s: %s" % (r, "، ".join(v)) for r, v in groups.items()]
    return "\n".join(out)
def _cairo_day():
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() + 7200))
def note_active(uid):
    try:
        a = state.get("__act")
        d = _cairo_day()
        if not isinstance(a, dict) or a.get("day") != d:
            a = {"day": d, "u": []}; state["__act"] = a
        u = str(uid)
        if u not in a["u"]:
            a["u"].append(u); save()
    except Exception: pass
def active_today():
    a = state.get("__act")
    return len(a["u"]) if isinstance(a, dict) and a.get("day") == _cairo_day() else 0
def stats_text():
    uids = [k for k in state.keys() if not k.startswith("__")]
    def _has(k, e): return bool(((state.get(k) or {}).get("keys") or {}).get(e))
    g = sum(1 for k in uids if _has(k, "g")); q = sum(1 for k in uids if _has(k, "q")); x = sum(1 for k in uids if _has(k, "x"))
    any_own = sum(1 for k in uids if (state.get(k) or {}).get("keys"))
    return ("إحصائيات البوت (ليك انت بس)\n\n"
      f"\u2022 المستخدمين المسجلين: {len(uids)}\n"
      f"\u2022 النشطين النهارده (بيتحسبوا من أول تشغيل النسخة دي): {active_today()}\n"
      f"\u2022 عندهم مفاتيح خاصة: {any_own} (Gemini {g}، Groq {q}، ElevenLabs {x})\n"
      f"\u2022 حروف Gemini النهارده من مفاتيح السيرفر: {usage['g']}\n"
      f"\u2022 مفاتيح Gemini على السيرفر (للمالك بس): {len(set(GKEYS))}\n\n"
      + ("البيانات محفوظة بشكل دائم في قاعدة البيانات، ومش بتتمسح مع تحديث البوت." if (SB_URL and SB_KEY) else "تنبيه: التخزين الدائم مش متظبط، والعدد ده من آخر تشغيل بس."))
def quota_text(uid):
    _day(); left = max(0, USER_Q - usage["u"].get(uid, 0)) if USER_Q else None
    return "أصوات Gemini وGroq وElevenLabs بتشتغل بمفاتيحك الخاصة (من /keys) ومن غير رصيد يومي من البوت.\nمن غير مفتاح، البوت بيستخدم أصوات ViSCO-Ai وEdge، وEdge مفتوحة بدون حد."
def merge_ogg(parts):
    if len(parts) == 1: return parts[0]
    d = tempfile.mkdtemp(); names = []
    for k, b in enumerate(parts):
        p = os.path.join(d, f"{k}.ogg"); open(p, "wb").write(b); names.append(p)
    lst = os.path.join(d, "l.txt"); open(lst, "w").write("".join(f"file '{n}'\n" for n in names))
    out = os.path.join(d, "o.ogg")
    r = subprocess.run(["ffmpeg","-v","error","-f","concat","-safe","0","-i",lst,"-c","copy",out], capture_output=True)
    if r.returncode: raise RuntimeError("merge")
    return open(out, "rb").read()

GFEM = {"Kore","Zephyr","Aoede","Leda","Callirrhoe","Autonoe","Despina","Erinome","Laomedeia","Achernar","Gacrux","Pulcherrima","Vindemiatrix","Sulafat","Algieba"}
def vox_fb(c, vid, fem=None):
    """ViSCO-Ai fallback voice with the same gender; raises if unavailable"""
    if not VOXA_KEY: raise RuntimeError("novox")
    if fem is None:
        n = vid.split(":",1)[-1]
        fem = n in GFEM or any(x in n.lower() for x in ("lulwa","noura","aisha","sarah","huda","emirati","mms")) or vid in (POOLS.get(vid[:1], ([],[]))[1])
    if is_latin(c): v = "sarah" if fem else "adrian"
    else: v = "huda" if fem else "egyptianm"
    return voxa_tts(c, v)
def one_chunk(c, vid, style, allow_fb, own=None):
    gstyle = STYLES[style][1]
    if vid.startswith("e:"):
        try: return edge_tts_run(c, vid[2:], style)
        except Exception:
            if not allow_fb or not own: raise
            return gemini_tts(c, "Kore", gstyle, own)
    for attempt in range(3):
        try: return gemini_tts(c, vid[2:], gstyle, own)
        except Exception:
            time.sleep(8 if attempt < 2 else 0)
    if not allow_fb: raise RuntimeError("gemini")
    try: return vox_fb(c, vid)
    except Exception: pass
    return edge_tts_run(c, "ar-EG-SalmaNeural", style)

import re as _re
try:
    from pypdf import PdfReader as _PdfReader
except Exception:
    _PdfReader = None
FEM = set("سارة ساره سارا مريم منى منة نور نورا هدى هبة هبه فاطمة فاطمه عائشة عايشة ليلى سلمى سلمي نادية رنا دينا ياسمين ملك أمل امل شيماء شروق رحاب نهى آية اية بنت ست الأم الام الجدة جدتي ماما امي أمي البنت sarah sara mary maria mona noor nour layla leila salma lina emma anna girl woman mom mother she".split())
MAL = set("ولد الولد الراوي الأب الاب بابا ابي أبي الجد boy man dad father narrator".split())
MV = ["ar-EG-ShakirNeural","ar-SA-HamedNeural","ar-AE-HamdanNeural","ar-JO-TaimNeural"]
FV = ["ar-EG-SalmaNeural","ar-SA-ZariyahNeural","ar-AE-FatimaNeural","ar-JO-SanaNeural"]
MVE = ["en-US-GuyNeural","en-GB-RyanNeural"]; FVE = ["en-US-JennyNeural","en-GB-SoniaNeural"]
SPK = _re.compile(r"^\s*[-\u2022*]?\s*([^:\uff1a\n]{1,25}?)\s*[:\uff1a]\s*(.+)$")
SPK_MID = _re.compile(r"(?<=\s)([-\u2022*]?[^\s:\uff1a]{1,25}(?:\s*\[[^\]\n]{1,20}\]){0,2})\s*[:\uff1a](?=\s|$|[^\d/\\])")  # v132: one-word speaker boundary mid-line; colon not before digit/slash (keeps 5:30 and https: out)
def _spk_name(raw):
    nm = FXTAG.sub("", raw).strip()
    if not nm or len(nm.split()) > 3: return None
    if not any(ch.isalpha() for ch in nm): return None
    return nm
def _spk_pre(raw):
    return ("".join(f"[{x}]" for x in FXTAG.findall(raw)) + " ") if FXTAG.findall(raw) else ""
def _split_speakers(ln):
    """v132: one line can hold several characters; each name: segment gets its own voice, in order"""
    first = None; rest = ln; off = 0
    mm = SPK.match(ln)
    if mm:
        nm = _spk_name(mm.group(1))
        if nm is not None:
            first = (nm, _spk_pre(mm.group(1))); rest = mm.group(2); off = mm.start(2)
    ms = []
    for m in SPK_MID.finditer(rest):
        nm = _spk_name(m.group(1))
        if nm is not None: ms.append((off + m.start(), off + m.end(), nm, m.group(1)))
    if first is None and not ms: return [(None, ln.strip())]
    segs = []
    if first is None and ln[:ms[0][0]].strip(): segs.append((None, ln[:ms[0][0]].strip()))
    for i, (st, en, nm, raw) in enumerate(ms):
        nxt = ms[i+1][0] if i + 1 < len(ms) else len(ln)
        if first is not None:
            tx0 = (first[1] + ln[off:st].strip()).strip()
            if tx0: segs.append((first[0], tx0))
            first = None
        tx = (_spk_pre(raw) + ln[en:nxt].strip()).strip()
        if tx: segs.append((nm, tx))
    if first is not None:
        tx0 = (first[1] + rest.strip()).strip()
        if tx0: segs.append((first[0], tx0))
    return segs or [(None, ln.strip())]
def parse_multi(text):
    out = []
    for ln in text.replace("\r","").split("\n"):
        if not ln.strip(): continue
        for nm, tx in _split_speakers(ln):
            if nm is None:
                if out: out[-1] = (out[-1][0], out[-1][1] + " " + tx)
                else: out.append(("الراوي", tx))
            else:
                out.append((nm, tx))
    return out
def is_fem(name):
    n = name.strip().lower().strip("()")
    if n in FEM: return True
    if n in MAL: return False
    return n.endswith(("ة","a","ه")) and n not in ("بابا","عبده")
def is_latin(t):
    a = sum(1 for ch in t if ch.isalpha()); l = sum(1 for ch in t if ch.isascii() and ch.isalpha())
    return a > 0 and l / a > 0.6
MUSIC = {"energetic": ["حماسي", "https://opengameart.org/sites/default/files/megasong_0.mp3", "https://opengameart.org/content/megasong", "Megasong", "emmama"], "calm": ["هادي", "https://opengameart.org/sites/default/files/007_Synthwave_421k.mp3", "https://opengameart.org/content/calm-relax-1-synthwave-421k", "Calm Relax 1 (Synthwave 421k)", "cynicmusic"], "sad": ["حزين", "https://opengameart.org/sites/default/files/Snowfall%20%28Looped%20ver.%29_0.ogg", "https://opengameart.org/content/snowfall", "Snowfall", "kistol"], "epic": ["ملحمي", "https://opengameart.org/sites/default/files/Juhani%20Junkala%20-%20Epic%20Boss%20Battle%20%5BSeamlessly%20Looping%5D.wav", "https://opengameart.org/content/boss-battle-music", "Boss Battle Music", "subspaceaudio"], "battle": ["قتالي", "https://opengameart.org/sites/default/files/CleytonRX%20-%20Battle%20RPG%20Theme_1.mp3", "https://opengameart.org/content/boss-battle-theme", "Boss Battle Theme", "cleytonkauffman"], "suspense": ["تشويق وغموض", "https://opengameart.org/sites/default/files/Night%20of%20the%20Streets_0.mp3", "https://opengameart.org/content/night-of-the-streets-horrorsuspense", "Night of the Streets [Horror/Suspense]", "nene"], "lofi": ["لو-فاي هادئ", "https://opengameart.org/sites/default/files/ChillLofiR_0.mp3", "https://opengameart.org/content/chill-lofi-inspired", "Chill lofi inspired", "omfgdude"], "kids": ["أطفال ومرح", "https://opengameart.org/sites/default/files/carnivalrides.ogg", "https://opengameart.org/content/carnival-rides", "Carnival Rides", "%C3%A9crivain"], "victory": ["انتصار وإيجابي", "https://opengameart.org/sites/default/files/ForgottenVictory.ogg", "https://opengameart.org/content/forgotten-victory", "Forgotten Victory", "yd"], "serene": ["تأمل وصفاء", "https://opengameart.org/sites/default/files/025_A_New_Town.mp3", "https://opengameart.org/content/a-new-town-rpg-theme", "A New Town (RPG Theme)", "cynicmusic"]}
FX = {"door": ["باب", ["باب", "door"], "https://opengameart.org/sites/default/files/door_preview.ogg", "https://opengameart.org/content/4-door-closes", 3.0, 0.8, "4 Door Closes", "starninjas"], "steps": ["خطوات", ["خطوات", "steps"], "https://opengameart.org/sites/default/files/01-footstep.ogg", "https://opengameart.org/content/footsteps-0", 2.0, 0.9, "Footsteps", "gboxmikefozzy"], "wind": ["رياح", ["رياح", "wind"], "https://opengameart.org/sites/default/files/wind%20woosh%20loop.ogg", "https://opengameart.org/content/wind-whoosh-loop", 3.5, 0.5, "wind whoosh loop", "sketchman3"], "applause": ["تصفيق", ["تصفيق", "applause"], "https://opengameart.org/sites/default/files/applause-clapping-church-crowd-immersive.wav", "https://opengameart.org/content/applause-in-a-large-hall-or-church", 4.0, 0.6, "Applause in a large hall or church", "expl0it3r"], "rain": ["مطر", ["مطر", "rain"], "https://opengameart.org/sites/default/files/1_7.mp3", "https://opengameart.org/content/rain-loopable", 6.0, 0.5, "Rain (loopable) - full 192k recording", "Ylmir - CC0"], "birds": ["طيور", ["طيور", "birds"], "https://opengameart.org/sites/default/files/birds-isaiah658_0.ogg", "https://opengameart.org/content/ambient-bird-sounds", 6.0, 0.5, "Ambient Bird Sounds", "isaiah658"], "car": ["سيارة", ["سيارة", "car"], "https://opengameart.org/sites/default/files/car_acceleration.ogg", "https://opengameart.org/content/car-sound-effects-pack-low-quality", 3.0, 0.7, "Car Sound Effects Pack (Low Quality)", "ggbotnet"], "phone": ["جرس الباب", ["جرس الباب", "doorbell"], "https://opengameart.org/sites/default/files/doorbell-old-tring.ogg", "https://opengameart.org/content/doorbell-ring", 4.3, 0.8, "Doorbell ring", "?"], "bell": ["جرس", ["جرس", "bell"], "https://opengameart.org/sites/default/files/24.wav", "https://opengameart.org/content/bell-arpeggio-24", 2.6, 0.7, "Bell Arpeggio 24", "cynicmusic"], "water": ["قطرات ماء", ["قطرات", "ماء", "water"], "https://opengameart.org/sites/default/files/audio_preview/atmo.mp3.ogg", "https://opengameart.org/content/dripping-water-loop", 5.0, 0.5, "Dripping water loop", "?"], "fire": ["نار", ["نار", "fire"], "https://opengameart.org/sites/default/files/fire.wav", "https://opengameart.org/content/fireplace-sound-loop", 6.0, 0.5, "Fireplace Sound loop", "pagdev"]}

TRACKS = {"energetic": [["https://opengameart.org/sites/default/files/megasong_0.mp3", "https://opengameart.org/content/megasong", "Megasong", "emmama"], ["https://opengameart.org/sites/default/files/happy_adveture.mp3", "https://opengameart.org/content/happy-adventure-loop", "Happy Adventure (Loop)", "TinyWorlds"], ["https://opengameart.org/sites/default/files/8bit%20attempt.ogg", "https://opengameart.org/content/summer-park-8bit-tune-loop", "Summer Park - 8bit tune (loop)", "Scribe"], ["https://opengameart.org/sites/default/files/S31-Winning%20the%20Race.ogg", "https://opengameart.org/content/winning-the-race", "Winning the Race", "section31"]], "calm": [["https://opengameart.org/sites/default/files/007_Synthwave_421k.mp3", "https://opengameart.org/content/calm-relax-1-synthwave-421k", "Calm Relax 1 (Synthwave 421k)", "cynicmusic"], ["https://opengameart.org/sites/default/files/TownTheme.mp3", "https://opengameart.org/content/town-theme-rpg", "Town Theme RPG", "cynicmusic"], ["https://opengameart.org/sites/default/files/The_Old_Tower_Inn.mp3", "https://opengameart.org/content/medieval-the-old-tower-inn", "Medieval: The Old Tower Inn", "RandomMind"], ["https://opengameart.org/sites/default/files/013_Another_August_0.mp3", "https://opengameart.org/content/another-august", "Another August", "cynicmusic"]], "sad": [["https://opengameart.org/sites/default/files/Snowfall%20%28Looped%20ver.%29_0.ogg", "https://opengameart.org/content/snowfall", "Snowfall", "kistol"], ["https://opengameart.org/sites/default/files/Piano%20Loop.wav", "https://opengameart.org/content/emotional-piano-loop", "Emotional piano loop", "extenz"], ["https://opengameart.org/sites/default/files/Sadness_0.ogg", "https://opengameart.org/content/sadness", "Sadness", "Kistol"]], "epic": [["https://opengameart.org/sites/default/files/Juhani%20Junkala%20-%20Epic%20Boss%20Battle%20%5BSeamlessly%20Looping%5D.wav", "https://opengameart.org/content/boss-battle-music", "Boss Battle Music", "subspaceaudio"], ["https://opengameart.org/sites/default/files/battleThemeB.mp3", "https://opengameart.org/content/battle-theme-b-for-rpg", "Battle Theme B for RPG", "cynicmusic"]], "battle": [["https://opengameart.org/sites/default/files/CleytonRX%20-%20Battle%20RPG%20Theme_1.mp3", "https://opengameart.org/content/boss-battle-theme", "Boss Battle Theme", "cleytonkauffman"], ["https://opengameart.org/sites/default/files/battleThemeA.mp3", "https://opengameart.org/content/battle-theme-a", "Battle Theme A", "cynicmusic"], ["https://opengameart.org/sites/default/files/fight_looped.wav", "https://opengameart.org/content/fast-fight-battle-music-looped", "Fast fight / battle music (looped)", "XCVG"], ["https://opengameart.org/sites/default/files/Fighting%20is%20not%20an%20option.ogg", "https://opengameart.org/content/rpg-battle-theme-ii", "RPG Battle Theme II", "CleytonKauffman"]], "suspense": [["https://opengameart.org/sites/default/files/Night%20of%20the%20Streets_0.mp3", "https://opengameart.org/content/night-of-the-streets-horrorsuspense", "Night of the Streets [Horror/Suspense]", "nene"], ["https://opengameart.org/sites/default/files/Horror%20Clich%C3%A9_0.mp3", "https://opengameart.org/content/horror-cliche", "Horror Cliche", "Indieteur"], ["https://opengameart.org/sites/default/files/Darkest%20Hour_0.mp3", "https://opengameart.org/content/darkest-hour", "Darkest Hour", "Indieteur"], ["https://opengameart.org/sites/default/files/MonsterVania%20-%20Ghost%20Land.mp3", "https://opengameart.org/content/monstervania-ghost-land", "MonsterVania - Ghost Land", "HydroGene"], ["https://opengameart.org/sites/default/files/Spacearray_0.ogg", "https://opengameart.org/content/deep-space-array", "Deep Space Array", "Tozan"]], "lofi": [["https://opengameart.org/sites/default/files/ChillLofiR_0.mp3", "https://opengameart.org/content/chill-lofi-inspired", "Chill lofi inspired", "omfgdude"], ["https://opengameart.org/sites/default/files/lofihiphop.ogg", "https://opengameart.org/content/lofi-hip-hop", "lofi hip hop", "omfgdude"], ["https://opengameart.org/sites/default/files/lofiagain.ogg", "https://opengameart.org/content/lofi-again", "Lofi again", "omfgdude"]], "kids": [["https://opengameart.org/sites/default/files/carnivalrides.ogg", "https://opengameart.org/content/carnival-rides", "Carnival Rides", "%C3%A9crivain"], ["https://opengameart.org/sites/default/files/TootToot_0.ogg", "https://opengameart.org/content/toottoot", "TootToot", "Tozan"], ["https://opengameart.org/sites/default/files/snow_globe_shorter_original.ogg", "https://opengameart.org/content/snow-globe", "Snow Globe", "Bobjt"]], "victory": [["https://opengameart.org/sites/default/files/ForgottenVictory.ogg", "https://opengameart.org/content/forgotten-victory", "Forgotten Victory", "yd"], ["https://opengameart.org/sites/default/files/8bitvictory_0.ogg", "https://opengameart.org/content/8-bit-victory-loop", "8-Bit Victory Loop", "Wolfgang_"], ["https://opengameart.org/sites/default/files/Victory1_1.mp3", "https://opengameart.org/content/victory-theme-for-rpg", "Victory Theme for RPG", "cynicmusic"]], "serene": [["https://opengameart.org/sites/default/files/025_A_New_Town.mp3", "https://opengameart.org/content/a-new-town-rpg-theme", "A New Town (RPG Theme)", "cynicmusic"], ["https://opengameart.org/sites/default/files/Contemplation.mp3", "https://opengameart.org/content/contemplation-0", "Contemplation", "Joth"], ["https://opengameart.org/sites/default/files/Mirror%20Lake.mp3", "https://opengameart.org/content/mirror-lake", "Mirror Lake", "Joth"], ["https://opengameart.org/sites/default/files/Rising_Moon_0.mp3", "https://opengameart.org/content/fantasy-rising-moon", "Fantasy: Rising Moon", "RandomMind"]]}
MUSIC.update({"horror": ["رعب", "https://opengameart.org/sites/default/files/CrEEP.ogg", "https://opengameart.org/content/creepy", "Creepy", "TokyoGeisha"], "romantic": ["رومانسي", "https://opengameart.org/sites/default/files/gasmask_love_loop.mp3", "https://opengameart.org/content/gasmask-love-loop", "Gasmask Love (Loop)", "kani chow"], "funny": ["مرح وكوميدي", "https://opengameart.org/sites/default/files/the_fridge_is_hungry.ogg", "https://opengameart.org/content/the-fridge-is-hungry", "The Fridge is Hungry", "congusbongus"], "scifi": ["خيال علمي", "https://opengameart.org/sites/default/files/magic%20space.mp3", "https://opengameart.org/content/magic-space", "Magic Space", "CodeManu"], "jazz": ["جاز وهدوء", "https://opengameart.org/sites/default/files/8bit%20Bossa.mp3", "https://opengameart.org/content/bossa-nova", "Bossa Nova", "Joth"], "detective": ["تحقيق وغموض", "https://opengameart.org/sites/default/files/Unsolved-Investigation-isaiah658_0.ogg", "https://opengameart.org/content/unsolved-investigation", "Unsolved Investigation", "isaiah658"], "nature": ["طبيعة", "https://opengameart.org/sites/default/files/nature_comes_sharp.ogg", "https://opengameart.org/content/nature-comes", "Nature Comes", "Écrivain"], "drama": ["درامي", "https://opengameart.org/sites/default/files/Heavy%20Concept%20A%20Bass%20Master.wav", "https://opengameart.org/content/dramatic-boss-encounter", "Dramatic Boss Encounter", "cynicmusic"]})
FX.update({"laugh": ["ضحك", ["ضحك", "laugh", "giggle"], "https://opengameart.org/sites/default/files/group_giggling.ogg", "https://opengameart.org/content/group-giggling", 4, 0.56, "Group giggling", "Nocturnal_Vanguard"], "evil": ["ضحكة شريرة", ["ضحكة شريرة", "evil laugh"], "https://opengameart.org/sites/default/files/laugh-evil-1_0.ogg", "https://opengameart.org/content/evil-laugh", 2.5, 0.45, "Evil Laugh", "AntumDeluge"], "clock": ["ساعة", ["ساعة", "clock"], "https://opengameart.org/sites/default/files/ticking_clock.wav", "https://opengameart.org/content/ticking-clock", 5, 1.12, "Ticking clock.", "bart"], "explosion": ["انفجار", ["انفجار", "explosion"], "https://opengameart.org/sites/default/files/NenadSimic%20-%20Muffled%20Distant%20Explosion.wav", "https://opengameart.org/content/muffled-distant-explosion", 4, 0.54, "Muffled Distant Explosion", "NenadSimic"], "gun": ["طلقة", ["طلقة", "gunshot"], "https://opengameart.org/sites/default/files/gunshot.mp3", "https://opengameart.org/content/gunshot-sound-effect", 0.7, 1.12, "Gunshot sound effect", "hingydunyas"], "cat": ["قطة", ["قطة", "cat", "meow"], "https://opengameart.org/sites/default/files/Meow.ogg", "https://opengameart.org/content/meow", 0.6, 0.64, "Meow", "IgnasD"], "notify": ["إشعار", ["اشعار", "إشعار", "notification"], "https://opengameart.org/sites/default/files/alert.wav", "https://opengameart.org/content/alertnotification-sound", 1.0, 1.08, "Alert/Notification Sound", "frosty ham"], "ding": ["دينج", ["دينج", "ding"], "https://opengameart.org/sites/default/files/pleasing-bell.wav", "https://opengameart.org/content/pleasing-bell-sound-effect", 0.7, 1.12, "Pleasing Bell Sound Effect", "Spring Spring"], "win": ["فوز", ["فوز", "win"], "https://opengameart.org/sites/default/files/sfx_-_success.ogg", "https://opengameart.org/content/16bit-success-sound", 2.3, 0.6, "16bit Success sound", "flush"], "whoosh": ["ووش", ["ووش", "whoosh"], "https://opengameart.org/sites/default/files/whoosh2_0.wav", "https://opengameart.org/content/air-whoosh", 2.0, 1.06, "Air whoosh", "pyranostudios"]})
TRACKS.update({"horror": [["https://opengameart.org/sites/default/files/CrEEP.ogg", "https://opengameart.org/content/creepy", "Creepy", "TokyoGeisha"], ["https://opengameart.org/sites/default/files/at%20the%20end%20of%20hope_0.mp3", "https://opengameart.org/content/at-the-end-of-hope", "At the end of hope", "Emma_MA"]], "romantic": [["https://opengameart.org/sites/default/files/gasmask_love_loop.mp3", "https://opengameart.org/content/gasmask-love-loop", "Gasmask Love (Loop)", "kani chow"], ["https://opengameart.org/sites/default/files/daisy_0.ogg", "https://opengameart.org/content/daisy", "Daisy", "Kistol"]], "funny": [["https://opengameart.org/sites/default/files/the_fridge_is_hungry.ogg", "https://opengameart.org/content/the-fridge-is-hungry", "The Fridge is Hungry", "congusbongus"], ["https://opengameart.org/sites/default/files/14._i_am_not_clumsy_0.mp3", "https://opengameart.org/content/8-bit-i-am-not-clumsy", "8-bit - I am not clumsy!", "HydroGene"]], "scifi": [["https://opengameart.org/sites/default/files/magic%20space.mp3", "https://opengameart.org/content/magic-space", "Magic Space", "CodeManu"], ["https://opengameart.org/sites/default/files/Cyberpunk%20Moonlight%20Sonata_0.mp3", "https://opengameart.org/content/cyberpunk-moonlight-sonata", "Cyberpunk Moonlight Sonata", "Joth"]], "jazz": [["https://opengameart.org/sites/default/files/8bit%20Bossa.mp3", "https://opengameart.org/content/bossa-nova", "Bossa Nova", "Joth"], ["https://opengameart.org/sites/default/files/blues_0.mp3", "https://opengameart.org/content/jazzy-blues", "Jazzy blues", "LushoGames"]], "detective": [["https://opengameart.org/sites/default/files/Unsolved-Investigation-isaiah658_0.ogg", "https://opengameart.org/content/unsolved-investigation", "Unsolved Investigation", "isaiah658"], ["https://opengameart.org/sites/default/files/IswearIsawit_0.ogg", "https://opengameart.org/content/i-swear-i-saw-it-background-track", "I swear I saw it - background track", "yd"]], "nature": [["https://opengameart.org/sites/default/files/nature_comes_sharp.ogg", "https://opengameart.org/content/nature-comes", "Nature Comes", "Écrivain"], ["https://opengameart.org/sites/default/files/BMGS_0.ogg", "https://opengameart.org/content/blue-meadow-in-green-sky", "Blue Meadow In Green Sky", "yd"], ["https://opengameart.org/sites/default/files/002_Synthwave_15k.mp3", "https://opengameart.org/content/calm-ambient-2-synthwave-15k", "Calm Ambient 2 (Synthwave 15k)", "cynicmusic"]], "drama": [["https://opengameart.org/sites/default/files/Heavy%20Concept%20A%20Bass%20Master.wav", "https://opengameart.org/content/dramatic-boss-encounter", "Dramatic Boss Encounter", "cynicmusic"], ["https://opengameart.org/sites/default/files/Generic%20Trailer%20Music_0.mp3", "https://opengameart.org/content/generic-trailer-music", "Generic trailer music", "Emma_MA"]]})
import random as _random
import wave as _wave
MC = "/tmp/mcache"; _mlock = threading.Lock()
TRACKS.update({k: TRACKS[k] + v for k, v in {"horror": [["https://opengameart.org/sites/default/files/foreboding-theme_0.ogg", "https://opengameart.org/content/foreboding-theme-0", "foreboding theme", "pebonius"], ["https://opengameart.org/sites/default/files/evil_0.ogg", "https://opengameart.org/content/a-lurking-evil-horror-ambience", "A lurking evil (horror ambience)", "congusbongus"]], "suspense": [["https://opengameart.org/sites/default/files/abandoned_castle_music_-_starninjas_6.ogg", "https://opengameart.org/content/abandoned-castle-music-loop", "Abandoned Castle Music (Loop)", "StarNinjas"], ["https://opengameart.org/sites/default/files/GameMusic_ForestTheme_24_0.mp3", "https://opengameart.org/content/dark-forest-theme", "Dark Forest Theme", "cynicmusic"], ["https://opengameart.org/sites/default/files/dark_cavern_ambient_001.ogg", "https://opengameart.org/content/dark-cavern-ambient", "Dark Cavern Ambient", "Paul Wortmann"], ["https://opengameart.org/sites/default/files/haunting%20piano_0.mp3", "https://opengameart.org/content/haunting-piano", "Haunting piano", "Emma_MA"]], "serene": [["https://opengameart.org/sites/default/files/rememberWinter.ogg", "https://opengameart.org/content/short-loop-winter-theme", "Short Loop: winter theme", "yd"], ["https://opengameart.org/sites/default/files/Ambient-Loop-isaiah658_0.ogg", "https://opengameart.org/content/ambient-relaxing-loop", "Ambient Relaxing Loop", "isaiah658"]]}.items()})
TRACKS.update({"fantasy": [["https://opengameart.org/sites/default/files/Magic%20Town_0.mp3", "https://opengameart.org/content/magic-town", "Magic Town", "controllerhead"], ["https://opengameart.org/sites/default/files/song18_0.mp3", "https://opengameart.org/content/crystal-cave-song18", "Crystal Cave (song18)", "cynicmusic"], ["https://opengameart.org/sites/default/files/song17.mp3", "https://opengameart.org/content/happy-lullaby-song17", "Happy Lullaby (song17)", "cynicmusic"]], "adventure": [["https://opengameart.org/sites/default/files/Sword%20Of%20Mystery_0.mp3", "https://opengameart.org/content/sword-of-mystery", "Sword Of Mystery", "Pro Sensory"], ["https://opengameart.org/sites/default/files/dungeon.wav", "https://opengameart.org/content/zelda-like-dungeon-theme", "Zelda-like Dungeon theme", "genderfreak"]], "news": [["https://raw.githubusercontent.com/TempleRunApp/future-tts-bot/main/assets/2-news_bed.mp3", "https://www.incompetech.com/wordpress/2017/01/gamelan-gamelan-gamelan/", "Digital Lemonade", "Kevin MacLeod (incompetech.com) - CC BY 4.0"], ["https://raw.githubusercontent.com/TempleRunApp/future-tts-bot/main/assets/3-news_theme.mp3", "https://incompetech.com/wordpress/2009/01/3-pieces-soundtrack-tuesday/", "News Theme", "Kevin MacLeod (incompetech.com) - CC BY 4.0"]]})
MUSIC.update({"fantasy": ["سحري وخيالي", "https://opengameart.org/sites/default/files/Magic%20Town_0.mp3", "https://opengameart.org/content/magic-town", "Magic Town", "controllerhead"], "adventure": ["مغامرة", "https://opengameart.org/sites/default/files/Sword%20Of%20Mystery_0.mp3", "https://opengameart.org/content/sword-of-mystery", "Sword Of Mystery", "Pro Sensory"], "news": ["أخبار وإعلانات", "https://raw.githubusercontent.com/TempleRunApp/future-tts-bot/main/assets/2-news_bed.mp3", "https://www.incompetech.com/wordpress/2017/01/gamelan-gamelan-gamelan/", "Digital Lemonade", "Kevin MacLeod (incompetech.com) - CC BY 4.0"]})
FX.update({"thunder": ["رعد", ["رعد", "برق", "thunder"], "https://opengameart.org/sites/default/files/rain-thunder.ogg", "https://opengameart.org/content/rain-long-thunder", 6.0, 0.7, "Rain + Long Thunder", "WuxiaScrub"]})
FX.update({
 "heartbeat": ["نبض القلب", ["نبض", "دقات القلب", "heartbeat"], "https://opengameart.org/sites/default/files/heartbeat_slow_0.wav", "https://opengameart.org/content/heartbeat-sounds", 2.5, 0.7, "Heartbeat sounds", "bart"],
 "typing": ["كتابة", ["كتابة", "كيبورد", "typing", "keyboard"], "https://opengameart.org/sites/default/files/typing_0.ogg", "https://opengameart.org/content/typing-soundeffect", 4.0, 0.5, "typing soundeffect", "johndekale"],
 "siren": ["سارينة", ["سارينة", "صافرة إنذار", "siren"], "https://opengameart.org/sites/default/files/siren_0.mp3", "https://opengameart.org/content/sirens-and-alarm-noise", 4.0, 0.4, "Sirens and Alarm Noise", "aquinn"],
 "alarm": ["منبه", ["منبه", "إنذار", "alarm"], "https://opengameart.org/sites/default/files/alarm_2.wav", "https://opengameart.org/content/alarm-sound-effect", 3.0, 0.5, "Alarm Sound Effect", "bonzille"],
 "cheer": ["هتاف", ["هتاف", "تشجيع", "cheer", "cheering"], "https://opengameart.org/sites/default/files/cheers_1.ogg", "https://opengameart.org/content/cheers-0", 2.0, 0.7, "Cheers", "Nocturnal_Vanguard"],
 "magic": ["سحر", ["سحر", "تعويذة", "magic", "spell"], "https://opengameart.org/sites/default/files/magical_1_0.ogg", "https://opengameart.org/content/magic-spell-sfx", 1.6, 0.6, "Magic Spell SFX", "JaggedStone"],
 "dog": ["كلب", ["كلب", "نباح", "dog", "bark"], "https://files.catbox.moe/grsspn.mp3", "https://soundbible.com/2215-Labrador-Barking-Dog.html", 3.5, 1.25, "Labrador Barking Dog", "Daniel Simion - CC BY 3.0"],
 "dogs": ["كلاب", ["كلاب", "نباح كلاب", "dogs"], "https://files.catbox.moe/x57aav.mp3", "https://bigsoundbank.com/2-dogs-barking-s0868.html", 3.5, 1.25, "2 dogs barking", "Joseph SARDIN (BigSoundBank) - CC0"],
 "horse": ["حصان", ["حصان", "خيل", "horse"], "https://opengameart.org/sites/default/files/Trot.ogg", "https://opengameart.org/content/horse-trotting", 5.0, 0.5, "Horse Trotting", "EZduzziteh"],
 "glass": ["زجاج", ["زجاج", "تكسير", "glass", "اتكسر", "انكسر", "تحطم"], "https://opengameart.org/sites/default/files/glass_breaking.wav", "https://opengameart.org/content/glass-break", 1.4, 0.6, "Glass Break", "Till Behrend"],
 "crickets": ["صراصير", ["صراصير", "صرصور", "crickets"], "https://opengameart.org/sites/default/files/crickets_1.mp3", "https://opengameart.org/content/crickets-ambient-noise-loopable", 6.0, 0.35, "Crickets Ambient Noise - loopable", "Wolfgang_"],
 "wolf": ["ذئب", ["ذئب", "عواء", "wolf"], "emb:wolf3.mp3", "https://pixabay.com/sound-effects/nature-realistic-wolf-howling-sound-effect-echoing-wild-call-sfx-444193/", 7.7, 0.6, "Realistic Wolf Howling - Echoing Wild Call", "PWLPL - Pixabay Content License"],
 "bull": ["ثور", ["ثور", "ثيران", "بطوره", "bull"], "emb:bull2.mp3", "https://pixabay.com/sound-effects/nature-cow-moo-122255/", 2.2, 0.8, "Bull bellow (Cow Moo)", "Universfield - Pixabay Content License"],
 "camera": ["كاميرا", ["كاميرا", "صورة", "camera"], "https://opengameart.org/sites/default/files/photo.ogg", "https://opengameart.org/content/camera", 1.0, 0.7, "Camera", "themightyglider"],
 "static": ["تشويش راديو", ["تشويش", "راديو", "static"], "https://opengameart.org/sites/default/files/radio_noise_loop.wav", "https://opengameart.org/content/radio-noise-1", 4.0, 0.35, "Radio Noise 1", "Kresiek The Furry"],
 "horn": ["كلاكس", ["كلاكس", "بوق", "horn"], "emb:horn2.mp3", "https://pixabay.com/sound-effects/city-car-horn-beep-beep-two-beeps-honk-honk-6188/", 0.8, 0.5, "Car horn beep beep", "freesound_community - Pixabay Content License"],
 "baby": ["صوت طفل", ["بيبي", "طفل صغير", "baby"], "https://opengameart.org/sites/default/files/Baby%2001_0.ogg", "https://opengameart.org/content/baby-sound-effect", 1.5, 0.6, "Baby Sound Effect", "TokyoGeisha"],
})
TRACKS.setdefault("horror", []).append(["https://soundbible.com/mp3/Horror%20Movie%20Ambiance-SoundBible.com-2028850439.mp3", "https://soundbible.com/1351-Horror-Movie-Ambiance.html", "Horror Movie Ambiance", "SoundBible - CC BY 3.0"])
TRACKS.setdefault("suspense", []).append(["https://soundbible.com/mp3/Incoming_Suspense-Maximilien_-1060577487.mp3", "https://soundbible.com/2046-Incoming-Suspense.html", "Incoming Suspense", "Maximilien - CC BY 3.0"])
FX.update({
 'rooster': ['ديك', ['ديك', 'ديوك', 'ديكه', 'صياح', 'يصيح', 'كوكوكو', 'rooster'], 'https://soundbible.com/mp3/Rooster%20Crowing-SoundBible.com-43612401.mp3', 'https://soundbible.com/1134-Rooster-Crowing.html', 2.5, 0.46, 'Rooster Crowing', 'Mike Koenig - CC BY 3.0'],
 'chicken': ['دجاجة', ['دجاجه', 'دجاج', 'فرخه', 'فراخ', 'كتكوت', 'كتاكيت', 'قوقاه', 'chicken', 'hen'], 'https://soundbible.com/mp3/Chicken-SoundBible.com-744739895.mp3', 'https://soundbible.com/871-Chicken.html', 4.0, 1.78, 'Chicken Sounds', 'SoundBible - Public Domain'],
 'cow': ['بقرة', ['بقره', 'بقر', 'خوار', 'تخور', 'جاموسه', 'cow', 'moo'], 'https://soundbible.com/mp3/Cow_Moo-Mike_Koenig-42670858.mp3', 'https://soundbible.com/1778-Cow-Moo.html', 3.6, 0.35, 'Cow Moo', 'Mike Koenig - CC BY 3.0'],
 'sheep': ['خروف', ['خروف', 'خرفان', 'غنمه', 'غنم', 'نعجه', 'مأمأه', 'sheep', 'baa'], 'https://opengameart.org/sites/default/files/sheep_baa_0.ogg', 'https://opengameart.org/content/sheep-baa', 0.8, 1.8, 'Sheep Baa', 'AntumDeluge - CC0'],
 'goat': ['ماعز', ['ماعز', 'معيز', 'عنزه', 'جدي', 'ثغاء', 'goat'], 'https://soundbible.com/mp3/Goat%20Bah-SoundBible.com-959734934.mp3', 'https://soundbible.com/619-Goat-Bah.html', 2.0, 1.8, 'Goat Bah', 'SoundBible - CC BY 3.0'],
 'neigh': ['صهيل', ['صهيل', 'يصهل', 'صهيل الحصان', 'neigh'], 'https://soundbible.com/mp3/Horse%20Neigh-SoundBible.com-1740540960.mp3', 'https://soundbible.com/1296-Horse-Neigh.html', 2.0, 0.86, 'Horse Neigh', 'SoundBible - CC BY 3.0'],
 'donkey': ['حمار', ['حمار', 'حمير', 'نهيق', 'ينهق', 'donkey'], 'https://opengameart.org/sites/default/files/donkey_bray_-_starninjas_0.ogg', 'https://opengameart.org/content/donkey-bray', 1.7, 1.8, 'Donkey Bray', 'starninjas - CC0'],
 'camel': ['جمل', ['جمل', 'جمال', 'ناقه', 'رغاء', 'camel'], 'https://opengameart.org/sites/default/files/camel.zip', 'https://opengameart.org/content/camel-groan', 3.3, 1.19, 'Camel Groan', 'AntumDeluge - CC0'],
 'lion': ['أسد', ['اسد', 'لبوه', 'سبع', 'زئير', 'يزأر', 'lion', 'roar'], 'https://soundbible.com/mp3/Lion%20Roar-SoundBible.com-718441804.mp3', 'https://soundbible.com/1282-Lion-Roar.html', 2.2, 0.52, 'Lion Roar', 'SoundBible - CC BY 3.0'],
 'tiger': ['نمر', ['نمر', 'نمور', 'ببر', 'tiger'], 'https://soundbible.com/mp3/Tiger%20Growling-SoundBible.com-258880045.mp3', 'https://soundbible.com/1485-Tiger-Growling.html', 2.0, 0.82, 'Tiger Growling', 'SoundBible - CC BY 3.0'],
 'elephant': ['فيل', ['فيل', 'فيله', 'افيال', 'نهيم', 'elephant'], 'https://soundbible.com/mp3/Elephant-SoundBible.com-551032783.mp3', 'https://soundbible.com/1140-Elephant.html', 2.0, 0.7, 'Elephant', 'SoundBible - CC BY 3.0'],
 'monkey': ['قرد', ['قرد', 'قرود', 'monkey'], 'https://opengameart.org/sites/default/files/monkey-sounds_0.zip', 'https://opengameart.org/content/monkey-sounds', 1.0, 1.8, 'Monkey Sounds', 'AntumDeluge - CC0'],
 'gorilla': ['غوريلا', ['غوريلا', 'gorilla'], 'https://opengameart.org/sites/default/files/gorilla.zip', 'https://opengameart.org/content/gorilla-sounds', 3.5, 1.8, 'Gorilla Sounds', 'AntumDeluge - CC0'],
 'bear': ['دب', ['دب', 'دبه', 'دببه', 'bear'], 'https://opengameart.org/sites/default/files/bear.zip', 'https://opengameart.org/content/bear-growls', 1.1, 1.35, 'Bear Growls', 'AntumDeluge - CC0'],
 'bat': ['خفاش', ['خفاش', 'خفافيش', 'bat'], 'https://opengameart.org/sites/default/files/bat.zip', 'https://opengameart.org/content/bat-screeches', 1.4, 1.8, 'Bat Screeches', 'AntumDeluge - CC0'],
 'penguin': ['بطريق', ['بطريق', 'بطاريق', 'penguin'], 'https://opengameart.org/sites/default/files/penguin.zip', 'https://opengameart.org/content/penguin-sounds', 0.6, 1.46, 'Penguin Sounds', 'AntumDeluge - CC0'],
 'frog': ['ضفدع', ['ضفدع', 'ضفادع', 'نقيق', 'ينق', 'frog'], 'https://opengameart.org/sites/default/files/croak_01_0.mp3', 'https://opengameart.org/content/frog-croaks', 0.9, 1.8, 'Frog Croaks', 'AntumDeluge - CC0'],
 'grasshopper': ['جرادة', ['جراده', 'جراد', 'grasshopper'], 'https://opengameart.org/sites/default/files/grasshopper.zip', 'https://opengameart.org/content/grasshopper', 1.8, 1.8, 'Grasshopper', 'AntumDeluge - CC0'],
 'mouse': ['فأر', ['فار', 'فئران', 'mouse'], 'https://opengameart.org/sites/default/files/mouse-2_0.ogg', 'https://opengameart.org/content/mouse-imitation', 0.9, 1.8, 'Mouse Imitation', 'AntumDeluge - CC0'],
 'rabbit': ['أرنب', ['ارنب', 'ارانب', 'rabbit'], 'https://opengameart.org/sites/default/files/RabbitEating.wav', 'https://opengameart.org/content/rabbit-eating', 4.0, 1.8, 'Rabbit Eating', 'AntumDeluge - CC0'],
 'yak': ['ياك', ['ياك', 'yak'], 'https://opengameart.org/sites/default/files/yak_0.ogg', 'https://opengameart.org/content/yak-imitation', 0.6, 1.8, 'Yak Imitation', 'AntumDeluge - CC0'],
 'quail': ['سمان', ['سمان', 'سمانه', 'quail'], 'https://opengameart.org/sites/default/files/quail-1_0.ogg', 'https://opengameart.org/content/quail-imitation', 1.4, 1.57, 'Quail Imitation', 'AntumDeluge - CC0'],
 'vulture': ['نسر', ['نسر', 'نسور', 'vulture'], 'https://opengameart.org/sites/default/files/vulture-1_0.ogg', 'https://opengameart.org/content/vulture-imitation', 1.2, 1.8, 'Vulture Imitation', 'AntumDeluge - CC0'],
 'hawk': ['صقر', ['صقر', 'صقور', 'شاهين', 'hawk'], 'https://soundbible.com/mp3/Hawk%20Call%202x-SoundBible.com-1697796838.mp3', 'https://soundbible.com/1481-Hawk-Call-2x.html', 3.3, 0.76, 'Hawk Call', 'SoundBible - CC BY 3.0'],
 'crow': ['غراب', ['غراب', 'غربان', 'نعيق', 'crow', 'raven'], 'https://opengameart.org/sites/default/files/crow_caw.wav', 'https://opengameart.org/content/crow-caw', 0.6, 1.8, 'Crow Caw', 'AntumDeluge - CC0'],
 'seagull': ['نورس', ['نورس', 'طيور النورس', 'seagull'], 'https://opengameart.org/sites/default/files/Seagull%20Ambient%201.wav', 'https://opengameart.org/content/solo-seagull-sound-effects', 3.9, 1.3, 'Seagull Ambient', 'AntumDeluge - CC0'],
 'duck': ['بطة', ['بطه', 'بط', 'بطوط', 'بطبطه', 'duck', 'quack'], 'https://soundbible.com/mp3/mallard_duck_quacking-Mike_Koenig-1781775990.mp3', 'https://soundbible.com/1862-Mallard-Duck-Quacking.html', 2.6, 1.16, 'Mallard Duck Quacking', 'Mike Koenig - CC BY 3.0'],
 'turkey': ['ديك رومي', ['ديك رومي', 'تركي', 'turkey'], 'https://soundbible.com/mp3/Turkey%20Gobble-SoundBible.com-123256561.mp3', 'https://soundbible.com/1737-Turkey-Gobble.html', 2.0, 1.17, 'Turkey Gobble', 'SoundBible - Public Domain'],
 'peacock': ['طاووس', ['طاووس', 'peacock'], 'https://opengameart.org/sites/default/files/peacock_chirp_0.ogg', 'https://opengameart.org/content/peacock-chirp', 1.9, 1.8, 'Peacock Chirp', 'AntumDeluge - CC0'],
 'chirp': ['زقزقة', ['زقزقه', 'تغريد', 'يغرد', 'chirp'], 'https://opengameart.org/sites/default/files/birdchirping071414_0.mp3', 'https://opengameart.org/content/bird-chirping-sounds', 2.2, 1.8, 'Bird Chirping', 'AntumDeluge - CC0'],
 'wings': ['رفرفة أجنحة', ['رفرفه', 'اجنحه', 'wings'], 'https://opengameart.org/sites/default/files/wings_flap_large.zip', 'https://opengameart.org/content/large-wings-flap', 2.6, 1.8, 'Large Wings Flap', 'AntumDeluge - CC0'],
 'trex': ['ديناصور', ['ديناصور', 'ديناصورات', 'تي ريكس', 'dinosaur', 'trex'], 'https://opengameart.org/sites/default/files/t-rex_calls.mp3', 'https://opengameart.org/content/t-rex-calls', 4.0, 1.23, 'T-rex Calls', 'AntumDeluge - CC0'],
 'scream': ['صرخة', ['صرخه', 'صرخات', 'صراخ', 'يصرخ', 'صرخ', 'زعيق', 'عويل', 'scream', 'shriek'], 'emb:fscream3.mp3', 'https://pixabay.com/sound-effects/people-girl-scream-45657/', 1.6, 0.9, 'Girl Scream', 'freesound_community - Pixabay Content License'],
 'scream_m': ['صرخة ولد', ['صرخة ولد', 'صرخه ولد', 'صرخة راجل'], 'emb:mscream2.mp3', 'https://pixabay.com/sound-effects/people-male-horror-scream-08-352438/', 5.1, 0.9, 'Male Horror Scream 08', 'Universfield - Pixabay Content License'],
 'ghost': ['شبح', ['شبح', 'اشباح', 'ارواح', 'همس', 'جني', 'ghost', 'whisper'], 'https://soundbible.com/mp3/Demon_Girls_Mockingbir-Hello-1365708396.mp3', 'https://soundbible.com/2038-Demon-Girls-Mockingbird.html', 6.0, 1.35, 'Demon Girls Mockingbird', 'Hello - Public Domain'],
 'creak': ['صرير باب', ['صرير', 'يصر', 'باب قديم', 'creak'], 'https://soundbible.com/mp3/Sqeaking_door-Sarasprella-1653672487.mp3', 'https://soundbible.com/1870-Sqeaking-Door.html', 6.0, 1.8, 'Squeaking Door', 'Sarasprella - CC BY 3.0'],
 'mummy': ['مومياء', ['مومياء', 'زومبي', 'zombie', 'mummy'], 'https://soundbible.com/mp3/Mummy%20Zombie-SoundBible.com-1966938763.mp3', 'https://soundbible.com/1059-Mummy-Zombie.html', 2.0, 0.47, 'Mummy Zombie', 'SoundBible - CC BY 3.0'],
 'monsterlaugh': ['ضحكة وحش', ['ضحكه وحش', 'monster laugh'], 'https://soundbible.com/mp3/Monster%20Laugh-SoundBible.com-542163030.mp3', 'https://soundbible.com/1049-Monster-Laugh.html', 3.6, 1.45, 'Monster Laugh', 'SoundBible - CC BY 3.0'],
 'subscribe': ['اشتراك', ['اشتراك', 'سبسكرايب', 'subscribe'], 'https://soundbible.com/mp3/Temple%20Bell-SoundBible.com-756181215.mp3', 'https://soundbible.com/1531-Temple-Bell.html', 4.0, 0.49, 'Temple Bell', 'SoundBible - CC BY 3.0'],
 'like': ['لايك', ['لايك', 'لايكات', 'اعجاب', 'like'], 'https://soundbible.com/mp3/Coin_Drop-Willem_Hunt-569197907.mp3', 'https://soundbible.com/2081-Coin-Drop.html', 3.2, 1.8, 'Coin Drop', 'Willem Hunt - Public Domain'],
 'pop': ['فرقعة', ['بوب', 'فرقعه', 'pop', 'blop'], 'https://soundbible.com/mp3/Blop-Mark_DiAngelo-79054334.mp3', 'https://soundbible.com/2067-Blop.html', 0.6, 1.8, 'Blop', 'Mark DiAngelo - CC BY 3.0'],
 'msg': ['رسالة', ['رساله', 'مسج', 'message', 'sms'], 'https://soundbible.com/mp3/sms-alert-5-daniel_simon.mp3', 'https://soundbible.com/2158-Text-Message-Alert-5.html', 2.0, 1.8, 'Text Message Alert', 'daniel_simon - CC BY 3.0'],
 'musicbox': ['صندوق موسيقى', ['صندوق موسيقي', 'علبه موسيقي', 'music box'], 'https://soundbible.com/mp3/Music_Box-Big_Daddy-1389738694.mp3', 'https://soundbible.com/1619-Music-Box.html', 2.1, 1.2, 'Music Box', 'Big Daddy - Public Domain'],
 'punch': ['لكمة', ['لكمه', 'ضربه', 'خناقه', 'punch'], 'https://soundbible.com/mp3/Realistic_Punch-Mark_DiAngelo-1609462330.mp3', 'https://soundbible.com/2069-Realistic-Punch.html', 1.0, 0.71, 'Realistic Punch', 'Mark DiAngelo - CC BY 3.0'],
 'whip': ['كرباج', ['كرباج', 'سوط', 'whip'], 'https://soundbible.com/mp3/Whip%20Crack-SoundBible.com-330576409.mp3', 'https://soundbible.com/1375-Whip-Crack.html', 2.0, 1.8, 'Whip Crack', 'SoundBible - CC BY 3.0'],
 'balloon': ['بالون', ['بالون', 'balloon'], 'https://soundbible.com/mp3/Balloon%20Popping-SoundBible.com-1247261379.mp3', 'https://soundbible.com/1522-Balloon-Popping.html', 2.0, 1.45, 'Balloon Popping', 'SoundBible - CC BY 3.0'],
 'storm': ['عاصفة', ['عاصفه', 'امطار غزيره', 'storm'], 'https://soundbible.com/mp3/2_Minute_Thunderstorm-Mike_Koenig-574654058.mp3', 'https://soundbible.com/1908-2-Minute-Storm.html', 6.0, 1.8, '2 Minute Thunderstorm', 'Mike Koenig - CC BY 3.0'],
})
FX_VARIANTS = {
 'rooster': [
  ('https://soundbible.com/mp3/Rooster%20Crowing-SoundBible.com-43612401.mp3', 'https://soundbible.com/1134-Rooster-Crowing.html', 'Rooster Crowing', 'Mike Koenig - CC BY 3.0'),
  ('https://soundbible.com/mp3/Rooster-SoundBible.com-1114473528.mp3', 'https://soundbible.com/1510-Rooster.html', 'Rooster', 'SoundBible - CC BY 3.0'),
 ],
 'cow': [
  ('https://soundbible.com/mp3/Cow_Moo-Mike_Koenig-42670858.mp3', 'https://soundbible.com/1778-Cow-Moo.html', 'Cow Moo', 'Mike Koenig - CC BY 3.0'),
  ('https://soundbible.com/mp3/Small%20Herd%20Cattle-SoundBible.com-101186334.mp3', 'https://soundbible.com/1568-Small-Herd-Cattle.html', 'Small Herd Cattle', 'SoundBible - CC BY 3.0'),
 ],
 'sheep': [
  ('https://opengameart.org/sites/default/files/sheep_baa_0.ogg', 'https://opengameart.org/content/sheep-baa', 'Sheep Baa', 'AntumDeluge - CC0'),
  ('https://soundbible.com/mp3/Bleat-SoundBible.com-893851569.mp3', 'https://soundbible.com/821-Bleat.html', 'Bleat', 'SoundBible - CC BY 3.0'),
 ],
 'goat': [
  ('https://soundbible.com/mp3/Goat%20Bah-SoundBible.com-959734934.mp3', 'https://soundbible.com/619-Goat-Bah.html', 'Goat Bah', 'SoundBible - CC BY 3.0'),
  ('https://soundbible.com/mp3/Billy%20Goat%20Bleat-SoundBible.com-498372940.mp3', 'https://soundbible.com/852-Billy-Goat-Bleat.html', 'Billy Goat Bleat', 'SoundBible - CC BY 3.0'),
 ],
 'lion': [
  ('https://soundbible.com/mp3/Lion%20Roar-SoundBible.com-718441804.mp3', 'https://soundbible.com/1282-Lion-Roar.html', 'Lion Roar', 'SoundBible - CC BY 3.0'),
  ('https://soundbible.com/mp3/Lion%20Growling-SoundBible.com-657113062.mp3', 'https://soundbible.com/1483-Lion-Growling.html', 'Lion Growling', 'SoundBible - CC BY 3.0'),
 ],
 'crow': [
  ('https://opengameart.org/sites/default/files/crow_caw.wav', 'https://opengameart.org/content/crow-caw', 'Crow Caw', 'AntumDeluge - CC0'),
  ('https://opengameart.org/sites/default/files/Crows.ogg', 'https://opengameart.org/content/crows-singing', 'Crows Singing', 'AntumDeluge - CC0'),
  ('https://soundbible.com/mp3/Raven-SoundBible.com-1790882934.mp3', 'https://soundbible.com/935-Raven.html', 'Raven', 'SoundBible - Public Domain'),
 ],
 'peacock': [
  ('https://opengameart.org/sites/default/files/peacock_chirp_0.ogg', 'https://opengameart.org/content/peacock-chirp', 'Peacock Chirp', 'AntumDeluge - CC0'),
  ('https://opengameart.org/sites/default/files/peacockscream.flac', 'https://opengameart.org/content/peacock-scream', 'Peacock Scream', 'AntumDeluge - CC0'),
 ],
}


# ================= v46: user fx pack (ملفات المستخدم) =================
_FXP_ZIPS = ["https://files.catbox.moe/q3nwlk.zip", "https://files.catbox.moe/k59iwj.zip", "https://files.catbox.moe/l250h6.zip", "https://files.catbox.moe/eu6rpi.zip", "https://files.catbox.moe/42ixzx.zip", "https://files.catbox.moe/nqiwkh.zip", "https://files.catbox.moe/m4hs1l.zip", "https://files.catbox.moe/p3r9yo.zip", "https://files.catbox.moe/4cayx0.zip"]
def _fxp_dir(): return os.path.join(MC, "fxpack")
def _ensure_fxpack():
    d = _fxp_dir(); mark = os.path.join(d, ".okv67")
    if os.path.exists(mark): return
    os.makedirs(d, exist_ok=True)
    import io as _io, zipfile as _zf
    for zn in _FXP_ZIPS:
        z = _zf.ZipFile(_io.BytesIO(_dl(zn)))
        z.extractall(d)
    open(mark, "w").write("ok")
def _fxp_file(fn):
    _ensure_fxpack()
    p = os.path.join(_fxp_dir(), fn)
    if not os.path.exists(p): raise RuntimeError("fxp missing " + fn)
    return p
_FXP_GAIN = {'animals_1.mp3': 1.905, 'animals_2.mp3': 0.966, 'applause_1.mp3': 0.933, 'applause_2.mp3': 0.871, 'applause_3.mp3': 0.495, 'applause_4.mp3': 0.617, 'birds_1.mp3': 1.413, 'birds_2.mp3': 1.462, 'boom_1.mp3': 0.851, 'boom_2.mp3': 0.575, 'boom_3.mp3': 0.841, 'boom_4.mp3': 0.501, 'boom_5.mp3': 0.724, 'camera_1.mp3': 1.928, 'camera_2.mp3': 0.684, 'camera_3.mp3': 0.955, 'camera_4.mp3': 0.638, 'ding_1.mp3': 1.023, 'ding_2.mp3': 0.977, 'ding_3.mp3': 1.429, 'ding_4.mp3': 4.5, 'ding_5.mp3': 0.813, 'door_1.mp3': 1.365, 'door_2.mp3': 0.912, 'engage_1.mp3': 2.291, 'engage_10.mp3': 4.5, 'engage_11.mp3': 4.5, 'engage_12.mp3': 4.5, 'engage_13.mp3': 0.741, 'engage_14.mp3': 4.5, 'engage_15.mp3': 4.5, 'engage_16.mp3': 4.5, 'engage_17.mp3': 4.074, 'engage_18.mp3': 1.023, 'engage_19.mp3': 4.5, 'engage_2.mp3': 3.631, 'engage_20.mp3': 3.846, 'engage_3.mp3': 2.483, 'engage_4.mp3': 2.512, 'engage_5.mp3': 0.912, 'engage_6.mp3': 2.065, 'engage_7.mp3': 2.951, 'engage_8.mp3': 3.162, 'engage_9.mp3': 1.641, 'error_1.mp3': 0.603, 'glass_1.mp3': 1.396, 'glass_2.mp3': 1.396, 'glass_3.mp3': 0.851, 'heartbeat_1.mp3': 0.38, 'heartbeat_2.mp3': 0.376, 'heartbeat_3.mp3': 0.385, 'horrorfx_1.mp3': 0.966, 'horrorfx_2.mp3': 0.891, 'horrorfx_3.mp3': 1.161, 'horrorfx_4.mp3': 1.462, 'islamic_2.mp3': 1.109, 'islamic_3.mp3': 0.733, 'laugh_1.mp3': 0.653, 'laugh_2.mp3': 0.668, 'laugh_3.mp3': 0.624, 'laugh_4.mp3': 0.49, 'night_1.mp3': 0.944, 'notification_1.mp3': 0.447, 'notification_2.mp3': 0.519, 'notification_3.mp3': 0.989, 'notification_4.mp3': 0.813, 'pop_1.mp3': 1.884, 'pop_2.mp3': 1.396, 'pop_3.mp3': 0.966, 'pop_4.mp3': 1.738, 'pop_5.mp3': 1.66, 'rain_1.mp3': 0.841, 'rain_2.mp3': 1.334, 'riser_1.mp3': 1.318, 'riser_2.mp3': 1.274, 'riser_3.mp3': 1.122, 'riser_4.mp3': 1.334, 'riser_5.mp3': 0.785, 'scratch_1.mp3': 0.804, 'scratch_2.mp3': 0.759, 'scratch_3.mp3': 1.66, 'sea_1.mp3': 1.245, 'sea_2.mp3': 1.738, 'steps_1.mp3': 1.202, 'steps_2.mp3': 4.5, 'success_1.mp3': 1.084, 'success_2.mp3': 0.653, 'thunder_1.mp3': 0.331, 'transition_1.mp3': 2.917, 'transition_2.mp3': 0.38, 'transition_3.mp3': 1.175, 'typing_1.mp3': 2.57, 'typing_2.mp3': 1.072, 'underwater_1.mp3': 1.012, 'village_1.mp3': 4.5, 'whoosh_1.mp3': 0.484, 'whoosh_2.mp3': 0.394, 'whoosh_3.mp3': 0.495, 'whoosh_4.mp3': 0.7, 'whoosh_5.mp3': 2.371, 'whoosh_6.mp3': 1.059, 'wind_1.mp3': 0.668, 'wow_1.mp3': 1.084, 'wow_2.mp3': 0.822, 'wow_3.mp3': 0.977, 'wow_4.mp3': 2.239}
_FXP_SEEK = {"village_1.mp3": 120, "night_1.mp3": 120, "birds_1.mp3": 30, "rain_2.mp3": 15}
def _fxpv(fn, t): return ("fxp:" + fn, "pack", t, "من حزمة المستخدم")
def _v0(k): return (FX[k][2], FX[k][3], FX[k][6], FX[k][7])
FX.update({
 "wow": ["واو", ["واو", "دهشة", "wow"], "fxp:wow_1.mp3", "pack", 7.0, 1.0, "wow 1", "من حزمة المستخدم"],
 "riser": ["تصاعد", ["تصاعد", "رايزر", "riser"], "fxp:riser_1.mp3", "pack", 7.0, 1.0, "riser 1", "من حزمة المستخدم"],
 "boom": ["دوي", ["دوي", "بوم", "boom"], "fxp:boom_1.mp3", "pack", 9.0, 1.0, "boom 1", "من حزمة المستخدم"],
 "transition": ["انتقال", ["انتقال", "ترانزيشن", "transition"], "fxp:transition_1.mp3", "pack", 6.0, 1.0, "transition 1", "من حزمة المستخدم"],
 "scratch": ["خدش", ["خدش", "سكراتش", "scratch"], "fxp:scratch_1.mp3", "pack", 8.0, 1.0, "scratch 1", "من حزمة المستخدم"],
 "success": ["نجاح", ["نجاح", "success"], "fxp:success_1.mp3", "pack", 7.0, 1.0, "success 1", "من حزمة المستخدم"],
 "sea": ["بحر", ["بحر", "أمواج", "موج", "sea"], "fxp:sea_1.mp3", "pack", 8.0, 1.0, "sea 1", "من حزمة المستخدم"],
 "night": ["ليل", ["ليل", "أجواء ليلية", "night"], "fxp:night_1.mp3", "pack", 8.0, 1.0, "night 1", "من حزمة المستخدم"],
 "village": ["قرية", ["قرية", "village"], "fxp:village_1.mp3", "pack", 8.0, 1.0, "village 1", "من حزمة المستخدم"],
 "underwater": ["تحت الماء", ["تحت الماء", "غوص", "underwater"], "fxp:underwater_1.mp3", "pack", 8.0, 1.0, "underwater 1", "من حزمة المستخدم"],
 "error": ["خطأ", ["خطأ", "غلط", "error"], "fxp:error_1.mp3", "pack", 7.0, 1.0, "error 1", "من حزمة المستخدم"],
 "islamic": ["إسلامي", ["إسلامي", "ديني", "islamic"], "fxp:islamic_2.mp3", "pack", 8.0, 1.0, "islamic 2", "من حزمة المستخدم"],
 "horrorfx": ["رعب", ["رعب", "مخيف", "horror fx"], "fxp:horror_1.mp3", "pack", 8.0, 1.0, "horror 1", "من حزمة المستخدم"],
 "animals": ["حيوانات", ["حيوانات", "حيوان", "animals"], "fxp:animals_1.mp3", "pack", 8.0, 1.0, "animals 1", "من حزمة المستخدم"],
 "engage": ["تفاعل", ["تفاعل", "engage"], "fxp:engage_1.mp3", "pack", 8.0, 1.0, "engage 1", "من حزمة المستخدم"],
})
FX_VARIANTS.update({
 "wow": [_fxpv("wow_%d.mp3" % i, "wow %d" % i) for i in (1, 2, 3, 4)],
 "riser": [_fxpv("riser_%d.mp3" % i, "riser %d" % i) for i in (1, 2, 5)],
 "boom": [_fxpv("boom_%d.mp3" % i, "boom %d" % i) for i in (1, 2, 4, 5)],
 "transition": [_fxpv("transition_%d.mp3" % i, "transition %d" % i) for i in (1, 2, 3)],
 "scratch": [_fxpv("scratch_%d.mp3" % i, "scratch %d" % i) for i in (1, 2, 3)],
 "success": [_fxpv("success_%d.mp3" % i, "success %d" % i) for i in (1, 2)],
 "sea": [_fxpv("sea_%d.mp3" % i, "sea %d" % i) for i in (1, 2)],
 "night": [_fxpv("night_1.mp3", "night 1")],
 "village": [_fxpv("village_1.mp3", "village 1")],
 "underwater": [_fxpv("underwater_1.mp3", "underwater 1")],
 "error": [_fxpv("error_1.mp3", "error 1")],
 "islamic": [_fxpv("islamic_%d.mp3" % i, "islamic %d" % i) for i in (2, 3)],
 "horrorfx": [_fxpv("horror_%d.mp3" % i, "horror %d" % i) for i in (1, 2, 3, 4)],
 "animals": [_fxpv("animals_%d.mp3" % i, "animals %d" % i) for i in (1, 2)],
 "engage": [_fxpv("engage_%d.mp3" % i, "engage %d" % i) for i in range(1, 21) if i != 11],
 "applause": [_v0("applause")] + [_fxpv("applause_%d.mp3" % i, "applause %d" % i) for i in (1, 2, 3, 4)],
 "rain": [_v0("rain"),
          ("https://opengameart.org/sites/default/files/rain_on_window_loop.mp3", "https://opengameart.org/content/rain-on-window-loop", "Rain on Window", "alxl - CC0"),
          ("https://opengameart.org/sites/default/files/rain-gutter-loop_0.mp3", "https://opengameart.org/content/rain-gutter-loop", "Rain in the Gutter", "Ogrebane - CC0")],  # v144: real recordings only
 "birds": [_v0("birds")] + [_fxpv("birds_%d.mp3" % i, "birds %d" % i) for i in (1, 2)],
 "wind": [_v0("wind"), _fxpv("wind_1.mp3", "wind 1")],
 "steps": [_v0("steps"), _fxpv("steps_1.mp3", "steps 1")],  # v76: steps_2 (cartoonish walk) removed for good
 "door": [_v0("door")] + [_fxpv("door_%d.mp3" % i, "door %d" % i) for i in (1, 2)],
 "glass": [_v0("glass")] + [_fxpv("glass_%d.mp3" % i, "glass %d" % i) for i in (1, 2, 3)],
 "typing": [_v0("typing")] + [_fxpv("typing_%d.mp3" % i, "typing %d" % i) for i in (1, 2)],
 "heartbeat": [_v0("heartbeat")] + [_fxpv("heartbeat_%d.mp3" % i, "heartbeat %d" % i) for i in (1, 2, 3)],
 "laugh": [_v0("laugh")] + [_fxpv("laugh_%d.mp3" % i, "laugh %d" % i) for i in (1, 2, 3, 4)],
 "camera": [_v0("camera")] + [_fxpv("camera_%d.mp3" % i, "camera %d" % i) for i in (1, 2, 3, 4)],
 "ding": [_v0("ding")] + [_fxpv("ding_%d.mp3" % i, "ding %d" % i) for i in (1, 2, 3, 4, 5)],
 "pop": [_v0("pop")] + [_fxpv("pop_%d.mp3" % i, "pop %d" % i) for i in (1, 2, 3, 4, 5)],
 "whoosh": [_v0("whoosh")] + [_fxpv("whoosh_%d.mp3" % i, "whoosh %d" % i) for i in (1, 2, 3, 4, 5, 6)],
 "thunder": [_v0("thunder"), _fxpv("thunder_1.mp3", "thunder 1")],
 "notify": [_v0("notify")] + [_fxpv("notification_%d.mp3" % i, "notification %d" % i) for i in (1, 2, 3, 4)],
 "subscribe": [_fxpv("engage_13.mp3", "subscribe (حزمة المستخدم) 1"), _fxpv("engage_5.mp3", "subscribe (حزمة المستخدم) 2")],
 "like": [_fxpv("engage_18.mp3", "like (حزمة المستخدم) 1"), _fxpv("engage_17.mp3", "like (حزمة المستخدم) 2")],
})
for _k, _d in {"applause": 8.0, "rain": 8.0, "birds": 8.0, "wind": 8.0, "steps": 6.0, "door": 5.5, "glass": 5.0, "typing": 8.0, "heartbeat": 8.0, "laugh": 8.0, "camera": 5.0, "ding": 5.5, "pop": 7.5, "whoosh": 6.0, "thunder": 8.0, "notify": 7.0, "subscribe": 6.0, "like": 6.0}.items():
    if _k in FX: FX[_k][4] = _d
for _k, _v2 in {"dog": 1.25, "cat": 0.95}.items():
    if _k in FX: FX[_k][5] = _v2
# ================= end v46 =================
_FXP_ZIPS.append("https://files.catbox.moe/6ec5g8.zip")
# ================= v48: مكتبة مؤثرات موسعة (CC0) =================
def _fxpv2(fn, t, a): return ('fxp:' + fn, 'pack', t, a)
_FX48 = {
 "dishes": ["أطباق", ["اطباق", "صحون", "مواعين", "dishes"], "fxp:n_dishes_1.mp3", 'pack', 0.79, 1.0, "100 CC0 SFX", "Thomas Deisz (rubberduck) - CC0"],
 "pot": ["حلة", ["حله", "طنجرة", "طنجره", "pot", "cooking"], "fxp:n_pot_1.mp3", 'pack', 0.41, 1.0, "100 CC0 SFX", "Thomas Deisz (rubberduck) - CC0"],
 "paper": ["ورق", ["ورق", "صفحة", "صفحه", "جورنال", "paper", "page"], "fxp:n_paper_1.mp3", 'pack', 0.41, 1.0, "100 CC0 SFX", "Thomas Deisz (rubberduck) - CC0"],
 "keys": ["مفاتيح", ["مفاتيح", "مفتاح", "keys", "keyring"], "fxp:n_keys_1.mp3", 'pack', 0.41, 1.0, "100 CC0 metal and wood SFX", "Thomas Deisz (rubberduck) - CC0"],
 "lock": ["قفل", ["قفل", "فتح القفل", "lock", "unlock"], "fxp:n_lock_1.mp3", 'pack', 0.41, 1.0, "80 CC0 RPG SFX", "Thomas Deisz (rubberduck) - CC0"],
 "slam": ["باب بيتقفل بعنف", ["باب بيتقفل", "قفل الباب", "خبط جامد", "slam", "door slam"], "fxp:n_slam_1.mp3", 'pack', 0.47, 1.0, "100 CC0 SFX", "Thomas Deisz (rubberduck) - CC0"],
 "switch": ["مفتاح نور", ["مفتاح النور", "كبس", "switch", "light switch"], "fxp:n_switch_1.mp3", 'pack', 0.40, 1.0, "100 CC0 SFX", "Thomas Deisz (rubberduck) - CC0"],
 "tools": ["عدة وشغل", ["عدة", "عده", "شغل", "tools", "workshop"], "fxp:n_tools_1.mp3", 'pack', 0.51, 1.0, "100 CC0 SFX", "Thomas Deisz (rubberduck) - CC0"],
 "spring": ["سوستة", ["سوسته", "سوستة", "spring", "boing"], "fxp:n_spring_1.mp3", 'pack', 1.29, 1.0, "100 CC0 SFX", "Thomas Deisz (rubberduck) - CC0"],
 "machine": ["ماكينة", ["ماكينه", "مصنع", "machine", "engine"], "fxp:n_machine_1.mp3", 'pack', 0.55, 1.0, "100 CC0 SFX", "Thomas Deisz (rubberduck) - CC0"],
 "metal": ["معدن", ["معدن", "حديد", "metal", "clang"], "fxp:n_metal_1.mp3", 'pack', 0.60, 1.0, "100 CC0 SFX", "Thomas Deisz (rubberduck) - CC0"],
 "wood": ["خشب", ["خشب", "wood", "wooden"], "fxp:n_wood_1.mp3", 'pack', 0.40, 1.0, "100 CC0 SFX", "Thomas Deisz (rubberduck) - CC0"],
 "crack": ["تطقيط خشب", ["تطقيط", "خشب بيتكسر", "wood crack"], "fxp:n_crack_1.mp3", 'pack', 0.40, 1.0, "100 CC0 metal and wood SFX", "Thomas Deisz (rubberduck) - CC0"],
 "woodbreak": ["تكسير خشب", ["تكسير خشب", "خشب بيتكسر", "wood breaking"], "fxp:n_woodbreak_1.mp3", 'pack', 0.56, 1.0, "100 CC0 metal and wood SFX", "Thomas Deisz (rubberduck) - CC0"],
 "fall": ["سقوط", ["سقوط", "وقع", "falling", "fall"], "fxp:n_fall_1.mp3", 'pack', 1.07, 1.0, "75 CC0 breaking/falling/hit", "Thomas Deisz (rubberduck) - CC0"],
 "rockfall": ["حجارة بتقع", ["حجارة", "حجار", "صخور", "rockfall", "rocks"], "fxp:n_rockfall_1.mp3", 'pack', 0.92, 1.0, "75 CC0 breaking/falling/hit", "Thomas Deisz (rubberduck) - CC0"],
 "breaking": ["تكسير", ["تكسير", "انكسار", "breaking", "smash"], "fxp:n_breaking_1.mp3", 'pack', 1.06, 1.0, "75 CC0 breaking/falling/hit", "Thomas Deisz (rubberduck) - CC0"],
 "hit": ["ضربة", ["ضربة", "ضربه", "خبطة", "hit", "thud"], "fxp:n_hit_1.mp3", 'pack', 0.73, 1.0, "75 CC0 breaking/falling/hit", "Thomas Deisz (rubberduck) - CC0"],
 "hammer": ["شاكوش", ["شاكوش", "مطرقة", "مطرقه", "hammer"], "fxp:n_hammer_1.mp3", 'pack', 0.50, 1.0, "100 CC0 metal and wood SFX", "Thomas Deisz (rubberduck) - CC0"],
 "gong": ["جونج", ["جونج", "ناقوس", "gong"], "fxp:n_gong_1.mp3", 'pack', 1.42, 1.0, "100 CC0 SFX", "Thomas Deisz (rubberduck) - CC0"],
 "splash": ["رشة مية", ["رشة مية", "بخ ميه", "splash"], "fxp:n_splash_1.mp3", 'pack', 0.74, 1.0, "100 CC0 SFX", "Thomas Deisz (rubberduck) - CC0"],
 "coins": ["عملات", ["عملات", "فلوس", "جنيهات", "coins", "money"], "fxp:n_coins_1.mp3", 'pack', 0.41, 1.0, "80 CC0 RPG SFX", "Thomas Deisz (rubberduck) - CC0"],
 "gem": ["جوهرة", ["جوهرة", "جواهر", "gem"], "fxp:n_gem_1.mp3", 'pack', 0.40, 1.0, "80 CC0 RPG SFX", "Thomas Deisz (rubberduck) - CC0"],
 "stones": ["حجارة", ["حجارة", "طوب", "stones"], "fxp:n_stones_1.mp3", 'pack', 0.68, 1.0, "80 CC0 RPG SFX", "Thomas Deisz (rubberduck) - CC0"],
 "book": ["كتاب", ["كتاب", "كتب", "book"], "fxp:n_book_1.mp3", 'pack', 0.72, 1.0, "80 CC0 RPG SFX", "Thomas Deisz (rubberduck) - CC0"],
 "chains": ["سلاسل", ["سلسلة", "سلاسل", "chains"], "fxp:n_chains_1.mp3", 'pack', 0.51, 1.0, "80 CC0 RPG SFX", "Thomas Deisz (rubberduck) - CC0"],
 "sword": ["سيف", ["سيف", "سيوف", "blade", "sword"], "fxp:n_sword_1.mp3", 'pack', 0.40, 1.0, "80 CC0 RPG SFX", "Thomas Deisz (rubberduck) - CC0"],
 "spell": ["تعويذة", ["تعويذة", "تعويذه", "spell", "magic"], "fxp:n_spell_1.mp3", 'pack', 0.63, 1.0, "80 CC0 RPG SFX", "Thomas Deisz (rubberduck) - CC0"],
 "spellfire": ["نار سحرية", ["نار سحرية", "نار سحريه", "spell fire"], "fxp:n_spellfire_1.mp3", 'pack', 1.03, 1.0, "80 CC0 RPG SFX", "Thomas Deisz (rubberduck) - CC0"],
 "monster": ["وحش", ["وحش", "وحوش", "monster"], "fxp:n_monster_1.mp3", 'pack', 1.00, 1.0, "80 CC0 creature SFX", "Thomas Deisz (rubberduck) - CC0"],
 "roar": ["زئير", ["زئير", "زئر", "roar"], "fxp:n_roar_1.mp3", 'pack', 0.40, 1.0, "80 CC0 creature SFX", "Thomas Deisz (rubberduck) - CC0"],
 "grunt": ["زمجرة", ["زمجرة", "زمجره", "grunt", "growl"], "fxp:n_grunt_1.mp3", 'pack', 0.91, 1.0, "80 CC0 creature SFX", "Thomas Deisz (rubberduck) - CC0"],
 "alien": ["فضائي", ["فضائي", "كائن فضائي", "alien"], "fxp:n_alien_1.mp3", 'pack', 0.68, 1.0, "80 CC0 creature SFX", "Thomas Deisz (rubberduck) - CC0"],
 "troll": ["غول", ["غول", "ترول", "troll"], "fxp:n_troll_1.mp3", 'pack', 0.57, 1.0, "80 CC0 creature SFX", "Thomas Deisz (rubberduck) - CC0"],
 "hurt": ["تأوه", ["تأوه", "تأوه", "أه", "hurt", "ouch"], "fxp:n_hurt_1.mp3", 'pack', 0.50, 1.0, "80 CC0 creature SFX", "Thomas Deisz (rubberduck) - CC0"],
 "cough": ["كحة", ["كحة", "كحه", "cough"], "fxp:n_cough_1.mp3", 'pack', 0.43, 1.0, "80 CC0 creature SFX", "Thomas Deisz (rubberduck) - CC0"],
 "burp": ["تكريعة", ["تكريعة", "تكريعه", "burp"], "fxp:n_burp_1.mp3", 'pack', 0.69, 1.0, "80 CC0 creature SFX", "Thomas Deisz (rubberduck) - CC0"],
 "eating": ["أكل", ["أكل", "اكل", "مضغ", "eating", "chewing"], "fxp:n_eating_1.mp3", 'pack', 0.58, 1.0, "80 CC0 creature SFX", "Thomas Deisz (rubberduck) - CC0"],
 "snore": ["شخير", ["شخير", "بيشخر", "snore"], "fxp:n_snore_1.mp3", 'pack', 0.43, 1.0, "80 CC0 creature SFX", "Thomas Deisz (rubberduck) - CC0"],
 "breath": ["نفس ولهاث", ["نفس", "لهاث", "تنفس", "breath"], "fxp:n_breath_1.mp3", 'pack', 0.67, 1.0, "80 CC0 creature SFX", "Thomas Deisz (rubberduck) - CC0"],
 "weird": ["صوت غريب", ["غريب", "صوت غريب", "weird"], "fxp:n_weird_1.mp3", 'pack', 0.58, 1.0, "80 CC0 creature SFX", "Thomas Deisz (rubberduck) - CC0"],
 "bug": ["حشرات", ["حشرات", "حشره", "وزوز", "insects", "bug"], "fxp:n_bug_1.mp3", 'pack', 0.54, 1.0, "80 CC0 creature SFX", "Thomas Deisz (rubberduck) - CC0"],
 "cute": ["صوت لطيف", ["لطيف", "كائن لطيف", "cute"], "fxp:n_cute_1.mp3", 'pack', 0.40, 1.0, "80 CC0 creature SFX", "Thomas Deisz (rubberduck) - CC0"],
 "creature": ["كائن", ["كائن", "مخلوق", "creature"], "fxp:n_creature_1.mp3", 'pack', 0.64, 1.0, "80 CC0 RPG SFX", "Thomas Deisz (rubberduck) - CC0"],
 "creaturedie": ["موت كائن", ["موت الكائن", "creature die"], "fxp:n_creaturedie_1.mp3", 'pack', 1.03, 1.0, "80 CC0 RPG SFX", "Thomas Deisz (rubberduck) - CC0"],
 "scififx": ["مؤثر خيال علمي", ["خيال علمي", "ليزر", "فضاء", "scifi", "laser"], "fxp:n_scififx_1.mp3", 'pack', 0.69, 1.0, "60 CC0 Sci-Fi SFX", "Thomas Deisz (rubberduck) - CC0"],
 "amb_forest": ["خلفية غابة", ["غابة", "غابه", "forest", "jungle"], "fxp:n_amb_forest_1.mp3", 'pack', 10.09, 1.0, "100 CC0 SFX #2", "Thomas Deisz (rubberduck) - CC0"],
 "amb_machine": ["خلفية ماكينات", ["مصنع", "ماكينات", "factory", "machines"], "fxp:n_amb_machine_1.mp3", 'pack', 1.20, 1.0, "30 CC0 SFX loops", "Thomas Deisz (rubberduck) - CC0"],
 "amb_ambient": ["خلفية عامة", ["خلفية", "خلفيه", "ambient"], "fxp:n_amb_ambient_1.mp3", 'pack', 8.23, 1.0, "30 CC0 SFX loops", "Thomas Deisz (rubberduck) - CC0"],
 "amb_noise": ["تشويش خلفية", ["تشويش", "noise", "static"], "fxp:n_amb_noise_1.mp3", 'pack', 7.23, 1.0, "30 CC0 SFX loops", "Thomas Deisz (rubberduck) - CC0"],
 "amb_weird": ["خلفية غريبة", ["غريب", "weird ambience"], "fxp:n_amb_weird_1.mp3", 'pack', 1.15, 1.0, "30 CC0 SFX loops", "Thomas Deisz (rubberduck) - CC0"],
 "amb_water": ["خلفية مياه", ["مية جارية", "مياه", "water ambience"], "fxp:n_amb_water_1.mp3", 'pack', 6.37, 1.0, "100 CC0 SFX #2", "Thomas Deisz (rubberduck) - CC0"],
 "amb_city": ["خلفية مدينة", ["مدينة", "شارع", "city", "street"], "fxp:n_amb_city_1.mp3", 'pack', 16.67, 1.0, "100 CC0 SFX #2", "Thomas Deisz (rubberduck) - CC0"],
 "amb_build": ["خلفية ورشة بناء", ["بناء", "ورشة", "construction"], "fxp:n_amb_build_1.mp3", 'pack', 14.52, 1.0, "100 CC0 SFX #2", "Thomas Deisz (rubberduck) - CC0"],
 "stairs": ["صرير سلم", ["صرير سلم", "سلم بيزيق", "تزييق", "درج", "creaking stairs", "stairs creak"], "fxp:n_stairs_1.mp3", 'pack', 6.49, 1.0, "Tree Creaking", "Department64 (upload: AntumDeluge) - CC0"],
 "sing": ["غناء مرعب", ["غناء مرعب", "حد بيغني", "صوت بيغني", "بيغني", "يغني", "غنا", "أغنية رعب", "اغنية رعب", "eerie singing", "humming"], "fxp:n_sing_1.mp3", 'pack', 18.00, 1.0, "Ghostly Humming", "AuraVoice (Nocturnal_Vanguard) - CC0"],
 "chant": ["ترتيل مرعب", ["ترتيل", "تمتمة", "طلاسم", "chanting", "creepy chant"], "fxp:n_chant_1.mp3", 'pack', 18.00, 1.0, "Creepy Incoherent Chanting", "OpenGameArt contributor - CC0"],
 "ghostvoice": ["أصوات أشباح", ["أصوات أشباح", "اصوات اشباح", "همس", "أرواح", "ghost voices"], "fxp:n_ghostvoice_1.mp3", 'pack', 18.00, 1.0, "Ghost Voice Pack", "OpenGameArt contributor - CC0"],
}
FX.update(_FX48)
_FX48V = {
 "dishes": [_fxpv2("n_dishes_1.mp3", "أطباق 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_dishes_2.mp3", "أطباق 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_dishes_3.mp3", "أطباق 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_dishes_4.mp3", "أطباق 4", "Thomas Deisz (rubberduck) - CC0")],
 "pot": [_fxpv2("n_pot_1.mp3", "حلة 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_pot_2.mp3", "حلة 2", "Thomas Deisz (rubberduck) - CC0")],
 "paper": [_fxpv2("n_paper_1.mp3", "ورق 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_paper_2.mp3", "ورق 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_paper_3.mp3", "ورق 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_paper_4.mp3", "ورق 4", "Thomas Deisz (rubberduck) - CC0")],
 "keys": [_fxpv2("n_keys_1.mp3", "مفاتيح 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_keys_2.mp3", "مفاتيح 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_keys_3.mp3", "مفاتيح 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_keys_4.mp3", "مفاتيح 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_keys_5.mp3", "مفاتيح 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_keys_6.mp3", "مفاتيح 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_keys_7.mp3", "مفاتيح 7", "Thomas Deisz (rubberduck) - CC0")],
 "lock": [_fxpv2("n_lock_1.mp3", "قفل 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_lock_2.mp3", "قفل 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_lock_3.mp3", "قفل 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_lock_4.mp3", "قفل 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_lock_5.mp3", "قفل 5", "Thomas Deisz (rubberduck) - CC0")],
 "slam": [_fxpv2("n_slam_1.mp3", "باب بيتقفل بعنف 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_slam_2.mp3", "باب بيتقفل بعنف 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_slam_3.mp3", "باب بيتقفل بعنف 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_slam_4.mp3", "باب بيتقفل بعنف 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_slam_5.mp3", "باب بيتقفل بعنف 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_slam_6.mp3", "باب بيتقفل بعنف 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_slam_7.mp3", "باب بيتقفل بعنف 7", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_slam_8.mp3", "باب بيتقفل بعنف 8", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_slam_9.mp3", "باب بيتقفل بعنف 9", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_slam_10.mp3", "باب بيتقفل بعنف 10", "Thomas Deisz (rubberduck) - CC0")],
 "switch": [_fxpv2("n_switch_1.mp3", "مفتاح نور 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_switch_2.mp3", "مفتاح نور 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_switch_3.mp3", "مفتاح نور 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_switch_4.mp3", "مفتاح نور 4", "Thomas Deisz (rubberduck) - CC0")],
 "tools": [_fxpv2("n_tools_1.mp3", "عدة وشغل 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_tools_2.mp3", "عدة وشغل 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_tools_3.mp3", "عدة وشغل 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_tools_4.mp3", "عدة وشغل 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_tools_5.mp3", "عدة وشغل 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_tools_6.mp3", "عدة وشغل 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_tools_7.mp3", "عدة وشغل 7", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_tools_8.mp3", "عدة وشغل 8", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_tools_9.mp3", "عدة وشغل 9", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_tools_10.mp3", "عدة وشغل 10", "Thomas Deisz (rubberduck) - CC0")],
 "spring": [_fxpv2("n_spring_1.mp3", "سوستة 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spring_2.mp3", "سوستة 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spring_3.mp3", "سوستة 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spring_4.mp3", "سوستة 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spring_5.mp3", "سوستة 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spring_6.mp3", "سوستة 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spring_7.mp3", "سوستة 7", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spring_8.mp3", "سوستة 8", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spring_9.mp3", "سوستة 9", "Thomas Deisz (rubberduck) - CC0")],
 "machine": [_fxpv2("n_machine_1.mp3", "ماكينة 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_machine_2.mp3", "ماكينة 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_machine_3.mp3", "ماكينة 3", "Thomas Deisz (rubberduck) - CC0")],
 "metal": [_fxpv2("n_metal_1.mp3", "معدن 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_metal_2.mp3", "معدن 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_metal_3.mp3", "معدن 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_metal_4.mp3", "معدن 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_metal_5.mp3", "معدن 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_metal_6.mp3", "معدن 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_metal_7.mp3", "معدن 7", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_metal_8.mp3", "معدن 8", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_metal_9.mp3", "معدن 9", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_metal_10.mp3", "معدن 10", "Thomas Deisz (rubberduck) - CC0")],
 "wood": [_fxpv2("n_wood_1.mp3", "خشب 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_wood_2.mp3", "خشب 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_wood_3.mp3", "خشب 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_wood_4.mp3", "خشب 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_wood_5.mp3", "خشب 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_wood_6.mp3", "خشب 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_wood_7.mp3", "خشب 7", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_wood_8.mp3", "خشب 8", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_wood_9.mp3", "خشب 9", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_wood_10.mp3", "خشب 10", "Thomas Deisz (rubberduck) - CC0")],
 "crack": [_fxpv2("n_crack_1.mp3", "تطقيط خشب 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_crack_2.mp3", "تطقيط خشب 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_crack_3.mp3", "تطقيط خشب 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_crack_4.mp3", "تطقيط خشب 4", "Thomas Deisz (rubberduck) - CC0")],
 "woodbreak": [_fxpv2("n_woodbreak_1.mp3", "تكسير خشب 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_woodbreak_2.mp3", "تكسير خشب 2", "Thomas Deisz (rubberduck) - CC0")],
 "fall": [_fxpv2("n_fall_1.mp3", "سقوط 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_fall_2.mp3", "سقوط 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_fall_3.mp3", "سقوط 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_fall_4.mp3", "سقوط 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_fall_5.mp3", "سقوط 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_fall_6.mp3", "سقوط 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_fall_7.mp3", "سقوط 7", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_fall_8.mp3", "سقوط 8", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_fall_9.mp3", "سقوط 9", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_fall_10.mp3", "سقوط 10", "Thomas Deisz (rubberduck) - CC0")],
 "rockfall": [_fxpv2("n_rockfall_1.mp3", "حجارة بتقع 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_rockfall_2.mp3", "حجارة بتقع 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_rockfall_3.mp3", "حجارة بتقع 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_rockfall_4.mp3", "حجارة بتقع 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_rockfall_5.mp3", "حجارة بتقع 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_rockfall_6.mp3", "حجارة بتقع 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_rockfall_7.mp3", "حجارة بتقع 7", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_rockfall_8.mp3", "حجارة بتقع 8", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_rockfall_9.mp3", "حجارة بتقع 9", "Thomas Deisz (rubberduck) - CC0")],
 "breaking": [_fxpv2("n_breaking_1.mp3", "تكسير 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_breaking_2.mp3", "تكسير 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_breaking_3.mp3", "تكسير 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_breaking_4.mp3", "تكسير 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_breaking_5.mp3", "تكسير 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_breaking_6.mp3", "تكسير 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_breaking_7.mp3", "تكسير 7", "Thomas Deisz (rubberduck) - CC0")],
 "hit": [_fxpv2("n_hit_1.mp3", "ضربة 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hit_2.mp3", "ضربة 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hit_3.mp3", "ضربة 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hit_4.mp3", "ضربة 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hit_5.mp3", "ضربة 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hit_6.mp3", "ضربة 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hit_7.mp3", "ضربة 7", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hit_8.mp3", "ضربة 8", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hit_9.mp3", "ضربة 9", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hit_10.mp3", "ضربة 10", "Thomas Deisz (rubberduck) - CC0")],
 "hammer": [_fxpv2("n_hammer_1.mp3", "شاكوش 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hammer_2.mp3", "شاكوش 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hammer_3.mp3", "شاكوش 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hammer_4.mp3", "شاكوش 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hammer_5.mp3", "شاكوش 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hammer_6.mp3", "شاكوش 6", "Thomas Deisz (rubberduck) - CC0")],
 "gong": [_fxpv2("n_gong_1.mp3", "جونج 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_gong_2.mp3", "جونج 2", "Thomas Deisz (rubberduck) - CC0")],
 "splash": [_fxpv2("n_splash_1.mp3", "رشة مية 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_splash_2.mp3", "رشة مية 2", "Thomas Deisz (rubberduck) - CC0")],
 "coins": [_fxpv2("n_coins_1.mp3", "عملات 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_coins_2.mp3", "عملات 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_coins_3.mp3", "عملات 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_coins_4.mp3", "عملات 4", "Thomas Deisz (rubberduck) - CC0")],
 "gem": [_fxpv2("n_gem_1.mp3", "جوهرة 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_gem_2.mp3", "جوهرة 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_gem_3.mp3", "جوهرة 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_gem_4.mp3", "جوهرة 4", "Thomas Deisz (rubberduck) - CC0")],
 "stones": [_fxpv2("n_stones_1.mp3", "حجارة 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_stones_2.mp3", "حجارة 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_stones_3.mp3", "حجارة 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_stones_4.mp3", "حجارة 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_stones_5.mp3", "حجارة 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_stones_6.mp3", "حجارة 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_stones_7.mp3", "حجارة 7", "Thomas Deisz (rubberduck) - CC0")],
 "book": [_fxpv2("n_book_1.mp3", "كتاب 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_book_2.mp3", "كتاب 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_book_3.mp3", "كتاب 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_book_4.mp3", "كتاب 4", "Thomas Deisz (rubberduck) - CC0")],
 "chains": [_fxpv2("n_chains_1.mp3", "سلاسل 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_chains_2.mp3", "سلاسل 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_chains_3.mp3", "سلاسل 3", "Thomas Deisz (rubberduck) - CC0")],
 "sword": [_fxpv2("n_sword_1.mp3", "سيف 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_sword_2.mp3", "سيف 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_sword_3.mp3", "سيف 3", "Thomas Deisz (rubberduck) - CC0")],
 "spell": [_fxpv2("n_spell_1.mp3", "تعويذة 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spell_2.mp3", "تعويذة 2", "Thomas Deisz (rubberduck) - CC0")],
 "spellfire": [_fxpv2("n_spellfire_1.mp3", "نار سحرية 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spellfire_2.mp3", "نار سحرية 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spellfire_3.mp3", "نار سحرية 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spellfire_4.mp3", "نار سحرية 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spellfire_5.mp3", "نار سحرية 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spellfire_6.mp3", "نار سحرية 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_spellfire_7.mp3", "نار سحرية 7", "Thomas Deisz (rubberduck) - CC0")],
 "monster": [_fxpv2("n_monster_1.mp3", "وحش 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_monster_2.mp3", "وحش 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_monster_3.mp3", "وحش 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_monster_4.mp3", "وحش 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_monster_5.mp3", "وحش 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_monster_6.mp3", "وحش 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_monster_7.mp3", "وحش 7", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_monster_8.mp3", "وحش 8", "Ogrebane - CC0"), _fxpv2("n_monster_9.mp3", "وحش 9", "Ogrebane - CC0"), _fxpv2("n_monster_10.mp3", "وحش 10", "Ogrebane - CC0")],
 "roar": [_fxpv2("n_roar_1.mp3", "زئير 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_roar_2.mp3", "زئير 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_roar_3.mp3", "زئير 3", "Thomas Deisz (rubberduck) - CC0")],
 "grunt": [_fxpv2("n_grunt_1.mp3", "زمجرة 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_grunt_2.mp3", "زمجرة 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_grunt_3.mp3", "زمجرة 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_grunt_4.mp3", "زمجرة 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_grunt_5.mp3", "زمجرة 5", "Thomas Deisz (rubberduck) - CC0")],
 "alien": [_fxpv2("n_alien_1.mp3", "فضائي 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_alien_2.mp3", "فضائي 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_alien_3.mp3", "فضائي 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_alien_4.mp3", "فضائي 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_alien_5.mp3", "فضائي 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_alien_6.mp3", "فضائي 6", "Thomas Deisz (rubberduck) - CC0")],
 "troll": [_fxpv2("n_troll_1.mp3", "غول 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_troll_2.mp3", "غول 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_troll_3.mp3", "غول 3", "Thomas Deisz (rubberduck) - CC0")],
 "hurt": [_fxpv2("n_hurt_1.mp3", "تأوه 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hurt_2.mp3", "تأوه 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hurt_3.mp3", "تأوه 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hurt_4.mp3", "تأوه 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_hurt_5.mp3", "تأوه 5", "Thomas Deisz (rubberduck) - CC0")],
 "cough": [_fxpv2("n_cough_1.mp3", "كحة 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_cough_2.mp3", "كحة 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_cough_3.mp3", "كحة 3", "Thomas Deisz (rubberduck) - CC0")],
 "burp": [_fxpv2("n_burp_1.mp3", "تكريعة 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_burp_2.mp3", "تكريعة 2", "Thomas Deisz (rubberduck) - CC0")],
 "eating": [_fxpv2("n_eating_1.mp3", "أكل 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_eating_2.mp3", "أكل 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_eating_3.mp3", "أكل 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_eating_4.mp3", "أكل 4", "Thomas Deisz (rubberduck) - CC0")],
 "weird": [_fxpv2("n_weird_1.mp3", "صوت غريب 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_weird_2.mp3", "صوت غريب 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_weird_3.mp3", "صوت غريب 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_weird_4.mp3", "صوت غريب 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_weird_5.mp3", "صوت غريب 5", "Thomas Deisz (rubberduck) - CC0")],
 "bug": [_fxpv2("n_bug_1.mp3", "حشرات 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_bug_2.mp3", "حشرات 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_bug_3.mp3", "حشرات 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_bug_4.mp3", "حشرات 4", "Thomas Deisz (rubberduck) - CC0")],
 "cute": [_fxpv2("n_cute_1.mp3", "صوت لطيف 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_cute_2.mp3", "صوت لطيف 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_cute_3.mp3", "صوت لطيف 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_cute_4.mp3", "صوت لطيف 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_cute_5.mp3", "صوت لطيف 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_cute_6.mp3", "صوت لطيف 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_cute_7.mp3", "صوت لطيف 7", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_cute_8.mp3", "صوت لطيف 8", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_cute_9.mp3", "صوت لطيف 9", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_cute_10.mp3", "صوت لطيف 10", "Thomas Deisz (rubberduck) - CC0")],
 "creature": [_fxpv2("n_creature_1.mp3", "كائن 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_creature_2.mp3", "كائن 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_creature_3.mp3", "كائن 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_creature_4.mp3", "كائن 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_creature_5.mp3", "كائن 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_creature_6.mp3", "كائن 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_creature_7.mp3", "كائن 7", "Thomas Deisz (rubberduck) - CC0")],
 "creaturedie": [_fxpv2("n_creaturedie_1.mp3", "موت كائن 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_creaturedie_2.mp3", "موت كائن 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_creaturedie_3.mp3", "موت كائن 3", "Thomas Deisz (rubberduck) - CC0")],
 "scififx": [_fxpv2("n_scififx_1.mp3", "مؤثر خيال علمي 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_scififx_2.mp3", "مؤثر خيال علمي 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_scififx_3.mp3", "مؤثر خيال علمي 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_scififx_4.mp3", "مؤثر خيال علمي 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_scififx_5.mp3", "مؤثر خيال علمي 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_scififx_6.mp3", "مؤثر خيال علمي 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_scififx_7.mp3", "مؤثر خيال علمي 7", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_scififx_8.mp3", "مؤثر خيال علمي 8", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_scififx_9.mp3", "مؤثر خيال علمي 9", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_scififx_10.mp3", "مؤثر خيال علمي 10", "Thomas Deisz (rubberduck) - CC0")],
 "amb_forest": [_fxpv2("n_amb_forest_1.mp3", "خلفية غابة 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_forest_2.mp3", "خلفية غابة 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_forest_3.mp3", "خلفية غابة 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_forest_4.mp3", "خلفية غابة 4", "Thomas Deisz (rubberduck) - CC0")],
 "amb_machine": [_fxpv2("n_amb_machine_1.mp3", "خلفية ماكينات 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_machine_2.mp3", "خلفية ماكينات 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_machine_3.mp3", "خلفية ماكينات 3", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_machine_4.mp3", "خلفية ماكينات 4", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_machine_5.mp3", "خلفية ماكينات 5", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_machine_6.mp3", "خلفية ماكينات 6", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_machine_7.mp3", "خلفية ماكينات 7", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_machine_8.mp3", "خلفية ماكينات 8", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_machine_9.mp3", "خلفية ماكينات 9", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_machine_10.mp3", "خلفية ماكينات 10", "Thomas Deisz (rubberduck) - CC0")],
 "amb_ambient": [_fxpv2("n_amb_ambient_1.mp3", "خلفية عامة 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_ambient_2.mp3", "خلفية عامة 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_ambient_3.mp3", "خلفية عامة 3", "Thomas Deisz (rubberduck) - CC0")],
 "amb_noise": [_fxpv2("n_amb_noise_1.mp3", "تشويش خلفية 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_noise_2.mp3", "تشويش خلفية 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_noise_3.mp3", "تشويش خلفية 3", "Thomas Deisz (rubberduck) - CC0")],
 "amb_weird": [_fxpv2("n_amb_weird_1.mp3", "خلفية غريبة 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_weird_2.mp3", "خلفية غريبة 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_weird_3.mp3", "خلفية غريبة 3", "Thomas Deisz (rubberduck) - CC0")],
 "amb_water": [_fxpv2("n_amb_water_1.mp3", "خلفية مياه 1", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_water_2.mp3", "خلفية مياه 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_amb_water_3.mp3", "خلفية مياه 3", "Thomas Deisz (rubberduck) - CC0")],
 "stairs": [_fxpv2("n_stairs_1.mp3", "صرير سلم 1", "Department64 (upload: AntumDeluge) - CC0"), _fxpv2("n_stairs_2.mp3", "صرير سلم 2", "Thomas Deisz (rubberduck) - CC0"), _fxpv2("n_stairs_3.mp3", "صرير سلم 3", "Thomas Deisz (rubberduck) - CC0")],
}
for _k, _vv in _FX48V.items(): FX_VARIANTS[_k] = _vv

# ================= v127: real wolf + car horn embedded in fxdata.py (Pixabay Content License) =================
FX_VARIANTS['wolf'] = [
 ('emb:wolf2.mp3', 'https://pixabay.com/sound-effects/nature-wolf-howl-6310/', 'Wolf howl (wilderness)', 'freesound_community / NaturesTemper - Pixabay Content License'),
 ('emb:wolf3.mp3', 'https://pixabay.com/sound-effects/nature-realistic-wolf-howling-sound-effect-echoing-wild-call-sfx-444193/', 'Realistic Wolf Howling - Echoing Wild Call', 'PWLPL - Pixabay Content License'),
 ('emb:wolf4.mp3', 'https://pixabay.com/sound-effects/nature-wolf-howl-140235/', 'Wolf Howl (haunting)', 'Universfield - Pixabay Content License'),
]
# ================= v129: real horse neighs embedded in fxdata.py (Pixabay Content License) =================
FX_VARIANTS['horse'] = [
 ('emb:horse1.mp3', 'https://pixabay.com/sound-effects/nature-horse-neigh-390297/', 'Horse Neigh (short)', 'DRAGON-STUDIO - Pixabay Content License'),
 ('emb:horse2.mp3', 'https://pixabay.com/sound-effects/nature-neighing-of-a-horse-154724/', 'Neighing of a Horse (clear)', 'u_7bikmggkv2 - Pixabay Content License'),
]
try:
    from fxdata import EMB_FX as _EMB_FX
except Exception:
    _EMB_FX = {}
def _emb_file(fn):
    os.makedirs(MC, exist_ok=True)
    p = os.path.join(MC, "emb_" + fn)
    if not (os.path.exists(p) and os.path.getsize(p) > 1000):
        import base64 as _b64
        open(p, "wb").write(_b64.b64decode(_EMB_FX[fn]))
    return p
# ================= end v48 =================


# ================= v145: Stage A sounds (real recordings, CC0, source + licence on record) =================
FX.update({
 "streetcrowd": ["زحمة ناس", ["زحمه ناس", "زحمة شارع", "ناس في الشارع", "street crowd", "crowd noise"], "https://opengameart.org/sites/default/files/crowd_shouting.ogg", "https://opengameart.org/content/crowd-shoutingspeaking-ambience", 6.0, 0.55, "Crowd shouting/speaking ambience", "OpenGameArt - CC0"],
 "traffic": ["شارع وعربيات", ["زحمة عربيات", "مرور", "street traffic", "traffic noise"], "https://opengameart.org/sites/default/files/gatve%20Varniu_2.ogg", "https://opengameart.org/content/high-traffic-road-sounds", 8.0, 0.5, "High traffic road sounds", "OpenGameArt - CC0"],
 "pen": ["قلم على ورق", ["قلم", "كتابة بالقلم", "بيكتب", "pen on paper", "writing"], "https://opengameart.org/sites/default/files/pencil_write.ogg", "https://opengameart.org/content/pencil-sounds", 3.0, 1.0, "Pencil write", "OpenGameArt - CC0"],
 "dooropen": ["فتح الباب", ["فتح الباب", "الباب اتفتح", "door open"], "https://opengameart.org/sites/default/files/montageAudio-20120408%40130003.mp3", "https://opengameart.org/content/door-open-door-close", 3.0, 0.8, "Door open, door close", "OpenGameArt - CC0"],
 "fireworks": ["ألعاب نارية", ["العاب ناريه", "العاب نارية", "طوبة نار", "fireworks", "firecracker"], "https://opengameart.org/sites/default/files/25-CC0-bang-sfx.zip", "https://opengameart.org/content/25-cc0-bang-firework-sfx", 2.5, 0.85, "25 CC0 bang/firework SFX", "OpenGameArt - CC0"],
 "reload": ["تعبئة ذخيرة", ["ذخيره", "ذخيرة", "تعبئه", "تعبئة", "خرطوشه", "خرطوشة", "reload", "cock gun"], "https://opengameart.org/sites/default/files/assaultriflereload1_0.wav", "https://opengameart.org/content/gun-reload-sounds", 2.0, 0.9, "Assault rifle reload", "OpenGameArt - CC0"],
})
_STAGE_A = ("streetcrowd", "traffic", "pen", "dooropen", "fireworks", "reload")
# ================= end v145 =================

FXALIAS = {}
for _k, _v in FX.items():
    for _a in _v[1]: FXALIAS[_a.lower()] = _k
FXTAG = _re.compile(r"\[([^\]\n]{1,20})\]")
for _k, _v in {"steps":1.3,"water":0.9,"fire":0.9,"clock":1.5,"gun":1.5,"ding":1.5,"thunder":1.1,"typing":0.9,"crickets":0.7}.items():
    if _k in FX: FX[_k][5] = _v

def _dl(url):
    return urllib.request.urlopen(urllib.request.Request(url.replace(" ", "%20"), headers={"User-Agent": "futuretts/1.0"}), timeout=60).read()
def _fetch(url, raw):
    data = _dl(url)
    if url.lower().split("?")[0].endswith(".zip"):
        import io as _io, zipfile as _zf
        z = _zf.ZipFile(_io.BytesIO(data))
        names = sorted(n for n in z.namelist() if n.lower().endswith((".ogg", ".mp3", ".wav", ".flac")))
        if not names: raise RuntimeError("zip")
        data = z.read(names[0]); raw = raw + os.path.splitext(names[0])[1]
    open(raw, "wb").write(data); return raw
_last_fx = {}
def _pick_fx(k):
    n = len(FX_VARIANTS.get(k) or [])
    if n <= 1: return 0
    prev = _last_fx.get(k); i = _random.randrange(n)
    if prev is not None and i == prev: i = (i + 1) % n
    _last_fx[k] = i; return i
_last_track = {}
def _pick_track(k):
    n = len(TRACKS.get(k) or [])
    if n <= 1: return 0
    prev = _last_track.get(k); i = _random.randrange(n)
    if prev is not None and i == prev: i = (i + 1) % n
    _last_track[k] = i; return i
_KM = "https://incompetech.com/music/royalty-free/mp3-royaltyfree/"
_KP = "https://incompetech.com/music/royalty-free/music.html"
_KC = "Kevin MacLeod (incompetech.com) - CC BY 4.0"
import urllib.parse as _up
_KM_SET = {'funny': ['Sneaky Snitch', 'Monkeys Spinning Monkeys', 'Fluffing a Duck', 'Scheming Weasel faster', 'Wallpaper', 'Fig Leaf Times Two'], 'epic': ['Heroic Age', 'Crusade', 'Rynos Theme', 'Five Armies', 'Curse of the Scarab', 'Impact Prelude', 'Long Road Ahead'], 'battle': ['Volatile Reaction', 'Killers', 'Five Armies', 'Impact Prelude'], 'jazz': ['Smooth Lovin', 'Bossa Antigua', 'Local Forecast - Elevator', 'AcidJazz', 'Backbay Lounge', 'Cool Vibes', 'Hard Boiled', 'Sidewalk Shade', 'Apero Hour'], 'horror': ['Ossuary 1 - A Beginning', 'Anguish', 'Crypto', 'Anxiety', 'Darkest Child', 'The House of Leaves', 'Long Note One'], 'calm': ['Easy Lemon', 'Carefree', 'Meditation Impromptu 01', 'Windswept', 'Almost in F', 'Deliberate Thought'], 'energetic': ['Hot Pursuit', 'Faster Does It', 'Take the Lead', 'Pump', 'Rocket Power', 'Voltaic'], 'adventure': ['Pamgaea', 'Achaidh Cheide', 'Master of the Feast', 'Folk Round'], 'romantic': ['Air Prelude'], 'sad': ['Heartbreaking', 'Sad Trio'], 'kids': ['Life of Riley', 'Happy Happy Game Show'], 'scifi': ['Space Fighter Loop', 'Floating Cities'], 'suspense': ['Investigations', 'Spy Glass', 'Dark Fog', 'Deadly Roulette'], 'detective': ['Investigations', 'Spy Glass'], 'drama': ['Curse of the Scarab'], 'victory': ['Fanfare for Space']}
for k, ns in _KM_SET.items():
    TRACKS[k] = TRACKS.get(k, []) + [[_KM + _up.quote(n) + '.mp3', _KP, n, _KC] for n in ns]
# ================= v49: long background beds (Kevin MacLeod, CC BY 4.0) =================
_BEDS = {
 'horror': [
  ('Deep Noise.mp3', 'Deep Noise'),
  ('Unnatural Situation.mp3', 'Unnatural Situation'),
  ('Darkening Developments.mp3', 'Darkening Developments'),
  ('Static Motion.mp3', 'Static Motion'),
  ('Dreamlike.mp3', 'Dreamlike'),
  ('Night of Chaos.mp3', 'Night of Chaos'),
  ('Spider Eyes.mp3', 'Spider Eyes'),
  ('Awkward Meeting.mp3', 'Awkward Meeting'),
  ('Very Low Note.mp3', 'Very Low Note'),
  ('Phantasm.mp3', 'Phantasm'),
  ('Tenebrous Brothers Carnival - Act One.mp3', 'Tenebrous Brothers Carnival - Act One'),
  ('Ossuary 6 - Air.mp3', 'Ossuary 6 - Air'),
  ('Day of Chaos.mp3', 'Day of Chaos'),
  ('Interloper.mp3', 'Interloper'),
  ('Ice Demon.mp3', 'Ice Demon'),
  ('Gathering Darkness.mp3', 'Gathering Darkness'),
  ('Digital Bark.mp3', 'Digital Bark'),
  ('Bent and Broken.mp3', 'Bent and Broken'),
  ('Decay.mp3', 'Decay'),
  ('Evening of Chaos.mp3', 'Evening of Chaos'),
  ('Gagool.mp3', 'Gagool'),
  ('Controlled Chaos.mp3', 'Controlled Chaos'),
  ('The Second Coming - Instrumental.mp3', 'The Second Coming Instrumental'),
  ('The Second Coming.mp3', 'The Second Coming'),
  ('Blue Sizzle.mp3', 'Blue Sizzle'),
  ('Horror_Spacial Winds.mp3', 'Spacial Winds'),
  ('Zombie Chase.mp3', 'Zombie Chase'),
  ('Sunset at Glengorm.mp3', 'Sunset at Glengorm'),
  ('Asian Drums.mp3', 'Asian Drums'),
  ('Come Play with Me.mp3', 'Come Play with Me'),
  ('Night Break.mp3', 'Night Break'),
  ('Impromptu in Blue.mp3', 'Impromptu in Blue'),
  ('Seven March.mp3', 'Seven March'),
  ('The Machine Thinks.mp3', 'The Machine Thinks'),
  ('Classic Horror 3.mp3', 'Classic Horror 3'),
  ('It is Lost.mp3', 'It is Lost'),
  ('Tenebrous Brothers Carnival - Intermission.mp3', 'Tenebrous Brothers Carnival - Intermission'),
  ('Tenebrous Brothers Carnival - Act Three.mp3', 'Tenebrous Brothers Carnival - Act Three'),
  ('Martian Cowboy.mp3', 'Martian Cowboy'),
  ('Shamanistic.mp3', 'Shamanistic'),
  ('Ghostpocalypse - 4 Temptress.mp3', 'Ghostpocalypse - 4 Temptress'),
  ('The Chamber.mp3', 'The Chamber'),
  ('Unlight.mp3', 'Unlight'),
  ('Road to Hell.mp3', 'Road to Hell'),
  ('Fantastic Dim Bar.mp3', 'Fantastic Dim Bar'),
  ('Intrepid.mp3', 'Intrepid'),
  ('Satiate Percussion.mp3', 'Satiate - only percussion'),
  ('Aftermath.mp3', 'Aftermath'),
  ('Darkest Child var A.mp3', 'Darkest Child var A'),
  ('The Dread.mp3', 'The Dread'),
  ('Oppressive Gloom.mp3', 'Oppressive Gloom'),
  ('Tenebrous Brothers Carnival - Snake Lady.mp3', 'Tenebrous Brothers Carnival - Snake Lady'),
  ('Arcadia.mp3', 'Arcadia'),
  ('Private Reflection.mp3', 'Private Reflection'),
  ('Classic Horror 1.mp3', 'Classic Horror 1')
 ],
 'suspense': [
  ('Zombie Hoodoo.mp3', 'Zombie Hoodoo'),
  ('Tenebrous Brothers Carnival - Mermaid.mp3', 'Tenebrous Brothers Carnival - Mermaid'),
  ('Land of Phantoms.mp3', 'Land of Phantoms'),
  ('Overriding Concern.mp3', 'Overriding Concern'),
  ('Texture for Violincello and Pianoforte No. 2.mp3', 'Texture for Violincello and Pianoforte No. 2'),
  ('Thunder Dreams.mp3', 'Thunder Dreams'),
  ('Himalayan Atmosphere.mp3', 'Himalayan Atmosphere'),
  ('Right Behind You.mp3', 'Right Behind You'),
  ('Lost Frontier.mp3', 'Lost Frontier'),
  ('Redletter.mp3', 'Redletter'),
  ('Blue Feather.mp3', 'Blue Feather'),
  ('Fire Prelude.mp3', 'Fire Prelude'),
  ('Dama-May.mp3', 'Dama-May'),
  ('Controlled Chaos - no percussion.mp3', 'Controlled Chaos - no percussion'),
  ('Hush.mp3', 'Hush'),
  ('Dances and Dames.mp3', 'Dances and Dames'),
  ('Phantom from Space.mp3', 'Phantom from Space'),
  ('Impending Boom.mp3', 'Impending Boom'),
  ('Constance.mp3', 'Constance'),
  ('Ghostpocalypse - 2 The Call.mp3', 'Ghostpocalypse - 2 The Call'),
  ('March of the Mind.mp3', 'March of the Mind'),
  ('Exotic Battle.mp3', 'Exotic Battle'),
  ('Gloom Horizon.mp3', 'Gloom Horizon'),
  ('Nerves.mp3', 'Nerves'),
  ('Overworld.mp3', 'Overworld'),
  ('Drums of the Deep.mp3', 'Drums of the Deep'),
  ('Confused State.mp3', 'Confused State'),
  ('Shadowlands 5 - Antechamber.mp3', 'Shadowlands 5 - Antechamber'),
  ('Enter the Maze.mp3', 'Enter the Maze'),
  ('Love Song.mp3', 'Love Song'),
  ('BlockMan.mp3', 'BlockMan'),
  ('Nervous Piano.mp3', 'Nervous'),
  ('Simplex.mp3', 'Simplex'),
  ('Devastation and Revenge.mp3', 'Devastation and Revenge'),
  ('Lord of the Land.mp3', 'Lord of the Land')
 ],
 'drama': [
  ('Lasting Hope.mp3', 'Lasting Hope'),
  ('Ignosi.mp3', 'Ignosi'),
  ('Final Count.mp3', 'Final Count'),
  ('Gnarled Situation.mp3', 'Gnarled Situation'),
  ('Hall of the Mountain King.mp3', 'Hall of the Mountain King'),
  ('Rocket.mp3', 'Rocket'),
  ('Club Diver.mp3', 'Club Diver'),
  ('Industrial Revolution.mp3', 'Industrial Revolution'),
  ('Full On.mp3', 'Full On'),
  ('Steel Rods.mp3', 'Steel Rods'),
  ('Bet You Can ver 2.mp3', 'Bet You Can ver 2'),
  ('Death of Kings.mp3', 'Death of Kings'),
  ('Big Mojo.mp3', 'Big Mojo'),
  ('Mary Celeste.mp3', 'Mary Celeste'),
  ('Video Dungeon Boss.mp3', 'Video Dungeon Boss'),
  ('Loss.mp3', 'Loss'),
  ('Funeral March for Brass.mp3', 'Funeral March for Brass'),
  ('Serene.mp3', 'Serene'),
  ('Black Vortex.mp3', 'Black Vortex'),
  ('Darkness is Coming.mp3', 'Darkness is Coming'),
  ('Sinfonia Number 5.mp3', 'Sinfonia Number 5'),
  ('Ujangong Mix.mp3', 'Ujangong Mix'),
  ('Night on the Docks - Sax.mp3', 'Night on the Docks - Sax'),
  ('Night on the Docks - Trumpet.mp3', 'Night on the Docks - Trumpet'),
  ('Night on the Docks.mp3', 'Night on the Docks - Piano'),
  ('MTA.mp3', 'MTA'),
  ('Some Amount of Evil.mp3', 'Some Amount of Evil'),
  ('The Path of the Goblin King v2.mp3', 'The Path of the Goblin King v2'),
  ('Iron Horse - Distressed.mp3', 'Iron Horse - Distressed'),
  ('Spy Groove.mp3', 'Spy Groove')
 ],
 'sad': [
  ('Trio for Piano, Cello, and Clarinet.mp3', 'Trio for Piano, Cello, and Clarinet'),
  ('Blue Paint.mp3', 'Blue Paint'),
  ('With Regards.mp3', 'With Regards'),
  ('The Parting.mp3', 'The Parting'),
  ('Amazing Grace 2011.mp3', 'Amazing Grace 2011'),
  ('Memory Lane.mp3', 'Memory Lane'),
  ('Stages of Grief.mp3', 'Stages of Grief'),
  ('Bittersweet.mp3', 'Bittersweet'),
  ('Peaceful Desolation.mp3', 'Peaceful Desolation'),
  ('Feather Waltz.mp3', 'Feather Waltz'),
  ('Teller of the Tales.mp3', 'Teller of the Tales'),
  ('Nu Flute.mp3', 'Nu Flute'),
  ('DD Groove.mp3', 'DD Groove'),
  ('Danse Morialta.mp3', 'Danse Morialta'),
  ('Immersed.mp3', 'Immersed'),
  ('Ghostpocalypse - 3 Road of Trials.mp3', 'Ghostpocalypse - 3 Road of Trials'),
  ('Reminiscing.mp3', 'Reminiscing'),
  ('Morning.mp3', 'Morning'),
  ('Impromptu in Quarter Comma Meantone.mp3', 'Impromptu in Quarter Comma Meantone'),
  ('Townie Loop.mp3', 'Townie Loop'),
  ('Avec Soin.mp3', 'Avec Soin'),
  ('Water Lily.mp3', 'Water Lily'),
  ('Winter Reflections.mp3', 'Winter Reflections'),
  ('Gymnopedie No 2.mp3', 'Gymnopedie No. 2'),
  ('Cattails.mp3', 'Cattails')
 ],
 'battle': [
  ('Movement Proposition.mp3', 'Movement Proposition'),
  ('Cut and Run.mp3', 'Cut and Run'),
  ('Militaire Electronic.mp3', 'Militaire Electronic'),
  ('In a Heartbeat.mp3', 'In a Heartbeat'),
  ('Exciting Trailer.mp3', 'Exciting Trailer'),
  ('All This.mp3', 'All This'),
  ('Stoneworld Battle.mp3', 'Stoneworld Battle'),
  ('El Magicia.mp3', 'El Magicia'),
  ('The Complex.mp3', 'The Complex'),
  ('Cognitive Dissonance.mp3', 'Cognitive Dissonance'),
  ('Harmful or Fatal.mp3', 'Harmful or Fatal'),
  ('Enigma.mp3', 'Enigma'),
  ('Cortosis.mp3', 'Cortosis'),
  ('Exhilarate.mp3', 'Exhilarate'),
  ('Noise Attack.mp3', 'Noise Attack'),
  ('Jet Fueled Vixen.mp3', 'Jet Fueled Vixen'),
  ('Gearhead.mp3', 'Gearhead'),
  ('Ouroboros.mp3', 'Ouroboros'),
  ('Cool Hard Facts.mp3', 'Cool Hard Facts'),
  ('Chase.mp3', 'Chase'),
  ('Neolith.mp3', 'Neolith'),
  ('Death and Axes.mp3', 'Death and Axes'),
  ('Go Cart - Drop Mix.mp3', 'Go Cart - Drop Mix'),
  ('Darkling.mp3', 'Darkling'),
  ('rock hybrid.mp3', 'Rock Hybrid')
 ],
 'epic': [
  ('At Launch.mp3', 'At Launch'),
  ('Egmont Overture Finale.mp3', 'Egmont Overture Finale'),
  ('Gaslamp Funworks.mp3', 'Gaslamp Funworks'),
  ('Thaxted.mp3', 'Thaxted (Holst)'),
  ('Wagner Bridal Chorus.mp3', 'Wagner Bridal Chorus'),
  ('Reign.mp3', 'Reign'),
  ('Second Coming - no percussion.mp3', 'Second Coming - no percussion'),
  ('Mistake the Getaway.mp3', 'Mistake the Getaway'),
  ('Ghostpocalypse - 7 Master.mp3', 'Ghostpocalypse - 7 Master'),
  ('Tempting Secrets.mp3', 'Tempting Secrets'),
  ('Procession of the King.mp3', 'Procession of the King'),
  ('Rising Game.mp3', 'Rising Game'),
  ('The Descent.mp3', 'The Descent'),
  ('Serpentine Trek.mp3', 'Serpentine Trek'),
  ('Hitman.mp3', 'Hitman'),
  ('Americana.mp3', 'Americana'),
  ('For the Fallen.mp3', 'For the Fallen'),
  ('Truth of the Legend.mp3', 'Truth of the Legend'),
  ('Urban Gauntlet.mp3', 'Urban Gauntlet'),
  ('Clenched Teeth.mp3', 'Clenched Teeth'),
  ('Undaunted.mp3', 'Undaunted'),
  ('Minima.mp3', 'Minima'),
  ('Hero Down.mp3', 'Hero Down'),
  ('Our Story Begins.mp3', 'Our Story Begins'),
  ('Pennsylvania Rose.mp3', 'Pennsylvania Rose')
 ],
 'news': [
  ('Quirky Dog.mp3', 'Quirky Dog'),
  ('Aerosol of my Love.mp3', 'Aerosol of my Love'),
  ('Werq.mp3', 'Werq'),
  ('Laser Groove.mp3', 'Laser Groove'),
  ('New Friendly.mp3', 'New Friendly'),
  ('Voxel Revolution.mp3', 'Voxel Revolution'),
  ('Chipper Doodle v2.mp3', 'Chipper Doodle v2'),
  ('Comin Round the Mountain.mp3', 'Comin Round the Mountain'),
  ('Newer Wave.mp3', 'Newer Wave'),
  ('Glitter Blast.mp3', 'Glitter Blast'),
  ('Neon Laser Horizon.mp3', 'Neon Laser Horizon'),
  ('Space 1990-B.mp3', 'Space 1990-B'),
  ('Blippy Trance.mp3', 'Blippy Trance'),
  ('Loopster.mp3', 'Loopster'),
  ('Protofunk.mp3', 'Protofunk'),
  ('Delightful D.mp3', 'Delightful D'),
  ('Enter the Party.mp3', 'Enter the Party'),
  ('Bummin on Tremelo.mp3', 'Bummin on Tremelo'),
  ('Bit Shift.mp3', 'Bit Shift'),
  ('Killing Time.mp3', 'Killing Time')
 ],
 'energetic': [
  ('Motivator.mp3', 'Motivator'),
  ("Sergio's Magic Dustbin.mp3", "Sergio's Magic Dustbin"),
  ('Cruising for Goblins.mp3', 'Cruising for Goblins'),
  ('Blipotron.mp3', 'Blipotron'),
  ('Electrodoodle.mp3', 'Electrodoodle'),
  ('Super Friendly.mp3', 'Super Friendly'),
  ('Malt Shop Bop.mp3', 'Malt Shop Bop'),
  ('Sock Hop.mp3', 'Sock Hop'),
  ('Pinball Spring 160.mp3', 'Pinball Spring 160'),
  ('Salty Ditty.mp3', 'Salty Ditty'),
  ('Cyborg Ninja.mp3', 'Cyborg Ninja'),
  ('Desert of Lost Souls.mp3', 'Desert of Lost Souls'),
  ('Jaunty Gumption.mp3', 'Jaunty Gumption'),
  ('Laserpack.mp3', 'Laserpack'),
  ('Chipper Doodle.mp3', 'Chipper Doodle')
 ],
}
_MISFILED = {
 'horror': {"Dreamlike","Sunset at Glengorm","Impromptu in Blue","Arcadia","Private Reflection","Asian Drums","Shamanistic","Martian Cowboy","Blue Sizzle","Satiate - only percussion","Seven March","Intrepid","Fantastic Dim Bar","Digital Bark"},
 'suspense': {"Love Song","BlockMan","Overworld","Dances and Dames","Blue Feather","Dama-May","Fire Prelude","Redletter","Constance","Simplex"},
 'drama': {"Rocket","Club Diver","Industrial Revolution","Full On","Steel Rods","Bet You Can ver 2","Big Mojo","MTA","Spy Groove","Ujangong Mix","Video Dungeon Boss","Night on the Docks - Sax","Night on the Docks - Trumpet","Night on the Docks - Piano","Some Amount of Evil","The Path of the Goblin King v2"},
}
for _mk, _bad in _MISFILED.items():
    if _mk in _BEDS:
        _BEDS[_mk] = [x for x in _BEDS[_mk] if x[1] not in _bad]

for _bk, _bv in _BEDS.items():
    TRACKS[_bk] = TRACKS.get(_bk, []) + [[_KM + _up.quote(_fn), _KP, _ti, _KC] for _fn, _ti in _bv]
_BED_N = sum(len(v) for v in _BEDS.values())
def asset(kind, key, idx=0):
    os.makedirs(MC, exist_ok=True)
    out = f"{MC}/{kind}_{key}_{idx}.mp3"
    if os.path.exists(out) and os.path.getsize(out) > 1000: return out
    with _mlock:
        if os.path.exists(out) and os.path.getsize(out) > 1000: return out
        raw = f"{MC}/{kind}_{key}_{idx}.src"
        if kind == "m":
            open(raw, "wb").write(_dl(TRACKS[key][idx][0]))
            args = ["ffmpeg","-v","error","-y","-i",raw,"-t","150","-ac","2","-ar","44100","-b:a","64k",out]
        else:
            _vv = FX_VARIANTS.get(key)
            _src = _vv[idx % len(_vv)][0] if _vv else FX[key][2]
            if str(_src).startswith("emb:"):
                raw = _emb_file(_src[4:])
                args = ["ffmpeg","-v","error","-y","-i",raw,"-af","silenceremove=start_periods=1:start_silence=0.05:start_threshold=-45dB","-t",str(FX[key][4]),"-ac","2","-ar","44100","-b:a","96k",out]
            elif str(_src).startswith("fxp:"):
                _fn = _src[4:]
                raw = _fxp_file(_fn)
                _g = _FXP_GAIN.get(_fn, 1.0)
                _sk = _FXP_SEEK.get(_fn, 0)
                args = ["ffmpeg","-v","error","-y"] + (["-ss", str(_sk)] if _sk else []) + ["-i",raw,"-af","silenceremove=start_periods=1:start_silence=0.05:start_threshold=-45dB,volume=%.3f" % _g,"-t",str(FX[key][4]),"-ac","2","-ar","44100","-b:a","96k",out]
            else:
                raw = _fetch(_src, raw)
                if key == "steps":
                    args = ["ffmpeg","-v","error","-y","-i",raw,"-filter_complex","[0:a]asplit=4[a][b][c][d];[b]adelay=450|450[b1];[c]adelay=900|900[c1];[d]adelay=1350|1350[d1];[a][b1][c1][d1]amix=inputs=4:normalize=0","-ac","2","-ar","44100","-b:a","96k",out]
                else:
                    args = ["ffmpeg","-v","error","-y","-i",raw,"-af","silenceremove=start_periods=1:start_silence=0.05:start_threshold=-45dB","-t",str(FX[key][4]),"-ac","2","-ar","44100","-b:a","96k",out]
        subprocess.run(args, check=True, capture_output=True, timeout=180)
        if not str(raw).startswith(_fxp_dir()):
            try: os.remove(raw)
            except Exception: pass
    return out
_AN = str.maketrans({"أ":"ا","إ":"ا","آ":"ا","ى":"ي","ة":"ه"})
def _anorm(s): return _re.sub("[\u064B-\u0652\u0640]", "", s).translate(_AN).lower()
_AFX_STEMS = [
 ("thunder", ["رعد", "برق", "thunder"]),
 ("evil", ["ضحكه شريره", "ضحكة شريرة"]),
 ("laugh", ["ضحك", "ضحكه", "يضحك", "laugh", "giggle"]),
 ("scream", ["صرخه", "صرخ", "scream"]),
 ("clock", ["ساعه", "تكتكه", "clock"]),
 ("explosion", ["انفجار", "انفجر", "explosion"]),
 ("gun", ["طلقه", "رصاص", "رصاصه", "gunshot"]),
 ("cat", ["قطه", "قطط", "مواء", "meow"]),
 ("phone", ["جرس الباب", "doorbell", "door bell"]),
 ("bell", ["جرس", "اجراس", "bell"]),
 ("door", ["باب", "ابواب", "خبط", "طرق الباب", "door", "knock"]),
 ("steps", ["خطوات", "خطوه", "خطوة", "footstep", "footsteps", "steps"]),
 ("wind", ["ريح", "رياح", "هبه هوا", "wind", "breeze"]),
 ("applause", ["تصفيق", "صفق", "applause", "clapping"]),
 ("rain", ["مطر", "امطار", "شتا", "تمطر", "rain"]),
 ("birds", ["عصافير", "عصفور", "طيور", "طير", "طائر", "زقزقه", "bird", "birds"]),
 ("car", ["سياره", "سيارات", "عربيه", "عربية", "car"]),
 ("water", ["قطرات", "مياه", "ميه", "ماء", "نهر", "water", "drip"]),
 ("fire", ["نار", "نيران", "حريق", "لهب", "fire"]),
 ("heartbeat", ["نبض", "دقات القلب", "heartbeat"]),
 ("typing", ["كتابه", "كيبورد", "typing", "keyboard"]),
 ("siren", ["سارينه", "صافره انذار", "siren"]),
 ("alarm", ["منبه", "انذار", "alarm"]),
 ("cheer", ["هتاف", "تشجيع", "cheer", "cheering"]),
 ("magic", ["سحر", "تعويذ", "magic", "spell"]),
 ("dog", ["كلب", "نباح", "dog", "bark"]),
 ("dogs", ["كلاب", "نباح كلاب", "dogs"]),
 ("horse", ["حصان", "خيل", "horse"]),
 ("glass", ["زجاج", "تكسير", "glass"]),
 ("crickets", ["صراصير", "صرصور", "crickets"]),
 ("wolf", ["ذيب", "ذئب", "عواء", "wolf"]),
 ("bull", ["ثور", "ثيران", "بطوره", "bull"]),
 ("camera", ["كاميرا", "camera"]),
 ("static", ["تشويش", "راديو", "static"]),
 ("horn", ["كلاكس", "بوق", "horn"]),

  ("sing", ["\u0628\u064a\u063a\u0646\u064a", "\u064a\u063a\u0646\u064a", "\u0628\u062a\u063a\u0646\u064a", "\u063a\u0646\u0627", "\u063a\u0646\u0627\u0621", "\u0645\u063a\u0646\u064a", "singing", "sings"]),
 ("crack", ["\u062a\u0632\u064a\u064a\u0642", "\u064a\u0632\u064a\u0642", "\u0635\u0631\u064a\u0631", "\u0635\u0631\u0635\u0631\u0629", "\u062a\u0637\u0642\u064a\u0637"]),
 ("chains", ["\u0633\u0644\u0627\u0633\u0644", "\u0633\u0644\u0633\u0644\u0629", "chains"]),
 ("creature", ["\u0643\u0627\u0626\u0646", "\u0645\u062e\u0644\u0648\u0642", "creature"]),
 ("ghostvoice", ["\u0623\u0634\u0628\u0627\u062d", "\u0627\u0634\u0628\u0627\u062d", "\u0623\u0631\u0648\u0627\u062d", "\u0627\u0631\u0648\u0627\u062d", "\u0647\u0645\u0633"]),
 ("wolf", ["\u0639\u0648\u0627\u0621", "\u0630\u0626\u0628", "\u0630\u064a\u0628", "wolf"]),
 ("bull", ["\u062b\u0648\u0631", "\u062b\u064a\u0631\u0627\u0646", "\u0628\u0637\u0648\u0631\u0647", "bull"]),
('rooster', ['ديك', 'ديوك', 'ديكه', 'صياح', 'يصيح', 'كوكوكو', 'rooster']),
 ('chicken', ['دجاجه', 'دجاج', 'فرخه', 'فراخ', 'كتكوت', 'كتاكيت', 'قوقاه', 'chicken', 'hen']),
 ('cow', ['بقره', 'بقر', 'خوار', 'تخور', 'جاموسه', 'cow', 'moo']),
 ('sheep', ['خروف', 'خرفان', 'غنمه', 'غنم', 'نعجه', 'مأمأه', 'sheep', 'baa']),
 ('goat', ['ماعز', 'معيز', 'عنزه', 'جدي', 'ثغاء', 'goat']),
 ('neigh', ['صهيل', 'يصهل', 'صهيل الحصان', 'neigh']),
 ('donkey', ['حمار', 'حمير', 'نهيق', 'ينهق', 'donkey']),
 ('camel', ['جمل', 'جمال', 'ناقه', 'رغاء', 'camel']),
 ('lion', ['اسد', 'لبوه', 'سبع', 'زئير', 'يزأر', 'lion', 'roar']),
 ('tiger', ['نمر', 'نمور', 'ببر', 'tiger']),
 ('elephant', ['فيل', 'فيله', 'افيال', 'نهيم', 'elephant']),
 ('monkey', ['قرد', 'قرود', 'monkey']),
 ('gorilla', ['غوريلا', 'gorilla']),
 ('bear', ['دب', 'دبه', 'دببه', 'bear']),
 ('bat', ['خفاش', 'خفافيش', 'bat']),
 ('penguin', ['بطريق', 'بطاريق', 'penguin']),
 ('frog', ['ضفدع', 'ضفادع', 'نقيق', 'ينق', 'frog']),
 ('grasshopper', ['جراده', 'جراد', 'grasshopper']),
 ('mouse', ['فار', 'فئران', 'mouse']),
 ('rabbit', ['ارنب', 'ارانب', 'rabbit']),
 ('yak', ['ياك', 'yak']),
 ('quail', ['سمان', 'سمانه', 'quail']),
 ('vulture', ['نسر', 'نسور', 'vulture']),
 ('hawk', ['صقر', 'صقور', 'شاهين', 'hawk']),
 ('crow', ['غراب', 'غربان', 'نعيق', 'crow', 'raven']),
 ('seagull', ['نورس', 'طيور النورس', 'seagull']),
 ('duck', ['بطه', 'بط', 'بطوط', 'بطبطه', 'duck', 'quack']),
 ('turkey', ['ديك رومي', 'تركي', 'turkey']),
 ('peacock', ['طاووس', 'peacock']),
 ('chirp', ['زقزقه', 'تغريد', 'يغرد', 'chirp']),
 ('wings', ['رفرفه', 'اجنحه', 'wings']),
 ('trex', ['ديناصور', 'ديناصورات', 'تي ريكس', 'dinosaur', 'trex']),
 ('scream', ['صرخه', 'صرخات', 'صراخ', 'يصرخ', 'صرخ', 'زعيق', 'عويل', 'scream', 'shriek']),
 ('ghost', ['شبح', 'اشباح', 'ارواح', 'همس', 'جني', 'ghost', 'whisper']),
 ('creak', ['صرير', 'يصر', 'باب قديم', 'creak']),
 ('mummy', ['مومياء', 'زومبي', 'zombie', 'mummy']),
 ('monsterlaugh', ['ضحكه وحش', 'monster laugh']),
 ('subscribe', ['اشتراك', 'سبسكرايب', 'subscribe']),
 ('like', ['لايك', 'لايكات', 'اعجاب', 'like']),
 ('pop', ['بوب', 'فرقعه', 'pop', 'blop']),
 ('msg', ['رساله', 'مسج', 'message', 'sms']),
 ('musicbox', ['صندوق موسيقي', 'علبه موسيقي', 'music box']),
 ('punch', ['لكمه', 'ضربه', 'خناقه', 'punch']),
 ('whip', ['كرباج', 'سوط', 'whip']),
 ('balloon', ['بالون', 'balloon']),
 ('storm', ['عاصفه', 'امطار غزيره', 'storm']),
]
_AFX_STEMS += [
 ("subscribe", ["اشترك", "يشترك", "اشتراك", "سبسكرايب", "subscribe"]),
 ("like", ["لايك", "لايكات", "اعجاب", "أعجب", "like"]),
 ("wow", ["واو", "دهشه", "دهشة", "wow"]),
 ("riser", ["تصاعد", "رايزر", "riser"]),
 ("boom", ["دوي", "بوم", "boom"]),
 ("transition", ["انتقال", "ترانزيشن", "transition"]),
 ("scratch", ["خدش", "سكراتش", "scratch"]),
 ("success", ["نجاح", "success"]),
 ("sea", ["بحر", "امواج", "موج", "sea"]),
 ("village", ["قريه", "قرية", "village"]),
 ("underwater", ["تحت الماء", "غوص", "underwater"]),
 ("error", ["خطا", "خطأ", "غلط", "error"]),
 ("islamic", ["اسلامي", "إسلامي", "ديني", "islamic"]),
 ("horrorfx", ["رعب", "مخيف", "horror"]),
 ("animals", ["حيوانات", "حيوان", "animals"]),
 ("engage", ["تفاعل", "engage"]),
]
_AFX_STEMS += [
 ("sing", ["بيغني", "يغني", "غناء", "اغنيه", "حد بيغني"]),
 ("chant", ["ترتيل", "تمتمه", "طلاسم", "chanting"]),
 ("ghostvoice", ["همس", "اشباح", "أشباح", "ارواح", "اصوات غريبه"]),
 ("stairs", ["صرير سلم", "السلم", "سلم", "درج", "تزييق"]),
 ("chains", ["سلسله", "سلاسل", "chains"]),
 ("monster", ["وحش", "وحوش", "monster"]),
 ("roar", ["زئير", "زئر", "roar"]),
 ("grunt", ["زمجره", "زمجرة", "grunt"]),
 ("hurt", ["تأوه", "اه", "hurt"]),
 ("coins", ["عملات", "فلوس", "جنيهات", "coins"]),
 ("keys", ["مفاتيح", "مفتاح", "keys"]),
 ("paper", ["ورق", "صفحه", "paper"]),
 ("dishes", ["اطباق", "صحون", "مواعين", "dishes"]),
 ("slam", ["باب بيتقفل", "slam"]),
 ("hit", ["ضربه", "ضربة", "خبطه", "hit"]),
 ("sword", ["سيف", "سيوف", "sword"]),
 ("spell", ["تعويذة", "تعويذه", "spell"]),
 ("stones", ["حجاره", "حجارة", "طوب", "stones"]),
 ("breaking", ["تكسير", "انكسار", "breaking"]),
 ("fall", ["سقوط", "وقع", "falling"]),
 ("cough", ["كحه", "كحة", "cough"]),
 ("breath", ["نفس", "لهاث", "breath"]),
 ("snore", ["شخير", "snore"]),
 ("alien", ["فضائي", "alien"]),
 ("book", ["كتاب", "book"]),
 ("lock", ["قفل", "lock"]),
 ("switch", ["مفتاح النور", "switch"]),
 ("tools", ["عده", "عدة", "tools"]),
 ("hammer", ["شاكوش", "مطرقه", "hammer"]),
 ("metal", ["معدن", "حديد", "metal"]),
 ("wood", ["خشب", "wood"]),
]

# ================= v64: أسلحة وانفجارات وقنبلة ودرون من حزم المستخدم =================
_FXP_ZIPS.append("https://drive.google.com/uc?export=download&id=1rlDH1P_wHGW6nN_cEij6CqcOlw5QY74H")
_UPK = "من حزمة المستخدم"
for _fn in ("w_pistol_1.mp3","w_rifle_1.mp3","w_rifle_2.mp3","w_smg_1.mp3","w_sniper_1.mp3","w_shotgun_1.mp3","w_reload_1.mp3","w_reload_2.mp3","w_reload_3.mp3","w_impact_1.mp3","x_grenade_1.mp3","x_bunker_1.mp3","x_motor_1.mp3","x_mine_1.mp3","x_mixed_1.mp3","b_bomb_1.mp3","d_drone_1.mp3","u_click_1.mp3","u_click_2.mp3","c_crack_1.mp3","w_wind_flag_1.mp3"):
    _FXP_GAIN.setdefault(_fn, 0.75)
FX["gun"][4] = 2.4
FX_VARIANTS.setdefault("gun", []).extend([_fxpv("w_pistol_1.mp3", "مسدس"), _fxpv("w_rifle_1.mp3", "بندقية آلية"), _fxpv("w_rifle_2.mp3", "بندقية هجومية")])
FX_VARIANTS.setdefault("explosion", []).extend([_fxpv("x_grenade_1.mp3", "انفجار قنبلة يدوية"), _fxpv("x_bunker_1.mp3", "انفجار ضخم"), _fxpv("x_motor_1.mp3", "انفجار بعيد"), _fxpv("x_mine_1.mp3", "انفجار لغم"), _fxpv("x_mixed_1.mp3", "انفجار")])
if "crack" in FX: FX_VARIANTS.setdefault("crack", []).extend([_fxpv("c_crack_1.mp3", "تطقيط خشب")])
if "wind" in FX: FX_VARIANTS.setdefault("wind", []).extend([_fxpv("w_wind_flag_1.mp3", "رفرفة علم")])
FX.update({
 "gun_auto": ["رشاش", ["رشاش", "رشاش آلي", "مدفع رشاش", "smg", "machine gun"], "fxp:w_smg_1.mp3", "pack", 1.3, 0.85, "رشاش MP5", _UPK],
 "sniper": ["قناص", ["قناص", "بندقية قنص", "sniper"], "fxp:w_sniper_1.mp3", "pack", 2.5, 0.85, "بندقية قنص", _UPK],
 "shotgun": ["شوزن", ["شوزن", "خرطوش", "بندقية خرطوش", "shotgun"], "fxp:w_shotgun_1.mp3", "pack", 2.8, 0.85, "بندقية خرطوش", _UPK],
 "reload": ["إعادة تلقيم", ["تلقيم", "إعادة تلقيم", "شحن السلاح", "reload"], "fxp:w_reload_1.mp3", "pack", 1.7, 0.9, "إعادة تلقيم", _UPK],
 "impact": ["إصابة رصاص", ["إصابة رصاص", "رصاصة في الجسم", "impact"], "fxp:w_impact_1.mp3", "pack", 1.7, 0.85, "إصابة رصاص", _UPK],
 "bomb": ["قنبلة", ["قنبلة", "قنبلة يدوية", "لغم", "عبوة ناسفة", "bomb", "grenade"], "fxp:b_bomb_1.mp3", "pack", 3.3, 0.9, "قنبلة موقوتة", _UPK],
 "drone": ["درون", ["درون", "طائرة مسيرة", "drone"], "fxp:d_drone_1.mp3", "pack", 1.5, 0.8, "درون", _UPK],
 "click": ["نقرة", ["نقرة", "زرار", "كليك", "click"], "fxp:u_click_1.mp3", "pack", 0.5, 0.9, "نقرة زرار", _UPK],
})
FX_VARIANTS.setdefault("reload", []).extend([_fxpv("w_reload_2.mp3", "شحن السلاح"), _fxpv("w_reload_3.mp3", "تركيب مخزن")])
FX_VARIANTS.setdefault("click", []).extend([_fxpv("u_click_2.mp3", "نقرة كيبورد")])
_AFX_STEMS += [
 ("gun", ["إطلاق نار", "إطلاق النار", "تبادل إطلاق النار", "رشقات نارية"]),
 ("gun_auto", ["رشاش", "رشاش آلي", "مدفع رشاش", "رشاشات", "smg", "machine gun"]),
 ("sniper", ["قناص", "بندقية قنص", "sniper"]),
 ("shotgun", ["شوزن", "خرطوش", "بندقية خرطوش", "shotgun"]),
 ("reload", ["تلقيم", "إعادة تلقيم", "شحن السلاح", "يغير المخزن", "مخزن السلاح", "reload"]),
 ("impact", ["إصابة رصاص", "رصاصة في الجسم", "bullet impact"]),
 ("bomb", ["قنبلة", "قنبلة يدوية", "لغم", "عبوة ناسفة", "bomb", "grenade"]),
 ("drone", ["درون", "طائرة مسيرة", "drone"]),
 ("click", ["نقرة", "كليك", "click"]),
 ("explosion", ["تفجير", "انفجارات", "انفجار ضخم"]),
]
# ================= end v64 =================


# ================= v67: حزمة القنبلة (بازوكا، رشاش ثقيل، كهرباء، تلقيم) =================
_FXP_ZIPS.append("https://drive.google.com/uc?export=download&id=1j0E09STeckWACCe_q6QDWwZdPLCIAlEl")
for _fn in ("q_bazooka_1.mp3","q_bomb_1.mp3","q_heavy_1.mp3","q_heavy_2.mp3","q_auto_1.mp3","q_auto_2.mp3","q_auto_3.mp3","q_auto_4.mp3","q_auto_5.mp3","q_auto_6.mp3","q_shot_1.mp3","q_reload_1.mp3","q_reload_2.mp3","q_reload_3.mp3","q_reload_4.mp3","q_reload_5.mp3","q_reload_6.mp3","q_electric_1.mp3","q_airgun_1.mp3"):
    _FXP_GAIN.setdefault(_fn, 0.9)
FX.update({
 "bazooka": ["بازوكا", ["بازوكا", "بازوكه", "آر بي جي", "صاروخ", "bazooka", "rpg"], "fxp:q_bazooka_1.mp3", "pack", 4.0, 0.9, "بازوكا", _UPK],
 "heavy_gun": ["رشاش ثقيل", ["رشاش ثقيل", "رشاش رامبو", "رامبو", "heavy machine gun"], "fxp:q_heavy_1.mp3", "pack", 3.5, 0.85, "رشاش ثقيل", _UPK],
 "electric": ["سلاح كهربائي", ["سلاح كهربائي", "مسدس صاعق", "صاعق كهربائي", "صعق كهربائي", "taser"], "fxp:q_electric_1.mp3", "pack", 3.5, 0.9, "سلاح كهربائي", _UPK],
 "airgun": ["بندقية هوائية", ["بندقية هوائية", "سلاح هوائي", "مسدس هوائي", "airgun"], "fxp:q_airgun_1.mp3", "pack", 2.0, 0.9, "سلاح هوائي", _UPK],
})
FX_VARIANTS.setdefault("heavy_gun", []).extend([_fxpv("q_heavy_2.mp3", "رشاش ثقيل طويل"), _fxpv("q_auto_1.mp3", "رشاش رامبو 1"), _fxpv("q_auto_2.mp3", "رشاش رامبو 2"), _fxpv("q_auto_3.mp3", "رشاش رامبو 3"), _fxpv("q_auto_4.mp3", "رشاش رامبو 4"), _fxpv("q_auto_5.mp3", "رشاش رامبو 5"), _fxpv("q_auto_6.mp3", "رشاش رامبو 6")])
FX_VARIANTS.setdefault("bomb", []).extend([_fxpv("q_bomb_1.mp3", "قنبلة ضخمة")])
FX_VARIANTS.setdefault("reload", []).extend([_fxpv("q_reload_%d.mp3" % _i, "تلقيم %d" % _i) for _i in range(1, 7)])
FX_VARIANTS.setdefault("gun", []).extend([_fxpv("q_shot_1.mp3", "طلقة")])
_AFX_STEMS += [
 ("bazooka", ["بازوكا", "بازوكه", "آر بي جي", "bazooka", "rpg"]),
 ("heavy_gun", ["رشاش ثقيل", "رشاش رامبو", "heavy machine gun"]),
 ("electric", ["سلاح كهربائي", "مسدس صاعق", "صاعق كهربائي", "صعق كهربائي", "taser"]),
 ("airgun", ["بندقية هوائية", "سلاح هوائي", "مسدس هوائي", "airgun"]),
]
# ================= end v67 =================

FXALIAS = {}
for _k, _v in FX.items():
    for _a in _v[1]:
        FXALIAS[_a.lower()] = _k
        FXALIAS[_anorm(_a).lower()] = _k

# v146: Stage A stems added after _AFX_STEMS exists (v145 placed them before it and the boot failed)
_AFX_STEMS.extend([
 ("streetcrowd", ["زحمه ناس", "زحمه شارع", "زحمه", "ناس كتير"]),
 ("traffic", ["زحمه عربيات", "شارع مزدحم"]),
 ("pen", ["قلم", "اقلام", "بيكتب بالقلم"]),
 ("dooropen", ["فتح الباب", "اتفتح الباب"]),
 ("fireworks", ["العاب ناريه", "العاب نارية", "طوبه نار"]),
 ("reload", ["ذخيره", "تعبئه ذخيره", "خرطوشه"]),
])
_AFX_RE = []
for _k, _ws in _AFX_STEMS:
    _alts = "|".join(sorted({_re.escape(_anorm(w)) for w in _ws}, key=len, reverse=True))
    _AFX_RE.append((_k, _re.compile(r"(?<![\u0621-\u064Aa-z])(?:و|ف|ب|ل|ك|ال|وال|بال|فال|لل|كال|ولل|وبال|بلا)?(?:" + _alts + r")(?:ات|ان|ين|ون|ه|ها|هم|هن|ك|ي|نا|اب|تان|تين)?(?![\u0621-\u064Aa-z])")))
_NOFIRE = _re.compile(r"اطلاق\s+النار|اطلاق\s+نار|رشقات\s+ناريه|تبادل\s+اطلاق")
def _fire_scrub(ns):
    return _NOFIRE.sub(lambda m: " " * len(m.group(0)), ns)
def auto_fx_parts(text, maxn=16):
    """-> list of ('t', str) / ('x', key): effects after the sentence that mentions them"""
    out = []; last = None; n = 0
    for m in _re.finditer(r"[^.!?\u061F\u060C\n]+[.!?\u061F\u060C\n]*", text):
        sent = m.group(0); ns = _anorm(sent); hits = []; seen = set()
        _ns_fire = _fire_scrub(ns)
        for k, rx in _AFX_RE:
            mm = rx.search(_ns_fire if k == "fire" else ns)
            if mm and k not in seen:
                seen.add(k); hits.append((mm.start(), 0 if k == "phone" else 1, k))
        if "dogs" in seen and "dog" in seen:
            seen.discard("dog"); hits = [h for h in hits if h[2] != "dog"]
        hits.sort()
        if out and out[-1][0] == "t": out[-1] = ("t", out[-1][1] + sent)
        else: out.append(("t", sent))
        used = 0
        for _p, _o, k in hits:
            if used >= 3 or n >= maxn: break
            if k == last: continue
            out.append(("x", k)); last = k; used += 1; n += 1
    return [(a, b.strip() if a == "t" else b) for a, b in out if (a == "x" or b.strip())]


# ================= v68: automatic short effects at the spoken word, for every story type =================
class _Auto(str):
    """effect key placed automatically from a word in the text (mixed over the speech, no pause)"""
    mid = False
def _anorm_map(s):
    out = []; idx = []
    for i, ch in enumerate(s):
        if "\u064B" <= ch <= "\u0652" or ch == "\u0640": continue
        out.append(ch.translate(_AN).lower()); idx.append(i)
    return "".join(out), idx
_V68_DROP = {"goat": {"جدي"}, "breath": {"نفس"}, "hurt": {"اه"}, "clock": {"ساعه"}, "sing": set(), "crack": set(), "stairs": {"سلم"}, "creak": {"صرير", "يصر", "باب قديم", "creak"}}
_V68_SKIP = {"horrorfx", "animals", "engage", "islamic", "village", "transition", "riser", "error"}
_V68_ADD = {
 "sing": "غني تغني يغني بتغني بيغني غنت يغنون يغنوا غنوه غنوة اغنيه اغاني غناء مغنيه مطربه ترنيمه ترنم يترنم تدندن يدندن دندنه انشوده موال singing sings",
 "dog": "كلب نباح ينبح نبح بينبح بتنبح نبحت نابح هوهو عوعو جرو كلبه",
 "dogs": "كلاب",
 "wolf": "ذئب ذيب ديب ذياب ذئاب",
 "bull": "ثور ثيران طوره بطوره يخور bull",
 "crack": "بيزيق يزيق زيق تزيق بتزيق زيقه تزييق صرير يصر بيصر بتصر تصر قرقعه طقطقه تطقطق بتطقطق يطقطق صريره يصرصر",
 "stairs": "السلم سلالم درج الدرج درجات السلالم",
 "door": "باب ابواب خبط خبطه يخبط بيخبط بتخبط طرق يطرق بيطرق بوابه مقبض door knock",
 "steps": "خطوات خطوه خطي يخطو بيخطو اقدام دبيب يمشي بيمشي تمشي بتمشي مشيه مشي يجري بيجري ركض يركض بيركض هرول يهرول يتسلل footsteps|وقع اقدام|وقع الاقدام|صوت خطوات",
 "rain": "مطر امطار تمطر بتمطر ممطر ممطره شتا شتي بتشتي تشتي زخات هطول تهطل يهطل هطل rain",
 "thunder": "رعد رعود برق صاعقه صواعق يرعد بيرعد ترعد بترعد thunder",
 "scream": "صرخ صرخه صرخات صراخ يصرخ بتصرخ بيصرخ زعق زعيق بتزعق بيزعق يزعق صياح ولوله يولول scream",
 "laugh": "ضحك ضحكه يضحك بيضحك بتضحك تضحك ضحكات قهقه قهقهه يقهقه كركره بيكركر laugh",
 "evil": "ضحكه شريره ضحكه شيطانيه ضحكه مرعبه",
 "wind": "ريح رياح هبت هبه wind",
 "fire": "نار نيران حريق لهب بتولع يشتعل اشتعل تحترق يحترق اشتعال fire",
 "heartbeat": "نبض نبضات خفاقان خفقان يخفق تخفق|دقات القلب|دقه قلب|قلبه بيدق|قلبها بيدق|قلبي بيدق|قلبه بيدق|قلبه بيخبط|heartbeat",
 "clock": "تكتكه عقارب tick|تك تك|دقات الساعه|ساعه حائط|ساعه الحائط",
 "horse": "حصان خيل احصنه فرس حوافر سنابك horse",
 "cat": "قطه قطط مواء يموء بيموء ميو meow",
 "birds": "عصافير عصفور طيور طير زقزقه بتزقزق يزقزق حمام هديل بلبل bird birds",
 "gun": "طلقه طلقات رصاص رصاصه مسدس بندقيه يطلق النار|اطلق النار|اطلقوا النار|بيطلق النار|بتطلق النار|ضربوا نار|بيضربوا نار|ضرب نار|gunshot",
 "explosion": "انفجار انفجر ينفجر بينفجر تفجير تنفجر انفجارات explosion",
 "sword": "سيف سيوف سكين خنجر sword",
 "applause": "تصفيق صفق يصفقوا بيصفقوا صفقوا تصفق applause",
 "cheer": "هتاف يهتفون هتفوا زغاريد زغروطه تشجيع cheer",
 "punch": "لكمه لكم يلكم بيلكمه خناقه يتعارك عراك punch",
 "bell": "جرس اجراس ناقوس bell",
 "car": "سياره سيارات عربيه محرك موتور فرامل car",
 "breath": "لهاث يلهث انفاس تنفس بيتنفس breath",
 "hurt": "تاوه يتاوه بيتاوه انين يئن",
 "crickets": "صراصير صرصور جدجد crickets",
 "chains": "سلاسل سلسله اصفاد chains",
 "glass": "زجاج زجاجه تكسير شظايا glass",
}
def _v68_stems():
    d = {}
    for k, ws in _AFX_STEMS:
        if k in _V68_SKIP or k not in FX: continue
        for w in ws: d.setdefault(k, set()).add(_anorm(w).strip())
    for k, spec in _V68_ADD.items():
        if k not in FX: continue
        for pi_, part in enumerate(spec.split("|")):
            ws = part.split() if pi_ == 0 else [part.strip()]
            for w in ws: d.setdefault(k, set()).add(_anorm(w).strip())
    for k, bad in _V68_DROP.items():
        if k in d: d[k] -= {_anorm(x) for x in bad}
    return {k: v for k, v in d.items() if v}
_PRE_B = r"(?:و|ف)?(?:ال|بال|لل|كال|بي|بت|هي|هت|حي|حت|ما|ب|ل|ك|م|ي|ت|ن|ا)?"
_SUF_B = r"(?:ات|ان|ين|ون|ها|هم|هن|تها|ته|تان|تين|اب|نا|ني|كم|وا|ه|ك|ي|ت|ا|ن)?"
_PRE_N = r"(?:و|ف)?(?:ال|بال|لل|كال|ب|ل|ك)?"
_SUF_N = r"(?:ات|ان|ين|ون|ها|ه)?"
_LB = r"(?<![\u0621-\u064Aa-z0-9])"; _LA = r"(?![\u0621-\u064Aa-z0-9])"
def _v68_build():
    out = []
    for k, ws in _v68_stems().items():
        alts_b = []; alts_n = []
        for w in sorted(ws, key=len, reverse=True):
            if not w: continue
            pat = r"\s+".join(_re.escape(x) for x in w.split())
            (alts_b if len(w) >= 3 else alts_n).append(pat)
        parts = []
        if alts_b: parts.append(_LB + _PRE_B + "(?:" + "|".join(alts_b) + ")" + _SUF_B + _LA)
        if alts_n: parts.append(_LB + _PRE_N + "(?:" + "|".join(alts_n) + ")" + _SUF_N + _LA)
        out.append((k, _re.compile("|".join(parts))))
    return out
_AFX_RE2 = _v68_build()
FX["stairs"][5] = max(FX["stairs"][5], 1.8)
_NOFIRE2 = _re.compile(r"[يبتا]*طلق\w*\s+(?:ال)?نار|[يبتا]*ضرب\w*\s+(?:ال)?نار|اطلاق\s+(?:ال)?نار|رشقات\s+ناريه|تبادل\s+اطلاق")
def _v68_hits(ns, mood=None):
    raw = []
    nf = _NOFIRE2.sub(lambda m: " " * len(m.group(0)), ns)
    for k, rx in _AFX_RE2:
        s2 = nf if k == "fire" else ns
        for m in rx.finditer(s2):
            raw.append((m.start(), m.end(), k))
    for k, rx in _MXP_RE.get(mood or "", ()):
        for m in rx.finditer(ns):
            raw.append((m.start(), m.end(), k))
    # longest match first, drop overlaps
    raw.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    acc = []
    for h in sorted(raw, key=lambda h: -(h[1] - h[0])):
        if all(h[1] <= a[0] or h[0] >= a[1] for a in acc): acc.append(h)
    acc.sort()
    keys = {a[2] for a in acc}
    res = []
    for s, e, k in acc:
        near = lambda kk: any(a[2] == kk and abs(a[0] - s) <= 30 for a in acc)
        if k == "crack":
            if near("door"): k = "creak"
            elif near("stairs"): continue
        if k == "door" and any(a[2] == "crack" and abs(a[0] - s) <= 30 for a in acc): continue
        if k == "laugh" and "evil" in keys and any(a[2] == "evil" and abs(a[0] - s) <= 14 for a in acc): continue
        if k == "dog" and "dogs" in keys: continue
        if k == "dog" and ns[s:e] in ("جروا", "جروو", "بيجروا", "هيجروا"): continue  # v128: "جروا" (they ran) is not a puppy bark
        if k == "wolf" and _re.search(r"مش\s+$", ns[max(0, s - 8):s]): continue  # v128: "مش عواء" is negation
        res.append((s, e, k))
    res = [h for h in res if _v72_ok(ns, h[0], h[1], h[2])]  # v74: every named sound lands in any section; negation never does
    return res
def auto_fx_parts(text, maxn=400, mood=None):
    """-> ('t', str) / ('x', _Auto key). The effect is cut in right before the word that names the sound."""
    out = []; n = 0; cnt = {}; lastpos = {}; base = 0
    def addt(s):
        if not s: return
        if out and out[-1][0] == "t": out[-1] = ("t", out[-1][1] + s)
        else: out.append(("t", s))
    for m in _re.finditer(r"[^.!?\u061F\u060C\n]+[.!?\u061F\u060C\n]*", text):
        sent = m.group(0); ns, idx = _anorm_map(sent)
        pos = 0; used = 0
        for s, e, k in _v68_hits(ns, mood):
            if used >= 12 or n >= maxn: break
            if cnt.get(k, 0) >= 12 or (k in lastpos and base + s - lastpos[k] < 40): continue
            cut = idx[e] if e < len(idx) else len(sent)  # v76: cut AFTER the named word, so the sound lands with/after the mention
            before = sent[pos:cut]
            a = _Auto(k)
            if before:
                addt(before); a.mid = True; pos = cut
            else:
                a.mid = False
            out.append(("x", a)); cnt[k] = cnt.get(k, 0) + 1; lastpos[k] = base + s; used += 1; n += 1
        addt(sent[pos:]); base += len(sent)
    return [(a, b.strip() if a == "t" else b) for a, b in out if (a == "x" or b.strip())]
# ================= end v68 =================

# ================= v70: every section uses only its own sound pack =================
FX_PACK = {
 "news": {"notify","ding","whoosh","typing","camera","static","clock","msg","paper","click","win","gong","subscribe","success"},
 "horror": {"scream","evil","monsterlaugh","thunder","wind","heartbeat","door","steps","glass","static","clock","fire","whoosh","sing","crack","chains","creature","creaturedie","crickets","wolf","ghostvoice","ghost","monster","mummy","troll","bat","creak","stairs","night","weird","breath","scratch","horrorfx","chant","dog","dogs"},
 "drama": {"door","steps","rain","wind","fire","thunder","clock","typing","whoosh","heartbeat","car","bell","camera","crack","glass","slam","hurt","breath","paper","keys","phone","scream","scratch","coins"},
 "action": {"explosion","gun","gun_auto","heavy_gun","sniper","shotgun","reload","impact","bomb","drone","click","siren","car","horn","glass","steps","thunder","cheer","whoosh","heartbeat","bazooka","airgun","sword","punch","hit","whip","fall","breaking","metal","boom","rockfall","stones","woodbreak","electric"},
 "energetic": {"cheer","applause","whoosh","pop","win","success","wow","coins","spring","boom","click","balloon"},
 "calm": {"birds","wind","water","sea","rain","crickets","chirp","splash","night","book","paper","amb_forest","amb_water","amb_ambient"},
 "sad": {"rain","wind","clock","heartbeat","door","steps","paper","breath","hurt","bell","creak","night","typing","phone"},
 "epic": {"thunder","wind","boom","gong","whoosh","magic","spell","sword","cheer","applause","hit","metal","stones"},
 "battle": {"explosion","gun","gun_auto","heavy_gun","sniper","shotgun","reload","impact","bomb","drone","siren","sword","punch","hit","whip","glass","thunder","cheer","steps","whoosh","heartbeat","bazooka","airgun","metal","breaking","fall","boom","rockfall","stones","woodbreak","electric","horn"},
 "suspense": {"heartbeat","clock","static","wind","creak","stairs","door","steps","night","weird","breath","whoosh","glass","crickets","amb_noise"},
 "lofi": {"rain","wind","typing","paper","click","clock","birds","night","book","msg","amb_city","coins"},
 "kids": {"balloon","pop","cute","spring","wow","coins","like","msg","magic","baby","laugh","chirp","birds","duck","chicken","dog","cat","rabbit","sheep","cow","musicbox"},
 "victory": {"cheer","applause","win","success","wow","boom","gong","coins","pop","magic","bell"},
 "serene": {"birds","wind","water","sea","rain","crickets","chirp","night","amb_forest","amb_water","amb_ambient","splash","book","paper"},
 "romantic": {"heartbeat","rain","wind","birds","night","clock","door","steps","paper","breath","musicbox","sea","water","splash","bell","phone","laugh"},
 "funny": {"burp","pop","balloon","spring","wow","cute","laugh","like","dishes","pot","eating","snore","cough","keys","msg","coins","click","baby"},
 "scifi": {"scififx","alien","drone","machine","electric","static","whoosh","switch","click","error","msg","notify","amb_machine","boom","glass","metal"},
 "jazz": {"click","coins","glass","paper","clock","msg","notify","laugh","applause","cheer","dishes","keys","door","steps","phone","switch"},
 "detective": {"clock","static","typing","paper","camera","door","steps","creak","stairs","rain","wind","heartbeat","breath","keys","phone","bell","car","glass","night","click","msg"},
 "nature": {"birds","wind","water","sea","rain","crickets","chirp","splash","night","thunder","storm","seagull","duck","frog","hawk","crow","wolf","amb_forest","amb_water","bug","animals","roar","dog"},
 "fantasy": {"magic","spell","spellfire","gem","coins","whoosh","gong","musicbox","pop","wow","thunder","wind","sword","creature","troll","roar"},
 "adventure": {"steps","wind","rain","thunder","sword","whoosh","coins","rockfall","stones","fall","splash","water","sea","paper","horse","fire","night","car"},
}
def _v70_names(mood):
    return {FX[k][0] for k in FX_PACK.get(mood, ()) if k in FX}
_MXP = {
 # v75: news mood cues removed - they played ding/typing/gong on words that never named a sound
 "drama": {"breath": "تنهد|تنهيده|انفاس|لهاث", "hurt": "انين|تاوه|عويل", "glass": "تحطم|تكسر|انكسر", "slam": "صفق|اقفل",
           "paper": "خطاب|رساله|ورقه", "keys": "مفاتيح|مفتاح"},
 "horror": {"weird": "غريب|غريبه|عجيب", "night": "ظلام|ظلمه|ليله", "breath": "انفاس|لهاث", "scratch": "خدش|خربشه",
            "creature": "وحش|كائن", "ghostvoice": "شبح|اشباح|جثه", "chant": "ترتيل|تمتمه"},
 "action": {"impact": "اصابه|اصيب", "boom": "دوي|هدير", "metal": "معدن|حديد", "fall": "سقوط|يسقط", "breaking": "تكسير|تحطم", "electric": "صعقه|كهرباء"},
 "suspense": {"breath": "انفاس|لهاث", "weird": "غريب|صوت غريب", "night": "ظلام|ليل"},
 "epic": {"boom": "دوي|هدير", "gong": "ملحمه|اسطوره"},
 "adventure": {"rockfall": "حجاره|صخور", "coins": "كنز|ذهب", "paper": "خريطه"},
 "nature": {"storm": "عاصفه|اعصار", "bug": "حشرات|حشره", "animals": "حيوانات"},
 "scifi": {"alien": "فضائي|فضائيين", "machine": "ماكينه|روبوت", "error": "خطا|عطل", "switch": "زر|مفتاح"},
 "fantasy": {"gem": "جوهره|جواهر", "roar": "تنين|زئير", "creature": "وحش"},
 "detective": {"paper": "ملف|ملفات|دليل|ادله", "camera": "صوره|صور"},
 "romantic": {"breath": "انفاس|لهاث", "musicbox": "موسيقى|نغم"},
 "lofi": {"msg": "رساله|رسائل", "typing": "بيكتب|كتب|لابتوب", "click": "قهوه|كوبايه"},
 "energetic": {"cheer": "هتف|حماس|تشجيع", "whoosh": "انطلاق|انطلق", "pop": "فرقعه|بالون"},
 "victory": {"cheer": "هتف|كاس|بطل", "win": "كسب|فاز|نجح", "boom": "العاب ناريه|مفرقعات"},
 "jazz": {"glass": "اتكسر|كسرت", "click": "كوبايه|كاس"},
 "kids": {"cute": "لطيف|لطيفه"},
}
def _v70_rx(spec):
    alts = []
    for w in spec.split("|"):
        p = r"\s+".join(_re.escape(x) for x in _anorm(w).strip().split() if x)
        if p: alts.append(p)
    return _re.compile(_LB + _PRE_B + "(?:" + "|".join(alts) + ")" + _SUF_B + _LA)
_MXP_RE = {m: [(k, _v70_rx(w)) for k, w in d.items() if k in FX and k in FX_PACK.get(m, ())] for m, d in _MXP.items()}
# ================= end v70 =================

# ================= v71: an effect only when the sentence is actually about that sound =================
_V71_SOUNDISH = {"notify","ding","whoosh","typing","camera","static","clock","siren","alarm","bell","gong","glass","explosion","gun",
 "gun_auto","heavy_gun","sniper","shotgun","bomb","bazooka","airgun","reload","impact","hit","punch","whip","boom","breaking","slam",
 "thunder","scream","laugh","evil","monsterlaugh","chant","sing","roar","neigh","grunt","burp","cough","snore","splash",
 "scififx","horrorfx","creak","crack","scratch","weird","siren","click","pop","wow","win","success","subscribe","like","msg","hurt",
 "breath","fall","rockfall","woodbreak","metal","electric","stones","storm","wolf","creature","creaturedie","ghost","ghostvoice","monster","troll","mummy","bat","crickets","wings","horn"}
_V71_AMBIENT = {"birds","wind","water","sea","rain","crickets","fire","night","storm","splash","chirp","seagull","duck","frog","hawk","crow","bug","animals",
 "amb_forest","amb_water","amb_ambient","amb_city","amb_machine","amb_noise","horse","cat","dog","dogs","cow","sheep","chicken","rabbit","wolf","musicbox","pot","dishes","keys","paper","book","coins"}
_V71_CUE = _re.compile("صوت|اصوات|سمع|سمعت|سمعنا|نسمع|تسمع|بيسمع|دوي|ضجيج|رنين|هدير|نغم|وقع|انفجر|ضرب|دقت|رن|صرخ|زعق|نزل|بيزيق|زيق|طقطق|هبت|اشتعل|اتحرك|عوى|نبح|مواء|صهيل|زقزق|نقيق|خوار")
_V71_NEG = _re.compile("مفيش|من غير|بدون|بلا|ما فيش|لا يوجد|مش سامع|مش فيه")
def _v71_ok(ns, s, e, k):
    if _V71_NEG.search(ns[max(0, s - 22):s]): return False
    if k in _V71_SOUNDISH or k in _V71_AMBIENT: return True
    return bool(_V71_CUE.search(ns))
# ================= end v71 =================

# ================= v72: an explicitly named everyday sound always gets its effect, in any section =================
FX_UNIVERSAL = {"streetcrowd","traffic","pen","dooropen","fireworks","reload","door","steps","rain","thunder","car","horn","phone","bell","applause","cheer","dog","dogs","cat","birds","wind","water",
 "glass","clock","heartbeat","keys","paper","coins","fire","laugh","splash","typing","camera","msg","notify","ding","whoosh","click",
 "static","siren","alarm","slam","creak","horn","coins"}
def _v72_pack(mood):
    return FX_PACK.get(mood, set()) | FX_UNIVERSAL
def _v72_ok(ns, s, e, k):
    return not _V71_NEG.search(ns[max(0, s - 22):s])
# ================= end v72 =================

def auto_has(text): return any(k == "x" for k, _ in auto_fx_parts(text))
def split_fx(text, auto=False, mood=None):
    """-> list of ('t', str) / ('x', key); unknown [tags] are dropped"""
    parts = []; pos = 0
    for m in FXTAG.finditer(text):
        if m.start() > pos: parts.append(("t", text[pos:m.start()]))
        k = FXALIAS.get(m.group(1).strip().lower())
        if k: parts.append(("x", k))
        pos = m.end()
    if pos < len(text): parts.append(("t", text[pos:]))
    res = [(a, b.strip() if a == "t" else b) for a, b in parts if (a == "x" or b.strip())]
    if auto:
        nr = []
        for a, b in res:
            if a == "t": nr += auto_fx_parts(b, mood=mood)
            else: nr.append((a, b))
        res = nr
    return res
def _norm_wav(raw, mime):
    # v122: one ffmpeg pass (decode + loudnorm + resample) instead of two; falls back to the old two-step path
    if raw[:4] == b"OggS": args = []
    elif "mpeg" in mime: args = ["-f","mp3"]
    elif raw[:4] == b"RIFF": args = ["-f","wav"]
    else:
        rate = "24000"
        if "rate=" in mime: rate = mime.split("rate=")[1].split(";")[0]
        args = ["-f","s16le","-ar",rate,"-ac","1"]
    d = tempfile.mkdtemp(); o = os.path.join(d, "o.wav")
    p = subprocess.run(["ffmpeg","-v","error","-y"]+args+["-i","pipe:0","-af","loudnorm=I=-19:TP=-2:LRA=7,aresample=24000","-ac","1","-sample_fmt","s16","-f","wav",o], input=raw, capture_output=True, timeout=120)
    if p.returncode == 0 and os.path.exists(o) and os.path.getsize(o) > 100:
        return o
    ogg = to_ogg(raw, mime)
    d = tempfile.mkdtemp(); i = os.path.join(d, "i.ogg"); o = os.path.join(d, "o.wav")
    open(i, "wb").write(ogg)
    subprocess.run(["ffmpeg","-v","error","-y","-i",i,"-af","loudnorm=I=-19:TP=-2:LRA=7,aresample=24000","-ac","1","-sample_fmt","s16",o], check=True, capture_output=True, timeout=120)
    return o
def _news_frames(kind):
    """lead / sting / tail from the news theme as raw s16 mono 24k bytes (same recipe as the group news clips)"""
    out = f"{MC}/news_{kind}.raw"
    if os.path.exists(out) and os.path.getsize(out) > 1000: return open(out, "rb").read()
    os.makedirs(MC, exist_ok=True)
    src = f"{MC}/news_theme.mp3"
    if not (os.path.exists(src) and os.path.getsize(src) > 1000):
        open(src, "wb").write(_dl("https://raw.githubusercontent.com/TempleRunApp/future-tts-bot/main/assets/3-news_theme.mp3"))
    dur = {"lead": "4.5", "sting": "3", "tail": "6"}[kind]
    af = {"lead": "afade=t=in:d=0.1,afade=t=out:st=3.3:d=1.2", "sting": "afade=t=in:d=0.2,afade=t=out:st=2.2:d=0.8,volume=0.9",
          "tail": "afade=t=in:d=0.5,afade=t=out:st=3.5:d=2.5,volume=0.8"}[kind]
    subprocess.run(["ffmpeg", "-v", "error", "-y"] + (["-ss", "8"] if kind == "tail" else []) + ["-i", src, "-t", dur, "-af", af, "-f", "s16le", "-ar", "24000", "-ac", "1", out], check=True, capture_output=True, timeout=60)
    return open(out, "rb").read()
def _track_sting(path, dur=1.6, off=8.0):
    """short musical sting cut from a track -> raw s16 mono 24k"""
    d = tempfile.mkdtemp(); o = os.path.join(d, "st.raw")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(off), "-i", path, "-t", str(dur),
                    "-af", "afade=t=in:d=0.15,afade=t=out:st=%.2f:d=0.6,volume=0.55" % max(0.1, dur - 0.6),
                    "-f", "s16le", "-ar", "24000", "-ac", "1", o], check=True, capture_output=True, timeout=60)
    try: return open(o, "rb").read()
    except Exception: return b""

def _music_bed(blocks, total):
    """blocks: [(track_path, seconds)] -> one wav of the music bed, faded between scenes"""
    d = tempfile.mkdtemp(); parts = []
    for i, (p, dur) in enumerate(blocks):
        if not p or dur <= 0: continue
        o = os.path.join(d, "m%d.wav" % i)
        off = 6.0 + (i * 13.0) % 40.0
        fo = min(1.2, max(0.5, dur / 4.0))
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-stream_loop", "-1", "-i", p, "-t", "%.3f" % dur,
                        "-af", "atrim=start=%.2f,asetpts=N/SR/TB,afade=t=in:d=0.5,afade=t=out:st=%.2f:d=%.2f,volume=0.22" % (off, max(0.0, dur - fo), fo),
                        "-ac", "2", "-ar", "44100", o], check=True, capture_output=True, timeout=180)
        parts.append(o)
    if not parts: raise RuntimeError("bed")
    lst = os.path.join(d, "list.txt")
    open(lst, "w").write("".join("file '%s'\n" % p for p in parts))
    out = os.path.join(d, "bed.wav")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-t", "%.3f" % total,
                    "-ac", "2", "-ar", "44100", out], check=True, capture_output=True, timeout=180)
    return out

def _news_bed(path, total):
    """continuous news bed: looped track at 0.22 with 2s fade in and 3s fade out (same as the group news clips)"""
    d = tempfile.mkdtemp(); o = os.path.join(d, "nb.wav")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-stream_loop", "-1", "-i", path, "-t", "%.3f" % total,
                    "-af", "asetpts=N/SR/TB,volume=0.22,afade=t=in:d=2,afade=t=out:st=%.3f:d=3" % max(0.0, total - 3),
                    "-ac", "2", "-ar", "44100", o], check=True, capture_output=True, timeout=180)
    return o

FXLOG = []
try:
    import numpy as _np  # v122: in-memory effect overlay (fast path); falls back to the old ffmpeg graph when missing
except Exception:
    _np = None
_FXB = {}
def _fxboost(f, dur, target=-19.0):
    """dB boost so a quiet automatic effect is still heard over the speech (never reduces a loud one)"""
    key = (f, round(dur, 2))
    if key in _FXB: return _FXB[key]
    r = subprocess.run(["ffmpeg", "-v", "info", "-t", str(dur), "-i", f, "-af", "volumedetect", "-f", "null", "-"], capture_output=True, timeout=60, text=True)
    mm = _re.search(r"mean_volume: (-?[0-9.]+) dB", r.stderr)
    g = 0.0
    if mm: g = max(0.0, min(20.0, target - float(mm.group(1))))
    _FXB[key] = g; return g

def _fx_len(path):
    r = subprocess.run(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",path], capture_output=True, timeout=20)
    return float(r.stdout.decode().strip())
def assemble(pieces, music):
    """pieces: ('s', [(raw,mime)]) / ('x', key) / ('b', scene) . Returns (ogg_bytes, notes)."""
    d = tempfile.mkdtemp(); notes = []
    frames = []; t = 0.0; fxs = []
    def sil(sec): return b"\x00\x00" * int(24000 * sec)
    _flags = set(music.split("|")[2:]) if music else set()
    news = "n" in _flags  # v53: news template = theme lead-in + continuous bed + outro, stings between stories only in solo news
    _nst = "s" in _flags
    _fr = {}
    if news:
        try:
            _fr = {k: _news_frames(k) for k in ("lead", "sting", "tail")}
            frames.append(_fr["lead"]); t += len(_fr["lead"]) / 48000.0
        except Exception:
            import traceback as _tb; _tb.print_exc(); news = False; notes.append("news")
    mpath = None
    if music:
        try: mkey, midx = music.split("|")[:2]; mpath = asset("m", mkey, int(midx))
        except Exception: notes.append("music")
    def spath(info):
        tk = (info or {}).get("tk")
        if tk:
            try: return asset("m", tk[0], int(tk[1]))
            except Exception: notes.append("music")
        return mpath
    scenes = []; cur = None
    _fxend = 0.0
    def close():
        nonlocal cur
        if cur:
            cur[1] = t; scenes.append(cur); cur = None
    _spi = [i for i, p in enumerate(pieces) if p[0] == "s"]; _lastsp = _spi[-1] if _spi else -1
    for pi, p in enumerate(pieces):
        if p[0] == "b":
            close()
            if t > 0.05 and (mpath or news):
                if news:
                    frames.append(sil(0.35)); t += 0.35
                else:
                    frames.append(sil(0.5)); t += 0.5
                    try:
                        _p = spath(p[1]) or mpath
                        st = _track_sting(_p) if _p else b""
                        if len(st) < 4800 and _p: st = _track_sting(_p, 1.6, 0.0)
                        if st: frames.append(st); t += len(st) / 48000.0
                    except Exception:
                        notes.append("sting")
            cur = [t, t, spath(p[1])]
            continue
        if p[0] == "s":
            if cur is None: cur = [t, t, mpath]
            if news: frames.append(sil(0.35)); t += 0.35
            for (raw, mime) in p[1]:
                w = _norm_wav(raw, mime)
                with _wave.open(w, "rb") as wf: fr = wf.readframes(wf.getnframes()); n = wf.getnframes()
                frames.append(fr); t += n / 24000.0
            if news and _nst:
                if pi != _lastsp:
                    frames.append(sil(0.35)); frames.append(_fr["sting"]); t += 0.35 + len(_fr["sting"]) / 48000.0
            else:
                _nx = pieces[pi + 1] if pi + 1 < len(pieces) else None
                _gap = 0.06 if (_nx and _nx[0] == "x" and isinstance(_nx[1], _Auto) and getattr(_nx[1], "mid", False)) else 0.4
                frames.append(sil(_gap)); t += _gap
        else:
            _au = isinstance(p[1], _Auto)
            _at = max(0.0, t - (0.0 if _au else 0.15))
            _fp = None
            try: _fp = asset("x", p[1], _pick_fx(p[1]))
            except Exception: notes.append("fx")
            fxs.append((p[1], _at, _fp))
            if _au and _fp:  # v78: narration waits until the effect has really finished, so nothing is masked
                try:
                    _rd = min(_fx_len(_fp), min(float(FX[p[1]][4]), 5.0)); frames.append(sil(_rd)); t += _rd
                except Exception: pass
            try: _fxend = max(_fxend, _at + (min(float(FX[p[1]][4]), 5.0) if _au else float(FX[p[1]][4])))
            except Exception: pass
            if not _au: frames.append(sil(0.4)); t += 0.4
            if _au: FXLOG.append((p[1], round(_at, 2)))
    close()
    if news: frames.append(sil(3.6)); t += 3.6  # v57: outro is the same news bed fading, not a separate theme cut
    sp = os.path.join(d, "speech.wav")
    with _wave.open(sp, "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(24000); wf.writeframes(b"".join(frames))
    tot = t
    if _fxend > tot: tot = _fxend + 0.15
    if tot > 600 or _mem_heavy():
        try:
            import shutil as _sh3; _sh3.rmtree(d, True)
        except Exception: pass
        raise RuntimeError("toolong" if tot > 600 else "busy")
    spx = sp; _premixed = False
    if _np is not None and fxs:
        # v122: overlay the effects on the speech track in memory, so the final ffmpeg pass
        # has at most 2 inputs (speech+effects, music bed) no matter how many effects fire
        try:
            _fxc = {}
            def _fxpcm(path, key, dur, vol):
                ck = (path, round(float(dur), 2), float(vol), bool(isinstance(key, _Auto)))
                if ck in _fxc: return _fxc[ck]
                _lv = ""
                if isinstance(key, _Auto):
                    try:
                        _bg = _fxboost(path, dur)
                        if _bg > 0.5: _lv = ",volume=%.1fdB,alimiter=limit=0.9" % _bg
                    except Exception: _lv = ""
                r = subprocess.run(["ffmpeg","-v","error","-y","-i",path,"-af","atrim=0:%s,asetpts=N/SR/TB,afade=t=out:st=%s:d=0.5,volume=%s%s" % (dur, max(0,dur-0.5), vol, _lv),"-ac","1","-ar","24000","-f","s16le","pipe:1"], check=True, capture_output=True, timeout=60)
                a = _np.frombuffer(r.stdout, dtype=_np.int16); _fxc[ck] = a; return a
            with _wave.open(sp, "rb") as wf:
                acc = _np.frombuffer(wf.readframes(wf.getnframes()), dtype=_np.int16).astype(_np.int32)
            need = int(round(tot * 24000))
            if acc.size < need: acc = _np.concatenate([acc, _np.zeros(need - acc.size, _np.int32)])
            _ovl = 0
            for k, at, f in fxs:
                if not f: continue
                try:
                    dur = FX[k][4]; vol = FX[k][5]
                    if isinstance(k, _Auto): dur = min(dur, 5.0)
                    a = _fxpcm(f, k, dur, vol)
                    off = int(round(at * 24000)); end = min(acc.size, off + a.size)
                    if end > off: acc[off:end] += a[:end - off].astype(_np.int32); _ovl += 1
                except Exception:
                    import traceback as _tb; _tb.print_exc(); notes.append("fx")
            _np.clip(acc, -32768, 32767, out=acc)
            spx = os.path.join(d, "speechfx.wav")
            with _wave.open(spx, "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(24000); wf.writeframes(acc.astype(_np.int16).tobytes())
            _premixed = True
            print("MIX_PATH=overlay fx_overlaid=%d" % _ovl)
        except Exception:
            import traceback as _tb; _tb.print_exc(); spx = sp; _premixed = False
    inputs = ["-i", spx]; fl = []; idx = 1; fxl = []
    for k, at, f in (fxs if not _premixed else []):
        if not f: continue
        dur = FX[k][4]; vol = FX[k][5]
        _lv = ""
        if isinstance(k, _Auto):
            dur = min(dur, 5.0)
            try:
                _bg = _fxboost(f, dur)
                if _bg > 0.5: _lv = ",volume=%.1fdB,alimiter=limit=0.9" % _bg
            except Exception: _lv = ""
        inputs += ["-i", f]
        fl.append(f"[{idx}:a]atrim=0:{dur},asetpts=N/SR/TB,afade=t=out:st={max(0,dur-0.5)}:d=0.5,volume={vol}{_lv},adelay={int(at*1000)}|{int(at*1000)},aformat=channel_layouts=mono[x{idx}]"); fxl.append(f"[x{idx}]"); idx += 1
    bed = None
    if mpath and news:
        try: bed = _news_bed(mpath, tot)
        except Exception:
            import traceback as _tb; _tb.print_exc(); notes.append("music"); bed = None
    elif mpath:
        try:
            blocks = []
            for s0, e0, pth in scenes:
                pth = pth or mpath; dur = max(0.5, e0 - s0)
                if blocks and blocks[-1][0] == pth: blocks[-1] = (pth, blocks[-1][1] + dur)
                else: blocks.append((pth, dur))
            got = sum(b[1] for b in blocks)
            if blocks and got < tot - 0.2: blocks.append((blocks[-1][0], tot - got))
            bed = _music_bed(blocks, tot)
        except Exception:
            import traceback as _tb; _tb.print_exc(); notes.append("music"); bed = None
    parts = ["[sp0]"]
    fl.insert(0, "[0:a]aformat=channel_layouts=mono,asplit=2[sp0][sc]" if bed else "[0:a]aformat=channel_layouts=mono[sp0]")
    if bed:
        inputs += ["-i", bed]
        fl.append("[%d:a]aformat=channel_layouts=mono,atrim=0:%.3f,asetpts=N/SR/TB[m]" % (idx, tot))
        _dc = (8, 20, 400) if news else (12, 15, 500)
        fl.append("[m][sc]sidechaincompress=threshold=0.02:ratio=%d:attack=%d:release=%d:makeup=1[duck]" % _dc)
        parts.append("[duck]")
    parts += fxl
    _nrm = ",loudnorm=I=-16:TP=-1.5:LRA=11"  # v60: same level target for every profile
    fl.append("".join(parts) + "amix=inputs=%d:duration=longest:normalize=0%s,alimiter=limit=0.95,atrim=0:%.3f[o]" % (len(parts), _nrm, tot))
    out = os.path.join(d, "o.ogg")
    _trim()
    subprocess.run(["ffmpeg","-v","error","-y",*inputs,"-filter_complex",";".join(fl),"-map","[o]","-c:a","libopus","-b:a","48k",out], check=True, capture_output=True, timeout=300)
    _outb = open(out, "rb").read()
    try:
        import shutil as _sh4; _sh4.rmtree(d, True)
    except Exception: pass
    return _outb, notes

POOLS = {
 "e": (MV, FV),
 "g": (["g:Puck","g:Charon","g:Fenrir","g:Orus"], ["g:Kore","g:Zephyr","g:Aoede","g:Leda"]),
 "q": (["q:ar-abdullah","q:ar-fahad","q:ar-sultan"], ["q:ar-lulwa","q:ar-noura","q:ar-aisha"]),
 "x": (["x:CwhRBWXzGAHq8TQ4Fs17","x:JBFqnCBsd6RMkjVDRZzb","x:nPczCjzI2devNBz1zQrb","x:onwK4e9ZLuTAKqWW03F9"], ["x:EXAVITQu4vr4xnSDxMaL","x:XrExE9yKIg1WjnnlVkGX","x:pFZP5JQG7iQjIQuC4Bku","x:Xb7hH8MSUJpSbSDYk0k2"]),
 "v": (["v:egyptianm","v:adrian","v:amr","v:issam"], ["v:sarah","v:huda"]),
 "o": (["o:kareem","o:clartts"], ["o:emirati","o:mms"]),
 "r": (["r:onyx","r:ash","r:echo"], ["r:coral","r:nova","r:shimmer"]),
 "i": (["i:eg-m","i:sa-m","i:ma-m","i:iq-m"], ["i:eg-f","i:sa-f","i:lb-f","i:ma-f"]),
}
ENG_NAMES = {"auto":"تلقائي","e":"Microsoft Edge","g":"Gemini","q":"Groq","x":"ElevenLabs","v":"ViSCO-Ai","o":"Aether Voices","r":"OpenAI","i":"ICE-012"}
def multi_engines(uid):
    out = ["auto", "e", "g"]
    if GROQ_KEYS or ukey(uid, "q"): out.append("q")
    if ELEVEN_KEYS or ukey(uid, "x"): out.append("x")
    if VOXA_KEY: out.append("v")
    if time.time() >= rbrk["until"]: out.append("r")
    if ice_on(): out.append("i")
    out.append("o")
    return out
def multi_kb(uid):
    its = [{"text": ENG_NAMES[e] + (" (يختار الأنسب)" if e == "auto" else ""), "callback_data": "me:" + e} for e in multi_engines(uid)]
    return {"inline_keyboard": kb_rows(its, 2) + [[{"text": "إيقاف وضع الحوار", "callback_data": "me:off"}]]}
def multi_cast(uid, names, eng):
    cast = st(uid).setdefault("cast", {}); used = {"m":0,"f":0}; res = {}
    pm, pf = POOLS[eng]
    for nm in names:
        g = cast.get(nm.strip().lower())
        if g is None: g = "f" if is_fem(nm) else "m"
        k = "f" if g == "f" else "m"
        i = used[k]; used[k] += 1
        res[nm] = (k, (pf if k == "f" else pm)[i % len(pf if k == "f" else pm)], (FVE if k == "f" else MVE)[i % 2])
    sv = st(uid).get("mvoice", {}).get(eng, {})
    for nm in names:
        v = sv.get(nm.strip().lower())
        if v and v != "auto":
            res[nm] = ("f" if v in pf else "m", v, res[nm][2])
    return res
def edge_safe(c, voice, style):
    alts = [voice] + [v for v in (FV if voice in FV else MV) if v != voice]  # v58: try every Edge voice before giving up
    for v in alts:
        for _ in range(2):
            try: return edge_tts_run(c, v, style)
            except Exception: time.sleep(1.5)
    raise RuntimeError("edge")
def multi_line(uid, eng, vid, evoice, t, style, state):
    """one line -> list of (raw,mime). Falls back to Edge voice on any failure."""
    uk = ukey(uid, eng) if eng in ("g","q","x") else None
    try:
        if eng != "e" and state.get("nfail", 0) >= 2: raise RuntimeError("breaker")
        if eng == "e": return [one_chunk(c, "e:" + (evoice if is_latin(t) else vid[2:] if vid.startswith("e:") else vid), style, True, None) for c in chunks(t)]
        if is_latin(t) and eng in ("q","o","i"): raise RuntimeError("latin")
        res = []
        for c in chunks(t, 150 if eng == "o" else 180 if eng == "r" else 190 if eng == "q" else 200 if eng in ("v","i") else MAXCH):
            if eng == "g": res.append(one_chunk(c, vid, style, False, uk))
            elif eng == "q": lg, vn = vid[2:].split("-", 1); res.append(groq_tts(c, lg, vn, uk))
            elif eng == "x": res.append(eleven_tts(c, vid[2:], uk))
            elif eng == "v": res.append(voxa_tts(c, vid[2:]))
            elif eng == "o": res.append(oss_tts(c, vid[2:]))
            elif eng == "r": res.append(rly_tts(c, vid[2:]))
            elif eng == "i":
                if ice_ok(uid, 1): raise RuntimeError("ice quota")
                res.append(ice_tts(c, vid[2:])); ice_add(uid)
        if eng != "i": state["used"] = state.get("used", 0) + len(t) if not uk else state.get("used", 0)
        return res
    except Exception:
        if not (eng == "e" or is_latin(t)): state["fb"] = True; state["nfail"] = state.get("nfail", 0) + 1
        elif eng == "q" and is_latin(t): state["lat"] = True
        if eng not in ("v","e"):
            try:
                r = [vox_fb(c, vid) for c in chunks(t, 200)]
                state["fbv"] = True; return r
            except Exception: pass
        return [edge_safe(c, evoice if is_latin(t) else FV[0] if vid in POOLS[eng][1] else MV[0], style) for c in chunks(t)]
def gem_run(uid, run, cast, style, state):
    """one Gemini request for a run of consecutive lines (max 2 characters). returns list of (raw,mime) or raises"""
    uk = ukey(uid, "g")
    names = []
    for nm, t in run:
        if nm not in names: names.append(nm)
    gstyle = STYLES[style][1] if style in STYLES else ""
    ms = MOOD_STYLE.get(MOOD_NOW.get(uid) or "", "")
    stl = ", ".join(x for x in (ms, gstyle) if x)
    if len(names) == 1:
        text = "\n".join(t for _, t in run)
        r = gemini_tts(text, cast[names[0]][1][2:], stl, uk or None)
    else:
        lab = {names[0]: "A", names[1]: "B"}
        turns = [(lab[n], t, stl) for n, t in run]
        sp = {"multiSpeakerVoiceConfig": {"speakerVoiceConfigs": [{"speaker": lab[n], "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": cast[n][1][2:]}}} for n in names]}}
        r = gemini_tts("", "", "", uk or None, sp, turns)
    if not uk: state["used"] = state.get("used", 0) + sum(len(t) for _, t in run)
    state["greq"] = state.get("greq", 0) + 1
    return [r]
def gem_runs(segs, maxc=1500):
    """split segs into ('run',[(nm,t)...]) / ('x',key) with <=2 characters per run, broken at effects"""
    out = []; cur = []; names = []; size = 0
    def flush():
        nonlocal cur, names, size
        if cur: out.append(("run", cur))
        cur = []; names = []; size = 0
    for x in segs:
        if x[0] == "x": flush(); out.append(("x", x[1])); continue
        nm, t = x[1], x[2]
        if (nm not in names and len(names) >= 2) or size + len(t) > maxc: flush()
        if nm not in names: names.append(nm)
        cur.append((nm, t)); size += len(t)
    flush(); return out

def _sent_fx(fxp, minlen=10):
    """v77: never send a mid-sentence fragment to the TTS host (tiny fragments came back with words missing).
    Each effect moves to the end of the sentence that names it (so it can only come at or after the word).
    A sentence shorter than minlen is not cut off alone: its effects wait for the next sentence end."""
    T = ""; marks = []
    for kind, v in fxp:
        if kind == "t":
            v = v.strip()
            if not v: continue
            T += (" " if T else "") + v
        else: marks.append((len(T), v))
    if not marks: return [("t", T)] if T.strip() else []
    ends = [m.end() for m in _re.finditer(r"[.!?\u061f\u06d4\n]+(?=\s|$)", T)]
    if not ends or ends[-1] < len(T): ends.append(len(T))
    out = []; last = 0; pend = []
    for o, k in marks:
        e = next((x for x in ends if x >= o), len(T))
        pend.append((e, k))
    pend.sort(key=lambda z: z[0])
    i = 0
    while i < len(pend):
        e = pend[i][0]
        while e - last < minlen and e < len(T):
            e = next((x for x in ends if x > e), len(T))
        group = []
        while i < len(pend) and pend[i][0] <= e: group.append(pend[i][1]); i += 1
        if T[last:e].strip(): out.append(("t", T[last:e].strip()))
        out += [("x", k) for k in group]
        last = e
    if T[last:].strip(): out.append(("t", T[last:].strip()))
    return out
def _scream_gender(uid, nm):
    # v130: male characters get the male scream; female or unknown (incl. solo narrator) get the female scream
    if nm and nm != "*":
        g = st(uid).get("cast", {}).get(nm.strip().lower())
        if g is not None: return "f" if g == "f" else "m"
        return "f" if is_fem(nm) else "m"
    return "f"
def multi_speak(chat_id, uid, text, mid, lines, solo=False, picked=False, eng_force=None):
    s = st(uid); lines = lines[:80]
    _pf = PROF_NOW.get(uid)
    _sel = MOOD_NOW.get(uid) or s.get("music")  # v144: typed track word, or the pick from /music
    if _sel in (None, "auto"): _sel = auto_mood(text)  # otherwise pick the track from what the text is about
    _news_solo = bool(solo and _sel == "news")
    if _news_solo:
        _paras = [p.strip() for p in _re.split(r"\n\s*\n", text) if p.strip()]
        if len(_paras) > 1: lines = [("*", p) for p in _paras[:40]]
    _scene_meta = []
    if solo and not _news_solo and _sel in MUSIC:
        _sc = scene_split(text)
        if len(_sc) > 1:
            lines = [("*", p) for p in _sc]
            _tm = [_scene_tag_mood(p) for p in _sc]  # an explicitly typed [tag] can change the track for that scene
            _moods = [_tm[i] or _sel for i in range(len(_sc))]  # v144: one track for the clip, chosen from its content
            _mtr = {}
            for k in _moods:
                if k not in _mtr and TRACKS.get(k):
                    _mtr[k] = (k, _pick_track(k))
            _scene_meta = [{"i": i, "mood": _moods[i], "tk": _mtr.get(_moods[i])} for i in range(len(_sc))]
    if _sel in FX_PACK: _gmood = _sel
    elif _pf in FX_PACK: _gmood = _pf
    else: _gmood = auto_mood(text)
    segs = []  # ('t', name, text) / ('x', key) / ('b', scene)
    for li, (nm, tx) in enumerate(lines):
        if _scene_meta and li < len(_scene_meta): segs.append(("b", _scene_meta[li]))
        _lmood = (_scene_meta[li]["mood"] if (_scene_meta and li < len(_scene_meta)) else _gmood)
        _tx2 = _re.sub(r"^\s*\[[^\]\n]{1,20}\]\s*", "", tx) if _scene_meta else tx  # v75: section tag is a music marker, not a sound
        _fxp = split_fx(_tx2, not (_news_solo or _sel == "news" or _pf == "news"), _lmood)  # v105: news mode = news theme/bed only, no sounds triggered by words (explicit [tags] still work)
        for _it in _sent_fx(_fxp):
            if _it[0] == "t": segs.append(("t", nm, _it[1]))
            elif _it[1] == "scream": segs.append(("x", "scream_m" if _scream_gender(uid, nm) == "m" else "scream"))  # v130: scream follows the character's gender
            else: segs.append(("x", _it[1]))
    speech = [x for x in segs if x[0] == "t"]
    if not speech:
        tg("sendMessage", chat_id=chat_id, text="مفيش كلام أحوله، في مؤثرات بس.", reply_to_message_id=mid); return
    names = []
    for x in speech:
        if x[1] not in names: names.append(x[1])
    total = sum(len(x[2]) for x in speech)
    note = ""
    _fxn = [FX[x[1]][0] for x in segs if x[0] == "x" and x[1] in FX]
    if _fxn:
        note += "\n\u0627\u0644\u0645\u0624\u062b\u0631\u0627\u062a: " + "\u060c ".join(_fxn[:12]) + (" \u0648\u063a\u064a\u0631\u0647\u0627 (%d)" % (len(_fxn) - 12) if len(_fxn) > 12 else "")
    if solo:
        vid0 = s["voice"]; eng = vid0[0] if vid0[:2] in ("e:","g:","q:","x:","v:","o:","r:") else "e"
    else:
        eng = eng_force or s.get("mengine", "auto")
        if eng == "auto":
            eng = "g" if (ukey(uid, "g") or not gem_ok(uid, total)) else "e"
    if eng != "e":
        chk = {"g": lambda: None if ukey(uid,"g") else gem_ok(uid,total), "q": lambda: None if ukey(uid,"q") else groq_ok(uid,total),
               "x": lambda: None if ukey(uid,"x") else eleven_ok(uid,total), "v": lambda: voxa_ok(uid,total), "o": lambda: oss_ok(uid,total), "r": lambda: rly_ok(uid,total), "i": lambda: ice_ok(uid,1)}[eng]()
        if chk:
            eng = "e"; note = ("\n" + NOKEY_MSG) if (chk == "nokey") else "\nرصيدك اليومي في المحرك اللي اخترته خلص، فهستخدم Microsoft Edge المجاني."
    if eng == "o" and len(speech) > 12:
        keep = 0; ns = []
        for x in segs:
            if x[0] == "t":
                keep += 1
                if keep > 12: continue
            ns.append(x)
        segs = ns; speech = [x for x in segs if x[0] == "t"]; note += "\nAether Voices بطيئة، فهحول أول 12 سطر بس."
    if not solo and not picked and eng in POOLS:
        sv = s.setdefault("mvoice", {}).setdefault(eng, {})
        if any(n.strip().lower() not in sv for n in names):
            PICK[uid] = {"chat": chat_id, "text": text, "mid": mid, "lines": lines, "eng": eng, "names": names, "mood": MOOD_NOW.get(uid)}
            PICK[uid]["pmid"] = pick_prompt(chat_id, uid, eng, names, note, first=True)
            return
    if solo:
        _v = s["voice"]
        if eng == "e" and not _v.startswith("e:"): _v = edge_fallback(s)
        cast = {"*": ("m", _v, "en-US-JennyNeural")}
        names = ["*"]
    else:
        cast = multi_cast(uid, names, eng)
    mk = MOOD_NOW.get(uid) or s.get("music")  # v144: typed track word, or the pick from /music
    if mk in (None, "auto"): mk = auto_mood(" ".join(x[2] for x in speech))  # else from the text content
    mi = 0
    if mk in MUSIC:
        _t = s.get("mtrack") if mk == s.get("music") else None; n_t = len(TRACKS[mk])
        mi = _pick_track(mk) if _t in (None, "r") else min(int(_t), n_t - 1)
        if mk == "news": mi = 0
    head = ("المحرك: " + ENG_NAMES[eng] + "\nالشخصيات: " + "، ".join(f"{n} ({'بنت' if cast[n][0]=='f' else 'ولد'})" for n in names) + "\n") if not solo else ""
    _scnote = ""
    if _scene_meta:
        _tk = len({m["tk"] for m in _scene_meta if m["tk"]})
        _scnote = ("\nالمشاهد: %d، والموسيقى والمؤثرات بتتغير معاهم" % len(_scene_meta)) if _tk > 1 else ("\nالمشاهد: %d، وفاصل موسيقي بين كل مشهد" % len(_scene_meta))
    _head_txt = head + ("الموسيقى: " + MUSIC[mk][0] + (" (مقطوعة %d)" % (mi + 1) if len(TRACKS[mk]) > 1 else "") + _scnote + "\n" if mk in MUSIC else "") + note.strip() + "\nجاري التحويل، استنى لحظات."
    _pm = tg("sendMessage", chat_id=chat_id, text=_head_txt, reply_to_message_id=mid)
    try: _pid = _pm["result"]["message_id"]
    except Exception: _pid = None
    _pg = {"t0": time.time(), "n": 0, "tot": max(1, len([x for x in segs if x[0] == "t"]))}
    def _tick():
        _pg["n"] += 1
        if not _pid or _pg["n"] % 3: return
        if time.time() - _pg["t0"] < 40: return
        _pg["t0"] = time.time()
        try:
            tg("editMessageText", chat_id=chat_id, message_id=_pid, text=_head_txt + ("\n\u062e\u0644\u0635\u062a %d \u0645\u0646 %d \u0633\u0637\u0631." % (min(_pg["n"], _pg["tot"]), _pg["tot"])))
        except Exception: pass
    pieces = []; budget = MAXTOTAL; state = {}; allitems = []; _t_tts = time.time(); _t_mix = _t_tts
    if eng == "g":
        _flat = [("run", [(x[1], x[2])]) if x[0] == "t" else ("x", x[1]) if x[0] == "x" else ("b", x[1]) for x in segs]
        for kind, v in (gem_runs(segs) if not (_news_solo or _scene_meta) else _flat):
            if kind == "x": pieces.append(("x", v)); continue
            if kind == "b": pieces.append(("b", v)); continue
            tg("sendChatAction", chat_id=chat_id, action="record_voice")
            it = None
            if not state.get("gdead"):
                try: it = gem_run(uid, v, cast, s.get("style","normal"), state)
                except Exception:
                    import traceback as _tb; _tb.print_exc(); state["gdead"] = True
            if it is None:
                it = []; st2 = dict(state); st2["nfail"] = 99
                for nm, t in v: it += multi_line(uid, "g", cast[nm][1], cast[nm][2], t, s.get("style","normal"), st2)
                state["fb"] = True; state["fbv"] = state.get("fbv") or st2.get("fbv")
            pieces.append(("s", it)); allitems += it; _tick()
    else:
      for x in segs:
        if x[0] == "x": pieces.append(("x", x[1])); continue
        if x[0] == "b": pieces.append(("b", x[1])); continue
        nm, t = x[1], x[2][:max(budget, 0)]; budget -= len(t)
        if not t.strip(): continue
        tg("sendChatAction", chat_id=chat_id, action="record_voice")
        it = multi_line(uid, eng, cast[nm][1], cast[nm][2], t, s.get("style","normal"), state)
        pieces.append(("s", it)); allitems += it; _tick()
        if budget <= 0: break
    print("MULTI_REQS eng=%s gemini_requests=%s segs=%d tts_secs=%.1f lines=%d" % (eng, state.get("greq", 0), len(segs), time.time() - _t_tts, len(speech)))
    if state.get("used") and eng in ("g","q","x","v","o","r"):
        {"g": gem_add, "q": groq_add, "x": eleven_add, "v": voxa_add, "o": oss_add, "r": rly_add}[eng](uid, state["used"]) if not (eng in ("g","q","x") and ukey(uid, eng)) else None
    if state.get("lat") and not state.get("fb"): tg("sendMessage", chat_id=chat_id, text="الأسطر الإنجليزي اتقرت بصوت بديل (ViSCO-Ai أو Edge) لأن أصوات Groq عربي بس.")
    if state.get("fb"): tg("sendMessage", chat_id=chat_id, text="بعض الأسطر ما اشتغلتش على " + ENG_NAMES[eng] + (" فحولتها بصوت ViSCO-Ai بنفس النوع ولد/بنت." if state.get("fbv") else " فحولتها بصوت Edge."))
    _t_mix = time.time()
    try:
        data, notes = assemble(pieces, (("%s|%d" % (mk, mi)) + ("|n" if mk == "news" else "") + ("|s" if (_news_solo and mk == "news") else "")) if mk in MUSIC else None)
        if "music" in notes: tg("sendMessage", chat_id=chat_id, text="الموسيقى مش متاحة دلوقتي، بعتّ الصوت من غيرها.")
        if "fx" in notes: tg("sendMessage", chat_id=chat_id, text="بعض المؤثرات مش متاحة دلوقتي وتخطيتها.")
        ext, ct = "ogg", "audio/ogg"
    except Exception as _ex:
        import traceback as _tb; _tb.print_exc()
        ok = all("mpeg" in m for r, m in allitems)
        data = b"".join(r for r, m in allitems) if ok else merge_ogg([to_ogg(r, m) for r, m in allitems])
        ext, ct = ("mp3", "audio/mpeg") if ok else ("ogg", "audio/ogg")
        _em = "ما قدرتش أضبط الصوت والموسيقى، بعتّ الصوت عادي."
        if str(_ex) == "toolong": _em = "النص طويل أوي على السيرفر المجاني، بعتّه من غير موسيقى ومؤثرات. لو محتاج المكس، اقسم النص لجزئين."
        elif str(_ex) == "busy": _em = "السيرفر كان مشغول شوية، بعتّه من غير موسيقى ومؤثرات. جرّب تاني بعد دقيقة."
        tg("sendMessage", chat_id=chat_id, text=_em)
    print("MIX_DONE secs=%.1f bytes=%d fx_mixed=%d" % (time.time() - _t_mix, len(data), len(FXLOG)))
    _trim()
    tg_voice(chat_id, data, f"{BRAND} | " + ("حوار متعدد الأصوات | " + ENG_NAMES[eng] if not solo else "مؤثرات وموسيقى | " + ENG_NAMES[eng]), mid, ext, ct)
def autofx_kb(uid):
    on = bool(st(uid).get("autofx"))
    return {"inline_keyboard": [[{"text": "مؤثرات تلقائية: " + ("شغالة (اضغط للإيقاف)" if on else "مقفولة (اضغط للتشغيل)"), "callback_data": "af:t"}]]}
def music_kb():
    its = [{"text": "" + v[0], "callback_data": "mu:" + k} for k, v in MUSIC.items()]
    return {"inline_keyboard": kb_rows(its, 2) + [[{"text": "تلقائي حسب النص", "callback_data": "mu:auto"}], [{"text": "بدون موسيقى", "callback_data": "mu:none"}]]}
EFFECTS_TEXT = ("المؤثرات الصوتية\n\nاكتب اسم المؤثر بين قوسين مربعين في النص، وهو بيتحط بعد الكلام اللي قبله (أو قبل الكلام لو كتبته أول السطر). مثال:\nالراوي: دخل أحمد البيت [باب]\n\nالمؤثرات المتاحة:\n" + "\n".join("• [" + v[0] + "] أو [" + v[1][-1] + "]" for v in FX.values()) + "\n\nأي وسم مش معروف بيتشال ومش بيتقري. شغال مع الوضع العادي ووضع الحوار.")
CREDITS_TEXT = ("مصادر الموسيقى والمؤثرات\n"
 "موسيقى Kevin MacLeod (incompetech.com) برخصة CC BY 4.0 (creativecommons.org/licenses/by/4.0)\n"
 "موسيقى ومؤثرات من OpenGameArt برخصة CC0، ومن SoundBible برخصة CC BY 3.0 أو Public Domain\n"
 + "\n".join(f"• {x[2]} - {x[3]}" for v in TRACKS.values() for x in v)
 + "\n" + "\n".join(f"• {v[6]} - {v[7]}" for k, v in FX.items() if k not in FX_VARIANTS)
 + "\n" + "\n".join(f"• {x[2]} - {x[3]}" for vv in FX_VARIANTS.values() for x in vv))
TYPES_HELP = ("\u0634\u0631\u062d \u0633\u0631\u064a\u0639\n\n"
 "\u0661) \u0627\u0644\u0646\u0648\u0639 \u0645\u0646 \u0623\u0648\u0644 \u0643\u0644\u0645\u0629\n"
 "\u0627\u0643\u062a\u0628 \u0623\u0648\u0644 \u0643\u0644\u0645\u0629 \u0641\u064a \u0627\u0644\u0646\u0635: \u0623\u062e\u0628\u0627\u0631 \u0623\u0648 \u0631\u0639\u0628 \u0623\u0648 \u062f\u0631\u0627\u0645\u0627 \u0623\u0648 \u0627\u0643\u0634\u0646\u060c \u0648\u0627\u0644\u0628\u0648\u062a \u064a\u062e\u062a\u0627\u0631 \u0627\u0644\u0645\u0648\u0633\u064a\u0642\u0649 \u0648\u0627\u0644\u0645\u0624\u062b\u0631\u0627\u062a \u0639\u0644\u0649 \u062d\u0633\u0628 \u0627\u0644\u0646\u0648\u0639\u060c \u0648\u0627\u0644\u0643\u0644\u0645\u0629 \u0645\u0634 \u0628\u062a\u062a\u0642\u0631\u064a.\n"
 "\u2022 \u0623\u062e\u0628\u0627\u0631: \u0646\u0634\u0631\u0629 \u0647\u0627\u062f\u064a\u0629 \u0628\u0645\u0648\u0633\u064a\u0642\u0649 \u0623\u062e\u0628\u0627\u0631 \u0648\u0625\u0634\u0639\u0627\u0631\u0627\u062a \u0642\u0635\u064a\u0631\u0629\n"
 "\u2022 \u0631\u0639\u0628: \u0645\u0648\u0633\u064a\u0642\u0649 \u0645\u0631\u0639\u0628\u0629 \u0648\u0623\u0635\u0648\u0627\u062a \u0632\u064a \u0628\u0627\u0628\u060c \u062e\u0637\u0648\u0627\u062a\u060c \u0631\u0639\u062f\u060c \u0635\u0631\u0627\u062e\n"
 "\u2022 \u062f\u0631\u0627\u0645\u0627: \u0645\u0648\u0633\u064a\u0642\u0649 \u062f\u0631\u0627\u0645\u064a\u0629 \u0648\u0623\u0635\u0648\u0627\u062a \u0632\u064a \u0645\u0637\u0631\u060c \u0628\u0627\u0628\u060c \u0633\u0627\u0639\u0629\n"
 "\u2022 \u0627\u0643\u0634\u0646: \u0645\u0648\u0633\u064a\u0642\u0649 \u062d\u0645\u0627\u0633\u064a\u0629 \u0648\u0623\u0635\u0648\u0627\u062a \u0632\u064a \u0627\u0646\u0641\u062c\u0627\u0631\u060c \u0631\u0635\u0627\u0635\u060c \u0633\u0627\u0631\u064a\u0646\u0629\n\n"
 "\u0662) \u0627\u0644\u0645\u0624\u062b\u0631\u0627\u062a \u0628\u062a\u064a\u062c\u064a \u0644\u0648\u062d\u062f\u0647\u0627\n"
 "\u0645\u0634 \u0644\u0627\u0632\u0645 \u062a\u0643\u062a\u0628 \u0648\u0633\u0648\u0645. \u0644\u0648 \u0627\u0644\u0646\u0635 \u0641\u064a\u0647 \u00ab\u0627\u0644\u0628\u0627\u0628 \u062e\u0628\u0637\u00bb \u0623\u0648 \u00ab\u0627\u0644\u0645\u0637\u0631 \u0646\u0632\u0644\u00bb \u0627\u0644\u0628\u0648\u062a \u0628\u064a\u062d\u0637 \u0627\u0644\u0635\u0648\u062a \u0627\u0644\u0645\u0646\u0627\u0633\u0628 \u0644\u0648\u062d\u062f\u0647\u060c \u0648\u0628\u064a\u0642\u0648\u0644\u0643 \u0627\u062e\u062a\u0627\u0631 \u0625\u064a\u0647. \u0648\u0644\u0648 \u0639\u0627\u064a\u0632 \u062a\u062a\u062d\u0643\u0645\u060c \u0627\u0643\u062a\u0628 \u0627\u0644\u0648\u0633\u0645 \u0628\u064a\u0646 \u0642\u0648\u0633\u064a\u0646 \u0632\u064a [\u0628\u0627\u0628]\u060c \u0648\u0627\u0644\u0642\u0627\u0626\u0645\u0629 \u0643\u0644\u0647\u0627 \u0641\u064a /effects.\n\n"
 "\u0663) \u0648\u0636\u0639 \u0627\u0644\u062d\u0648\u0627\u0631 /multi\n"
 "\u0627\u0643\u062a\u0628 /multi on\u060c \u0648\u0627\u062e\u062a\u0627\u0631 \u0627\u0644\u0645\u062d\u0631\u0643 \u0645\u0631\u0629 \u0648\u0627\u062d\u062f\u0629\u060c \u0648\u0627\u0628\u0639\u062a \u0627\u0644\u0646\u0635 \u0648\u0643\u0644 \u0633\u0637\u0631: \u0627\u0633\u0645 \u0627\u0644\u0634\u062e\u0635\u064a\u0629: \u0627\u0644\u0643\u0644\u0627\u0645. \u0627\u0644\u0628\u0648\u062a \u0647\u064a\u0633\u0623\u0644\u0643 \u0635\u0648\u062a \u0643\u0644 \u0634\u062e\u0635\u064a\u0629 \u0648\u0627\u062d\u062f\u0629 \u0648\u0631\u0627 \u0627\u0644\u062a\u0627\u0646\u064a\u0629 \u0645\u0646 \u0646\u0641\u0633 \u0627\u0644\u0645\u062d\u0631\u0643\u060c \u0648\u0644\u0645\u0627 \u062a\u062e\u0644\u0635 \u0622\u062e\u0631 \u0635\u0648\u062a \u0627\u0644\u0645\u0642\u0637\u0639 \u0628\u064a\u062a\u0639\u0645\u0644 \u0644\u0648\u062d\u062f\u0647.\n\n"
 "\u0664) \u0627\u0644\u0628\u0627\u0642\u064a\n"
 "/music \u0644\u0644\u0645\u0648\u0633\u064a\u0642\u0649\u060c /voice \u0644\u0644\u0635\u0648\u062a\u060c /keys \u0644\u0645\u0641\u062a\u0627\u062d\u0643 \u0627\u0644\u062e\u0627\u0635\u060c /quota \u0644\u0631\u0635\u064a\u062f\u0643.")
MULTI_HELP = ("وضع الحوار (اختياري)\n\n"
 "بيحول النص اللي فيه شخصيات لصوت واحد، وكل شخصية بصوت مختلف.\n"
 "اكتب كل سطر كده: اسم الشخصية: الكلام\n"
 "مثال:\nأحمد: إزيك يا سارة\nسارة: الحمد لله، عامل إيه؟\n\n"
 "• /multi on لتشغيله: هتختار الأول المحرك (تلقائي أو Gemini أو ElevenLabs أو Groq أو Edge أو غيرهم)، وأصوات الولد والبنت بتيجي منه. /multi off لإيقافه (الأصل إنه مقفول).\n"
 "• البوت بيختار صوت ولد أو بنت من الاسم.\n"
 "• لو غلط: /cast اسم=بنت أو /cast اسم=ولد\n"
 "• السطر من غير اسم بيتقري بصوت الراوي.\n"
 "• بيحسب من رصيدك اليومي في المحرك المختار، ولو خلص أو فشل بيكمل بصوت Edge المجاني.")


MOOD_NOW = {}
PICK = {}
LAST_RUN = {}
def pick_prompt(chat_id, uid, eng, names, note="", head="", first=False, edit_mid=None):
    """ask for the next character voice; the engine is named once, at the start of the flow"""
    sv = st(uid).setdefault("mvoice", {}).setdefault(eng, {})
    miss = [x for x in names if x.strip().lower() not in sv]
    if not miss: return
    n = miss[0]; ci = names.index(n)
    its = [{"text": vlabel(eng, v), "callback_data": "mv:%d:%d" % (ci, vi)} for vi, v in enumerate(eng_voice_list(eng))]
    its.append({"text": "\u0627\u062e\u062a\u0627\u0631 \u0644\u064a \u062a\u0644\u0642\u0627\u0626\u064a", "callback_data": "mv:%d:-1" % ci})
    txt = ""
    if head: txt += head + "\n\n"
    if first:
        txt += "\u0648\u0636\u0639 \u0627\u0644\u062d\u0648\u0627\u0631 \u0639\u0644\u0649: " + ENG_NAMES[eng] + "\n"
        txt += "\u0627\u0644\u0634\u062e\u0635\u064a\u0627\u062a (" + str(len(names)) + "): " + "\u060c ".join(names) + "\n"
        txt += "\u0647\u0646\u062e\u062a\u0627\u0631 \u0635\u0648\u062a \u0643\u0644 \u0634\u062e\u0635\u064a\u0629 \u0648\u0627\u062d\u062f\u0629 \u0648\u0631\u0627 \u0627\u0644\u062a\u0627\u0646\u064a\u0629\u060c \u0648\u0628\u0639\u062f \u0622\u062e\u0631 \u0635\u0648\u062a \u0627\u0644\u0645\u0642\u0637\u0639 \u0628\u064a\u062a\u0639\u0645\u0644 \u0644\u0648\u062d\u062f\u0647." + note + "\n\n"
    txt += "\u0627\u062e\u062a\u0627\u0631 \u0635\u0648\u062a \u00ab" + n + "\u00bb"
    if len(names) > 1:
        txt += " \u2014 %d \u0645\u0646 %d" % (len(names) - len(miss) + 1, len(names))
    if len(miss) > 1:
        txt += "\n\n\u0644\u0633\u0647 \u0645\u0646 \u063a\u064a\u0631 \u0635\u0648\u062a: " + "\u060c ".join("\u00ab" + x + "\u00bb" for x in miss[1:])
    mkp = {"inline_keyboard": kb_rows(its, 2)}
    if edit_mid:
        try:
            r = tg("editMessageText", chat_id=chat_id, message_id=edit_mid, text=txt, reply_markup=mkp)
            if r.get("ok"): return edit_mid
        except Exception: pass
    r = tg("sendMessage", chat_id=chat_id, text=txt, reply_markup=mkp)
    try: return (r.get("result") or {}).get("message_id")
    except Exception: return None
MOOD_STYLE = {"energetic":"excited and energetic","calm":"calm and relaxed","sad":"sad and slow","epic":"epic and powerful","battle":"intense and aggressive","suspense":"suspenseful and tense","lofi":"relaxed and mellow","kids":"playful and cheerful","victory":"triumphant and joyful","serene":"serene and gentle","horror":"eerie, tense, low whispering","romantic":"soft, warm and tender","funny":"playful and humorous","scifi":"mysterious and futuristic","jazz":"smooth and relaxed","detective":"mysterious and serious","nature":"gentle and peaceful","drama":"dramatic and intense","news":"like a professional news announcer","fantasy":"wondrous, like a storyteller","adventure":"adventurous and lively"}
_MW = {"energetic":"حماسي متحمس حماس excited energetic","calm":"هادي هادئ هدوء calm relax relaxed استرخاء","sad":"حزين حزن sad","epic":"ملحمي ملحمه epic","battle":"قتالي قتال معركه battle action اكشن","suspense":"تشويق غموض suspense تشويق وغموض","lofi":"لوفاي lofi","kids":"اطفال كيدز kids","victory":"انتصار نصر victory","serene":"تاملي صفاء serene","horror":"رعب مرعب horror scary","romantic":"رومانسي حب romantic love","funny":"كوميدي مرح مضحك funny comedy","scifi":"خيال علمي scifi sci-fi فضاء","jazz":"جاز jazz","detective":"تحقيق بوليسي detective","nature":"طبيعه nature","drama":"درامي دراما drama","news":"اخباري اخبار نشره news اعلان اعلاني اعلانات promo","fantasy":"سحري خيالي فانتازيا fantasy magic","adventure":"مغامره adventure"}
MOOD_WORDS = {}
for _k, _ws in _MW.items():
    for _w in (_ws.split() if _k != "scifi" else ["خيال علمي", "scifi", "sci-fi", "فضاء"]) if _k not in ("suspense",) else ["تشويق", "غموض", "suspense", "تشويق وغموض"]:
        MOOD_WORDS[_anorm(_w)] = _k
PROFILES = {
 "news":   {"mood": "news",   "beds": ["news"],                      "fx": _v70_names("news")},
 "horror": {"mood": "horror", "beds": ["horror","suspense"],         "fx": _v70_names("horror")},
 "drama":  {"mood": "drama",  "beds": ["drama","sad","epic"],        "fx": _v70_names("drama")},
 "action": {"mood": "battle", "beds": ["battle","epic","energetic"], "fx": _v70_names("action")},
}
_PROFW = {"news": "اخبار اخباري نشره خبر", "horror": "رعب مرعب", "drama": "دراما درامي", "action": "اكشن حماسي حماس قتالي"}
PROF_NOW = {}
def profile_of(text):
    t = (text or "").lstrip()
    m = _re.match(r"\[\s*([^\]\n]{1,24}?)\s*\]", t)
    first = m.group(1) if m else t.partition("\n")[0]
    a = _anorm(first).strip(" .،-!:[]")
    for k, ws in _PROFW.items():
        if a in ws.split(): return k
    return None
def prof_ok(prof, key):
    p = PROFILES.get(prof or "")
    if not p: return True
    try: cat = FX[key][0]
    except Exception: return True
    return cat in p["fx"]
def lead_mood(text):
    t = text.lstrip()
    m = _re.match(r"\[\s*([^\]\n]{1,24}?)\s*\]\s*", t)
    if m:
        k = MOOD_WORDS.get(_anorm(m.group(1)).strip())
        if k: return k, t[m.end():].lstrip()
    first, _, rest = t.partition("\n")
    m = _re.match(r"^\s*([^:\uFF1A\n]{1,24}?)\s*[:\uFF1A]\s*(.*)$", first)
    if m:
        k = MOOD_WORDS.get(_anorm(m.group(1)).strip())
        if k and (m.group(2).strip() or rest.strip()): return k, (m.group(2) + "\n" + rest).strip()
    k = MOOD_WORDS.get(_anorm(first).strip(" .\u060c-!"))
    if k and rest.strip(): return k, rest.strip()
    return None, text
_AKW = {"horror":"رعب مرعب شبح اشباح جثه ظلام مخيف كابوس وحش horror ghost blood scream monster","romantic":"حب احبك عشق حبيبي حبيبتي رومانس غرام love kiss","sad":"حزين بكا دموع وفاه فراق حزن sad cry tears","energetic":"حماس سباق انطلاق مذهل excited amazing race","calm":"هدوء سكون استرخاء نسيم calm peace quiet","battle":"معركه حرب قتال سيف جيش battle war fight sword","drama":"دراما مأساه صدمه خيانه drama betray","news":"خبر اخبار عاجل اعلن تعلن اطلقت news announced breaking","scifi":"فضاء روبوت مستقبل صاروخ space robot future alien","detective":"جريمه تحقيق شرطه لغز مجرم قاتل detective crime murder clue","nature":"غابه نهر جبل طبيعه شجر بحر forest river mountain sea","funny":"نكته مضحك هزار funny joke","fantasy":"سحر ساحر تنين اميره magic dragon wizard fairy","adventure":"مغامره رحله كنز استكشاف adventure treasure journey"}
_extra = {'epic': 'ملحمه ملحمي مجد بطل ابطال قائد عظيم عظمه اسطوره امبراطوريه ملك الملك epic hero legend glory empire kingdom', 'victory': 'انتصر انتصار فوز فاز نجاح تتويج بطوله victory win won triumph champion', 'jazz': 'جاز مقهي المقهي قهوه القهوه ناعمه سهره jazz cafe coffee lounge', 'funny': 'ضحك ضحكه مضحك مهرج طريف نكته كوميدي مسخره يقهقهون funny joke clown laugh comedy', 'battle': 'هجوم هجم مقاتل مقاتلين سلاح رصاص انفجار attack soldier gun explosion', 'adventure': 'مغامره رحله كنز استكشاف جزيره ادغال adventure journey treasure explore island jungle', 'kids': 'اطفال طفل لعبه حكايه الاطفال kids children toy', 'fantasy': 'سحر ساحر تنين قلعه جنيه magic wizard dragon castle fairy', 'suspense': 'تشويق غموض ترقب خطر هروب suspense danger chase mystery'}
for _k, _w in _extra.items(): _AKW[_k] = _AKW.get(_k, '') + ' ' + _anorm(_w)
def _scene_tag_mood(p):
    """v74: a section tag at the start of a scene picks that scene's music"""
    m = _re.match(r"\[\s*([^\]\n]{1,24}?)\s*\]", (p or "").lstrip())
    if not m: return None
    k = MOOD_WORDS.get(_anorm(m.group(1)).strip())
    return k if k in MUSIC else None
def auto_mood(text):
    toks = _re.findall(r"[a-z\u0621-\u064A]+", _anorm(text)); best = None; bs = 0
    for k, ws in _AKW.items():
        kws = ws.split(); sc = 0
        for tk in toks:
            for w in kws:
                if tk == w or (len(w) >= 4 and tk.startswith(w)) or (len(w) >= 4 and len(tk) > 4 and tk.startswith("\u0627\u0644" + w)): sc += 1; break
        if sc > bs: best, bs = k, sc
    return best or "calm"
def scene_split(text, maxn=10):
    """narration -> scenes: blank-line paragraphs, else lines, else sentence groups"""
    ps = [p.strip() for p in _re.split(r"\n\s*\n", text) if p.strip()]
    if len(ps) < 2:
        ps = [p.strip() for p in text.split("\n") if p.strip()]
    if len(ps) < 2 and len(text) > 320:
        sents = [x for x in _re.split(r"(?<=[.!?\u061F])\s+", text) if x.strip()]
        ps = []; cur = ""
        for sn in sents:
            cur = (cur + " " + sn).strip()
            if len(cur) >= 180: ps.append(cur); cur = ""
        if cur: ps.append(cur)
    if len(ps) > maxn:
        ps = ps[:maxn - 1] + [" ".join(ps[maxn - 1:])]
    return ps

def eng_voice_list(eng):
    if eng == "g": return ["g:" + n for n in VOICES]
    pm, pf = POOLS[eng]
    return list(pm) + list(pf)
def vlabel(eng, vid):
    if eng == "q":
        try: return GROQ_VOICES["ar"][1].get(vid[2:].split("-", 1)[1], vid)
        except Exception: return vid
    if eng == "x": return ELEVEN_VOICES.get(vid[2:], vid)
    if eng == "g": n = vid[2:]; return n + " - " + VOICES.get(n, "") + " (" + gwho(n) + ")"
    if eng == "e":
        try:
            _, cc, nm = vid.split("-", 2)
            gd = (EDGE.get(vid) or {}).get("Gender")
            who = "ولد" if gd == "Male" else ("بنت" if gd == "Female" else ("ولد" if vid in MV else "بنت"))
            return nm.replace("Neural", "") + " (" + ARC.get(cc, cc) + ") " + who
        except Exception: return vid
    return disp(vid)
def run_picked(uid, p):
    with HEAVY:
        MOOD_NOW[uid] = p["mood"]
        try: multi_speak(p["chat"], uid, p["text"], p["mid"], p["lines"], picked=True, eng_force=p["eng"])
        except Exception:
            import traceback as _tb; _tb.print_exc()
            tg("sendMessage", chat_id=p["chat"], text="حصلت مشكلة في التحويل، جرب تاني.")
        finally: MOOD_NOW.pop(uid, None)
HEAVY = threading.Semaphore(2)
PLAIN = {}
def speak(chat_id, uid, text, mid):
    _NH.text = text
    with HEAVY:
        prof = profile_of(text)
        mood, text2 = lead_mood(text)
        if prof:
            mood = PROFILES[prof]["mood"]
            _t = text.lstrip(); _m = _re.match(r"\[\s*[^\]\n]{1,24}?\s*\]\s*", _t)
            _t = _t[_m.end():] if _m else _t.partition("\n")[2]
            text2 = _t.strip() or text
            PROF_NOW[uid] = prof
        if mood: MOOD_NOW[uid] = mood
        try: return _speak_impl(chat_id, uid, text2 if mood else text, mid)
        finally:
            MOOD_NOW.pop(uid, None); PROF_NOW.pop(uid, None)
def _speak_impl(chat_id, uid, text, mid):
    s = st(uid)
    text = text.replace('\\n', '\n').replace('\\r', '').strip()
    if s.get('multi') and time.time() - float(s.get('multi_at') or 0) > 1800:  # v69: dialogue mode is never sticky; it expires unless switched on in the last 30 min
        s['multi'] = False; s.pop('multi_at', None); save()
    _pl = PLAIN.get(uid)
    if s.get('multi') and not _pl:
        _ln = parse_multi(text)
        if len({n for n,_ in _ln}) >= 2:
            try: multi_speak(chat_id, uid, text, mid, _ln); return
            except Exception:
                import traceback as _tb; _tb.print_exc()
                tg('sendMessage', chat_id=chat_id, text='حصلت مشكلة في وضع الحوار، هحول النص عادي.')
    if not _pl and (FXTAG.search(text) or s.get('music') in MUSIC or MOOD_NOW.get(uid) or s.get('music') == 'auto' or (s.get('autofx') and auto_has(text))):
        try: multi_speak(chat_id, uid, text, mid, [("*", text)], solo=True); return
        except Exception:
            import traceback as _tb; _tb.print_exc()
            tg('sendMessage', chat_id=chat_id, text='حصلت مشكلة في المؤثرات والموسيقى، هحول النص عادي.')
            text = FXTAG.sub('', text).strip()
    cs = chunks(text[:MAXTOTAL], 190 if s["voice"].startswith("q:") else 200 if s["voice"].startswith("v:") else 150 if s["voice"].startswith("o:") else 180 if s["voice"].startswith("r:") else MAXCH)
    if len(text) > MAXTOTAL:
        tg("sendMessage", chat_id=chat_id, text=f"النص طويل، هحول أول {MAXTOTAL} حرف بس.", reply_to_message_id=mid)
    if len(cs) > 2:
        tg("sendMessage", chat_id=chat_id, text="النص طويل، التحويل هياخد دقيقة أو اتنين. استنى لحظات.", reply_to_message_id=mid)
    items = []
    vid = s["voice"]; total = sum(len(c) for c in cs); counted = False
    gcount = False; ecount = False
    if vid.startswith("q:"):
        uk = ukey(uid, "q")
        why = None if uk else groq_ok(uid, total)
        if why:
            vid = edge_fallback(s)
            tg("sendMessage", chat_id=chat_id, text=("خلص رصيدك اليومي من أصوات Groq، فهحول بصوت Edge المجاني. الرصيد بيتجدد بكرة." if why == "user" else "أصوات Groq وصلت للحد اليومي للبوت كله، فهحول بصوت Edge. جرب Groq تاني بكرة."), reply_to_message_id=mid)
            cs = chunks(text[:MAXTOTAL])
        else:
            try:
                lg, vn = vid[2:].split("-", 1)
                for c in cs:
                    tg("sendChatAction", chat_id=chat_id, action="record_voice")
                    items.append(groq_tts(c, lg, vn, uk)); time.sleep(0.5)
                gcount = not uk
            except Exception:
                items = []; vid = edge_fallback(s); cs = chunks(text[:MAXTOTAL])
                tg("sendMessage", chat_id=chat_id, text=("مفتاحك في Groq مش شغال، راجع المفتاح من /keys، وحولت بصوت Edge." if uk else "أصوات Groq مش متاحة دلوقتي، هحول بصوت Edge."), reply_to_message_id=mid)
    elif vid.startswith("x:"):
        ux = ukey(uid, "x")
        why = None if ux else eleven_ok(uid, total)
        if why:
            vid = edge_fallback(s)
            tg("sendMessage", chat_id=chat_id, text=("خلص رصيدك اليومي من أصوات ElevenLabs، فهحول بصوت Edge المجاني. الرصيد بيتجدد بكرة." if why == "user" else "أصوات ElevenLabs وصلت للحد اليومي للبوت كله، فهحول بصوت Edge. جرب تاني بكرة."), reply_to_message_id=mid)
        else:
            try:
                for c in cs:
                    tg("sendChatAction", chat_id=chat_id, action="record_voice")
                    items.append(eleven_tts(c, vid[2:], ux))
                ecount = not ux
            except Exception:
                items = []; vid = edge_fallback(s)
                tg("sendMessage", chat_id=chat_id, text=("مفتاحك في ElevenLabs مش شغال، راجع المفتاح من /keys، وحولت بصوت Edge." if ux else "أصوات ElevenLabs مش متاحة دلوقتي، هحول بصوت Edge."), reply_to_message_id=mid)
    elif vid.startswith("v:"):
        why = voxa_ok(uid, total)
        if why:
            vid = edge_fallback(s)
            tg("sendMessage", chat_id=chat_id, text=("خلص رصيدك اليومي من ViSCO-Ai، فهحول بصوت Edge المجاني. الرصيد بيتجدد بكرة." if why == "user" else "ViSCO-Ai مش متاحة دلوقتي، هحول بصوت Edge المجاني."))
            cs = chunks(text[:MAXTOTAL])
        else:
            try:
                for c in cs:
                    tg("sendChatAction", chat_id=chat_id, action="record_voice")
                    items.append(voxa_tts(c, vid[2:]))
                voxa_add(uid, total)
            except Exception:
                items = []; vid = edge_fallback(s); cs = chunks(text[:MAXTOTAL])
                tg("sendMessage", chat_id=chat_id, text="ViSCO-Ai مش متاحة دلوقتي (السيرفر بتاعها مجاني وممكن يقف)، حولت بصوت Edge.")
    elif vid.startswith("i:") and vid[2:] in ICE_V:
        _tx = text.strip()
        why = "long" if len(_tx) > ICE_MAX else ice_ok(uid, total)
        if why:
            vid = edge_fallback(s)
            tg("sendMessage", chat_id=chat_id, text=("\u0644\u0647\u062c\u0627\u062a ICE-012 \u0644\u0644\u0646\u0635\u0648\u0635 \u0627\u0644\u0642\u0635\u064a\u0631\u0629 (\u062d\u062a\u0649 %d \u062d\u0631\u0641)\u060c \u0641\u0647\u062d\u0648\u0644 \u0628\u0635\u0648\u062a Edge \u0627\u0644\u0645\u062c\u0627\u0646\u064a." % ICE_MAX if why == "long" else "\u062e\u0644\u0635 \u0631\u0635\u064a\u062f\u0643 \u0627\u0644\u064a\u0648\u0645\u064a \u0645\u0646 \u0644\u0647\u062c\u0627\u062a ICE-012\u060c \u0641\u0647\u062d\u0648\u0644 \u0628\u0635\u0648\u062a Edge \u0627\u0644\u0645\u062c\u0627\u0646\u064a. \u0627\u0644\u0631\u0635\u064a\u062f \u0628\u064a\u062a\u062c\u062f\u062f \u0628\u0643\u0631\u0629." if why == "user" else "\u0644\u0647\u062c\u0627\u062a ICE-012 \u0645\u0634 \u0645\u062a\u0627\u062d\u0629 \u062f\u0644\u0648\u0642\u062a\u064a\u060c \u0647\u062d\u0648\u0644 \u0628\u0635\u0648\u062a Edge \u0627\u0644\u0645\u062c\u0627\u0646\u064a."))
            cs = chunks(text[:MAXTOTAL])
        else:
            try:
                tg("sendMessage", chat_id=chat_id, text="\u0644\u0647\u062c\u0627\u062a ICE-012 \u062a\u062c\u0631\u064a\u0628\u064a\u0629\u060c \u0627\u0644\u062a\u062d\u0648\u064a\u0644 \u0645\u0645\u0643\u0646 \u064a\u0627\u062e\u062f \u0645\u0646 \u062b\u0648\u0627\u0646\u064a \u0644\u062d\u062f \u062f\u0642\u064a\u0642\u0629 \u0648\u0646\u0635. \u0627\u0633\u062a\u0646\u0649 \u0634\u0648\u064a\u0629.")
                tg("sendChatAction", chat_id=chat_id, action="record_voice")
                items.append(ice_tts(_tx, vid[2:]))
                ice_add(uid)
            except Exception:
                items = []; vid = edge_fallback(s); cs = chunks(text[:MAXTOTAL])
                tg("sendMessage", chat_id=chat_id, text="\u0644\u0647\u062c\u0627\u062a ICE-012 \u0645\u0634 \u0645\u062a\u0627\u062d\u0629 \u062f\u0644\u0648\u0642\u062a\u064a (\u062e\u062f\u0645\u0629 \u0645\u062c\u0627\u0646\u064a\u0629 \u062e\u0627\u0631\u062c\u064a\u0629)\u060c \u062d\u0648\u0644\u062a \u0628\u0635\u0648\u062a Edge.")
    elif vid.startswith("r:") and vid[2:] in RLY_VOICES:
        why = rly_ok(uid, total)
        if why:
            vid = edge_fallback(s)
            tg("sendMessage", chat_id=chat_id, text=("خلص رصيدك اليومي من أصوات OpenAI، فهحول بصوت Edge المجاني. الرصيد بيتجدد بكرة." if why == "user" else "أصوات OpenAI مش متاحة دلوقتي، هحول بصوت Edge المجاني."))
            cs = chunks(text[:MAXTOTAL])
        else:
            try:
                for c in cs:
                    tg("sendChatAction", chat_id=chat_id, action="record_voice")
                    items.append(rly_tts(c, vid[2:]))
                rly_add(uid, total)
            except Exception:
                items = []; vid = edge_fallback(s); cs = chunks(text[:MAXTOTAL])
                tg("sendMessage", chat_id=chat_id, text="أصوات OpenAI مش متاحة دلوقتي، حولت بصوت Edge.")
    elif vid.startswith("o:") and vid[2:] in OSS_VOICES:
        why = oss_ok(uid, total)
        if why:
            vid = edge_fallback(s)
            tg("sendMessage", chat_id=chat_id, text=("خلص رصيدك اليومي من Aether Voices، فهحول بصوت Edge المجاني. الرصيد بيتجدد بكرة." if why == "user" else "Aether Voices مش متاحة دلوقتي، هحول بصوت Edge المجاني."))
            cs = chunks(text[:MAXTOTAL])
        else:
            try:
                for c in cs:
                    tg("sendChatAction", chat_id=chat_id, action="record_voice")
                    items.append(oss_tts(c, vid[2:]))
                oss_add(uid, total)
            except Exception:
                items = []; vid = edge_fallback(s); cs = chunks(text[:MAXTOTAL])
                tg("sendMessage", chat_id=chat_id, text="Aether Voices مش متاحة دلوقتي، حولت بصوت Edge.")
    elif vid.startswith("g:"):
        ug = ukey(uid, "g")
        why = None if ug else gem_ok(uid, total)
        if why:
            vid = edge_fallback(s)
            tg("sendMessage", chat_id=chat_id, text=(NOKEY_MSG if why == "nokey" else "خلص رصيدك اليومي من أصوات Gemini، فهحول بصوت Edge المجاني. الرصيد بيتجدد بكرة." if why == "user" else "أصوات Gemini وصلت للحد اليومي للبوت كله، فهحول بصوت Edge. جرب Gemini تاني بكرة."), reply_to_message_id=mid)
        else: counted = not ug
    try:
        if not items:
            for n, c in enumerate(cs):
                tg("sendChatAction", chat_id=chat_id, action="record_voice")
                items.append(one_chunk(c, vid, s["style"], n == 0, ukey(uid, "g") if vid.startswith("g:") else None))
        if counted: gem_add(uid, total)
        if gcount: groq_add(uid, total)
        if ecount: eleven_add(uid, total)
        kinds = {("mp3" if "mpeg" in m else "ogg" if r[:4] == b"OggS" else "pcm" if (r[:4] != b"RIFF") else "wav") for r, m in items}
        if kinds == {"ogg"}:
            data = merge_ogg([r for r, m in items]); ext = "ogg"; ct = "audio/ogg"
        elif kinds == {"mp3"}:
            data = b"".join(r for r, m in items); ext = "mp3"; ct = "audio/mpeg"
        elif kinds == {"pcm"} and len({m for r, m in items}) == 1:
            data = to_ogg(b"".join(r for r, m in items), items[0][1]); ext = "ogg"; ct = "audio/ogg"
        else:
            data = merge_ogg([to_ogg(r, m) for r, m in items]); ext = "ogg"; ct = "audio/ogg"
    except Exception:
        tg("sendMessage", chat_id=chat_id, text="حصلت مشكلة وقت التحويل، جرب تاني بعد شوية.", reply_to_message_id=mid); return
    tg_voice(chat_id, data, f"{BRAND} | {disp(vid)}", mid, ext, ct)


# ---- AI section: chat with Gemini (v80) ----
AI_MODELS = ["gemini-3.5-flash-lite", "gemini-3.8-flash"]
AI_TTL = 1800
AI_TURNS = 8
AI_SYS_OLD = ("انت مساعد صوتي ودود جوه بوت تقنيات المستقبل. ردك هيتحول لصوت، فخليه قصير وطبيعي (من جملة لأربع جمل)، "
          "بنفس لغة ولهجة المستخدم (لو بيتكلم مصري رد بالمصري). من غير رموز ولا ماركداون ولا ايموجي ولا قوايم ولا أقواس مربعة. "
          "اكتب الأرقام والاختصارات بشكل يتقري بسهولة.")
AI_SYS = ("انت مساعد صوتي ودود جوه بوت تقنيات المستقبل. ردك هيتحول لصوت. جاوب على قد السؤال بس، بإيجاز: جملة أو جملتين، وأطول حاجة أربع جمل لو السؤال محتاج. "
          "بنفس لغة ولهجة المستخدم (لو بيتكلم مصري رد بالمصري). من غير رموز ولا ماركداون ولا ايموجي ولا قوايم ولا أقواس. اكتب الأرقام بشكل يتقري بسهولة. "
          "لو في قسم 'أخبار حديثة' تحت، اعتمد عليها في أي سؤال عن حاجة جديدة أو أخبار، وصيغها بكلامك من غير ما تنقل العنوان حرفيا ومن غير ذكر اسم أي موقع أو قناة أو وكالة. "
          "لو سألوا عن نتيجة مباراة أو حدث، دور في العناوين على النتيجة أو الخلاصة وقولها مباشرة في جملة قصيرة (مثلا مين كسب وبكام)، ولو العناوين بتدل على النتيجة اعتمد عليها. "
          "أي اسم أو كلمة أجنبية، زي أسماء الفرق واللاعبين والشركات والمنتجات والأماكن والمصطلحات التقنية، اكتبها بالحروف اللاتينية الإنجليزية زي ما هي ومتكتبهاش بحروف عربية. مثلا Primeiro de Agosto و Nvidia و Apple و Siri و OpenAI. والكلام العربي يفضل عربي. "
          "لو الأخبار دي مفيهاش اللي اتسأل عنه قول بصراحة إنك ملقيتش خبر عن ده، وجاوب من معلوماتك وقول إنها ممكن تكون قديمة.")
AI_MENU_TEXT = "قسم الذكاء الاصطناعي\n\nاختار:"
AI_INTRO = ("دردشة مع جيمناي شغالة. تقدر تغير صوتها من الزر تحت. الأخبار الحديثة بتتجاب من مصادر مجانية، وغير الأخبار من معلومات جيمناي وممكن تكون قديمة.\nلو بعتلي نص هرد عليك بنص، ولو بعتلي رسالة صوتية هرد عليك برسالة صوتية بالصوت اللي اخترته، وبفتكر كلامنا اللي فات.\n"
            "بستخدم مفتاح Gemini المجاني بتاعك من /keys.\nلإنهاء الدردشة اضغط الزر تحت أو ابعت /stop.")
AI_NOKEY = ("دردشة جيمناي بتحتاج مفتاح Gemini المجاني بتاعك.\nاضغط مفاتيحي أو ابعت /keys وضيف مفتاح (مجاني من Google AI Studio)، وبعدها افتح الدردشة تاني.")
AI_QUOTA = ("الحد المجاني بتاع مفتاح Gemini بتاعك خلص دلوقتي (الرسائل في الدقيقة أو في اليوم). استنى شوية وجرب تاني، أو ضيف مفتاح تاني من /keys.")

# ---- free news context (RSS, no key). Titles only, outlet names never shown. ----
NEWS_FEEDS = [
 "https://feeds.bbci.co.uk/arabic/rss.xml", "https://rss.dw.com/xml/rss-ar-all", "https://www.france24.com/ar/rss",
 "https://www.aljazeera.net/aljazeerarss/a7c186be-1baa-4bd4-9d80-a84db769f779/73d0e1b4-532f-45ef-b135-bfdff8b8cab9",
 "https://www.aljazeera.com/xml/rss/all.xml", "https://feeds.bbci.co.uk/news/world/rss.xml",
 "https://www.youm7.com/rss/SectionRss?SectionID=65",
 "https://feeds.bbci.co.uk/news/technology/rss.xml", "https://techcrunch.com/feed/", "https://www.theverge.com/rss/index.xml",
 "https://feeds.arstechnica.com/arstechnica/index", "https://www.engadget.com/rss.xml", "https://www.aitnews.com/feed/",
]
NEWS_TOPICS = {
 "sports": ["https://news.google.com/rss/headlines/section/topic/SPORTS?hl=ar&gl=EG&ceid=EG:ar", "https://www.youm7.com/rss/SectionRss?SectionID=48", "https://feeds.bbci.co.uk/sport/rss.xml"],
 "politics": ["https://news.google.com/rss/headlines/section/topic/NATION?hl=ar&gl=EG&ceid=EG:ar", "https://news.google.com/rss/headlines/section/topic/WORLD?hl=ar&gl=EG&ceid=EG:ar"],
 "economy": ["https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=ar&gl=EG&ceid=EG:ar"],
 "tech": ["https://news.google.com/rss/headlines/section/topic/TECHNOLOGY?hl=ar&gl=EG&ceid=EG:ar"],
 "health": ["https://news.google.com/rss/headlines/section/topic/HEALTH?hl=ar&gl=EG&ceid=EG:ar"],
 "science": ["https://news.google.com/rss/headlines/section/topic/SCIENCE?hl=ar&gl=EG&ceid=EG:ar"],
 "entertainment": ["https://news.google.com/rss/headlines/section/topic/ENTERTAINMENT?hl=ar&gl=EG&ceid=EG:ar"],
 "egypt": ["https://news.google.com/rss/headlines/section/geo/Cairo?hl=ar&gl=EG&ceid=EG:ar", "https://www.youm7.com/rss/SectionRss?SectionID=65"],
}
NEWS_CATWORDS = {
 "sports": "كورة|كرة|رياض|مباراة|ماتش|دوري|كأس|هدف|اهلي|الأهلي|زمالك|الزمالك|ليفربول|برشلونة|ريال|صلاح|منتخب|بطولة|فوز|هزيمة|تعادل|football|soccer|match|league|cup|score",
 "politics": "سياس|رئيس|حكوم|وزير|انتخاب|برلمان|حرب|غزة|اسرائيل|إسرائيل|ايران|إيران|امريكا|أمريكا|ترامب|روسيا|اوكرانيا|أوكرانيا|سودان|عسكري|politic|president|war|election|minister",
 "economy": "اقتصاد|دولار|جنيه|ذهب|سعر|اسعار|أسعار|بورصة|تضخم|فايدة|فائدة|بنك|استثمار|economy|dollar|gold|price|stock|inflation|market",
 "tech": "تكنولوج|ذكاء|اصطناعي|شريحة|انفيديا|إنفيديا|موبايل|ايفون|آيفون|سامسونج|اندرويد|أندرويد|ابل|أبل|جوجل|مايكروسوفت|شات|اوبن|تطبيق|AI|tech|iphone|android|apple|google|openai|chatgpt|gemini",
 "health": "صحة|مرض|دواء|علاج|طبيب|فيروس|وباء|مستشفى|health|disease|virus|medical",
 "science": "علم|علماء|فضاء|ناسا|كوكب|اكتشاف|بحث علمي|مناخ|science|space|nasa|planet|climate",
 "entertainment": "فن|فنان|فيلم|مسلسل|سينما|مهرجان|ممثل|مغني|اغنية|أغنية|حفل|entertainment|movie|film|series|singer|actor|celebrity",
 "egypt": "مصر|القاهرة|محافظة|المرور|الطقس|الجو|مترو|كهرباء|تموين|egypt|cairo|weather",
}
NEWS_CACHE = {"t": 0, "items": [], "cat": {}}
NEWS_LOCK = threading.Lock()
NEWS_CAP = 3.5
_NEWS_STOP = set("ما ماذا هل في من على عن الى إلى انا أنا هو هي ده دي ايه إيه اللي كان كانت يا مع او أو the a an of in on is are what who how when".split())
def _news_parse(xml):
    out = []
    for m in _re.finditer(r"<(?:item|entry)[ >](.*?)</(?:item|entry)>", xml, _re.S):
        b = m.group(1)
        t = _re.search(r"<title[^>]*>(.*?)</title>", b, _re.S)
        if not t: continue
        t = _re.sub(r"<!\[CDATA\[|\]\]>|<[^>]+>", "", t.group(1)).strip()
        d = _re.search(r"<(?:description|summary)[^>]*>(.*?)</(?:description|summary)>", b, _re.S)
        d = _re.sub(r"<!\[CDATA\[|\]\]>|<[^>]+>", "", d.group(1)).strip() if d else ""
        import html as _h
        t = _h.unescape(t); d = _h.unescape(d)
        d = _re.sub(r"<[^>]+>", "", d).strip()
        if "news.google.com" in b or len(d) < 25 or d.startswith(t[:30]): d = ""
        t = _re.sub(r"\s+[-|–]\s+[^-|–]{2,40}$", "", t)
        for _o in ("اليوم السابع", "BBC News", "بي بي سي", "الجزيرة", "دويتشه فيله", "فرانس 24"): t = t.replace(_o, "").strip(" -|:"); d = d.replace(_o, "").strip(" -|:")   # drop trailing outlet name (Google News style)
        pd = _re.search(r"<(?:pubDate|published|updated)[^>]*>(.*?)</(?:pubDate|published|updated)>", b, _re.S)
        ts = 0
        if pd:
            try:
                import email.utils as _eu; ts = _eu.parsedate_to_datetime(pd.group(1).strip()).timestamp()
            except Exception:
                try:
                    import datetime as _dt; ts = _dt.datetime.fromisoformat(pd.group(1).strip().replace("Z", "+00:00")).timestamp()
                except Exception: ts = 0
        if ts and time.time() - ts > 7 * 86400: continue   # nothing older than 7 days
        out.append((t[:160], d[:160], ts))
        if len(out) >= 12: break
    return out
def _news_get(url, out, i):
    try:
        r = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; FutureTTSBot/1.0)"})
        out[i] = _news_parse(urllib.request.urlopen(r, timeout=NEWS_CAP).read().decode("utf-8", "replace"))
    except Exception:
        out[i] = []
def news_refresh(extra_urls=(), cap=NEWS_CAP, with_topics=False):
    urls = list(NEWS_FEEDS) + (["__T__"] if False else []) + list(extra_urls)
    if with_topics:
        for _c, _l in NEWS_TOPICS.items(): urls += _l
    out = [None] * len(urls); th = []
    for i, u in enumerate(urls):
        t = threading.Thread(target=_news_get, args=(u, out, i), daemon=True); t.start(); th.append(t)
    end = time.time() + cap
    for t in th: t.join(max(0.05, end - time.time()))
    return [x or [] for x in out], len(NEWS_FEEDS) + 0, urls
def _news_cats(question):
    q = (question or "").lower(); out = []
    for c, ws in NEWS_CATWORDS.items():
        if _re.search(ws.lower(), q): out.append(c)
    return out
_NEWS_FILL = set("ايه إيه نتيجة مباراة ماتش النهارده النهاردة اليوم امبارح أمس اخر آخر اخبار أخبار خبر جديد حاليا دلوقتي الان الآن لسه حصل اتحصل قولي عايز عاوز عايزة ممكن لو سمحت كان كانت كام هو هي".split())
def news_context(question=None):
    """returns text block (no outlet names) or ''. Parallel free RSS + Google News search for the typed question + category feeds."""
    now = time.time(); q = None; extra = []
    if question:
        words = [(w[1:] if (w[0] == "و" and len(w) > 3) else w) for w in _re.findall(r"[\w\u0600-\u06FF]{2,}", question) if w.lower() not in _NEWS_STOP and w not in _NEWS_FILL]
        if words:
            q = " ".join(words[:5])
            extra = ["https://news.google.com/rss/search?q=" + urllib.parse.quote(q + " when:7d") + "&hl=ar&gl=EG&ceid=EG:ar"]
            if len(words) > 2: extra.append("https://news.google.com/rss/search?q=" + urllib.parse.quote(" ".join(words[:2]) + " when:7d") + "&hl=ar&gl=EG&ceid=EG:ar")
    with NEWS_LOCK: fresh = now - NEWS_CACHE["t"] < 300 and NEWS_CACHE["items"]
    if fresh:
        base = NEWS_CACHE["items"]; cat = NEWS_CACHE["cat"]; search_items = []
        if extra:
            lists, _n, _u = news_refresh(extra)
            search_items = [x for l in lists[len(NEWS_FEEDS):] for x in l]
    else:
        lists, _n, urls = news_refresh(extra, with_topics=True)
        base = [x for l in lists[:len(NEWS_FEEDS)] for x in l]
        search_items = [x for l in lists[len(NEWS_FEEDS):len(NEWS_FEEDS) + len(extra)] for x in l]
        cat = {}; i = len(NEWS_FEEDS) + len(extra)
        for c, ul in NEWS_TOPICS.items():
            cat[c] = [x for l in lists[i:i + len(ul)] for x in l]; i += len(ul)
        with NEWS_LOCK: NEWS_CACHE.update({"t": now, "items": base, "cat": cat})
    items = list(search_items[:8])
    for c in _news_cats(question)[:2]: items += (cat.get(c) or [])[:6]
    if question and base:
        toks = {w.lower() for w in _re.findall(r"[\w\u0600-\u06FF]{3,}", question) if w.lower() not in _NEWS_STOP and w not in _NEWS_FILL}
        pool = base + [x for l in cat.values() for x in l]
        sc = sorted(pool, key=lambda it: -sum(1 for w in toks if w in (it[0] + " " + it[1]).lower()))
        items += [it for it in sc if sum(1 for w in toks if w in (it[0] + " " + it[1]).lower()) > 0][:5]
    if not items: items = sorted(base + [x for l in cat.values() for x in l[:3]], key=lambda it: -(it[2] if len(it) > 2 else 0))[:14]
    seen = set(); lines = []
    items.sort(key=lambda it: -(it[2] if len(it) > 2 else 0))
    for it in items:
        t, d = it[0], it[1]; ts = it[2] if len(it) > 2 else 0
        if t in seen: continue
        seen.add(t); lines.append("- " + (time.strftime("%Y-%m-%d", time.gmtime(ts + 7200)) + " " if ts else "") + t + (" : " + d if d else ""))
    return "أخبار حديثة (للاستخدام الداخلي):\n" + "\n".join(lines[:16]) if lines else ""


AI_DEFAULT_VOICE = "Kore"
AI_BACKUP = "egyptianm"
def ai_voice(uid):
    v = st(uid).get("aivoice") or AI_DEFAULT_VOICE
    return v if v in VOICES else AI_DEFAULT_VOICE
def ai_voice_kb():
    its = [{"text": "%s - %s (%s)" % (n, VOICES[n], gwho(n)), "callback_data": "av:" + n} for n in VOICES]
    return {"inline_keyboard": kb_rows(its, 2) + [[{"text": "رجوع", "callback_data": "aic"}]]}
def ai_say(chat_id, uid, mid, reply):
    _NH.text = reply
    """Gemini voice on the user's own keys only; then ViSCO backup; then text. Never Edge/Microsoft. Caption says which engine spoke."""
    keys = ukey(uid, "g"); v = ai_voice(uid); t0 = time.time()
    tg("sendChatAction", chat_id=chat_id, action="record_voice")
    try:
        raw, mime = gemini_tts(reply, v, "", keys)
        data = to_ogg(raw, mime)
        print("AITIME gemini_tts=%.1fs" % (time.time() - t0))
        tg_voice(chat_id, data, "%s | Gemini %s" % (BRAND, v), mid, "ogg", "audio/ogg"); return
    except Exception:
        print("AITIME gemini_tts failed after %.1fs" % (time.time() - t0))
    tg("sendMessage", chat_id=chat_id, text="أصوات Gemini خلصت حدها المجاني على مفاتيحك دلوقتي، هقرا الرد بصوت ViSCO-Ai %s (صوت بديل، ممكن ياخد من 20 ثانية لدقيقتين)." % AI_BACKUP, reply_to_message_id=mid)
    t0 = time.time()
    try:
        if not VOXA_KEY: raise RuntimeError("novox")
        parts = []
        for c in chunks(reply, 200):
            tg("sendChatAction", chat_id=chat_id, action="record_voice")
            parts.append(voxa_tts(c, AI_BACKUP)[0])
        data = merge_ogg(parts) if len(parts) > 1 else parts[0]
        print("AITIME visco=%.1fs" % (time.time() - t0))
        tg_voice(chat_id, data, "%s | ViSCO-Ai %s (بديل)" % (BRAND, AI_BACKUP), mid, "ogg", "audio/ogg"); return
    except Exception:
        pass
    tg("sendMessage", chat_id=chat_id, text="ViSCO-Ai كمان مش متاح دلوقتي، دي إجابة جيمناي مكتوبة:\\n\\n" + reply, reply_to_message_id=mid)

def ai_menu_kb():
    return {"inline_keyboard":[[{"text":"توليد صور","callback_data":"aii"}],[{"text":"توليد موسيقى","callback_data":"aim"}],[{"text":"وصف صورة وفيديو","callback_data":"aid"}],[{"text":"تفريغ الكلام","callback_data":"aitx"}],[{"text":"ترجمة فيديو","callback_data":"aitl"}],[{"text":"كتابة اسم على شهادة","callback_data":"aicr"}],[{"text":"تعديل فيديو","callback_data":"avd"}],[{"text":"رجوع","callback_data":"lp:0"}]]}
def ai_stop_kb():
    return {"inline_keyboard":[[{"text":"تغيير صوت الدردشة","callback_data":"avm"}],[{"text":"إنهاء الدردشة","callback_data":"aix"}]]}
def ai_on(uid):
    s = st(uid)
    if not s.get("aichat"): return False
    if time.time() - float(s.get("aichat_at") or 0) > AI_TTL:
        s["aichat"] = False; save(); return False
    return True
def ai_start(uid):
    threading.Thread(target=news_context, daemon=True).start()
    s = st(uid); s["aitr"] = False; s["aitl"] = False; s["aicr"] = False; s["aidesc"] = False; s["aimus"] = False; s["aichat"] = True; s["aichat_at"] = time.time(); s["aihist"] = []; save()
def ai_stop(uid):
    s = st(uid); s["aitr"] = False; s["aitl"] = False; s["aicr"] = False; s["aidesc"] = False; s["aimus"] = False; s["aiimg"] = False; s["aichat"] = False; s.pop("aihist", None); s.pop("aichat_at", None); save()

# ---- AI image generation (Pollinations, free, no key). One global queue, 45 s spacing. ----
import queue as _queue
IMG_TTL = 1800
IMG_GAP = 46
IMG_MAXQ = 8
IMG_INTRO = ("توليد صور جاهز. ابعت وصف الصورة بنص أو برسالة صوتية، بالعربي أو بالإنجليزي، وهرجعلك صورة.\n"
             "الخدمة مجانية من Pollinations وبتولد صورة واحدة كل 45 ثانية لكل المستخدمين مع بعض، فلو في دور هقولك قد إيه تستنى. الصورة الواحدة بتاخد حوالي 10 ثواني لما يجيلها دورها.\n"
             "الصور مقاسها 768 بكسل وعليها علامة pollinations.ai، وده من الخدمة المجانية.\n"
             "الخدمة بتفهم الإنجليزي أحسن، فالوصف العربي بيتترجم الأول بمفتاح Gemini بتاعك (طلب صغير من حدك المجاني).\n"
             "الوصف المفصل بيدي نتيجة أحسن. لإنهاء الوضع اضغط الزر تحت أو ابعت /stop.")
IMG_DOWN = "خدمة توليد الصور المجانية مش متاحة دلوقتي. جرب تاني بعد شوية."
IMG_Q = _queue.Queue()
IMG_LOCK = threading.Lock()
IMG_STATE = {"next_ok": 0.0, "pending": {}, "n": 0}
def img_kb():
    return {"inline_keyboard":[[{"text":"إنهاء توليد الصور","callback_data":"aixi"}]]}
def img_on(uid):
    s = st(uid)
    if not s.get("aiimg"): return False
    if time.time() - float(s.get("aiimg_at") or 0) > IMG_TTL:
        s["aiimg"] = False; save(); return False
    return True
def img_start(uid):
    s = st(uid); s["aitr"] = False; s["aitl"] = False; s["aicr"] = False; s["aidesc"] = False; s["aimus"] = False; s["aiimg"] = True; s["aiimg_at"] = time.time(); s["aichat"] = False; s.pop("aihist", None); s.pop("aichat_at", None); save()
def img_stop(uid):
    s = st(uid); s["aiimg"] = False; s.pop("aiimg_at", None); save()
def tg_photo(chat_id, jpg, caption, reply_to):
    b = uuid.uuid4().hex
    parts = []
    def f(n, v): parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n{v}\r\n'.encode())
    f("chat_id", chat_id); f("caption", caption[:900]); f("reply_to_message_id", reply_to); f("allow_sending_without_reply", "true")
    parts.append((f'--{b}\r\nContent-Disposition: form-data; name="photo"; filename="image.jpg"\r\nContent-Type: image/jpeg\r\n\r\n').encode() + jpg + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    r = urllib.request.Request(API + "sendPhoto", b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={b}"})
    try: return json.load(urllib.request.urlopen(r, timeout=120))
    except urllib.error.HTTPError as e:
        try: return json.load(e)
        except Exception: return {"ok": False}
    except Exception:
        return {"ok": False}
def pollinations(prompt):
    """returns (jpg_bytes, None) or (None, reason). reason: 'limit'|'down'|'blocked'"""
    import urllib.parse as _up, random as _rnd
    url = "https://image.pollinations.ai/prompt/" + _up.quote(prompt[:600], safe="") + "?width=1024&height=1024&nologo=true&seed=%d" % _rnd.randint(1, 10**9)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 FutureTechBot"})
    try:
        r = urllib.request.urlopen(req, timeout=100)
        data = r.read()
        if data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n": return data, None
        return None, "down"
    except urllib.error.HTTPError as e:
        try: body = e.read().decode("utf-8", "replace")[:300]
        except Exception: body = ""
        print("IMG_ERR", e.code, body.replace("\n", " "))
        if e.code == 402 or "FREE_LIMIT" in body: return None, "limit"
        if e.code in (400, 422) : return None, "blocked"
        return None, "down"
    except Exception as e:
        print("IMG_ERR", str(e)[:200]); return None, "down"
def img_worker():
    while True:
        job = IMG_Q.get()
        try:
            chat_id, uid, mid, prompt = job
            data = None; why = None
            for attempt in range(3):
                wait = IMG_STATE["next_ok"] - time.time()
                if wait > 0: time.sleep(wait)
                t0 = time.time()
                data, why = pollinations(prompt)
                IMG_STATE["next_ok"] = time.time() + IMG_GAP if (why in (None, "limit")) else IMG_STATE["next_ok"]
                print("IMGTIME %.1fs ok=%s why=%s attempt=%d" % (time.time() - t0, bool(data), why, attempt + 1))
                if data or why != "limit": break
            with IMG_LOCK:
                IMG_STATE["pending"].pop(uid, None)
            if data:
                r = tg_photo(chat_id, data, "الصورة اتولدت بـ Pollinations (مجاني). مقاسها 768 بكسل وعليها علامة pollinations.ai.", mid)
                if not r.get("ok"): tg("sendMessage", chat_id=chat_id, text="الصورة اتولدت بس ما قدرتش أبعتها، جرب تاني.", reply_to_message_id=mid)
            elif why == "blocked":
                tg("sendMessage", chat_id=chat_id, text="الخدمة رفضت الوصف ده. جرب وصف تاني.", reply_to_message_id=mid)
            elif why == "limit":
                tg("sendMessage", chat_id=chat_id, text="الدور على توليد الصور زحمة دلوقتي ومقدرتش أخلص طلبك. جرب تاني كمان دقيقة.", reply_to_message_id=mid)
            else:
                tg("sendMessage", chat_id=chat_id, text=IMG_DOWN, reply_to_message_id=mid)
        except Exception:
            import traceback as _tb; _tb.print_exc()
            try:
                with IMG_LOCK: IMG_STATE["pending"].pop(job[1], None)
                tg("sendMessage", chat_id=job[0], text=IMG_DOWN, reply_to_message_id=job[2])
            except Exception: pass
threading.Thread(target=img_worker, daemon=True).start()
def img_translate(keys, prompt):
    """Arabic prompt -> short English image prompt using the user's own Gemini key. returns text or None."""
    body = {"contents":[{"role":"user","parts":[{"text":"Translate this image description into one clear, vivid English image-generation prompt. Keep every detail and the meaning exactly. Output only the English prompt, no quotes, no extra words.\n\n" + prompt}]}],
            "generationConfig":{"thinkingConfig":{"thinkingLevel":"minimal"}}}
    for k in keys:
        for model in AI_MODELS:
            for tc in (True, False):
                if not tc: body["generationConfig"].pop("thinkingConfig", None)
                try:
                    r = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent", json.dumps(body).encode(), {"Content-Type":"application/json","x-goog-api-key":k})
                    j = json.load(urllib.request.urlopen(r, timeout=30))
                    o = "".join(p.get("text","") for p in j["candidates"][0]["content"]["parts"] if "text" in p).strip().strip('"')
                    if o: return o[:600]
                    break
                except urllib.error.HTTPError as e:
                    if e.code == 400 and tc: continue
                    break
                except Exception:
                    break
    return None
def img_handle(chat_id, uid, mid, text=None, voice=None):
    s = st(uid)
    prompt = text
    if voice is not None:
        keys = ukey(uid, "g")
        if not keys:
            tg("sendMessage", chat_id=chat_id, text="الرسالة الصوتية بتحتاج مفتاح Gemini المجاني بتاعك من /keys. أو اكتب وصف الصورة نص.", reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}, reply_to_message_id=mid); return
        if voice.get("duration", 0) > 90:
            tg("sendMessage", chat_id=chat_id, text="الرسالة الصوتية طويلة، ابعت وصف أقل من دقيقة ونص.", reply_to_message_id=mid); return
        try:
            r = tg("getFile", file_id=voice["file_id"])
            audio = urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/" + r["result"]["file_path"], timeout=40).read()
            mime = voice.get("mime_type") or "audio/ogg"
            if mime in ("audio/x-opus+ogg", "audio/opus"): mime = "audio/ogg"
        except Exception:
            tg("sendMessage", chat_id=chat_id, text="ما قدرتش أنزل الرسالة الصوتية، ابعتها تاني.", reply_to_message_id=mid); return
        tg("sendChatAction", chat_id=chat_id, action="typing")
        try:
            prompt, _r = ai_call(keys, [], audio=audio, mime=mime)
        except RuntimeError as e:
            if str(e) == "quota": tg("sendMessage", chat_id=chat_id, text=AI_QUOTA, reply_to_message_id=mid)
            else: tg("sendMessage", chat_id=chat_id, text="ما قدرتش أفهم الرسالة الصوتية، جرب تاني أو اكتب الوصف.", reply_to_message_id=mid)
            return
    prompt = (prompt or "").strip()
    if not prompt:
        tg("sendMessage", chat_id=chat_id, text="ما فهمتش وصف الصورة، جرب تاني.", reply_to_message_id=mid); return
    with IMG_LOCK:
        if uid in IMG_STATE["pending"]:
            tg("sendMessage", chat_id=chat_id, text="لسه بولد صورتك اللي فاتت، استنى لما تخلص وبعدها ابعت التانية.", reply_to_message_id=mid); return
        ahead = len(IMG_STATE["pending"])
        if IMG_Q.qsize() >= IMG_MAXQ:
            tg("sendMessage", chat_id=chat_id, text="الدور على توليد الصور زحمة دلوقتي، جرب تاني بعد دقيقة.", reply_to_message_id=mid); return
        IMG_STATE["pending"][uid] = True
        eta = max(0, IMG_STATE["next_ok"] - time.time()) + ahead * IMG_GAP
    s["aiimg_at"] = time.time(); save()
    shown = prompt
    if any("\u0600" <= c <= "\u06ff" for c in prompt):
        _k = ukey(uid, "g"); _en = img_translate(_k, prompt) if _k else None
        print("IMGTR ok=%s" % bool(_en))
        if _en: shown = _en
        else: tg("sendMessage", chat_id=chat_id, text="ملحوظة: الخدمة بتفهم الإنجليزي أحسن، وما قدرتش أترجم الوصف (محتاج مفتاح Gemini من /keys)، فالنتيجة ممكن تكون أضعف.", reply_to_message_id=mid)
    IMG_Q.put((chat_id, uid, mid, shown))
    if eta > 8:
        tg("sendMessage", chat_id=chat_id, text=("استلمت الوصف. في %d طلب قبلك، فالصورة هتتأخر حوالي %d ثانية بسبب حد الخدمة المجانية." % (ahead, int(eta) + 10)) if ahead else ("استلمت الوصف. الصورة هتتأخر حوالي %d ثانية بسبب حد الخدمة المجانية (صورة كل 45 ثانية)." % (int(eta) + 10)), reply_to_message_id=mid)
    else:
        tg("sendMessage", chat_id=chat_id, text="استلمت الوصف، بولد الصورة (حوالي 10 ثواني).", reply_to_message_id=mid)


# ---- AI music generation: Google Lyria RealTime on the user's own Gemini key (free, experimental). ----
MUS_TTL = 1800
MUS_SECS = 30
MUS_INTRO = ("توليد موسيقى جاهز. ابعت وصف الموسيقى اللي عايزها بنص أو برسالة صوتية، بالعربي أو بالإنجليزي، زي: موسيقى هادية بالبيانو، أو إيقاع حماسي لمشهد أكشن.\n"
             "هولدلك مقطع حوالي 30 ثانية، موسيقى بس من غير كلام، وبياخد من نص دقيقة لدقيقة.\n"
             "بتشتغل بمفتاح Gemini المجاني بتاعك من /keys (الخدمة تجريبية من Google وليها حد مجاني). لو الوصف عربي بيتترجم الأول بنفس المفتاح.\n"
             "لإنهاء الوضع اضغط الزر تحت أو ابعت /stop.")
MUS_DOWN = "خدمة توليد الموسيقى مش متاحة دلوقتي أو الحد المجاني بتاع مفتاحك خلص. جرب تاني بعد شوية، أو ضيف مفتاح تاني من /keys."
MUS_PENDING = set()
MUS_SEM = threading.Semaphore(2)
def mus_kb():
    return {"inline_keyboard":[[{"text":"إنهاء توليد الموسيقى","callback_data":"aixm"}]]}
def mus_on(uid):
    s = st(uid)
    if not s.get("aimus"): return False
    if time.time() - float(s.get("aimus_at") or 0) > MUS_TTL:
        s["aimus"] = False; save(); return False
    return True
def mus_start(uid):
    s = st(uid); s["aitr"] = False; s["aitl"] = False; s["aicr"] = False; s["aidesc"] = False; s["aimus"] = True; s["aimus_at"] = time.time(); s["aiimg"] = False; s["aichat"] = False; s.pop("aihist", None); s.pop("aichat_at", None); save()
def mus_stop(uid):
    s = st(uid); s["aimus"] = False; s.pop("aimus_at", None); save()

def _ws_music(key, prompt, secs=30, ver="v1alpha"):
    """Lyria RealTime over a plain WebSocket (stdlib). Returns raw PCM s16le 48 kHz stereo bytes. Raises RuntimeError('quota'|'fail')."""
    import socket, ssl, struct, os as _o
    host = "generativelanguage.googleapis.com"
    path = "/ws/google.ai.generativelanguage." + ver + ".GenerativeService.BidiGenerateMusic"
    ctx = ssl.create_default_context()
    raw = socket.create_connection((host, 443), timeout=20)
    sk = ctx.wrap_socket(raw, server_hostname=host); sk.settimeout(30)
    try:
        wk = base64.b64encode(_o.urandom(16)).decode()
        sk.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nx-goog-api-key: %s\r\n\r\n" % (path, host, wk, key)).encode())
        hdr = b""
        while b"\r\n\r\n" not in hdr:
            c = sk.recv(4096)
            if not c: break
            hdr += c
        head, _, rest = hdr.partition(b"\r\n\r\n")
        first = head.split(b"\r\n")[0].decode("latin1")
        if " 101 " not in first:
            print("MUSIC ws handshake", first)
            raise RuntimeError("quota" if " 429 " in first else "fail")
        buf = [rest]
        def send(obj):
            d = json.dumps(obj).encode(); m = _o.urandom(4); n = len(d)
            h = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n)) + m
            sk.sendall(h + bytes(b ^ m[i % 4] for i, b in enumerate(d)))
        def recvn(n):
            while sum(len(x) for x in buf) < n:
                c = sk.recv(65536)
                if not c: raise RuntimeError("fail")
                buf.append(c)
            d = b"".join(buf); buf[:] = [d[n:]]; return d[:n]
        def recv_msg():
            data = b""
            while True:
                b0, b1 = recvn(2); ln = b1 & 0x7f
                if ln == 126: ln = struct.unpack(">H", recvn(2))[0]
                elif ln == 127: ln = struct.unpack(">Q", recvn(8))[0]
                p = recvn(ln); op = b0 & 0x0f
                if op == 8:
                    why = p[2:200].decode("utf-8", "replace"); print("MUSIC ws close", why)
                    raise RuntimeError("quota" if ("quota" in why.lower() or "429" in why or "exhaust" in why.lower()) else "fail")
                if op in (9, 10): continue
                data += p
                if b0 & 0x80: return data
        send({"setup": {"model": "models/lyria-realtime-exp"}})
        m = recv_msg()
        if b"setupComplete" not in m: raise RuntimeError("fail")
        send({"clientContent": {"weightedPrompts": [{"text": prompt, "weight": 1.0}]}})
        send({"playbackControl": "PLAY"})
        want = 192000 * secs; pcm = bytearray(); t0 = time.time()
        while len(pcm) < want and time.time() - t0 < 100:
            m = recv_msg()
            try: j = json.loads(m)
            except Exception: continue
            for ch in ((j.get("serverContent") or {}).get("audioChunks") or []):
                pcm += base64.b64decode(ch.get("data", ""))
        try: send({"playbackControl": "STOP"})
        except Exception: pass
        if len(pcm) < 192000 * 3: raise RuntimeError("fail")
        print("MUSIC pcm=%.1fs in %.1fs" % (len(pcm) / 192000.0, time.time() - t0))
        return bytes(pcm[:want])
    finally:
        try: sk.close()
        except Exception: pass

def mus_translate(keys, prompt):
    body = {"contents":[{"role":"user","parts":[{"text":"Turn this music description into one short, clear English music prompt (genre, mood, instruments, tempo). Keep the meaning exactly. Output only the English prompt, no quotes, no lyrics.\n\n" + prompt}]}],
            "generationConfig":{"thinkingConfig":{"thinkingLevel":"minimal"}}}
    for k in keys:
        for model in AI_MODELS:
            for tc in (True, False):
                if not tc: body["generationConfig"].pop("thinkingConfig", None)
                try:
                    r = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent", json.dumps(body).encode(), {"Content-Type":"application/json","x-goog-api-key":k})
                    j = json.load(urllib.request.urlopen(r, timeout=30))
                    o = "".join(p.get("text","") for p in j["candidates"][0]["content"]["parts"] if "text" in p).strip().strip('"')
                    if o: return o[:300]
                    break
                except urllib.error.HTTPError as e:
                    if e.code == 400 and tc: continue
                    break
                except Exception:
                    break
    return None

def mus_job(chat_id, uid, mid, prompt):
    _NH.text = "موسيقى " + (prompt or "")
    try:
        keys = ukey(uid, "g"); en = prompt
        if any("\u0600" <= c <= "\u06ff" for c in prompt):
            t = mus_translate(keys, prompt); print("MUSTR ok=%s" % bool(t))
            if t: en = t
        t0 = time.time(); pcm = None; quota = False
        with MUS_SEM:
            for k in keys:
                try:
                    tg("sendChatAction", chat_id=chat_id, action="upload_voice")
                    pcm = _ws_music(k, en, MUS_SECS); break
                except RuntimeError as e:
                    if str(e) == "quota": quota = True
                except Exception:
                    import traceback as _tb; _tb.print_exc()
        if not pcm:
            tg("sendMessage", chat_id=chat_id, text=MUS_DOWN, reply_to_message_id=mid); return
        p = subprocess.run(["ffmpeg", "-v", "error", "-f", "s16le", "-ar", "48000", "-ac", "2", "-i", "pipe:0", "-f", "wav", "pipe:1"], input=pcm, capture_output=True, timeout=120)
        if p.returncode or len(p.stdout) < 1000:
            tg("sendMessage", chat_id=chat_id, text="حصلت مشكلة في تجهيز الملف، جرب تاني.", reply_to_message_id=mid); return
        print("MUSTIME total=%.1fs" % (time.time() - t0))
        tg_voice(chat_id, p.stdout, "%s | موسيقى Google Lyria | %d ثانية" % (BRAND, len(pcm) // 192000), mid, "wav", "audio/wav")
    except Exception:
        import traceback as _tb; _tb.print_exc()
        try: tg("sendMessage", chat_id=chat_id, text=MUS_DOWN, reply_to_message_id=mid)
        except Exception: pass
    finally:
        MUS_PENDING.discard(uid)

def mus_handle(chat_id, uid, mid, text=None, voice=None):
    s = st(uid)
    keys = ukey(uid, "g")
    if not keys:
        tg("sendMessage", chat_id=chat_id, text="توليد الموسيقى بيحتاج مفتاح Gemini المجاني بتاعك من /keys.", reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
    prompt = text
    if voice is not None:
        if voice.get("duration", 0) > 90:
            tg("sendMessage", chat_id=chat_id, text="الرسالة الصوتية طويلة، ابعت وصف أقل من دقيقة ونص.", reply_to_message_id=mid); return
        try:
            r = tg("getFile", file_id=voice["file_id"])
            audio = urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/" + r["result"]["file_path"], timeout=40).read()
            mime = voice.get("mime_type") or "audio/ogg"
            if mime in ("audio/x-opus+ogg", "audio/opus"): mime = "audio/ogg"
        except Exception:
            tg("sendMessage", chat_id=chat_id, text="ما قدرتش أنزل الرسالة الصوتية، ابعتها تاني.", reply_to_message_id=mid); return
        tg("sendChatAction", chat_id=chat_id, action="typing")
        try:
            prompt, _r = ai_call(keys, [], audio=audio, mime=mime)
        except RuntimeError as e:
            if str(e) == "quota": tg("sendMessage", chat_id=chat_id, text=AI_QUOTA, reply_to_message_id=mid)
            else: tg("sendMessage", chat_id=chat_id, text="ما قدرتش أفهم الرسالة الصوتية، جرب تاني أو اكتب الوصف.", reply_to_message_id=mid)
            return
    prompt = (prompt or "").strip()
    if not prompt:
        tg("sendMessage", chat_id=chat_id, text="ما فهمتش وصف الموسيقى، جرب تاني.", reply_to_message_id=mid); return
    if uid in MUS_PENDING:
        tg("sendMessage", chat_id=chat_id, text="لسه بولد موسيقتك اللي فاتت، استنى لما تخلص وبعدها ابعت التانية.", reply_to_message_id=mid); return
    MUS_PENDING.add(uid)
    s["aimus_at"] = time.time(); save()
    tg("sendMessage", chat_id=chat_id, text="استلمت الوصف، بولد مقطع موسيقى حوالي 30 ثانية. هياخد من نص دقيقة لدقيقة.", reply_to_message_id=mid)
    threading.Thread(target=mus_job, args=(chat_id, uid, mid, prompt[:600]), daemon=True).start()


# ---- AI image + video description (Gemini vision on the user's own key; free). ----
DESC_TTL = 1800
DESC_SYS = ("انت مساعد بيوصف الصور والفيديوهات لشخص كفيف، جوه بوت تقنيات المستقبل. اوصف اللي في الصورة او الفيديو بدقة وبالتفصيل، بالعربي المصري البسيط. "
            "للصورة: المشهد العام، الناس (عددهم وملامحهم العامة وحركتهم وهدومهم) والحاجات والألوان والمكان والنص المكتوب فيها بالحرف زي ما هو. "
            "للفيديو: قول إيه اللي بيحصل بالترتيب، والكلام المسموع (لغته وخلاصته) والنص اللي بيظهر والأصوات والموسيقى. "
            "اكتب فقرات عادية من غير رموز ولا ماركداون ولا نجوم ولا قوايم. لو في سؤال محدد جاوب عليه مباشرة من الصورة او الفيديو. "
            "الدقة أهم حاجة: اذكر بس اللي شايفه او سامعه فعلا بوضوح، ومتضيفش اي تفصيلة من عندك او من توقعك، ومتفترضش حاجة مش ظاهرة. "
            "لو الصورة لقطة شاشة لتطبيق، اقرا النصوص الظاهرة بدقة زي ما هي بالظبط، وما تألفش رسايل او اسماء او اوقات مش مكتوبة قدامك، ولو نص مش مقروء قول إنه مش مقروء. "
            "لو حاجة مش واضحة قول إنها مش واضحة بدل ما تخمن. "
            "اكتب كله بالعربي المصري. ممنوع تكتب اي كلمة إنجليزية وسط الكلام العربي غير الأسماء والمصطلحات والنص المكتوب فعلا في الصورة او اللي اتقال في الفيديو؛ وأي صفة او وصف قوله بالعربي (مثلا مموه مش blurred). "
            "أي اسم أو كلمة أجنبية لازم تتكتب بالحروف اللاتينية زي ما هي ومتكتبهاش بحروف عربية. ما تعرفش على أشخاص بأسمائهم من وشهم.")
DESC_INTRO = ("وصف صورة وفيديو جاهز. ابعت صورة أو فيديو (أو رابط يوتيوب) وهوصفهولك بالتفصيل. تقدر تكتب في تعليق الصورة سؤال معين، وبعد الوصف تقدر تسأل عليها أسئلة تانية بنص أو برسالة صوتية.\n"
              "الفيديو لازم يكون أقل من 20 ميجا لأن تليجرام بيمنع البوتات تنزل ملفات أكبر من كده، والفيديو الطويل بياخد وقت أكتر. الوصف بيجيلك نص، وتحته زر لو عايزه صوت.\n"
              "بيشتغل بمفتاح Gemini المجاني بتاعك من /keys، والفيديو بيستهلك من الحد المجاني أكتر من الصورة.\n"
              "لإنهاء الوضع اضغط الزر تحت أو ابعت /stop.")
DESC_MAXMB = 20
DESC_FILES_MIN = 900 * 1024
DESC_CTX = {}
DESC_LAST = {}
DESC_PENDING = set()
YT_RE = _re_em.compile(r"(https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?[^\s]*v=|shorts/|live/)|youtu\.be/)[\w\-]{6,}[^\s]*)")
def desc_kb(mid=None):
    rows = []
    if mid: rows.append([{"text":"ابعت الوصف صوت","callback_data":"dsv:%s" % mid}])
    rows.append([{"text":"إنهاء وصف صورة وفيديو","callback_data":"aixd"}])
    return {"inline_keyboard": rows}
def desc_on(uid):
    s = st(uid)
    if not s.get("aidesc"): return False
    if time.time() - float(s.get("aidesc_at") or 0) > DESC_TTL:
        s["aidesc"] = False; save(); return False
    return True
def desc_start(uid):
    s = st(uid); s["aitr"] = False; s["aidesc"] = True; s["aidesc_at"] = time.time(); s["aiimg"] = False; s["aimus"] = False; s["aichat"] = False; s.pop("aihist", None); s.pop("aichat_at", None); save()
def desc_stop(uid):
    s = st(uid); s["aitr"] = False; s["aitl"] = False; s["aicr"] = False; s["aidesc"] = False; s.pop("aidesc_at", None); save(); DESC_CTX.pop(uid, None)

def gem_upload(key, data, mime):
    """Gemini Files API (free). returns file uri once ACTIVE."""
    base = "https://generativelanguage.googleapis.com"
    r = urllib.request.Request(base + "/upload/v1beta/files", json.dumps({"file": {"display_name": "tgmedia"}}).encode(),
        {"x-goog-api-key": key, "X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
         "X-Goog-Upload-Header-Content-Length": str(len(data)), "X-Goog-Upload-Header-Content-Type": mime, "Content-Type": "application/json"})
    resp = urllib.request.urlopen(r, timeout=40)
    up = resp.headers.get("X-Goog-Upload-URL")
    if not up: raise RuntimeError("fail")
    r = urllib.request.Request(up, data, {"Content-Length": str(len(data)), "X-Goog-Upload-Offset": "0", "X-Goog-Upload-Command": "upload, finalize"})
    j = json.load(urllib.request.urlopen(r, timeout=180))
    f = j.get("file") or {}
    name = f.get("name"); uri = f.get("uri"); state = f.get("state")
    t0 = time.time()
    while state != "ACTIVE" and time.time() - t0 < 120:
        if state == "FAILED": raise RuntimeError("fail")
        time.sleep(2)
        g = json.load(urllib.request.urlopen(urllib.request.Request(base + "/v1beta/" + name, headers={"x-goog-api-key": key}), timeout=30))
        state = g.get("state"); uri = g.get("uri") or uri
    if state != "ACTIVE": raise RuntimeError("fail")
    return uri

def desc_call(keys, ctx, question, hist):
    """ctx: {'mime','data'(bytes) or 'yt'}. returns description text. raises RuntimeError('quota'|'badkey'|'fail')."""
    quota = 0; bad = 0
    for k in keys:
        try:
            if ctx.get("yt"): media = {"fileData": {"fileUri": ctx["yt"]}}
            elif ctx["mime"].startswith("video/") and len(ctx["data"]) >= DESC_FILES_MIN:
                try: media = {"fileData": {"mimeType": ctx["mime"], "fileUri": gem_upload(k, ctx["data"], ctx["mime"])}}
                except urllib.error.HTTPError as e:
                    print("DESC upload err", e.code)
                    if e.code == 429: quota += 1; continue
                    if len(ctx["data"]) > 12 * 1024 * 1024: continue
                    media = {"inlineData": {"mimeType": ctx["mime"], "data": base64.b64encode(ctx["data"]).decode()}}
                except Exception as e:
                    print("DESC upload fail", str(e)[:100])
                    if len(ctx["data"]) > 12 * 1024 * 1024: continue
                    media = {"inlineData": {"mimeType": ctx["mime"], "data": base64.b64encode(ctx["data"]).decode()}}
            else:
                media = {"inlineData": {"mimeType": ctx["mime"], "data": base64.b64encode(ctx["data"]).decode()}}
        except Exception as e:
            print("DESC media fail", str(e)[:100]); continue
        contents = [{"role": "user", "parts": [media, {"text": (question or "اوصفلي ده بالتفصيل.")}]}] if not hist else None
        if hist:
            contents = [{"role": "user", "parts": [media, {"text": hist[0][0]}]}, {"role": "model", "parts": [{"text": hist[0][1]}]}]
            for q_, a_ in hist[1:]:
                contents.append({"role": "user", "parts": [{"text": q_}]}); contents.append({"role": "model", "parts": [{"text": a_}]})
            contents.append({"role": "user", "parts": [{"text": question}]})
        body = {"systemInstruction": {"parts": [{"text": DESC_SYS}]}, "contents": contents, "generationConfig": {"maxOutputTokens": 2000}}
        for model in list(reversed(AI_MODELS)):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            try:
                r = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", "x-goog-api-key": k})
                j = json.load(urllib.request.urlopen(r, timeout=150))
                t = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"] if "text" in p).strip()
                if t: return t
            except urllib.error.HTTPError as e:
                try: _b = e.read().decode("utf-8", "replace")[:300]
                except Exception: _b = ""
                print("DESC_ERR", model, e.code, _b.replace("\n", " "))
                if e.code == 429: quota += 1
                elif e.code in (400, 401, 403) and ("API key" in _b or "PERMISSION" in _b or "API_KEY" in _b): bad += 1; break
            except Exception as e:
                print("DESC_ERR", model, str(e)[:200])
    if quota: raise RuntimeError("quota")
    if bad and bad >= len(keys): raise RuntimeError("badkey")
    raise RuntimeError("fail")

def desc_job(chat_id, uid, mid, ctx, question, first, st_mid=None):
    try:
        keys = ukey(uid, "g")
        tg("sendChatAction", chat_id=chat_id, action="typing")
        if "fid" in ctx and "data" not in ctx:
            r = tg("getFile", file_id=ctx["fid"])
            ctx = dict(ctx); ctx["data"] = urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/" + r["result"]["file_path"], timeout=120).read()
        c = DESC_CTX.get(uid) or {}
        hist = [] if first else list(c.get("hist") or [])
        t0 = time.time()
        try:
            out = desc_call(keys, ctx, question if (first or not hist) else question, hist)
        except RuntimeError as e:
            if str(e) == "quota": tg("sendMessage", chat_id=chat_id, text=AI_QUOTA, reply_to_message_id=mid)
            elif str(e) == "badkey": tg("sendMessage", chat_id=chat_id, text="مفتاح Gemini بتاعك مش شغال. شوفه من /keys.", reply_to_message_id=mid)
            else: tg("sendMessage", chat_id=chat_id, text="ما قدرتش أوصف الملف دلوقتي، جرب تاني بعد شوية أو ابعت ملف تاني.", reply_to_message_id=mid)
            return
        out = _re_em.sub(r"[\*\#`_\[\]]+", "", out).strip()[:3600]
        print("DESCTIME %.1fs kind=%s" % (time.time() - t0, ctx.get("kind")))
        keep = {k_: v_ for k_, v_ in ctx.items() if k_ != "data"}
        c = {"ctx": keep, "hist": (hist + [((question or "اوصفلي ده بالتفصيل."), out)])[-6:], "t": time.time()}
        DESC_CTX[uid] = c
        r = tg("sendMessage", chat_id=chat_id, text=out, reply_to_message_id=mid)
        try: rm = r["result"]["message_id"]
        except Exception: rm = mid
        DESC_LAST.setdefault(uid, {})[str(rm)] = out
        if len(DESC_LAST[uid]) > 12:
            for k_ in list(DESC_LAST[uid])[:-12]: DESC_LAST[uid].pop(k_, None)
        tg("editMessageReplyMarkup", chat_id=chat_id, message_id=rm, reply_markup=desc_kb(rm))
    except Exception:
        import traceback as _tb; _tb.print_exc()
        try: tg("sendMessage", chat_id=chat_id, text="حصلت مشكلة، جرب تاني.", reply_to_message_id=mid)
        except Exception: pass
    finally:
        DESC_PENDING.discard(uid)
        if st_mid:
            try: tg("deleteMessage", chat_id=chat_id, message_id=st_mid)
            except Exception: pass

def _mid_of(r):
    try: return r["result"]["message_id"]
    except Exception: return None

def desc_media_of(m):
    """returns (kind, file_id, mime, size) or None"""
    if m.get("photo"):
        p = m["photo"][-1]; return ("image", p["file_id"], "image/jpeg", p.get("file_size", 0))
    for key_ in ("video", "animation", "video_note"):
        v = m.get(key_)
        if v: return ("video", v["file_id"], v.get("mime_type") or "video/mp4", v.get("file_size", 0))
    d = m.get("document")
    if d:
        mt = (d.get("mime_type") or "").lower()
        if mt.startswith("image/") and mt != "image/gif": return ("image", d["file_id"], mt, d.get("file_size", 0))
        if mt.startswith("video/"): return ("video", d["file_id"], mt, d.get("file_size", 0))
    return None

def desc_handle(chat_id, uid, mid, m=None, text=None, voice=None):
    keys = ukey(uid, "g")
    if not keys:
        tg("sendMessage", chat_id=chat_id, text="وصف الصور والفيديو بيحتاج مفتاح Gemini المجاني بتاعك من /keys.", reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
    st(uid)["aidesc_at"] = time.time()
    if uid in DESC_PENDING:
        tg("sendMessage", chat_id=chat_id, text="لسه بوصفلك اللي فات، استنى لما يخلص.", reply_to_message_id=mid); return
    if m is not None and desc_media_of(m):
        kind, fid, mime, size = desc_media_of(m)
        if size and size > DESC_MAXMB * 1024 * 1024:
            tg("sendMessage", chat_id=chat_id, text="الملف ده أكبر من 20 ميجا، وتليجرام بيمنع البوتات تنزل ملفات أكبر من كده. ابعت مقطع أقصر أو مضغوط، أو ابعت رابط يوتيوب.", reply_to_message_id=mid); return
        q = (m.get("caption") or "").strip() or None
        ctx = {"kind": kind, "fid": fid, "mime": mime}
        DESC_PENDING.add(uid)
        _sm = _mid_of(tg("sendMessage", chat_id=chat_id, text=("استلمت الصورة، بوصفها..." if kind == "image" else "استلمت الفيديو، بوصفه. هياخد من نص دقيقة لدقيقة حسب طوله..."), reply_to_message_id=mid))
        threading.Thread(target=desc_job, args=(chat_id, uid, mid, ctx, q, True, _sm), daemon=True).start(); return
    question = text
    if voice is not None:
        if voice.get("duration", 0) > 90:
            tg("sendMessage", chat_id=chat_id, text="الرسالة الصوتية طويلة، ابعت سؤال أقل من دقيقة ونص.", reply_to_message_id=mid); return
        try:
            r = tg("getFile", file_id=voice["file_id"])
            audio = urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/" + r["result"]["file_path"], timeout=40).read()
            mime = voice.get("mime_type") or "audio/ogg"
            if mime in ("audio/x-opus+ogg", "audio/opus"): mime = "audio/ogg"
            question, _r = ai_call(keys, [], audio=audio, mime=mime)
        except RuntimeError as e:
            tg("sendMessage", chat_id=chat_id, text=(AI_QUOTA if str(e) == "quota" else "ما قدرتش أفهم الرسالة الصوتية، جرب تاني أو اكتب السؤال."), reply_to_message_id=mid); return
        except Exception:
            tg("sendMessage", chat_id=chat_id, text="ما قدرتش أنزل الرسالة الصوتية، ابعتها تاني.", reply_to_message_id=mid); return
    question = (question or "").strip()
    if not question:
        tg("sendMessage", chat_id=chat_id, text="ابعت صورة أو فيديو أو رابط يوتيوب.", reply_to_message_id=mid); return
    ym = YT_RE.search(question)
    if ym:
        rest = question.replace(ym.group(1), "").strip() or None
        DESC_PENDING.add(uid)
        _sm = _mid_of(tg("sendMessage", chat_id=chat_id, text="استلمت الرابط، بوصف الفيديو. هياخد من نص دقيقة لدقيقة...", reply_to_message_id=mid))
        threading.Thread(target=desc_job, args=(chat_id, uid, mid, {"kind": "video", "yt": ym.group(1)}, rest, True, _sm), daemon=True).start(); return
    c = DESC_CTX.get(uid)
    if not c or time.time() - c.get("t", 0) > 6 * 3600:
        tg("sendMessage", chat_id=chat_id, text="ابعت الأول صورة أو فيديو أو رابط يوتيوب، وبعدها اسأل عليه.", reply_to_message_id=mid); return
    DESC_PENDING.add(uid)
    threading.Thread(target=desc_job, args=(chat_id, uid, mid, dict(c["ctx"]), question[:800], False), daemon=True).start()


# ---- Speech to text (تفريغ الكلام): Groq Whisper on the user's own Groq key, Gemini fallback on his Gemini key. Free. ----
TR_TTL = 1800
TR_MAXMB = 20
TR_PENDING = set()
TR_INTRO = ("تفريغ الكلام جاهز. ابعت رسالة صوتية أو ملف صوت أو فيديو وهكتبلك الكلام اللي فيه زي ما اتقال، بنفس اللغة واللهجة.\n"
            "الملف لازم يكون أقل من 20 ميجا لأن تليجرام بيمنع البوتات تنزل ملفات أكبر من كده.\n"
            "بيشتغل بمفتاح Groq المجاني بتاعك (Whisper)، ولو مفيش أو وقف بيشتغل بمفتاح Gemini من /keys.\n"
            "لإنهاء الوضع اضغط الزر تحت أو ابعت /stop.")
def tr_kb():
    return {"inline_keyboard": [[{"text":"إنهاء تفريغ الكلام","callback_data":"aixt"}]]}
def tr_on(uid):
    s = st(uid)
    if not s.get("aitr"): return False
    if time.time() - float(s.get("aitr_at") or 0) > TR_TTL:
        s["aitr"] = False; save(); return False
    return True
def tr_start(uid):
    s = st(uid); s["aitr"] = True; s["aitl"] = False; s["aicr"] = False; s["aitr_at"] = time.time(); s["aidesc"] = False; s["aiimg"] = False; s["aimus"] = False; s["aichat"] = False; s.pop("aihist", None); s.pop("aichat_at", None); save()
def tr_stop(uid):
    s = st(uid); s["aitr"] = False; s.pop("aitr_at", None); save()

def tr_media_of(m):
    """returns (fid, size) for any audio/video-like message, or None"""
    for key_ in ("voice", "audio", "video", "video_note", "animation"):
        v = m.get(key_)
        if v: return (v["file_id"], v.get("file_size", 0))
    d = m.get("document")
    if d:
        mt = (d.get("mime_type") or "").lower(); fn = (d.get("file_name") or "").lower()
        if mt.startswith(("audio/", "video/")) or mt in ("application/ogg",) or fn.endswith((".mp3", ".wav", ".m4a", ".ogg", ".opus", ".aac", ".flac", ".mp4", ".mov", ".mkv", ".webm", ".amr", ".wma")):
            return (d["file_id"], d.get("file_size", 0))
    return None

def tr_prep(raw):
    """any audio/video bytes -> small mono mp3 (16 kHz). Uses a temp file because mp4 needs a seekable input."""
    fn = os.path.join(tempfile.gettempdir(), "tr_" + uuid.uuid4().hex)
    try:
        open(fn, "wb").write(raw)
        p = subprocess.run(["ffmpeg", "-v", "error", "-i", fn, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "48k", "-f", "mp3", "pipe:1"], capture_output=True, timeout=300)
    finally:
        try: os.remove(fn)
        except Exception: pass
    if p.returncode != 0 or len(p.stdout) < 500:
        print("TR_FFMPEG", p.returncode, (p.stderr or b"")[:200])
        raise RuntimeError("noaudio")
    return p.stdout

TR_AR_PROMPT = "ده كلام بالعامية المصرية. عايز، مش، دلوقتي، بتاع، كده، ازاي، يعني، خلاص، اللي، عشان."
def tr_groq(key, mp3, language=None, prompt=None):
    bd = "----ftt" + uuid.uuid4().hex
    def part(name, val): return ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (bd, name, val)).encode()
    body = part("model", "whisper-large-v3") + part("response_format", "verbose_json") + part("temperature", "0") + (part("language", language) if language else b"") + (part("prompt", prompt) if prompt else b"")
    body += ("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"audio.mp3\"\r\nContent-Type: audio/mpeg\r\n\r\n" % bd).encode() + mp3 + ("\r\n--%s--\r\n" % bd).encode()
    r = urllib.request.Request("https://api.groq.com/openai/v1/audio/transcriptions", body, {"Authorization": "Bearer " + key, "Content-Type": "multipart/form-data; boundary=" + bd, "User-Agent": "futuretts/1.0"})
    j = json.load(urllib.request.urlopen(r, timeout=180))
    return (j.get("text") or "").strip(), (j.get("language") or "").lower()

TR_GEM_Q = ("فرغ الكلام المسموع في الملف ده حرفيا، بنفس لغته ولهجته زي ما اتقال بالظبط. من غير تلخيص ومن غير ما تضيف او تحذف او تصلح كلام، "
            "ومن غير مقدمة او تعليق، اكتب النص بس. الكلام العربي اكتبه عربي بعلامات ترقيم بسيطة، وأي كلمة او اسم اجنبي اكتبه بالحروف اللاتينية. "
            "لو الملف مفيهوش كلام مفهوم اكتب بس: مفيش كلام واضح.")
def tr_gemini(keys, mp3):
    quota = 0; bad = 0
    for k in keys:
        body = {"contents": [{"role": "user", "parts": [{"inlineData": {"mimeType": "audio/mpeg", "data": base64.b64encode(mp3).decode()}}, {"text": TR_GEM_Q}]}], "generationConfig": {"maxOutputTokens": 8000, "temperature": 0}}
        for model in list(reversed(AI_MODELS)):
            try:
                r = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent", json.dumps(body).encode(), {"Content-Type": "application/json", "x-goog-api-key": k})
                j = json.load(urllib.request.urlopen(r, timeout=80))
                t = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"] if "text" in p).strip()
                if t: return t
            except urllib.error.HTTPError as e:
                try: _b = e.read().decode("utf-8", "replace")[:300]
                except Exception: _b = ""
                print("TR_GEM_ERR", model, e.code, _b.replace("\n", " "))
                if e.code == 429: quota += 1
                elif e.code in (400, 401, 403) and ("API key" in _b or "PERMISSION" in _b or "API_KEY" in _b): bad += 1; break
            except Exception as e:
                print("TR_GEM_ERR", model, str(e)[:200])
    if quota: raise RuntimeError("quota")
    if bad and bad >= len(keys): raise RuntimeError("badkey")
    raise RuntimeError("fail")

def tr_send_text(chat_id, mid, text, tail):
    text = text.strip()
    chunks = []
    while len(text) > 3800:
        cut = max(text.rfind(". ", 0, 3800), text.rfind("\n", 0, 3800), text.rfind(" ", 0, 3800))
        if cut < 1500: cut = 3800
        chunks.append(text[:cut + 1].strip()); text = text[cut + 1:].strip()
    chunks.append(text)
    for n, c in enumerate(chunks):
        last = n == len(chunks) - 1
        _kw = {}
        if n == 0: _kw["reply_to_message_id"] = mid
        if last: _kw["reply_markup"] = tr_kb()
        tg("sendMessage", chat_id=chat_id, text=(c + ("\n\n" + tail if last else "")), **_kw)

def tr_job(chat_id, uid, mid, fid, st_mid):
    try:
        tg("sendChatAction", chat_id=chat_id, action="typing")
        try:
            r = tg("getFile", file_id=fid)
            raw = urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/" + r["result"]["file_path"], timeout=120).read()
        except Exception:
            tg("sendMessage", chat_id=chat_id, text="ما قدرتش أنزل الملف، ابعته تاني.", reply_to_message_id=mid); return
        try: mp3 = tr_prep(raw)
        except Exception as e:
            print("TR_PREP", str(e)[:200])
            tg("sendMessage", chat_id=chat_id, text="ما لقيتش صوت في الملف ده أو الصيغة مش مدعومة. ابعت رسالة صوتية أو ملف صوت أو فيديو.", reply_to_message_id=mid); return
        t0 = time.time(); text = None; eng = None; quota = False; lang = ""
        for k in ukey(uid, "q"):
            try:
                text, lang = tr_groq(k, mp3); eng = "Groq Whisper"
                if text is not None and lang in ("arabic", "ar"):
                    try:
                        _t2, _l2 = tr_groq(k, mp3, language="ar", prompt=TR_AR_PROMPT)
                        print("TR_AR1 " + text[:80].replace("\n", " ")); print("TR_AR2 " + _t2[:80].replace("\n", " "))
                        if _t2 and len(_t2) > 3: text = _t2
                    except Exception as e: print("TR_AR2_ERR", str(e)[:100])
                if text is not None: break
            except urllib.error.HTTPError as e:
                try: _b = e.read().decode("utf-8", "replace")[:200]
                except Exception: _b = ""
                print("TR_GROQ_ERR", e.code, _b.replace("\n", " "))
            except Exception as e:
                print("TR_GROQ_ERR", str(e)[:200])
        if text is None:
            gk = ukey(uid, "g")
            if not gk:
                tg("sendMessage", chat_id=chat_id, text="ما قدرتش أفرغ الصوت بمفتاح Groq بتاعك، وملقتش مفتاح Gemini احتياطي. شوف مفاتيحك من /keys.", reply_to_message_id=mid, reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
            try: text = tr_gemini(gk, mp3); eng = "Gemini"
            except RuntimeError as e:
                if str(e) == "quota": tg("sendMessage", chat_id=chat_id, text=AI_QUOTA, reply_to_message_id=mid)
                elif str(e) == "badkey": tg("sendMessage", chat_id=chat_id, text="مفتاح Gemini بتاعك مش شغال. شوفه من /keys.", reply_to_message_id=mid)
                else: tg("sendMessage", chat_id=chat_id, text="ما قدرتش أفرغ الملف دلوقتي، جرب تاني بعد شوية.", reply_to_message_id=mid)
                return
        print("TRTIME %.1fs eng=%s chars=%d" % (time.time() - t0, eng, len(text or "")))
        if not (text or "").strip():
            tg("sendMessage", chat_id=chat_id, text="مفيش كلام واضح في الملف ده.", reply_to_message_id=mid, reply_markup=tr_kb()); return
        tr_send_text(chat_id, mid, text, "(اتفرغ بـ %s)" % eng)
    except Exception:
        import traceback as _tb; _tb.print_exc()
        try: tg("sendMessage", chat_id=chat_id, text="حصلت مشكلة، جرب تاني.", reply_to_message_id=mid)
        except Exception: pass
    finally:
        TR_PENDING.discard(uid)
        if st_mid:
            try: tg("deleteMessage", chat_id=chat_id, message_id=st_mid)
            except Exception: pass

def tr_handle(chat_id, uid, mid, m=None, text=None):
    if not (ukey(uid, "q") or ukey(uid, "g")):
        tg("sendMessage", chat_id=chat_id, text="تفريغ الكلام بيحتاج مفتاح Groq أو Gemini المجاني بتاعك من /keys.", reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
    st(uid)["aitr_at"] = time.time()
    mm = tr_media_of(m) if m is not None else None
    if not mm:
        tg("sendMessage", chat_id=chat_id, text="ابعت رسالة صوتية أو ملف صوت أو فيديو وأنا هفرغه لنص.", reply_to_message_id=mid); return
    if uid in TR_PENDING:
        tg("sendMessage", chat_id=chat_id, text="لسه بفرغ اللي فات، استنى لما يخلص.", reply_to_message_id=mid); return
    fid, size = mm
    if size and size > TR_MAXMB * 1024 * 1024:
        tg("sendMessage", chat_id=chat_id, text="الملف ده أكبر من 20 ميجا، وتليجرام بيمنع البوتات تنزل ملفات أكبر من كده. ابعت جزء أقصر أو مضغوط.", reply_to_message_id=mid); return
    TR_PENDING.add(uid)
    _sm = _mid_of(tg("sendMessage", chat_id=chat_id, text="استلمت الملف، بفرغ الكلام...", reply_to_message_id=mid))
    threading.Thread(target=tr_job, args=(chat_id, uid, mid, fid, _sm), daemon=True).start()


# ---- Video / audio translation: Groq Whisper transcript, Gemini translation (his own keys, free). ----
TL_TTL = 1800
TL_PENDING = set()
TL_LAST = {}
TL_LANGS = [("العربية", "ar", "Arabic"), ("الإنجليزية", "en", "English"), ("الفرنسية", "fr", "French"), ("الإسبانية", "es", "Spanish"),
            ("الألمانية", "de", "German"), ("التركية", "tr", "Turkish"), ("الإيطالية", "it", "Italian"), ("البرتغالية", "pt", "Portuguese"),
            ("الروسية", "ru", "Russian"), ("الصينية", "zh", "Chinese"), ("اليابانية", "ja", "Japanese"), ("الكورية", "ko", "Korean"),
            ("الهندية", "hi", "Hindi"), ("الأردية", "ur", "Urdu"), ("الإندونيسية", "id", "Indonesian")]
def tl_lang_kb():
    rows = []; row = []
    for ar, code, en in TL_LANGS:
        row.append({"text": ar, "callback_data": "tlg:" + code})
        if len(row) == 2: rows.append(row); row = []
    if row: rows.append(row)
    rows.append([{"text": "إنهاء ترجمة فيديو", "callback_data": "aixl"}])
    return {"inline_keyboard": rows}
def tl_kb(mid=None, srt=False):
    rows = []
    if mid:
        r1 = [{"text": "ابعت الترجمة صوت", "callback_data": "tsv:%s" % mid}]
        if srt: r1.append({"text": "ملف ترجمة SRT", "callback_data": "tsr:%s" % mid})
        rows.append(r1)
    rows.append([{"text": "تغيير اللغة", "callback_data": "tlc"}, {"text": "إنهاء ترجمة فيديو", "callback_data": "aixl"}])
    return {"inline_keyboard": rows}
def tl_lang_of(uid):
    c = st(uid).get("aitl_lang")
    for ar, code, en in TL_LANGS:
        if code == c: return ar, code, en
    return None
def tl_on(uid):
    s = st(uid)
    if not s.get("aitl"): return False
    if time.time() - float(s.get("aitl_at") or 0) > TL_TTL:
        s["aitl"] = False; s["aicr"] = False; save(); return False
    return True
def tl_start(uid):
    s = st(uid); s["aitl"] = True; s["aitl_at"] = time.time(); s["aicr"] = False; s["aitr"] = False; s["aidesc"] = False; s["aiimg"] = False; s["aimus"] = False; s["aichat"] = False; s.pop("aihist", None); s.pop("aichat_at", None); save()
def tl_stop(uid):
    s = st(uid); s["aitl"] = False; s["aicr"] = False; s.pop("aitl_at", None); save()
TL_INTRO = ("ترجمة فيديو جاهزة. ابعت فيديو أو ملف صوت أو رسالة صوتية (أو اكتب نص) وأنا أفرغ الكلام وأترجمه للغة اللي تختارها، وتحت الترجمة زر لو عايزها صوت وزر لملف ترجمة SRT.\n"
            "الملف لازم يكون أقل من 20 ميجا لأن تليجرام بيمنع البوتات تنزل ملفات أكبر من كده.\n"
            "بيشتغل بمفتاح Groq (التفريغ) ومفتاح Gemini (الترجمة) المجانيين بتوعك من /keys.\n"
            "الأول اختار لغة الترجمة:")

def tl_gem(keys, prompt):
    quota = 0; bad = 0
    for k in keys:
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": {"maxOutputTokens": 8000, "temperature": 0.2}}
        for model in list(AI_MODELS):
            try:
                r = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent", json.dumps(body).encode(), {"Content-Type": "application/json", "x-goog-api-key": k})
                j = json.load(urllib.request.urlopen(r, timeout=80))
                t = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"] if "text" in p).strip()
                if t: return t
            except urllib.error.HTTPError as e:
                try: _b = e.read().decode("utf-8", "replace")[:300]
                except Exception: _b = ""
                print("TL_GEM_ERR", model, e.code, _b.replace("\n", " "))
                if e.code == 429: quota += 1
                elif e.code in (400, 401, 403) and ("API key" in _b or "PERMISSION" in _b or "API_KEY" in _b): bad += 1; break
            except Exception as e:
                print("TL_GEM_ERR", model, str(e)[:200])
    if quota: raise RuntimeError("quota")
    if bad and bad >= len(keys): raise RuntimeError("badkey")
    raise RuntimeError("fail")

def tl_translate(keys, text, en_name):
    p = ("Translate the following text into %s. Give an accurate, natural translation that keeps the meaning and tone. "
         "Output only the translation, with no notes, no quotes and no explanation. Keep names as they are.\n\n%s" % (en_name, text))
    return tl_gem(keys, p)

def tl_srt_time(t):
    t = max(0.0, float(t)); h = int(t // 3600); m = int((t % 3600) // 60); sec = t % 60
    return "%02d:%02d:%06.3f" % (h, m, sec) if False else "%02d:%02d:%02d,%03d" % (h, m, int(sec), int(round((sec - int(sec)) * 1000)) % 1000)

def tl_segments_translate(keys, segs, en_name):
    """segs: list of (start,end,text). returns list of translated lines or None."""
    segs = segs[:150]
    src = "\n".join("%d|%s" % (i + 1, (t or "").strip().replace("\n", " ")) for i, (a, b, t) in enumerate(segs))
    p = ("Translate each numbered line below into %s. Keep the same numbering and the format number|text, one line per number, no extra lines, no notes. "
         "Keep names as they are.\n\n%s" % (en_name, src))
    out = tl_gem(keys, p)
    d = {}
    for ln in out.splitlines():
        m = _re_em.match(r"\s*(\d+)\s*\|\s*(.*)$", ln)
        if m: d[int(m.group(1))] = m.group(2).strip()
    if len(d) < max(1, int(len(segs) * 0.8)): return None
    return [d.get(i + 1, "") for i in range(len(segs))]

def tl_post_doc(chat_id, name, data, caption, reply_to):
    b = uuid.uuid4().hex; parts = []
    def f(n, v): parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n{v}\r\n'.encode())
    f("chat_id", chat_id); f("caption", caption); f("reply_to_message_id", reply_to); f("allow_sending_without_reply", "true")
    parts.append((f'--{b}\r\nContent-Disposition: form-data; name="document"; filename="{name}"\r\nContent-Type: application/x-subrip\r\n\r\n').encode() + data + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    r = urllib.request.Request(API + "sendDocument", b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={b}"})
    try: return json.load(urllib.request.urlopen(r, timeout=120))
    except Exception as e: return {"ok": False, "err": str(e)}

def tl_transcribe(uid, mp3):
    """returns (text, lang, segs, engine). segs may be []"""
    for k in ukey(uid, "q"):
        try:
            bd = "----ftt" + uuid.uuid4().hex
            def part(name, val): return ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (bd, name, val)).encode()
            def call(language=None, prompt=None):
                body = part("model", "whisper-large-v3") + part("response_format", "verbose_json") + part("temperature", "0") + (part("language", language) if language else b"") + (part("prompt", prompt) if prompt else b"")
                body += ("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"audio.mp3\"\r\nContent-Type: audio/mpeg\r\n\r\n" % bd).encode() + mp3 + ("\r\n--%s--\r\n" % bd).encode()
                r = urllib.request.Request("https://api.groq.com/openai/v1/audio/transcriptions", body, {"Authorization": "Bearer " + k, "Content-Type": "multipart/form-data; boundary=" + bd, "User-Agent": "futuretts/1.0"})
                return json.load(urllib.request.urlopen(r, timeout=180))
            j = call(); lang = (j.get("language") or "").lower()
            if lang in ("arabic", "ar"):
                try:
                    j2 = call("ar", TR_AR_PROMPT)
                    if (j2.get("text") or "").strip(): j = j2
                except Exception as e: print("TL_AR2_ERR", str(e)[:100])
            segs = [(x.get("start", 0), x.get("end", 0), x.get("text", "")) for x in (j.get("segments") or [])]
            return (j.get("text") or "").strip(), lang, segs, "Groq Whisper"
        except urllib.error.HTTPError as e:
            try: _b = e.read().decode("utf-8", "replace")[:200]
            except Exception: _b = ""
            print("TL_GROQ_ERR", e.code, _b.replace("\n", " "))
        except Exception as e:
            print("TL_GROQ_ERR", str(e)[:200])
    gk = ukey(uid, "g")
    if gk:
        return tr_gemini(gk, mp3), "", [], "Gemini"
    raise RuntimeError("fail")

def tl_send_result(chat_id, uid, mid, translated, original, segs, tlines, lname):
    rm = None
    head = "الترجمة إلى %s:\n\n" % lname
    text = (head + translated).strip()
    chunks = []
    while len(text) > 3800:
        cut = max(text.rfind(". ", 0, 3800), text.rfind("\n", 0, 3800), text.rfind(" ", 0, 3800))
        if cut < 1500: cut = 3800
        chunks.append(text[:cut + 1].strip()); text = text[cut + 1:].strip()
    chunks.append(text)
    srt = None
    if segs and tlines:
        srt = "\n".join("%d\n%s --> %s\n%s\n" % (i + 1, tl_srt_time(a), tl_srt_time(b), (tlines[i] or "").strip()) for i, (a, b, t) in enumerate(segs[:len(tlines)]))
    for n, c in enumerate(chunks):
        last = n == len(chunks) - 1
        kw = {}
        if n == 0: kw["reply_to_message_id"] = mid
        r = tg("sendMessage", chat_id=chat_id, text=c, **kw)
        if last: rm = _mid_of(r)
    if rm:
        TL_LAST.setdefault(uid, {})[str(rm)] = {"tr": translated, "srt": srt}
        if len(TL_LAST[uid]) > 8:
            for k_ in list(TL_LAST[uid])[:-8]: TL_LAST[uid].pop(k_, None)
        tg("editMessageReplyMarkup", chat_id=chat_id, message_id=rm, reply_markup=tl_kb(rm, bool(srt)))
    if original:
        tg("sendMessage", chat_id=chat_id, text=("النص الأصلي:\n\n" + original)[:3900])

def tl_job(chat_id, uid, mid, fid, text, st_mid):
    try:
        lg = tl_lang_of(uid)
        if not lg: return
        lname, lcode, en = lg
        gk = ukey(uid, "g")
        tg("sendChatAction", chat_id=chat_id, action="typing")
        segs = []; original = None
        if text is not None:
            try: translated = tl_translate(gk, text, en)
            except RuntimeError as e:
                tg("sendMessage", chat_id=chat_id, text=(AI_QUOTA if str(e) == "quota" else "ما قدرتش أترجم دلوقتي، جرب تاني بعد شوية."), reply_to_message_id=mid); return
            tl_send_result(chat_id, uid, mid, translated, None, [], None, lname); return
        try:
            r = tg("getFile", file_id=fid)
            raw = urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/" + r["result"]["file_path"], timeout=120).read()
        except Exception:
            tg("sendMessage", chat_id=chat_id, text="ما قدرتش أنزل الملف، ابعته تاني.", reply_to_message_id=mid); return
        try: mp3 = tr_prep(raw)
        except Exception:
            tg("sendMessage", chat_id=chat_id, text="ما لقيتش صوت في الملف ده أو الصيغة مش مدعومة.", reply_to_message_id=mid); return
        t0 = time.time()
        try: original, dl, segs, eng = tl_transcribe(uid, mp3)
        except RuntimeError as e:
            tg("sendMessage", chat_id=chat_id, text=(AI_QUOTA if str(e) == "quota" else "ما قدرتش أفرغ الكلام، جرب تاني بعد شوية."), reply_to_message_id=mid); return
        if not (original or "").strip():
            tg("sendMessage", chat_id=chat_id, text="مفيش كلام واضح في الملف ده.", reply_to_message_id=mid, reply_markup=tl_kb()); return
        try:
            translated = tl_translate(gk, original, en)
        except RuntimeError as e:
            tg("sendMessage", chat_id=chat_id, text=(AI_QUOTA if str(e) == "quota" else "فرغت الكلام بس ما قدرتش أترجمه دلوقتي. ده الكلام:\n\n" + original[:3500]), reply_to_message_id=mid); return
        tlines = None
        if segs:
            try: tlines = tl_segments_translate(gk, segs, en)
            except Exception as e: print("TL_SEG_ERR", str(e)[:100])
        print("TLTIME %.1fs eng=%s lang=%s segs=%d" % (time.time() - t0, eng, dl, len(segs)))
        tl_send_result(chat_id, uid, mid, translated, original, segs if tlines else [], tlines, lname)
    except Exception:
        import traceback as _tb; _tb.print_exc()
        try: tg("sendMessage", chat_id=chat_id, text="حصلت مشكلة، جرب تاني.", reply_to_message_id=mid)
        except Exception: pass
    finally:
        TL_PENDING.discard(uid)
        if st_mid:
            try: tg("deleteMessage", chat_id=chat_id, message_id=st_mid)
            except Exception: pass

def tl_handle(chat_id, uid, mid, m=None, text=None):
    if not (ukey(uid, "g") and (ukey(uid, "q") or ukey(uid, "g"))):
        tg("sendMessage", chat_id=chat_id, text="ترجمة الفيديو بتحتاج مفتاح Gemini المجاني بتاعك (وGroq للتفريغ) من /keys.", reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
    st(uid)["aitl_at"] = time.time()
    if not tl_lang_of(uid):
        tg("sendMessage", chat_id=chat_id, text="اختار لغة الترجمة الأول:", reply_markup=tl_lang_kb()); return
    if uid in TL_PENDING:
        tg("sendMessage", chat_id=chat_id, text="لسه بترجم اللي فات، استنى لما يخلص.", reply_to_message_id=mid); return
    if m is not None:
        mm = tr_media_of(m)
        if not mm:
            tg("sendMessage", chat_id=chat_id, text="ابعت فيديو أو ملف صوت أو رسالة صوتية أو نص.", reply_to_message_id=mid); return
        fid, size = mm
        if size and size > TR_MAXMB * 1024 * 1024:
            tg("sendMessage", chat_id=chat_id, text="الملف ده أكبر من 20 ميجا، وتليجرام بيمنع البوتات تنزل ملفات أكبر من كده. ابعت جزء أقصر أو مضغوط.", reply_to_message_id=mid); return
        TL_PENDING.add(uid)
        _sm = _mid_of(tg("sendMessage", chat_id=chat_id, text="استلمت الملف، بفرغ الكلام وأترجمه...", reply_to_message_id=mid))
        threading.Thread(target=tl_job, args=(chat_id, uid, mid, fid, None, _sm), daemon=True).start(); return
    if text and text.strip():
        TL_PENDING.add(uid)
        _sm = _mid_of(tg("sendMessage", chat_id=chat_id, text="بترجم...", reply_to_message_id=mid))
        threading.Thread(target=tl_job, args=(chat_id, uid, mid, None, text.strip()[:6000], _sm), daemon=True).start()


# ---------------- certificate name writer (v97) ----------------
import re
CR_TTL = 1800
CR_CTX = {}
CR_FONT = "/tmp/cr_font_bold.ttf"
CR_FONT_URL = "https://github.com/google/fonts/raw/main/ofl/amiri/Amiri-Bold.ttf"
CR_READY = {"ok": False, "err": ""}
CR_LOCK = threading.Lock()

def cr_ensure():
    with CR_LOCK:
        if CR_READY["ok"]: return True
        try:
            try:
                import PIL, arabic_reshaper, bidi.algorithm
            except Exception:
                import subprocess, sys as _sys
                subprocess.run([_sys.executable, "-m", "pip", "install", "--no-cache-dir", "-q", "pillow", "arabic-reshaper", "python-bidi"], check=True, timeout=240)
            if not (os.path.exists(CR_FONT) and os.path.getsize(CR_FONT) > 100000):
                data = urllib.request.urlopen(CR_FONT_URL, timeout=60).read()
                open(CR_FONT, "wb").write(data)
            CR_READY["ok"] = True; return True
        except Exception as e:
            CR_READY["err"] = str(e)[:200]; print("CR_ENSURE_ERR", CR_READY["err"]); return False

def cr_on(uid):
    s = st(uid)
    if not s.get("aicr"): return False
    if time.time() - float(s.get("aicr_at") or 0) > CR_TTL:
        s["aicr"] = False; save(); return False
    return True

def cr_start(uid):
    s = st(uid); s["aicr"] = True; s["aicr_at"] = time.time(); s["aitl"] = False; s["aitr"] = False; s["aidesc"] = False; s["aiimg"] = False; s["aimus"] = False; s["aichat"] = False; s.pop("aihist", None); s.pop("aichat_at", None); save()
    CR_CTX.pop(uid, None)
    threading.Thread(target=cr_ensure, daemon=True).start()

def cr_stop(uid):
    s = st(uid); s["aicr"] = False; s.pop("aicr_at", None); save(); CR_CTX.pop(uid, None)

def cr_kb():
    return {"inline_keyboard": [[{"text": "شهادة جديدة", "callback_data": "crn"}], [{"text": "إنهاء كتابة الشهادة", "callback_data": "aixc"}]]}

CR_INTRO = ("كتابة اسم على شهادة جاهزة. ابعت صورة الشهادة (فاضية من الاسم)، وبعدها ابعت الاسم اللي عايزه يتكتب عليها، أو ابعت الاسم الأول وبعده الصورة.\n"
            "جيمناي بيدور لوحده على مكان الاسم في الشهادة، وأنا بكتب الاسم فيه بخط عربي واضح وبنفس لون كتابة الشهادة، والنتيجة بتيجيلك صورة وكمان ملف PNG بجودة كاملة.\n"
            "بعد كده تقدر تبعت أسماء تانية على نفس الشهادة من غير ما تبعتها تاني.\n"
            "بيشتغل بمفتاح Gemini المجاني بتاعك من /keys. الصورة لازم تكون أقل من 20 ميجا.")

def cr_vision(keys, raw, mime):
    prompt = ("This image is a certificate template. Find the exact place where the recipient's name should be written: a blank line, dotted or underscore line, "
              "a placeholder such as 'name' / 'اسم الطالب' / 'اسم المتدرب', or the empty space right after a phrase like 'this certifies that' / 'تشهد بأن' / 'يمنح'. "
              "Return ONLY JSON: {\"found\": true|false, \"box\": [ymin, xmin, ymax, xmax], \"color\": \"#rrggbb\", \"cover\": true|false}. "
              "box is normalized 0-1000. Its horizontal range is the full width of the blank line or placeholder (wide enough for a full name). Its bottom edge ymax is the y position of the writing line itself (the underline or dotted line), or the baseline of the placeholder text. Its top edge ymin is ymax minus roughly twice the height of the certificate's normal body text, so the box is the empty space just ABOVE the line where the name will be written, not centered on the line. "
              "color is the hex color best matching the main body text of the certificate (dark, readable on its background). "
              "cover is true only if there is placeholder text or dots that must be painted over before writing the name.")
    b64 = base64.b64encode(raw).decode()
    body = {"contents": [{"role": "user", "parts": [{"inline_data": {"mime_type": mime, "data": b64}}, {"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": 800, "temperature": 0.1, "responseMimeType": "application/json"}}
    quota = 0; bad = 0
    for k in keys:
        for model in list(AI_MODELS):
            try:
                r = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent", json.dumps(body).encode(), {"Content-Type": "application/json", "x-goog-api-key": k})
                j = json.load(urllib.request.urlopen(r, timeout=80))
                t = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"] if "text" in p).strip()
                t = re.sub(r"^```(?:json)?|```$", "", t.strip(), flags=re.M).strip()
                d = json.loads(t)
                if isinstance(d, list) and d: d = d[0]
                bx = d.get("box")
                if d.get("found") and isinstance(bx, list) and len(bx) == 4:
                    bx = [max(0, min(1000, float(v))) for v in bx]
                    if bx[2] > bx[0] and bx[3] > bx[1]:
                        return {"box": bx, "color": str(d.get("color") or ""), "cover": bool(d.get("cover"))}
                return None
            except urllib.error.HTTPError as e:
                try: _b = e.read().decode("utf-8", "replace")[:300]
                except Exception: _b = ""
                print("CR_VIS_ERR", model, e.code, _b.replace("\n", " "))
                if e.code == 429: quota += 1
                elif e.code in (400, 401, 403) and ("API key" in _b or "PERMISSION" in _b or "API_KEY" in _b): bad += 1; break
            except Exception as e:
                print("CR_VIS_ERR", model, str(e)[:200])
    if quota: raise RuntimeError("quota")
    if bad and bad >= len(keys): raise RuntimeError("badkey")
    raise RuntimeError("fail")

def cr_render(raw, info, name):
    from PIL import Image, ImageDraw, ImageFont
    import io as _io
    import arabic_reshaper
    from bidi.algorithm import get_display
    im = Image.open(_io.BytesIO(raw)); im = im.convert("RGB")
    W, H = im.size
    y0, x0, y1, x1 = info["box"]
    bx0, by0, bx1, by1 = int(x0 / 1000 * W), int(y0 / 1000 * H), int(x1 / 1000 * W), int(y1 / 1000 * H)
    pad = max(2, int((by1 - by0) * 0.08))
    if info.get("cover"):
        ring = []
        px = im.load()
        for xx in range(max(0, bx0 - 6), min(W, bx1 + 6), max(1, (bx1 - bx0) // 40)):
            for yy in (max(0, by0 - 6), min(H - 1, by1 + 6)): ring.append(px[xx, yy])
        for yy in range(max(0, by0 - 6), min(H, by1 + 6), max(1, (by1 - by0) // 20)):
            for xx in (max(0, bx0 - 6), min(W - 1, bx1 + 6)): ring.append(px[xx, yy])
        if ring:
            bg = tuple(sorted(c[i] for c in ring)[len(ring) // 2] for i in range(3))
            ImageDraw.Draw(im).rectangle([bx0 - pad, by0 - pad, bx1 + pad, by1 + pad], fill=bg)
    ar = bool(re.search(r"[\u0600-\u06FF]", name))
    shown = get_display(arabic_reshaper.reshape(name)) if ar else name
    bw = max(10, bx1 - bx0); bh = max(10, by1 - by0)
    size = max(12, int(max(bh * 0.6, H * 0.055)))
    d = ImageDraw.Draw(im)
    while True:
        f = ImageFont.truetype(CR_FONT, size, layout_engine=ImageFont.Layout.BASIC)
        l, t, r, b = d.textbbox((0, 0), shown, font=f)
        if (r - l) <= bw * 0.98 or size <= 12: break
        size = int(size * 0.93)
    tw, th = r - l, b - t
    cx = (bx0 + bx1) / 2; cy = (by0 + by1) / 2
    px_, py_ = cx - tw / 2 - l, cy - th / 2 - t
    col = (26, 26, 26)
    m = re.match(r"^#?([0-9a-fA-F]{6})$", (info.get("color") or "").strip())
    if m:
        h = m.group(1); col = (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    try:
        sx, sy = int(min(max(cx, 0), W - 1)), int(min(max(by1 + 4, 0), H - 1))
        bgc = im.getpixel((sx, sy)); lum = lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]
        if abs(lum(col) - lum(bgc)) < 90: col = (20, 20, 20) if lum(bgc) > 128 else (245, 245, 245)
    except Exception: pass
    d.text((cx, by1 - max(6, size * 0.34)), shown, font=f, fill=col, anchor='ms')
    o1 = _io.BytesIO(); im.save(o1, "JPEG", quality=95)
    o2 = _io.BytesIO(); im.save(o2, "PNG")
    return o1.getvalue(), o2.getvalue()

def cr_post_doc(chat_id, fname, data, caption, reply_to, ctype="image/png"):
    b = uuid.uuid4().hex; parts = []
    def f(n, v): parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n{v}\r\n'.encode())
    f("chat_id", chat_id); f("caption", caption); f("reply_to_message_id", reply_to); f("allow_sending_without_reply", "true")
    parts.append((f'--{b}\r\nContent-Disposition: form-data; name="document"; filename="{fname}"\r\nContent-Type: {ctype}\r\n\r\n').encode() + data + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    r = urllib.request.Request(API + "sendDocument", b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={b}"})
    try: return json.load(urllib.request.urlopen(r, timeout=120))
    except Exception as e: return {"ok": False, "err": str(e)}

CR_BUSY = set()

def cr_job(chat_id, uid, mid, name):
    try:
        c = CR_CTX.get(uid) or {}
        if not cr_ensure():
            tg("sendMessage", chat_id=chat_id, text="ما قدرتش أجهز أدوات الرسم دلوقتي، جرب تاني بعد شوية.", reply_to_message_id=mid); return
        if not c.get("raw"):
            try:
                r = tg("getFile", file_id=c["fid"])
                c["raw"] = urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/" + r["result"]["file_path"], timeout=120).read()
            except Exception:
                tg("sendMessage", chat_id=chat_id, text="ما قدرتش أنزل صورة الشهادة، ابعتها تاني.", reply_to_message_id=mid); return
        if not c.get("info"):
            mime = c.get("mime") or "image/jpeg"
            try: info = cr_vision(ukey(uid, "g"), c["raw"], mime)
            except RuntimeError as e:
                tg("sendMessage", chat_id=chat_id, text=(AI_QUOTA if str(e) == "quota" else "ما قدرتش أحلل الشهادة دلوقتي، جرب تاني بعد شوية."), reply_to_message_id=mid); return
            if not info:
                tg("sendMessage", chat_id=chat_id, text="ما لقيتش مكان واضح للاسم في الصورة دي. ابعت صورة شهادة أوضح أو من غير اسم مكتوب.", reply_to_message_id=mid, reply_markup=cr_kb()); return
            c["info"] = info
        try: jpg, png = cr_render(c["raw"], c["info"], name)
        except Exception as e:
            print("CR_RENDER_ERR", str(e)[:300])
            tg("sendMessage", chat_id=chat_id, text="حصلت مشكلة وأنا بكتب الاسم، جرب تاني.", reply_to_message_id=mid); return
        cap = "الشهادة باسم: " + name
        pr = tg_photo(chat_id, jpg, cap, mid)
        cr_post_doc(chat_id, "certificate.png", png, "نفس الشهادة بجودة كاملة (PNG)", mid)
        tg("sendMessage", chat_id=chat_id, text="ابعت اسم تاني لنفس الشهادة، أو اضغط شهادة جديدة.", reply_markup=cr_kb())
    finally:
        CR_BUSY.discard(uid)

def cr_handle(chat_id, uid, mid, m=None, text=None):
    if not ukey(uid, "g"):
        tg("sendMessage", chat_id=chat_id, text="كتابة الاسم على الشهادة بتحتاج مفتاح Gemini المجاني بتاعك من /keys.", reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
    st(uid)["aicr_at"] = time.time()
    c = CR_CTX.setdefault(uid, {})
    if uid in CR_BUSY:
        tg("sendMessage", chat_id=chat_id, text="لسه بكتب الاسم اللي فات، استنى لحظة.", reply_to_message_id=mid); return
    if m is not None:
        dm = desc_media_of(m)
        if not dm or dm[0] != "image":
            tg("sendMessage", chat_id=chat_id, text="ابعت صورة الشهادة (صورة مش فيديو).", reply_to_message_id=mid); return
        kind, fid, mime, size = dm
        if size and size > 20 * 1024 * 1024:
            tg("sendMessage", chat_id=chat_id, text="الصورة أكبر من 20 ميجا، ابعت نسخة أصغر.", reply_to_message_id=mid); return
        c.clear(); c.update({"fid": fid, "mime": mime, "name": c.get("name")})
        nm = c.get("name")
        if nm:
            CR_BUSY.add(uid); tg("sendMessage", chat_id=chat_id, text="استلمت الشهادة، بكتب الاسم...", reply_to_message_id=mid)
            threading.Thread(target=cr_job, args=(chat_id, uid, mid, nm), daemon=True).start(); return
        tg("sendMessage", chat_id=chat_id, text="استلمت الشهادة. ابعت الاسم اللي عايز تكتبه عليها.", reply_to_message_id=mid, reply_markup=cr_kb()); return
    if text and text.strip():
        name = " ".join(text.strip().split())[:60]
        if not c.get("fid"):
            c["name"] = name
            tg("sendMessage", chat_id=chat_id, text="تمام، الاسم: %s. ابعت صورة الشهادة." % name, reply_to_message_id=mid, reply_markup=cr_kb()); return
        c["name"] = name
        CR_BUSY.add(uid); tg("sendMessage", chat_id=chat_id, text="بكتب الاسم على الشهادة...", reply_to_message_id=mid)
        threading.Thread(target=cr_job, args=(chat_id, uid, mid, name), daemon=True).start()
# ---------------- end certificate ----------------

def ai_call(keys, hist, text=None, audio=None, mime="audio/ogg", news=""):
    """returns (transcript, reply). raises RuntimeError('quota'|'badkey'|'fail')."""
    contents = []
    for h in hist:
        contents.append({"role":"user","parts":[{"text":h["u"]}]})
        contents.append({"role":"model","parts":[{"text":h["m"]}]})
    if audio is not None:
        cur = [{"inlineData":{"mimeType":mime,"data":base64.b64encode(audio).decode()}},
               {"text":"دي رسالة صوتية من المستخدم. اكتب ما قاله في transcript ثم رد عليه في reply."}]
    else:
        cur = [{"text":text}]
    contents.append({"role":"user","parts":cur})
    body = {"systemInstruction":{"parts":[{"text":_ai_sys() + ("\n\n" + news if news else "")}]},
            "contents":contents,
            "generationConfig":{"maxOutputTokens":3000,"responseMimeType":"application/json",
                "responseSchema":{"type":"OBJECT","properties":{"transcript":{"type":"STRING"},"reply":{"type":"STRING"}},"required":["transcript","reply"]}}}
    seen = set(); quota = 0; bad = 0; n = 0
    _gc = body["generationConfig"]; _gc["thinkingConfig"] = {"thinkingLevel": "minimal"}
    for k in keys:
        for model in AI_MODELS:
            n += 1
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            r = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type":"application/json","x-goog-api-key":k})
            try:
                j = json.load(urllib.request.urlopen(r, timeout=90))
                t = "".join(p.get("text","") for p in j["candidates"][0]["content"]["parts"] if "text" in p)
                o = json.loads(t)
                rep_ = (o.get("reply") or "").strip()
                if rep_: return (o.get("transcript") or "").strip(), rep_
            except urllib.error.HTTPError as e:
                try: _b = e.read().decode("utf-8","replace")[:300]
                except Exception: _b = ""
                print("AICHAT_ERR", model, e.code, _b.replace("\n"," "))
                if e.code == 400 and "thinkingConfig" in _gc and "API key" not in _b and "API_KEY" not in _b:
                    _gc.pop("thinkingConfig", None)
                    try:
                        r = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type":"application/json","x-goog-api-key":k})
                        j = json.load(urllib.request.urlopen(r, timeout=90))
                        t = "".join(p.get("text","") for p in j["candidates"][0]["content"]["parts"] if "text" in p)
                        o = json.loads(t); rep_ = (o.get("reply") or "").strip()
                        if rep_: return (o.get("transcript") or "").strip(), rep_
                    except Exception: pass
                    continue
                if e.code == 429: quota += 1
                elif e.code in (400, 401, 403) and ("API key" in _b or "PERMISSION" in _b or "API_KEY" in _b): bad += 1; break
            except Exception as e:
                print("AICHAT_ERR", model, str(e)[:200])
    if quota: raise RuntimeError("quota")
    if bad and bad >= len(keys): raise RuntimeError("badkey")
    raise RuntimeError("fail")
def ai_clean(t):
    t = _re_em.sub(r"[\*\#`_\[\]]+", "", t or "")
    return t.strip()[:3800]
def _ai_handle_g(chat_id, uid, mid, text=None, voice=None):
    s = st(uid)
    keys = ukey(uid, "g")
    if not keys:
        tg("sendMessage", chat_id=chat_id, text=AI_NOKEY, reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
    audio = None; mime = "audio/ogg"
    if voice is not None:
        if voice.get("duration", 0) > 180:
            tg("sendMessage", chat_id=chat_id, text="الرسالة الصوتية طويلة، ابعت رسالة أقل من 3 دقايق.", reply_to_message_id=mid); return
        try:
            r = tg("getFile", file_id=voice["file_id"])
            audio = urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/"+r["result"]["file_path"], timeout=40).read()
            mime = voice.get("mime_type") or "audio/ogg"
            if mime in ("audio/x-opus+ogg", "audio/opus"): mime = "audio/ogg"
        except Exception:
            tg("sendMessage", chat_id=chat_id, text="ما قدرتش أنزل الرسالة الصوتية، ابعتها تاني.", reply_to_message_id=mid); return
    tg("sendChatAction", chat_id=chat_id, action="typing")
    try:
        _t0 = time.time()
        _nw = news_context(text) if text is not None else news_context(None)
        _t1 = time.time()
        tr, reply = ai_call(keys, s.get("aihist") or [], text=text, audio=audio, mime=mime, news=_nw)
        print("AITIME news=%.1fs gemini=%.1fs" % (_t1 - _t0, time.time() - _t1))
    except RuntimeError as e:
        w = str(e)
        if w == "quota": tg("sendMessage", chat_id=chat_id, text=AI_QUOTA, reply_to_message_id=mid)
        elif w == "badkey": tg("sendMessage", chat_id=chat_id, text="مفتاح Gemini بتاعك مش شغال، راجعه من /keys.", reply_to_message_id=mid)
        else: tg("sendMessage", chat_id=chat_id, text="جيمناي مردش دلوقتي، جرب تاني بعد شوية.", reply_to_message_id=mid)
        return
    reply = ai_clean(reply)
    umsg = (text if audio is None else tr) or "(رسالة صوتية)"
    h = (s.get("aihist") or []) + [{"u": umsg[:600], "m": reply[:900]}]
    s["aihist"] = h[-AI_TURNS:]; s["aichat_at"] = time.time(); save()
    if voice is None:
        tg("sendMessage", chat_id=chat_id, text=reply, reply_to_message_id=mid)
    else:
        ai_say(chat_id, uid, mid, reply)

# ---- v112: detailed chat answers + extra chat engines (free). Remove an engine from AI_ENGS if it dies. ----
_AIL = threading.local()
_AI_TAIL = AI_SYS[AI_SYS.index("لو في قسم"):]
AI_SYS_D = ("انت مساعد ودود جوه بوت تقنيات المستقبل. بنفس لغة ولهجة المستخدم (لو بيتكلم مصري رد بالمصري). "
            "لو المستخدم قال موضوع أو سأل عن حاجة أو طلب شرح، جاوب بالتفصيل الكامل: مقدمة قصيرة، وبعدين الشرح كله في فقرات واضحة ومترتبة، بالأمثلة والأرقام والمعلومات المهمة، وخاتمة لو تنفع. الإجابة الطويلة والكاملة مطلوبة هنا ومش عيب. "
            "لو الرسالة سلام أو كلام عادي أو سؤال بسيط جدا، رد رد قصير وطبيعي. "
            "اكتب نص عادي من غير ماركداون ولا نجوم ولا هاشتاج ولا ايموجي. لو في ترتيب استخدم كلمات زي أولا وثانيا في جمل عادية. اكتب الأرقام بشكل يتقري بسهولة. " + _AI_TAIL)
AI_SYS_V = ("انت مساعد صوتي ودود جوه بوت تقنيات المستقبل. ردك هيتقري بصوت. بنفس لغة ولهجة المستخدم (لو بيتكلم مصري رد بالمصري). "
            "لو المستخدم سأل عن موضوع أو طلب شرح، اشرح كويس بتفاصيل مفيدة في حدود ستة لتمانية جمل متصلة. لو الكلام عادي أو سؤال بسيط، رد جملة أو جملتين. "
            "من غير رموز ولا ماركداون ولا ايموجي ولا قوايم. اكتب الأرقام بشكل يتقري بسهولة. " + _AI_TAIL)
def _ai_sys(): return AI_SYS_V if getattr(_AIL, "mode", "text") == "voice" else AI_SYS_D

AI_ENGS = {
    "g": ("Gemini (مفتاحك)", "gemini", ""),
    "o": ("ChatGPT (OpenAI، من غير مفتاح)", "relay", ""),
    "q1": ("GPT-OSS 120B (نموذج OpenAI المفتوح، عبر Groq)", "groq", "openai/gpt-oss-120b"),
    "q2": ("GPT-OSS 20B (OpenAI المفتوح، عبر Groq)", "groq", "openai/gpt-oss-20b"),
    "q3": ("Qwen 3.8 27B (عبر Groq)", "groq", "qwen/qwen3.8-27b"),
    "q4": ("ALLaM 7B (نموذج عربي، عبر Groq)", "groq", "allam-2-7b"),
    "x1": ("ch.at (خدمة عامة مجانية)", "pub", "https://ch.at/v1/chat/completions|"),
    "x2": ("Pollinations GPT (عام ومجاني)", "pub", "https://text.pollinations.ai/openai|openai-fast"),
    "n1": ("MiniMax M3.1 (عبر NVIDIA)", "nv", "minimaxai/minimax-m3.1-flash"),
    "n2": ("Step 5 (عبر NVIDIA)", "nv", "stepfun-ai/step-5-preview"),
    "n3": ("Kimi K3.1 Pro (عبر NVIDIA)", "nv", "moonshotai/kimi-k3.1-pro"),
}
AI_ENG_NOTE = ("محركات الدردشة المتاحة (كلها مجانية):\n"
  "Gemini: بمفتاحك من /keys، بيفهم الرسائل الصوتية كمان.\n"
  "ChatGPT: من غير مفتاح، ليه حد يومي. لو بعتله رسالة صوتية بيرد بصوت.\n"
  "GPT-OSS 120B و GPT-OSS 20B و Qwen 3.8 و ALLaM: مجانية للكل، بالنص أو بالرسائل الصوتية (بيرد بصوت لو بعتله صوت). لو عندك مفتاح Groq في /keys بتستخدمه هو.\n"
  "MiniMax M3.1 و Step 5 و Kimi K3.1: مجانية للكل عبر NVIDIA، بالنص أو بالرسائل الصوتية (بيرد بصوت لو بعتله صوت).\n"
  "ch.at و Pollinations: خدمات عامة مجانية، ممكن تبطئ أو تقف، ولو وقفت بتتخفى لوحدها.\nالمحركات الجديدة بتتضاف لما يتوفر ليها طريق مجاني ثابت.\nكل مستخدم ليه حد يومي، ولو محرك وقف بيتخفى لوحده.\n\nاختار المحرك:")
def ai_eng_kb():
    its = [{"text": v[0], "callback_data": "ae:" + k} for k, v in AI_ENGS.items() if k == "g" or k == "o" and k not in AO_OFF or ao_live(k) or (v[1] == "groq" and k not in AO_OFF)]
    return {"inline_keyboard": [[i] for i in its] + [[{"text": "رجوع", "callback_data": "lp:0"}]]}
AO_USER_Q = int(os.environ.get("AO_USER_DAILY", "30"))
ao_use = {"day": "", "u": {}}
def _ao_count(uid):
    d = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 7200))
    if ao_use["day"] != d: ao_use.update(day=d, u={})
    return ao_use["u"].get(uid, 0)
def _ao_msgs(eng, hist, text, news):
    sysm = AI_SYS_D + ("\n\n" + news if news else "")
    m = [{"role": "system", "content": sysm}]
    for h in hist:
        m.append({"role": "user", "content": h["u"]}); m.append({"role": "assistant", "content": h["m"]})
    m.append({"role": "user", "content": text})
    return m
AO_GROQ_SHARED = [k.strip() for k in os.environ.get("GROQ_CHAT_KEY", "").split(",") if k.strip()]
AO_NV_SHARED = [k.strip() for k in os.environ.get("NVIDIA_CHAT_KEY", "").split(",") if k.strip()]
AO_OFF = set(x.strip() for x in os.environ.get("AO_OFF", "").split(",") if x.strip())
AO_BRK = {}
AO_GLOBAL_Q = int(os.environ.get("AO_GLOBAL_DAILY", "600"))
ao_g = {"day": "", "n": 0}
def ao_live(k):
    if k not in AI_ENGS or k in AO_OFF or time.time() < AO_BRK.get(k, {}).get("until", 0): return False
    _t = AI_ENGS[k][1]
    if _t == "groq": return bool(AO_GROQ_SHARED)
    if _t == "nv": return bool(AO_NV_SHARED)
    return True
def ao_fail(k, ok):
    b = AO_BRK.setdefault(k, {"f": 0, "until": 0})
    if ok: b["f"] = 0; return
    b["f"] += 1
    if b["f"] >= 3: b["until"] = time.time() + 900; b["f"] = 0
def _ao_groq(uid, model, hist, text, news):
    keys = ukey(uid, "q") or AO_GROQ_SHARED
    if not keys: raise RuntimeError("nokey")
    body = {"model": model, "messages": _ao_msgs("q", hist, text, news), "max_tokens": 1600}
    if "gpt-oss" in model: body["reasoning_effort"] = "low"
    quota = 0; bad = 0
    for k in keys:
        r = urllib.request.Request("https://api.groq.com/openai/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": "Bearer " + k, "User-Agent": "Mozilla/5.0"})
        try:
            j = json.load(urllib.request.urlopen(r, timeout=70))
            t = _re.sub(r"<think>.*?</think>", "", j["choices"][0]["message"].get("content") or "", flags=_re.S).strip()
            if t: return t
        except urllib.error.HTTPError as e:
            print("AO_GROQ_ERR", model, e.code)
            if e.code == 429: quota += 1
            elif e.code in (401, 403): bad += 1
        except Exception as e:
            print("AO_GROQ_ERR", model, str(e)[:120])
    if quota: raise RuntimeError("quota")
    if bad: raise RuntimeError("badkey")
    raise RuntimeError("fail")
def _ao_nv(model, hist, text, news):
    keys = AO_NV_SHARED
    if not keys: raise RuntimeError("nokey")
    body = {"model": model, "messages": _ao_msgs("n", hist, text, news), "max_tokens": 1600, "temperature": 0.6}
    for k in keys:
        r = urllib.request.Request("https://integrate.api.nvidia.com/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": "Bearer " + k, "User-Agent": "Mozilla/5.0"})
        try:
            j = json.load(urllib.request.urlopen(r, timeout=75))
            t = _re.sub(r"<think>.*?</think>", "", j["choices"][0]["message"].get("content") or "", flags=_re.S).strip()
            if t: return t
        except urllib.error.HTTPError as e:
            print("AO_NV_ERR", model, e.code)
        except Exception as e:
            print("AO_NV_ERR", model, str(e)[:120])
    raise RuntimeError("fail")
AO_PUB_SEM = threading.Semaphore(2)
def _ao_pub(spec, hist, text, news):
    url, model = spec[2].split("|", 1)
    body = {"messages": _ao_msgs("x", hist, text, news), "max_tokens": 1200}
    if model: body["model"] = model
    if not AO_PUB_SEM.acquire(timeout=20): raise RuntimeError("busy")
    try:
        r = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", "User-Agent": "futuretts/1.0"})
        try: j = json.load(urllib.request.urlopen(r, timeout=50))
        except urllib.error.HTTPError as e:
            print("AO_PUB_ERR", url[:30], e.code); raise RuntimeError("quota" if e.code == 429 else "fail")
        t = _re.sub(r"<think>.*?</think>", "", (j.get("choices") or [{}])[0].get("message", {}).get("content") or "", flags=_re.S).strip()
        if len(t) < 2: raise RuntimeError("fail")
        return t
    finally: AO_PUB_SEM.release()
def _ao_relay(uid, hist, text, news):
    why = rly_ok(uid, len(text))
    if why: raise RuntimeError("off")
    conv = "".join("المستخدم: %s\nالمساعد: %s\n" % (h["u"][:200], h["m"][:300]) for h in hist[-2:])
    prompt = ("جاوب بنفس لغة ولهجة المستخدم. لو سأل عن موضوع اشرحه في فقرتين أو تلات، لو الكلام عادي رد قصير. من غير رموز ولا ماركداون.\n" + ("المحادثة السابقة:\n" + conv if conv else "") + "المستخدم: " + text)
    body = json.dumps({"prompt": prompt[:1500], "voice": "coral", "format": "wav", "stream": False}).encode()
    if not rsem.acquire(timeout=25): raise RuntimeError("busy")
    try:
        r = urllib.request.Request(RLY_URL, body, {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
        j = json.loads(urllib.request.urlopen(r, timeout=45).read().decode("utf-8", "replace"))
        t = (j.get("transcript") or "").strip()
        if len(t) < 2: raise RuntimeError("empty")
        rly_add(uid, len(text)); rbrk["fails"] = 0
        return t
    except Exception:
        rbrk["fails"] += 1
        if rbrk["fails"] >= 4: rbrk["until"] = time.time() + 600; rbrk["fails"] = 0
        raise
    finally: rsem.release()
AO_VOICE = os.environ.get("AO_VOICE", "marin")
AO_VOICE_SUFFIX = "\n\n(رد بجمل قصيرة وطبيعية تصلح للقراءة بصوت عالي، ما تزيدش عن 4 جمل، من غير نجوم أو قوايم أو رموز.)"
def _ai_other_voice(chat_id, uid, mid, voice, eng):
    keys = ukey(uid, "q") or AO_GROQ_SHARED
    if not keys:
        tg("sendMessage", chat_id=chat_id, text="الرسائل الصوتية لازم أفرغها الأول وده بيحتاج مفتاح Groq المجاني. ابعت رسالة مكتوبة.", reply_to_message_id=mid); return
    if (voice or {}).get("duration", 0) > 60:
        tg("sendMessage", chat_id=chat_id, text="الرسالة الصوتية أطول من دقيقة. ابعت رسالة أقصر.", reply_to_message_id=mid); return
    tg("sendChatAction", chat_id=chat_id, action="typing")
    try:
        r = tg("getFile", file_id=voice["file_id"])
        raw = urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/" + r["result"]["file_path"], timeout=60).read()
        mp3 = tr_prep(raw)
    except Exception as e:
        print("AOV_PREP", str(e)[:120]); tg("sendMessage", chat_id=chat_id, text="ما قدرتش أسمع الرسالة الصوتية دي. جرب تبعتها تاني.", reply_to_message_id=mid); return
    text = ""
    for k in keys:
        try:
            text, _l = tr_groq(k, mp3)
            if text: break
        except Exception as e: print("AOV_STT", str(e)[:100])
    if not text or len(text) < 2:
        tg("sendMessage", chat_id=chat_id, text="ما فهمتش الرسالة الصوتية. جرب تتكلم أوضح أو ابعت مكتوب.", reply_to_message_id=mid); return
    return _ai_other(chat_id, uid, mid, text, eng, vo=True)
def _ai_say_free(chat_id, uid, mid, rep_):
    spoken = rep_.strip()
    if len(spoken) > 650:
        cut = max(spoken.rfind(". ", 0, 650), spoken.rfind("؟", 0, 650), spoken.rfind("\n", 0, 650))
        spoken = spoken[:cut + 1] if cut > 200 else spoken[:650]
    why = rly_ok(uid, len(spoken))
    if why: return False
    tg("sendChatAction", chat_id=chat_id, action="record_voice")
    try:
        raw, mime = rly_tts(spoken, AO_VOICE)
        data = to_ogg(raw, mime)
        rly_add(uid, len(spoken))
        tg_voice(chat_id, data, spoken[:900], mid, "ogg", "audio/ogg"); return True
    except Exception as e:
        print("AOV_TTS", str(e)[:120]); return False
def _avtest(chat_id, uid, text):
    """owner-only: speak a question with a different relay voice, send it as a real voice message, then run the full voice-chat path on it"""
    raw, mime = rly_tts(text, "cedar")
    ogg = to_ogg(raw, mime)
    b = uuid.uuid4().hex; head = []
    def f(n, v): head.append(f'--{b}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n{v}\r\n'.encode())
    f("chat_id", chat_id); f("caption", "سؤال تجربة بصوت")
    body = b"".join(head) + (f'--{b}\r\nContent-Disposition: form-data; name="voice"; filename="q.ogg"\r\nContent-Type: audio/ogg\r\n\r\n').encode() + ogg + f"\r\n--{b}--\r\n".encode()
    rr = json.load(urllib.request.urlopen(urllib.request.Request(API + "sendVoice", body, {"Content-Type": f"multipart/form-data; boundary={b}"}), timeout=60))
    v = (rr.get("result") or {}).get("voice") or {}
    if not v.get("file_id"): tg("sendMessage", chat_id=chat_id, text="فشل تجهيز رسالة التجربة"); return
    eng = st(uid).get("aieng") or "o"
    if eng == "g" or eng not in AI_ENGS: eng = "o"
    _ai_other_voice(chat_id, uid, (rr.get("result") or {}).get("message_id") or 0, v, eng)
def _ai_other(chat_id, uid, mid, text, eng, vo=False):
    s = st(uid); spec = AI_ENGS[eng]
    if text is None or text == "\x00DOC":
        tg("sendMessage", chat_id=chat_id, text="المحرك ده بياخد نص بس. ابعت رسالة مكتوبة، أو غير المحرك لـ Gemini من قسم الذكاء الاصطناعي لو عايز ترسل صوت.", reply_to_message_id=mid); return
    _own = bool(spec[1] == "groq" and ukey(uid, "q"))
    _d = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 7200))
    if ao_g["day"] != _d: ao_g.update(day=_d, n=0)
    if not _own and spec[1] != "gemini":
        if _ao_count(uid) >= AO_USER_Q:
            tg("sendMessage", chat_id=chat_id, text="خلص حدك اليومي من الدردشة المجانية (%d رسالة). بيتجدد بكرة. تقدر تستخدم جيمناي بمفتاحك أو تضيف مفتاح Groq من /keys." % AO_USER_Q, reply_to_message_id=mid); return
        if AO_GLOBAL_Q and ao_g["n"] >= AO_GLOBAL_Q:
            tg("sendMessage", chat_id=chat_id, text="الدردشة المجانية وصلت حدها اليومي للبوت كله. جرب بكرة أو استخدم جيمناي بمفتاحك.", reply_to_message_id=mid); return
    if eng in AO_OFF or not ao_live(eng) and spec[1] in ("groq", "nv"):
        tg("sendMessage", chat_id=chat_id, text="المحرك ده مش متاح دلوقتي. اختار محرك تاني من الدردشة مع الذكاء الاصطناعي.", reply_to_message_id=mid); return
    tg("sendChatAction", chat_id=chat_id, action="typing")
    try:
        nw = news_context(text)
        hist = s.get("aihist") or []
        if spec[1] == "groq":
            _chain = [eng] + [k for k, v in AI_ENGS.items() if v[1] == "groq" and k != eng and ao_live(k)]
            rep_ = None; _last = None; _used = eng
            for _k in _chain:
                try:
                    rep_ = _ao_groq(uid, AI_ENGS[_k][2], hist, text + (AO_VOICE_SUFFIX if vo else ""), nw); _used = _k; ao_fail(_k, True); break
                except RuntimeError as _e:
                    _last = _e
                    if str(_e) not in ("nokey", "badkey"): ao_fail(_k, False)
            if rep_ is None: raise _last or RuntimeError("fail")
            if _used != eng: rep_ = rep_ + "\n\n(رد من " + AI_ENGS[_used][0].split(" (")[0] + " لأن المحرك المختار مشغول دلوقتي.)"
        elif spec[1] == "nv":
            _chain = [eng] + [k for k, v in AI_ENGS.items() if v[1] == "nv" and k != eng and ao_live(k)]
            rep_ = None; _last = None; _used = eng
            for _k in _chain:
                try:
                    rep_ = _ao_nv(AI_ENGS[_k][2], hist, text + (AO_VOICE_SUFFIX if vo else ""), nw); _used = _k; ao_fail(_k, True); break
                except RuntimeError as _e:
                    _last = _e
                    if str(_e) != "nokey": ao_fail(_k, False)
            if rep_ is None: raise _last or RuntimeError("fail")
            if _used != eng: rep_ = rep_ + "\n\n(رد من " + AI_ENGS[_used][0].split(" (")[0] + " لأن المحرك المختار مشغول دلوقتي.)"
        elif spec[1] == "pub":
            rep_ = _ao_pub(spec, hist, text + (AO_VOICE_SUFFIX if vo else ""), nw); ao_fail(eng, True)
        else:
            rep_ = _ao_relay(uid, hist, text + (AO_VOICE_SUFFIX if vo else ""), nw); ao_fail(eng, True)
        if not _own: ao_use["u"][uid] = _ao_count(uid) + 1; ao_g["n"] += 1
    except RuntimeError as e:
        w = str(e)
        if spec[1] == "pub": ao_fail(eng, False)
        msg = {"nokey": "المحرك ده بيحتاج مفتاح Groq المجاني بتاعك. افتح /keys وضيفه (مجاني من console.groq.com).", "quota": "الحد المجاني لمفتاح Groq خلص دلوقتي، استنى شوية وجرب تاني.",
               "badkey": "مفتاح Groq مش شغال، راجعه من /keys.", "off": "ChatGPT مش متاح دلوقتي أو خلص حده، جرب محرك تاني."}.get(w, spec[0] + " مردش دلوقتي، جرب تاني بعد شوية أو اختار محرك تاني.")
        tg("sendMessage", chat_id=chat_id, text=msg, reply_to_message_id=mid); return
    rep_ = ai_clean(rep_)
    h = (s.get("aihist") or []) + [{"u": text[:600], "m": rep_[:900]}]
    s["aihist"] = h[-AI_TURNS:]; s["aichat_at"] = time.time(); save()
    if vo and _ai_say_free(chat_id, uid, mid, rep_): return
    tg("sendMessage", chat_id=chat_id, text=rep_, reply_to_message_id=mid)
def ai_handle(chat_id, uid, mid, text=None, voice=None):
    eng = st(uid).get("aieng") or "g"
    if eng not in AI_ENGS: eng = "g"
    if eng != "g":
        if voice is not None and text is None: return _ai_other_voice(chat_id, uid, mid, voice, eng)
        return _ai_other(chat_id, uid, mid, text, eng)
    _AIL.mode = "voice" if voice is not None else "text"
    return _ai_handle_g(chat_id, uid, mid, text=text, voice=voice)

# ---- v116: video editing (free, own code, ffmpeg on the server) ----
import shutil
VD_MAXMB = 20
VD_TTL = 1800
VD_DAILY = int(os.environ.get("VD_DAILY", "12"))
VD_SMALL_MAXSEC = 45
VD_LOCK = threading.Lock()
VD_CTX = {}
VD_COUNT = {}
VD_INTRO = ("تعديل الفيديو (مجاني).\nابعت فيديو (لحد 20 ميجا) وبعدها اختار اللي عايزه:\n"
            "• تنضيف الصوت: بيشيل الهسهسة ويعدل علو الصوت، والصورة زي ما هي من غير ما تتأثر.\n"
            "• استخراج الصوت: ملف mp3.\n• كتم الصوت.\n• قص: بتحدد البداية والنهاية.\n"
            "• تصغير الحجم: لمقاطع لحد 45 ثانية.\n"
            "السيرفر مجاني وبطيء، فبيشتغل على مقطع واحد في المرة. بتتبعتلك النتيجة جاهزة.")
def vd_kb():
    return {"inline_keyboard": [[{"text": "إنهاء تعديل الفيديو", "callback_data": "aixv"}]]}
def vd_ops_kb():
    return {"inline_keyboard": [[{"text": "تنضيف الصوت", "callback_data": "vo:clean"}, {"text": "استخراج الصوت mp3", "callback_data": "vo:aud"}],
                                [{"text": "كتم الصوت", "callback_data": "vo:mute"}, {"text": "قص", "callback_data": "vo:trim"}],
                                [{"text": "تصغير الحجم", "callback_data": "vo:small"}],
                                [{"text": "إنهاء تعديل الفيديو", "callback_data": "aixv"}]]}
def vd_on(uid):
    s = st(uid)
    if not s.get("aivd"): return False
    t = float(s.get("aivd_at") or 0)
    if time.time() - t > VD_TTL:
        s["aivd"] = False; save(); return False
    for k in ("aitr_at", "aitl_at", "aicr_at", "aidesc_at", "aiimg_at", "aimus_at", "aichat_at"):
        if float(s.get(k) or 0) > t and s.get(k[:-3]): return False
    return True
def vd_start(uid):
    s = st(uid)
    for k in ("aitr", "aitl", "aicr", "aidesc", "aiimg", "aimus", "aichat"): s[k] = False
    s.pop("aihist", None); s.pop("aichat_at", None)
    s["aivd"] = True; s["aivd_at"] = time.time(); save()
def vd_stop(uid):
    s = st(uid); s["aivd"] = False; s.pop("aivd_at", None); save()
    c = VD_CTX.pop(uid, None)
def vd_media_of(m):
    for key_ in ("video", "animation", "video_note"):
        v = m.get(key_)
        if v: return (v["file_id"], v.get("file_size", 0), v.get("duration", 0))
    d = m.get("document")
    if d and (d.get("mime_type") or "").lower().startswith("video/"): return (d["file_id"], d.get("file_size", 0), 0)
    return None
def vd_probe(path):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", path], capture_output=True, timeout=60, text=True)
    t = p.stderr or ""
    mm = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", t)
    dur = (int(mm.group(1)) * 3600 + int(mm.group(2)) * 60 + float(mm.group(3))) if mm else 0.0
    return {"dur": dur, "audio": bool(re.search(r"Stream #.*Audio:", t)), "video": bool(re.search(r"Stream #.*Video:", t))}
def vd_parse_time(x):
    x = x.strip().replace("٫", ".").replace(",", ".")
    x = x.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
    parts = x.split(":")
    if not 1 <= len(parts) <= 3: raise ValueError
    v = 0.0
    for p_ in parts: v = v * 60 + float(p_)
    return v
def vd_receive(chat_id, uid, mid, m):
    kind = vd_media_of(m)
    fid, size, dur = kind
    if size and size > VD_MAXMB * 1024 * 1024:
        tg("sendMessage", chat_id=chat_id, text="الفيديو أكبر من 20 ميجا، وتليجرام بيمنع البوتات تنزل أكبر من كده. ابعت مقطع أقصر أو مضغوط.", reply_to_message_id=mid); return
    st(uid)["aivd_at"] = time.time()
    VD_CTX[uid] = {"fid": fid, "size": size, "dur": dur, "at": time.time(), "await": None}
    tg("sendMessage", chat_id=chat_id, text="استلمت الفيديو. اختار اللي عايزه:", reply_markup=vd_ops_kb(), reply_to_message_id=mid)
def _tg_stream_upload(method, head, field, fn, ctype, path):
    """upload a file to Telegram by streaming it from disk (no whole-file read, no double copy)"""
    import http.client as _hc
    b = uuid.uuid4().hex
    hb = b"".join(head)
    hb += ('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\nContent-Type: %s\r\n\r\n' % (b, field, fn, ctype)).encode()
    tail = ('\r\n--%s--\r\n' % b).encode()
    size = os.path.getsize(path)
    c = _hc.HTTPSConnection("api.telegram.org", timeout=300)
    try:
        c.putrequest("POST", "/bot" + TOKEN + "/" + method)
        c.putheader("Content-Type", "multipart/form-data; boundary=" + b)
        c.putheader("Content-Length", str(len(hb) + size + len(tail)))
        c.endheaders()
        c.send(hb)
        with open(path, "rb") as f:
            while True:
                ch = f.read(1 << 16)
                if not ch: break
                c.send(ch)
        c.send(tail)
        r = c.getresponse(); body = r.read()
    finally:
        try: c.close()
        except Exception: pass
    return json.loads(body.decode("utf-8", "replace"))

def vd_send_file(chat_id, path, kind, caption, reply_to):
    b = uuid.uuid4().hex
    field, method, ctype = {"video": ("video", "sendVideo", "video/mp4"), "audio": ("audio", "sendAudio", "audio/mpeg")}[kind]
    head = []
    def f(n, v): head.append(f'--{b}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n{v}\r\n'.encode())
    f("chat_id", chat_id); f("caption", caption); f("reply_to_message_id", reply_to); f("allow_sending_without_reply", "true")
    if kind == "video": f("supports_streaming", "true")
    fn = "edited.mp4" if kind == "video" else "audio.mp3"
    try: return _tg_stream_upload(method, head, field, fn, ctype, path)
    except Exception as _se: print("VD_STREAM_FALLBACK", repr(_se)[:160])
    data = open(path, "rb").read()
    body = b"".join(head) + (f'--{b}\r\nContent-Disposition: form-data; name="{field}"; filename="{fn}"\r\nContent-Type: {ctype}\r\n\r\n').encode() + data + f"\r\n--{b}--\r\n".encode()
    r = urllib.request.Request(API + method, body, {"Content-Type": f"multipart/form-data; boundary={b}"})
    try: return json.load(urllib.request.urlopen(r, timeout=180))
    except urllib.error.HTTPError as e:
        try: return json.load(e)
        except Exception: return {"ok": False}
    except Exception as e: return {"ok": False, "err": str(e)}
def vd_run_op(src, op, info, trim=None):
    """returns (outpath, kind, caption) or raises RuntimeError(user message)"""
    out = src + "." + op + (".mp3" if op == "aud" else ".mp4")
    if op == "clean":
        if not info["audio"]: raise RuntimeError("الفيديو ده مفيهوش صوت.")
        a = ["ffmpeg", "-v", "error", "-y", "-i", src, "-map", "0:v:0?", "-map", "0:a:0", "-c:v", "copy", "-af", "highpass=f=70,afftdn=nr=12:nf=-40,loudnorm=I=-16:TP=-1.5:LRA=11", "-ar", "44100", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", out]
        cap, kind = "تم تنضيف الصوت وتعديل علوه. الصورة زي ما هي.", "video"
    elif op == "aud":
        if not info["audio"]: raise RuntimeError("الفيديو ده مفيهوش صوت.")
        a = ["ffmpeg", "-v", "error", "-y", "-i", src, "-vn", "-c:a", "libmp3lame", "-b:a", "128k", out]
        cap, kind = "الصوت المستخرج من الفيديو.", "audio"
    elif op == "mute":
        a = ["ffmpeg", "-v", "error", "-y", "-i", src, "-map", "0:v:0", "-c:v", "copy", "-an", "-movflags", "+faststart", out]
        cap, kind = "الفيديو من غير صوت.", "video"
    elif op == "trim":
        s0, e0 = trim[0], trim[1]
        if s0 >= info["dur"] > 0: raise RuntimeError("البداية بعد نهاية الفيديو (مدته %.1f ثانية)." % info["dur"])
        if e0 <= s0: raise RuntimeError("النهاية لازم تكون بعد البداية.")
        a = ["ffmpeg", "-v", "error", "-y", "-ss", "%.3f" % s0, "-i", src, "-t", "%.3f" % (e0 - s0), "-c", "copy", "-avoid_negative_ts", "make_zero", "-movflags", "+faststart", out]
        cap, kind = "تم القص من %s إلى %s. القص بيتم عند أقرب نقطة مفتاحية فممكن يفرق ثانية أو اتنين." % (trim[2], trim[3]), "video"
    elif op == "small":
        if info["dur"] > VD_SMALL_MAXSEC: raise RuntimeError("تصغير الحجم متاح للمقاطع لحد %d ثانية بس، لأن السيرفر المجاني بطيء. استخدم القص الأول." % VD_SMALL_MAXSEC)
        a = ["ffmpeg", "-v", "error", "-y", "-i", src, "-vf", "scale=-2:480", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-threads", "1", "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", out]
        cap, kind = "تم تصغير الحجم (480p).", "video"
    else: raise RuntimeError("عملية مش معروفة.")
    p = subprocess.run(a, capture_output=True, timeout=420)
    if p.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) < 500:
        print("VD_FFMPEG", op, p.returncode, (p.stderr or b"")[-300:])
        raise RuntimeError("ما قدرتش أعمل العملية دي على الفيديو ده. جرب فيديو تاني.")
    return out, kind, cap
def vd_job(chat_id, uid, mid, op, trim=None, local=None):
    if not VD_LOCK.acquire(blocking=False):
        tg("sendMessage", chat_id=chat_id, text="السيرفر بيشتغل على فيديو تاني دلوقتي. جرب بعد دقيقة."); return
    try:
        if _mem_busy(200)[0]:
            VD_LOCK.release()
            tg("sendMessage", chat_id=chat_id, text="السيرفر مشغول شوية دلوقتي. جرب بعد دقيقة."); return
    except Exception: pass
    ctx = VD_CTX.get(uid) or {}
    src = None; out = None; stm = None
    try:
        d = time.strftime("%Y-%m-%d")
        c = VD_COUNT.get(uid)
        if not c or c[0] != d: c = [d, 0]
        if c[1] >= VD_DAILY and not is_owner(uid):
            tg("sendMessage", chat_id=chat_id, text="وصلت حد تعديل الفيديو النهارده (%d عمليات). جرب بكرة." % VD_DAILY); return
        c[1] += 1; VD_COUNT[uid] = c
        stm = _mid_of(tg("sendMessage", chat_id=chat_id, text="بشتغل على الفيديو، ممكن ياخد من ثواني لدقائق حسب الطول..."))
        tg("sendChatAction", chat_id=chat_id, action="upload_video")
        src = os.path.join(tempfile.gettempdir(), "vd_" + uuid.uuid4().hex)
        try:
            r = tg("getFile", file_id=ctx["fid"])
            with urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/" + r["result"]["file_path"], timeout=120) as rr, open(src, "wb") as ff:
                shutil.copyfileobj(rr, ff)
        except Exception:
            tg("sendMessage", chat_id=chat_id, text="ما قدرتش أنزل الفيديو، ابعته تاني."); return
        try: info = vd_probe(src)
        except Exception: info = {"dur": 0, "audio": False, "video": False}
        if not info["video"]:
            tg("sendMessage", chat_id=chat_id, text="الملف ده مش فيديو أقدر أقراه."); return
        t0 = time.time()
        try: out, kind, cap = vd_run_op(src, op, info, trim)
        except RuntimeError as e:
            tg("sendMessage", chat_id=chat_id, text=str(e), reply_markup=vd_ops_kb()); return
        except subprocess.TimeoutExpired:
            tg("sendMessage", chat_id=chat_id, text="العملية خدت وقت طويل والسيرفر المجاني وقفها. جرب مقطع أقصر."); return
        except Exception as e:
            print("VD_ERR", repr(e)[:200]); tg("sendMessage", chat_id=chat_id, text="حصلت مشكلة في العملية دي. جرب تاني أو جرب فيديو تاني."); return
        el = time.time() - t0
        sz = os.path.getsize(out)
        print("VD_DONE op=%s dur=%.1f in=%d out=%d secs=%.1f" % (op, info["dur"], os.path.getsize(src), sz, el))
        if sz > 49 * 1024 * 1024:
            tg("sendMessage", chat_id=chat_id, text="النتيجة أكبر من 50 ميجا وتليجرام مش هيسمح أبعتها. جرب تصغير الحجم أو قص."); return
        rs = vd_send_file(chat_id, out, kind, cap, mid)
        if not rs.get("ok"):
            print("VD_SEND_FAIL", str(rs)[:200]); tg("sendMessage", chat_id=chat_id, text="ما قدرتش أبعت النتيجة. جرب تاني."); return
        try: _od = vd_probe(out)["dur"]
        except Exception: _od = 0
        tg("sendMessage", chat_id=chat_id, text="تمام (اتعمل في %d ثانية، مدة النتيجة %.1f ثانية). تحب تعمل حاجة تانية على نفس الفيديو؟" % (round(el), _od), reply_markup=vd_ops_kb())
    finally:
        for p_ in (src, out):
            if p_:
                try: os.remove(p_)
                except Exception: pass
        VD_LOCK.release()
        _trim()
        if stm:
            try: tg("deleteMessage", chat_id=chat_id, message_id=stm)
            except Exception: pass
def vd_cb(chat_id, uid, d, mid):
    ctx = VD_CTX.get(uid)
    if not ctx or time.time() - ctx["at"] > 3600:
        tg("sendMessage", chat_id=chat_id, text="ابعت الفيديو الأول."); return
    op = d[3:]
    if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
    if op == "trim":
        ctx["await"] = "trim"
        tg("sendMessage", chat_id=chat_id, text="ابعت وقت البداية والنهاية، مثلا: 0:10 0:35 (دقايق:ثواني). أو ثواني بس: 10 35.", reply_markup=vd_kb()); return
    threading.Thread(target=vd_job, args=(chat_id, uid, mid, op), daemon=True).start()
def vd_text(chat_id, uid, mid, text):
    ctx = VD_CTX.get(uid)
    if ctx and ctx.get("await") == "trim":
        t = text.replace("-", " ").replace("إلى", " ").replace("الى", " ").replace("،", " ").split()
        try:
            if len(t) != 2: raise ValueError
            s0, e0 = vd_parse_time(t[0]), vd_parse_time(t[1])
            if e0 <= s0 or s0 < 0: raise ValueError
        except Exception:
            tg("sendMessage", chat_id=chat_id, text="مفهمتش الأوقات. اكتبهم كده: 0:10 0:35", reply_markup=vd_kb()); return
        ctx["await"] = None
        threading.Thread(target=vd_job, args=(chat_id, uid, mid, "trim", (s0, e0, t[0], t[1])), daemon=True).start(); return
    tg("sendMessage", chat_id=chat_id, text="ابعت فيديو عشان أعدله. لإنهاء الوضع اضغط الزر.", reply_markup=vd_kb())
def vd_demo(chat_id, uid):
    """owner-only: make a synthetic noisy test video, send it, and register it as the current video"""
    p = os.path.join(tempfile.gettempdir(), "vdemo_" + uuid.uuid4().hex + ".mp4")
    try:
        a = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=426x240:rate=24:duration=20", "-f", "lavfi", "-i", "sine=frequency=440:duration=20", "-f", "lavfi", "-i", "anoisesrc=color=white:amplitude=0.05:duration=20", "-filter_complex", "[1:a][2:a]amix=inputs=2:normalize=0[a]", "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-c:a", "aac", "-b:a", "96k", p]
        pr = subprocess.run(a, capture_output=True, timeout=200)
        if pr.returncode != 0: tg("sendMessage", chat_id=chat_id, text="فشل توليد فيديو التجربة"); return
        rs = vd_send_file(chat_id, p, "video", "فيديو تجربة (20 ثانية، فيه ضوضاء).", 0)
        v = ((rs.get("result") or {}).get("video") or {})
        if not v.get("file_id"): tg("sendMessage", chat_id=chat_id, text="ما قدرتش أبعت فيديو التجربة"); return
        vd_start(uid)
        VD_CTX[uid] = {"fid": v["file_id"], "size": v.get("file_size", 0), "dur": v.get("duration", 20), "at": time.time(), "await": None}
        tg("sendMessage", chat_id=chat_id, text="فيديو التجربة جاهز. اختار عملية:", reply_markup=vd_ops_kb())
    finally:
        try: os.remove(p)
        except Exception: pass

def ffinfo_text():
    import shutil as _sh, tempfile as _tf
    L = []
    def run(a, t=120):
        t0 = time.time()
        p = subprocess.run(a, capture_output=True, timeout=t)
        return p, time.time() - t0
    try:
        L.append("cpus: %s" % os.cpu_count())
        try: L.append("cgroup cpu.max: " + open("/sys/fs/cgroup/cpu.max").read().strip())
        except Exception: pass
        try: L.append("cgroup mem max: " + open("/sys/fs/cgroup/memory.max").read().strip())
        except Exception: pass
        try: L.append("meminfo: " + open("/proc/meminfo").readline().strip())
        except Exception: pass
        d = _sh.disk_usage("/tmp"); L.append("tmp free MB: %d" % (d.free // 1048576))
        p, _t = run(["ffmpeg", "-hide_banner", "-version"]); L.append(p.stdout.decode()[:60].split("\n")[0])
        p, _t = run(["ffmpeg", "-hide_banner", "-filters"]); f = p.stdout.decode()
        L.append("filters: " + ",".join(x for x in ("subtitles", "ass", "drawtext", "loudnorm", "afftdn", "arnndn", "xfade", "vidstabdetect", "scale", "overlay", "amix", "atempo", "setpts", "eq", "unsharp", "hue", "silenceremove") if (" " + x + " ") in f))
        p, _t = run(["ffmpeg", "-hide_banner", "-encoders"]); e = p.stdout.decode()
        L.append("encoders: " + ",".join(x for x in ("libx264", "libx265", "libvpx-vp9", "aac", "libmp3lame", "libopus") if (" " + x + " ") in e))
        td = _tf.mkdtemp(); o = os.path.join(td, "t.mp4")
        for w, h, d_ in ((1280, 720, 5), (854, 480, 5)):
            p, t = run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=%dx%d:rate=30:duration=%d" % (w, h, d_), "-f", "lavfi", "-i", "sine=frequency=440:duration=%d" % d_, "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-c:a", "aac", "-shortest", o], 170)
            L.append("encode %dx%d %ds clip: %.1fs rc=%d size=%dKB" % (w, h, d_, t, p.returncode, (os.path.getsize(o) // 1024) if os.path.exists(o) else -1))
        _sh.rmtree(td, True)
    except Exception as ex:
        L.append("ERR " + str(ex)[:200])
    return "\n".join(L)

pend = {}
plock = threading.Lock()
def _doc_dec(b):
    for enc in ("utf-8", "cp1256", "latin-1"):
        try: return b.decode(enc)
        except Exception: pass
    return b.decode("utf-8", "ignore")

def html_to_text(t):
    from html.parser import HTMLParser
    class _H(HTMLParser):
        def __init__(self): super().__init__(); self.out = []; self.skip = 0
        def handle_starttag(self, tag, attrs):
            if tag in ("script", "style"): self.skip += 1
            elif tag in ("p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article"): self.out.append("\n")
        def handle_endtag(self, tag):
            if tag in ("script", "style") and self.skip: self.skip -= 1
        def handle_data(self, d):
            if not self.skip: self.out.append(d)
    p = _H()
    try: p.feed(t)
    except Exception: pass
    return _re.sub(r"\n{3,}", "\n\n", "".join(p.out)).strip()

def srt_to_text(t):
    out = []
    for ln in t.splitlines():
        s = ln.strip().lstrip("\ufeff")
        if not s or s.isdigit(): continue
        if _re.match(r"\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}\s*-->", s): continue
        out.append(s)
    return "\n".join(out)

def md_to_text(t):
    t = _re.sub(r"```.*?```", " ", t, flags=_re.S)
    t = _re.sub(r"^#{1,6}\s*", "", t, flags=_re.M)
    t = _re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)
    t = _re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = _re.sub(r"^\s*[-*+]\s+", "", t, flags=_re.M)
    t = _re.sub(r"^\s*>\s?", "", t, flags=_re.M)
    return t.replace("**", "").replace("__", "").replace("`", "").strip()

def csv_to_text(t):
    import csv as _csv
    try:
        rows = list(_csv.reader(io.StringIO(t.lstrip("\ufeff"))))
        return "\n".join("، ".join(c.strip() for c in row if c.strip()) for row in rows).strip()
    except Exception:
        return t

def rtf_to_text(t):
    t = _re.sub(r"\{\\(?:fonttbl|colortbl|stylesheet|info|pict|fontemb|filetbl)\b(\{[^{}]*\}|[^{}])*\}", " ", t)
    t = _re.sub(r"\\par[d]?", "\n", t)
    def _uni(mo):
        n = int(mo.group(1))
        if n < 0: n += 65536
        try: return chr(n)
        except Exception: return ""
    t = _re.sub(r"\\u(-?\d+)\??", _uni, t)
    t = _re.sub(r"\\'([0-9a-fA-F]{2})", lambda mo: bytes([int(mo.group(1), 16)]).decode("cp1256", "ignore"), t)
    t = _re.sub(r"[{}]", "", t)
    t = _re.sub(r"\\[a-zA-Z]+-?\d* ?", "", t)
    t = _re.sub(r"\\[^a-zA-Z]", "", t)
    return t.strip()

DOC_EXTS = (".txt", ".md", ".markdown", ".csv", ".srt", ".rtf", ".html", ".htm", ".log", ".text")
def doc_kind(doc):
    name = (doc.get("file_name") or "").lower(); mime = (doc.get("mime_type") or "").lower()
    if mime == "application/pdf" or name.endswith(".pdf"): return "pdf"
    if mime == "text/html" or name.endswith((".html", ".htm")): return "html"
    if mime in ("application/rtf", "text/rtf") or name.endswith(".rtf"): return "rtf"
    if mime == "application/x-subrip" or name.endswith(".srt"): return "srt"
    if mime == "text/csv" or name.endswith(".csv"): return "csv"
    if mime.startswith("text/") or name.endswith(DOC_EXTS): return "text"
    return None

def doc_text(doc, raw):
    kind = doc_kind(doc)
    if kind is None: return None
    if kind == "pdf":
        if _PdfReader is None: return None
        try:
            import unicodedata as _ud
            rd = _PdfReader(io.BytesIO(raw))
            out = []; n = 0
            for pg in rd.pages[:60]:
                out.append(pg.extract_text() or ""); n += len(out[-1])
                if n > MAXTOTAL + 1000: break
            t = "\n".join(out)
            pres = sum(1 for ch in t[:4000] if 0xFB50 <= ord(ch) <= 0xFEFF)
            if pres >= 3: t = _ud.normalize("NFKC", t)
            lines = []
            for ln in t.split("\n"):
                ln = ln.strip()
                if any("\u0600" <= c <= "\u06ff" for c in ln):
                    i = 0
                    while i < len(ln) and ln[i] in ".,\u060c:\u061b\u061f!\u2026-": i += 1
                    if i and ln[i:].strip(): ln = ln[i:].strip() + ln[:i]
                lines.append(ln)
            return "\n".join(lines).strip()
        except Exception:
            return ""
    t = _doc_dec(raw)
    if kind == "html": return html_to_text(t)
    if kind == "rtf": return rtf_to_text(t)
    if kind == "srt": return srt_to_text(t)
    if kind == "csv": return csv_to_text(t)
    name = (doc.get("file_name") or "").lower()
    if name.endswith((".md", ".markdown")): return md_to_text(t)
    return t

def queue_text(chat_id, uid, text, mid):
    # join consecutive messages (Telegram splits long texts at 4096 chars) into one audio
    with plock:
        e = pend.get(uid)
        if e is None:
            e = pend[uid] = {"parts": [], "mid": mid, "chat": chat_id}
        e["parts"].append(text); e["n"] = e.get("n", 0) + 1; n = e["n"]
    def fire():
        time.sleep(3)
        with plock:
            e = pend.get(uid)
            if not e or e["n"] != n: return
            pend.pop(uid, None)
        speak(e["chat"], uid, "\n".join(e["parts"]), e["mid"])
    threading.Thread(target=fire, daemon=True).start()

def on_message(m):
    chat_id = m["chat"]["id"]; uid = m["from"]["id"]; mid = m["message_id"]
    if m["chat"].get("type") != "private": return
    note_active(uid)
    text = m.get("text")
    doc = m.get("document")
    if not text and doc and doc_kind(doc):
        if doc.get("file_size", 0) > 15000000:
            tg("sendMessage", chat_id=chat_id, text="الملف كبير أوي (أكتر من 15 ميجا). ابعت ملف أصغر.", reply_to_message_id=mid); return
        text = "\x00DOC"
    _vo = m.get("voice") or (m.get("audio") if (m.get("audio") or {}).get("duration", 0) else None)
    if not text and _vo:
        if CHANNELS:
            ok = is_member(uid)
            if ok is False: gate_msg(chat_id); return
            if ok is None: tg("sendMessage", chat_id=chat_id, text="البوت تحت الصيانة لحظات، جرب بعد شوية."); return
        if tl_on(uid):
            if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
            tl_handle(chat_id, uid, mid, m=m); return
        if tr_on(uid):
            if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
            tr_handle(chat_id, uid, mid, m=m); return
        if desc_on(uid):
            if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
            desc_handle(chat_id, uid, mid, voice=_vo); return
        if mus_on(uid):
            if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
            mus_handle(chat_id, uid, mid, voice=_vo); return
        if img_on(uid) and not ai_on(uid):
            if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
            img_handle(chat_id, uid, mid, voice=_vo); return
        if not ai_on(uid):
            tg("sendMessage", chat_id=chat_id, text="الرسائل الصوتية بتتستخدم في الدردشة مع جيمناي. افتح قسم الذكاء الاصطناعي من الزر أو ابعت /ai.", reply_markup={"inline_keyboard":[[{"text":"قسم الذكاء الاصطناعي","callback_data":"ai"}]]}); return
        if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
        if not st(uid).get("chosen"):
            tg("sendMessage", chat_id=chat_id, text="الأول اختار اللغة والصوت:", reply_markup=lang_kb()); return
        ai_handle(chat_id, uid, mid, voice=_vo); return
    if not text and tl_on(uid) and tr_media_of(m):
        if CHANNELS:
            ok = is_member(uid)
            if ok is False: gate_msg(chat_id); return
            if ok is None: tg("sendMessage", chat_id=chat_id, text="البوت تحت الصيانة لحظات، جرب بعد شوية."); return
        if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
        tl_handle(chat_id, uid, mid, m=m); return
    if not text and tr_on(uid) and tr_media_of(m):
        if CHANNELS:
            ok = is_member(uid)
            if ok is False: gate_msg(chat_id); return
            if ok is None: tg("sendMessage", chat_id=chat_id, text="البوت تحت الصيانة لحظات، جرب بعد شوية."); return
        if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
        tr_handle(chat_id, uid, mid, m=m); return
    if not text and vd_on(uid) and vd_media_of(m):
        if CHANNELS:
            ok = is_member(uid)
            if ok is False: gate_msg(chat_id); return
            if ok is None: tg("sendMessage", chat_id=chat_id, text="البوت تحت الصيانة لحظات، جرب بعد شوية."); return
        if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
        vd_receive(chat_id, uid, mid, m); return
    if not text and cr_on(uid) and desc_media_of(m):
        if CHANNELS:
            ok = is_member(uid)
            if ok is False: gate_msg(chat_id); return
            if ok is None: tg("sendMessage", chat_id=chat_id, text="البوت تحت الصيانة لحظات، جرب بعد شوية."); return
        if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
        cr_handle(chat_id, uid, mid, m=m); return
    if not text and desc_media_of(m):
        if CHANNELS:
            ok = is_member(uid)
            if ok is False: gate_msg(chat_id); return
            if ok is None: tg("sendMessage", chat_id=chat_id, text="البوت تحت الصيانة لحظات، جرب بعد شوية."); return
        if desc_on(uid):
            if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
            desc_handle(chat_id, uid, mid, m=m); return
        tg("sendMessage", chat_id=chat_id, text="لوصف صورة أو فيديو افتح قسم الذكاء الاصطناعي واضغط «وصف صورة وفيديو»، وبعدها ابعت الملف.", reply_markup={"inline_keyboard":[[{"text":"قسم الذكاء الاصطناعي","callback_data":"ai"}]]}); return
    if not text:
        tg("sendMessage", chat_id=chat_id, text="ابعت نص أو ملف نصي (txt أو md أو csv أو srt أو rtf أو html) أو PDF عشان أحوله لصوت."); return
    if CHANNELS:
        ok = is_member(uid)
        if ok is False or ok is None and False: gate_msg(chat_id); return
        if ok is None:
            tg("sendMessage", chat_id=chat_id, text="البوت تحت الصيانة لحظات، جرب بعد شوية."); return
    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    if cmd == "/start":
        if str(uid) not in state:
            st(uid); save()
            tg("sendMessage", chat_id=chat_id, text=welcome_text(m))
        else:
            tg("sendMessage", chat_id=chat_id, text=HELP)
        tg("sendMessage", chat_id=chat_id, text=LANG_PROMPT, reply_markup=lang_kb())
    elif cmd == "/help":
        tg("sendMessage", chat_id=chat_id, text=TYPES_HELP)
        tg("sendMessage", chat_id=chat_id, text=LANG_PROMPT, reply_markup=lang_kb())
    elif cmd == "/quota": tg("sendMessage", chat_id=chat_id, text=quota_text(uid))
    elif cmd == "/gstatus":
        if is_owner(uid):
            tg("sendMessage", chat_id=chat_id, text="بفحص مفاتيح Gemini...")
            _gt = gstatus_text(uid); _buf = ""
            for _l in _gt.split("\n"):
                if len(_buf) + len(_l) > 3500: tg("sendMessage", chat_id=chat_id, text=_buf); _buf = ""
                _buf += _l + "\n"
            if _buf: tg("sendMessage", chat_id=chat_id, text=_buf)
    elif cmd == "/gproj":
        if is_owner(uid): tg("sendMessage", chat_id=chat_id, text="بقارن مشاريع المفاتيح..."); tg("sendMessage", chat_id=chat_id, text=gproj_text(uid)[:3900])
    elif cmd == "/stats":
        if is_owner(uid): tg("sendMessage", chat_id=chat_id, text=stats_text())
    elif cmd in ("/video", "/vdemo"):
        if cmd == "/vdemo":
            if is_owner(uid): threading.Thread(target=vd_demo, args=(chat_id, uid), daemon=True).start()
        else:
            vd_start(uid); tg("sendMessage", chat_id=chat_id, text=VD_INTRO, reply_markup=vd_kb())
    elif cmd == "/avtest":
        if is_owner(uid):
            _tx = (m.get("text") or "").split(None, 1)
            _tx = _tx[1] if len(_tx) > 1 else "ما هي أفضل ثلاث نصائح لتعلم Python بسرعة؟"
            threading.Thread(target=lambda: _avtest(chat_id, uid, _tx), daemon=True).start()
    elif cmd == "/ffinfo":
        if is_owner(uid):
            tg("sendMessage", chat_id=chat_id, text="بقيس السيرفر...")
            threading.Thread(target=lambda: tg("sendMessage", chat_id=chat_id, text=ffinfo_text()[:3900]), daemon=True).start()
    elif cmd in ("/contact","/support"): tg("sendMessage", chat_id=chat_id, text=CONTACT_TEXT, reply_markup=contact_kb())
    elif cmd in ("/keys","/key","/mykeys"): tg("sendMessage", chat_id=chat_id, text=keys_text(uid), reply_markup=keys_kb(uid))
    elif cmd == "/engine":
        if is_owner(uid):
            _a = (m.get("text") or "").split()[1:]
            if len(_a) == 2 and _a[0] in ("on", "off") and _a[1] in AI_ENGS:
                (AO_OFF.discard if _a[0] == "on" else AO_OFF.add)(_a[1])
                AO_BRK.pop(_a[1], None)
            tg("sendMessage", chat_id=chat_id, text="محركات الدردشة:\n" + "\n".join("%s %s [%s]" % (k, v[0], "مقفول" if k in AO_OFF else "شغال") for k, v in AI_ENGS.items()) + "\nللتحكم: /engine off q3 أو /engine on q3 (مؤقت لحد إعادة التشغيل، وللدايم AO_OFF في الإعدادات).")
    elif cmd in ("/chat","/ask"): tg("sendMessage", chat_id=chat_id, text=AI_ENG_NOTE, reply_markup=ai_eng_kb())
    elif cmd == "/ai": tg("sendMessage", chat_id=chat_id, text=AI_MENU_TEXT, reply_markup=ai_menu_kb())
    elif cmd == "/aivoice": tg("sendMessage", chat_id=chat_id, text="صوت الدردشة الحالي: %s. اختار صوت جيمناي:" % ai_voice(uid), reply_markup=ai_voice_kb())
    elif cmd == "/stop": ai_stop(uid); tg("sendMessage", chat_id=chat_id, text="تمام، قفلت الدردشة. أي نص هبعتهولك دلوقتي هحوله لصوت عادي.")
    elif cmd in ("/cancel","/الغاء"): await_key.pop(uid, None); tg("sendMessage", chat_id=chat_id, text="تمام، لغيت.")
    elif cmd in ("/voice","/language"):
        st(uid)["multi"] = False; save(); tg("sendMessage", chat_id=chat_id, text=LANG_PROMPT, reply_markup=lang_kb())
    elif cmd == "/music":
        cur = st(uid).get("music")
        tg("sendMessage", chat_id=chat_id, text="الموسيقى الخلفية: " + (("شغالة (" + MUSIC[cur][0] + ")") if cur in MUSIC else "مقفولة") + "\nالموسيقى بتتختار حسب النص لوحده: أخبار لموسيقى أخبار، دراما لدراما، رعب لرعب. بتتقص على طول الكلام وبتنزل لما حد يتكلم.\nعايز تثبت مقطوعة معينة؟ اختارها من هنا. أو اكتب اسمها في أول النص (رعب، حماسي، هادي، رومانسي، اخباري، سحري، مغامرة)، والكلمة مش بتتقري.", reply_markup=music_kb())
    elif cmd in ("/effects","/sfx"):
        _et = EFFECTS_TEXT + "\n\nالمؤثرات التلقائية: " + ("شغالة" if st(uid).get("autofx") else "مقفولة") + ". لما تشغلها البوت يقرا النص ويحط المؤثر المناسب لوحده (عصافير، باب، مطر، وغيرهم)."
        _b = ""
        for _l in _et.split("\n"):
            if len(_b) + len(_l) > 3300:
                tg("sendMessage", chat_id=chat_id, text=_b, disable_web_page_preview=True); _b = ""
            _b += _l + "\n"
        if _b: tg("sendMessage", chat_id=chat_id, text=_b, reply_markup=autofx_kb(uid), disable_web_page_preview=True)
    elif cmd == "/credits":
        _b = ""
        for _l in CREDITS_TEXT.split("\n"):
            if len(_b) + len(_l) > 3500: tg("sendMessage", chat_id=chat_id, text=_b, disable_web_page_preview=True); _b = ""
            _b += _l + "\n"
        if _b: tg("sendMessage", chat_id=chat_id, text=_b, disable_web_page_preview=True)
    elif cmd == "/export":
        _hd = "/tmp/tts_hist"
        _fs = sorted(f for f in os.listdir(_hd) if f.endswith((".mp3", ".ogg"))) if os.path.isdir(_hd) else []
        if not _fs:
            tg("sendMessage", chat_id=chat_id, text="مفيش ملف صوت متسجل لسه.")
        else:
            _a = (text.split()[1:2] or [""])[0]
            _n = int(_a) if _a.isdigit() else 1
            _n = max(1, min(_n, len(_fs)))
            _p = os.path.join(_hd, _fs[-_n])
            try:
                _bd = uuid.uuid4().hex
                _body = (f'--{_bd}\r\nContent-Disposition: form-data; name="reqtype"\r\n\r\nfileupload\r\n'
                         f'--{_bd}\r\nContent-Disposition: form-data; name="fileToUpload"; filename="{os.path.basename(_p)}"\r\nContent-Type: audio/mpeg\r\n\r\n').encode() + open(_p, "rb").read() + f"\r\n--{_bd}--\r\n".encode()
                _r = urllib.request.Request("https://catbox.moe/user/api.php", _body, {"Content-Type": f"multipart/form-data; boundary={_bd}", "User-Agent": "Mozilla/5.0"})
                _u = urllib.request.urlopen(_r, timeout=300).read().decode().strip()
                tg("sendMessage", chat_id=chat_id, text="رابط الصوت: " + _u, disable_web_page_preview=True)
            except Exception as _e:
                tg("sendMessage", chat_id=chat_id, text="فشل الرفع: " + str(_e)[:120])
    elif cmd == "/multi":
        a = (text.split()[1:2] or [""])[0].lower()
        if a in ("off","ايقاف","إيقاف","اقفل"):
            st(uid)["multi"] = False; save(); tg("sendMessage", chat_id=chat_id, text="تم إيقاف وضع الحوار.")
        else:
            tg("sendMessage", chat_id=chat_id, text=("الحالة: " + (("شغال على " + ENG_NAMES.get(st(uid).get("mengine","auto"),"")) if st(uid).get("multi") else "مقفول") + "\n\n" + MULTI_HELP + "\n\nاختار المحرك اللي تحب أصوات الشخصيات تيجي منه:"), reply_markup=multi_kb(uid))
    elif cmd == "/cast":
        mm = _re.match(r"/cast\S*\s+(.+?)\s*=\s*(\S+)", text)
        if _re.match(r"/cast\S*\s+(مسح|reset)", text):
            st(uid)["mvoice"] = {}; st(uid)["cast"] = {}; save(); tg("sendMessage", chat_id=chat_id, text="تم مسح الأصوات المحفوظة للشخصيات. المرة الجاية هتختار من جديد.")
        elif mm:
            g = "f" if mm.group(2) in ("بنت","girl","f","انثى","أنثى") else "m"
            st(uid).setdefault("cast", {})[mm.group(1).strip().lower()] = g; save()
            tg("sendMessage", chat_id=chat_id, text=f"تمام، {mm.group(1)} بقى {'بنت' if g=='f' else 'ولد'}.")
        else: tg("sendMessage", chat_id=chat_id, text="اكتب كده: /cast سارة=بنت أو /cast أحمد=ولد")
    elif cmd == "/style": tg("sendMessage", chat_id=chat_id, text="اختار طريقة الإلقاء:", reply_markup=style_kb())
    elif cmd: tg("sendMessage", chat_id=chat_id, text=HELP)
    else:
        eng = await_key.get(uid)
        if eng:
            toks = [t for t in _re.split(r"[\s,;،]+", text.strip()) if t]
            tg("deleteMessage", chat_id=chat_id, message_id=mid)
            nm = 'Gemini' if eng=='g' else 'Groq' if eng=='q' else 'ElevenLabs'
            saved = []; dups = []; bad = []; full = False
            for k in toks[:10]:
                if len(k) < 15: bad.append(("؟", "مش شكل مفتاح")); continue
                if not check_key(eng, k): bad.append((mask(k), "رفضه المزود")); continue
                r = add_ukey(uid, eng, k)
                if r == "ok":
                    saved.append(mask(k))
                    if eng == "g":
                        _t = _gtest(k, MODELS[0])
                        if "429" in _t: saved[-1] += " (صالح بس كوتا الصوت اليومية بتاعته خلصت، هيشتغل لما تتجدد)"
                elif r == "dup": dups.append(mask(k))
                else: full = True; break
            n = len(ukey(uid, eng))
            lines = []
            if saved: lines.append("اتحفظ %d: %s" % (len(saved), "، ".join(saved)))
            if dups: lines.append("متسجل قبل كده %d: %s" % (len(dups), "، ".join(dups)))
            if bad: lines.append("مش شغال %d: %s" % (len(bad), "، ".join(m + " (" + w + ")" for m, w in bad)))
            if not toks: lines.append("ما لقيتش مفتاح في الرسالة.")
            lines.append("عندك دلوقتي %d من %d لـ %s." % (n, MAXKEYS, nm))
            if n >= MAXKEYS or full:
                await_key.pop(uid, None); lines.append("وصلت للحد الأقصى، قفلت وضع إضافة المفاتيح.")
                tg("sendMessage", chat_id=chat_id, text="\n".join(lines))
            else:
                lines.append("ابعت المفتاح اللي بعده (أو كذا مفتاح في رسالة واحدة)، أو اضغط تم.")
                tg("sendMessage", chat_id=chat_id, text="\n".join(lines), reply_markup={"inline_keyboard": [[{"text": "تم", "callback_data": "kd"}]]})
            return
        if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
        if not st(uid).get("chosen"):
            tg("sendMessage", chat_id=chat_id, text="الأول اختار اللغة والصوت:", reply_markup=lang_kb()); return
        if text != "\x00DOC" and cr_on(uid):
            cr_handle(chat_id, uid, mid, text=text); return
        if text != "\x00DOC" and vd_on(uid):
            vd_text(chat_id, uid, mid, text); return
        if text != "\x00DOC" and tl_on(uid):
            tl_handle(chat_id, uid, mid, text=text); return
        if text != "\x00DOC" and tr_on(uid):
            tg("sendMessage", chat_id=chat_id, text="ابعت رسالة صوتية أو ملف صوت أو فيديو وأنا هفرغه لنص. لإنهاء الوضع اضغط الزر تحت أو ابعت /stop.", reply_to_message_id=mid, reply_markup=tr_kb()); return
        if text != "\x00DOC" and desc_on(uid):
            desc_handle(chat_id, uid, mid, text=text); return
        if text != "\x00DOC" and mus_on(uid):
            mus_handle(chat_id, uid, mid, text=text); return
        if text != "\x00DOC" and img_on(uid) and not ai_on(uid):
            img_handle(chat_id, uid, mid, text=text); return
        if text != "\x00DOC" and ai_on(uid):
            ai_handle(chat_id, uid, mid, text=text); return
        if text == "\x00DOC":
            try:
                r = tg("getFile", file_id=doc["file_id"])
                raw = urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/"+r["result"]["file_path"], timeout=60).read()
            except Exception:
                tg("sendMessage", chat_id=chat_id, text="ما قدرتش أنزل الملف من تليجرام. جرب تاني.", reply_to_message_id=mid); return
            text = doc_text(doc, raw)
            if text is None:
                tg("sendMessage", chat_id=chat_id, text="النوع ده من الملفات مش مدعوم. ابعت ملف نصي (txt أو md أو csv أو srt أو rtf أو html) أو PDF.", reply_to_message_id=mid); return
            if not text.strip():
                tg("sendMessage", chat_id=chat_id, text="ما لقيتش نص في الملف ده. لو الملف PDF متصور (صورة)، النص مش بيتقري.", reply_to_message_id=mid); return
            queue_text(chat_id, uid, text, mid); return
        queue_text(chat_id, uid, text, mid)

def on_cb(q):
    uid = q["from"]["id"]; chat_id = q["message"]["chat"]["id"]; d = q.get("data","")
    note_active(uid)
    if d == "chk":
        ok = is_member(uid)
        if ok: tg("answerCallbackQuery", callback_query_id=q["id"], text="تم التحقق"); tg("sendMessage", chat_id=chat_id, text=HELP); tg("sendMessage", chat_id=chat_id, text=LANG_PROMPT, reply_markup=lang_kb())
        else: tg("answerCallbackQuery", callback_query_id=q["id"], text="لسه ما اشتركتش", show_alert=True)
        return
    if CHANNELS and not is_member(uid):
        tg("answerCallbackQuery", callback_query_id=q["id"], text="اشترك في القناة الأول", show_alert=True); return
    tg("answerCallbackQuery", callback_query_id=q["id"])
    if d == "ai":
        tg("sendMessage", chat_id=chat_id, text=AI_MENU_TEXT, reply_markup=ai_menu_kb()); return
    if d == "aii":
        if not st(uid).get("chosen"):
            tg("sendMessage", chat_id=chat_id, text="الأول اختار اللغة والصوت:", reply_markup=lang_kb()); return
        img_start(uid); tg("sendMessage", chat_id=chat_id, text=IMG_INTRO, reply_markup=img_kb()); return
    if d == "aid":
        if not ukey(uid, "g"):
            tg("sendMessage", chat_id=chat_id, text=AI_NOKEY, reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
        if not st(uid).get("chosen"):
            tg("sendMessage", chat_id=chat_id, text="الأول اختار اللغة والصوت:", reply_markup=lang_kb()); return
        desc_start(uid); tg("sendMessage", chat_id=chat_id, text=DESC_INTRO, reply_markup=desc_kb()); return
    if d == "aicr":
        if not ukey(uid, "g"):
            tg("sendMessage", chat_id=chat_id, text="كتابة الاسم على الشهادة بتحتاج مفتاح Gemini المجاني بتاعك من /keys.", reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
        cr_start(uid); tg("sendMessage", chat_id=chat_id, text=CR_INTRO, reply_markup=cr_kb()); return
    if d == "crn":
        CR_CTX.pop(uid, None)
        if not cr_on(uid): cr_start(uid)
        tg("sendMessage", chat_id=chat_id, text="تمام، ابعت صورة الشهادة الجديدة.", reply_markup=cr_kb()); return
    if d == "aixc":
        cr_stop(uid); tg("sendMessage", chat_id=chat_id, text="تمام، قفلت كتابة الشهادة. أي نص هبعتهولك دلوقتي هحوله لصوت عادي."); return
    if d == "aitl" or d == "tlc":
        if not ukey(uid, "g"):
            tg("sendMessage", chat_id=chat_id, text="ترجمة الفيديو بتحتاج مفتاح Gemini المجاني بتاعك (وGroq للتفريغ) من /keys.", reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
        if d == "aitl" or not tl_on(uid): tl_start(uid)
        tg("sendMessage", chat_id=chat_id, text=(TL_INTRO if d == "aitl" else "اختار لغة الترجمة:"), reply_markup=tl_lang_kb()); return
    if d.startswith("tlg:"):
        _c = d[4:]
        if not any(c_ == _c for a_, c_, e_ in TL_LANGS): return
        if not tl_on(uid): tl_start(uid)
        st(uid)["aitl_lang"] = _c; save()
        _n = [a_ for a_, c_, e_ in TL_LANGS if c_ == _c][0]
        tg("sendMessage", chat_id=chat_id, text="تمام، هترجم للغة %s. ابعت فيديو أو ملف صوت أو رسالة صوتية أو اكتب نص." % _n, reply_markup=tl_kb()); return
    if d == "aixl":
        tl_stop(uid); tg("sendMessage", chat_id=chat_id, text="تمام، قفلت ترجمة الفيديو. أي نص هبعتهولك دلوقتي هحوله لصوت عادي."); return
    if d.startswith("tsv:"):
        _e = (TL_LAST.get(uid) or {}).get(d[4:])
        if not _e:
            tg("sendMessage", chat_id=chat_id, text="الترجمة دي قديمة ومش فاكراها. ابعت الملف تاني."); return
        if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
        if not ukey(uid, "g"):
            tg("sendMessage", chat_id=chat_id, text=AI_NOKEY, reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
        ai_say(chat_id, uid, q["message"]["message_id"], _e["tr"][:1500]); return
    if d.startswith("tsr:"):
        _e = (TL_LAST.get(uid) or {}).get(d[4:])
        if not _e or not _e.get("srt"):
            tg("sendMessage", chat_id=chat_id, text="ملف الترجمة ده مش متاح. ابعت الملف تاني."); return
        tl_post_doc(chat_id, "translation.srt", _e["srt"].encode("utf-8"), "ملف الترجمة SRT", q["message"]["message_id"]); return
    if d == "avd":
        vd_start(uid); tg("sendMessage", chat_id=chat_id, text=VD_INTRO, reply_markup=vd_kb()); return
    if d == "aixv":
        vd_stop(uid); tg("sendMessage", chat_id=chat_id, text="تمام، قفلت تعديل الفيديو. أي نص هبعتهولك دلوقتي هحوله لصوت عادي."); return
    if d.startswith("vo:"):
        vd_cb(chat_id, uid, d, q["message"]["message_id"]); return
    if d == "aitx":
        if not (ukey(uid, "q") or ukey(uid, "g")):
            tg("sendMessage", chat_id=chat_id, text="تفريغ الكلام بيحتاج مفتاح Groq أو Gemini المجاني بتاعك من /keys.", reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
        tr_start(uid); tg("sendMessage", chat_id=chat_id, text=TR_INTRO, reply_markup=tr_kb()); return
    if d == "aixt":
        tr_stop(uid); tg("sendMessage", chat_id=chat_id, text="تمام، قفلت تفريغ الكلام. أي نص هبعتهولك دلوقتي هحوله لصوت عادي."); return
    if d == "aixd":
        desc_stop(uid); tg("sendMessage", chat_id=chat_id, text="تمام، قفلت وصف الصور والفيديو. أي نص هبعتهولك دلوقتي هحوله لصوت عادي."); return
    if d.startswith("dsv:"):
        _t = (DESC_LAST.get(uid) or {}).get(d[4:])
        if not _t:
            tg("sendMessage", chat_id=chat_id, text="الوصف ده قديم ومش فاكره. ابعت الملف تاني."); return
        if limited(uid): tg("sendMessage", chat_id=chat_id, text="استنى دقيقة وجرب تاني."); return
        if not ukey(uid, "g"):
            tg("sendMessage", chat_id=chat_id, text=AI_NOKEY, reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
        ai_say(chat_id, uid, q["message"]["message_id"], _t[:1500]); return
    if d == "aim":
        if not ukey(uid, "g"):
            tg("sendMessage", chat_id=chat_id, text=AI_NOKEY, reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
        if not st(uid).get("chosen"):
            tg("sendMessage", chat_id=chat_id, text="الأول اختار اللغة والصوت:", reply_markup=lang_kb()); return
        mus_start(uid); tg("sendMessage", chat_id=chat_id, text=MUS_INTRO, reply_markup=mus_kb()); return
    if d == "aixm":
        mus_stop(uid); tg("sendMessage", chat_id=chat_id, text="تمام، قفلت توليد الموسيقى. أي نص هبعتهولك دلوقتي هحوله لصوت عادي."); return
    if d == "aixi":
        img_stop(uid); tg("sendMessage", chat_id=chat_id, text="تمام، قفلت توليد الصور. أي نص هبعتهولك دلوقتي هحوله لصوت عادي."); return
    if d == "aic":
        if not ukey(uid, "g"):
            tg("sendMessage", chat_id=chat_id, text=AI_NOKEY, reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
        if not st(uid).get("chosen"):
            tg("sendMessage", chat_id=chat_id, text="الأول اختار اللغة والصوت:", reply_markup=lang_kb()); return
        st(uid)["aieng"] = "g"; img_stop(uid); ai_start(uid); tg("sendMessage", chat_id=chat_id, text=AI_INTRO, reply_markup=ai_stop_kb()); return
    if d == "aie":
        tg("sendMessage", chat_id=chat_id, text=AI_ENG_NOTE, reply_markup=ai_eng_kb()); return
    if d.startswith("ae:") and d[3:] in AI_ENGS:
        _e = d[3:]
        if _e == "g": st(uid)["aieng"] = "g"; save(); d = "aic"
        else:
            if AI_ENGS[_e][1] == "groq" and not ukey(uid, "q") and not AO_GROQ_SHARED:
                tg("sendMessage", chat_id=chat_id, text="المحرك ده بيشتغل على مفتاح Groq المجاني بتاعك. اضغط مفاتيحي وضيف المفتاح (مجاني من console.groq.com)، وبعدين اختاره تاني.", reply_markup={"inline_keyboard":[[{"text":"مفاتيحي (API keys)","callback_data":"mk"}]]}); return
            if not st(uid).get("chosen"):
                tg("sendMessage", chat_id=chat_id, text="الأول اختار اللغة والصوت:", reply_markup=lang_kb()); return
            st(uid)["aieng"] = _e; img_stop(uid); ai_start(uid)
            tg("sendMessage", chat_id=chat_id, text="دردشة مع " + AI_ENGS[_e][0] + " شغالة. ابعت رسالة مكتوبة أو رسالة صوتية، ولو بعت صوت هرد عليك بصوت.\nلإنهاء الدردشة اضغط الزر تحت أو ابعت /stop.", reply_markup={"inline_keyboard":[[{"text":"إنهاء الدردشة","callback_data":"aix"}]]}); return
    if d == "avm":
        tg("sendMessage", chat_id=chat_id, text="صوت الدردشة الحالي: %s. اختار صوت جيمناي:" % ai_voice(uid), reply_markup=ai_voice_kb()); return
    if d.startswith("av:") and d[3:] in VOICES:
        st(uid)["aivoice"] = d[3:]; save(); tg("sendMessage", chat_id=chat_id, text="تمام، صوت الدردشة بقى %s. صوتك الأساسي في البوت ما اتغيرش." % d[3:]); return
    if d == "aix":
        ai_stop(uid); tg("sendMessage", chat_id=chat_id, text="تمام، قفلت الدردشة. أي نص هبعتهولك دلوقتي هحوله لصوت عادي."); return
    if d == "mk":
        tg("sendMessage", chat_id=chat_id, text=keys_text(uid), reply_markup=keys_kb(uid)); return
    if d == "ct":
        tg("sendMessage", chat_id=chat_id, text=CONTACT_TEXT, reply_markup=contact_kb()); return
    if d == "af:t":
        s = st(uid); s["autofx"] = not s.get("autofx"); save()
        tg("sendMessage", chat_id=chat_id, text=("تمام، المؤثرات التلقائية شغالة. ابعت نص فيه أصوات زي عصافير أو باب أو مطر وهتتحط لوحدها. الموسيقى من /music زي ما هي." if s["autofx"] else "تمام، المؤثرات التلقائية اتقفلت. الوسوم اليدوية زي [باب] لسه شغالة."), reply_markup=autofx_kb(uid))
        return
    if d.startswith("mv:"):
        pk = PICK.get(uid)
        if not pk:
            if time.time() - LAST_RUN.get(uid, 0) < 180: return
            tg("sendMessage", chat_id=chat_id, text="\u0627\u0644\u0637\u0644\u0628 \u062f\u0647 \u062e\u0644\u0635 \u0623\u0648 \u0627\u062a\u0644\u063a\u0649\u060c \u0627\u0628\u0639\u062a \u0627\u0644\u0646\u0635 \u062a\u0627\u0646\u064a."); return
        _x, ci, vi = d.split(":"); ci = int(ci); vi = int(vi)
        if ci < 0 or ci >= len(pk["names"]):
            tg("sendMessage", chat_id=chat_id, text="الاختيار ده مش متطابق، ابعت النص تاني."); return
        n = pk["names"][ci]; eng = pk["eng"]; s = st(uid)
        sv = s.setdefault("mvoice", {}).setdefault(eng, {})
        lst = eng_voice_list(eng)
        if vi >= len(lst): vi = -1
        sv[n.strip().lower()] = "auto" if vi < 0 else lst[vi]
        save()
        miss = [x for x in pk["names"] if x.strip().lower() not in sv]
        msg = "\u062a\u0645\u0627\u0645\u060c \u00ab" + n + "\u00bb: " + ("\u062a\u0644\u0642\u0627\u0626\u064a" if vi < 0 else vlabel(eng, lst[vi]))
        if miss:
            pk["pmid"] = pick_prompt(chat_id, uid, eng, pk["names"], head=msg, edit_mid=pk.get("pmid"))
        else:
            fin = msg + "\n\n\u0643\u0644 \u0627\u0644\u0623\u0635\u0648\u0627\u062a \u0627\u062a\u062d\u062f\u062f\u062a \u0628\u062c\u0647\u0632 \u0627\u0644\u0635\u0648\u062a \u062f\u0644\u0648\u0642\u062a\u064a."
            done = False
            if pk.get("pmid"):
                try: done = bool(tg("editMessageText", chat_id=chat_id, message_id=pk["pmid"], text=fin, reply_markup={"inline_keyboard": []}).get("ok"))
                except Exception: done = False
            if not done: tg("sendMessage", chat_id=chat_id, text=fin)
            PICK.pop(uid, None); LAST_RUN[uid] = time.time()
            threading.Thread(target=run_picked, args=(uid, pk), daemon=True).start()
        return
    if d.startswith("mu:"):
        k = d[3:]; s = st(uid)
        if k == "none": s["music"] = None; save(); tg("sendMessage", chat_id=chat_id, text="تمام، من غير موسيقى.")
        elif k == "auto": s["music"] = "auto"; s["mtrack"] = None; save(); tg("sendMessage", chat_id=chat_id, text="تمام، البوت هيقرا النص ويختار الموسيقى المناسبة لوحده: أخبار لموسيقى أخبار، دراما لدراما، رعب لرعب. وتقدر في أي وقت تكتب اسم المقطوعة في أول النص (مثلا: رعب) وهي بتتطبق ومش بتتقري.")
        elif k in MUSIC:
            s["music"] = k; s["mtrack"] = None; save()
            tg("sendMessage", chat_id=chat_id, text="تمام، الموسيقى: " + MUSIC[k][0] + ". بيتختار مقطع مناسب كل مرة، وبتتحط تحت الصوت وبتتقص على طوله. لإيقافها: /music وبدون موسيقى.")
        return
    if d.startswith("mt:"):
        s = st(uid); v = d[3:]; s["mtrack"] = None if v == "r" else int(v); save()
        tg("sendMessage", chat_id=chat_id, text="تمام، " + ("عشوائي في كل مرة." if v == "r" else "مقطوعة رقم %d ثابتة." % (int(v) + 1)))
        return
    if d.startswith("me:"):
        e = d[3:]; s = st(uid)
        if e == "off": s["multi"] = False; save(); tg("sendMessage", chat_id=chat_id, text="تم إيقاف وضع الحوار."); return
        if e in ENG_NAMES: s["multi"] = True; s["multi_at"] = time.time(); s["mengine"] = e; save(); tg("sendMessage", chat_id=chat_id, text="تمام، وضع الحوار شغال على: " + ENG_NAMES[e] + ".\nابعت النص وكل سطر: اسم الشخصية: الكلام.\nلتغيير جنس شخصية: /cast اسم=بنت")
        return
    if d.startswith("lp:"):
        show(chat_id, LANG_PROMPT, lang_kb(int(d[3:] or 0)), q)
    elif d.startswith("L:"):
        l=d[2:]; s=st(uid); s["lang"]=l; save()
        show(chat_id, f"اختار الصوت للغة {LANGNAMES.get(l,l)}:", voice_kb(l, uid), q)
    elif d.startswith("M:"):
        show(chat_id, "أصوات Microsoft:", edge_kb(d[2:]), q)
    elif d.startswith("G:"):
        show(chat_id, "أصوات Gemini الطبيعية (بتقرا أي لغة):", gem_kb(d[2:]), q)
    elif d in ("kg","kq","kx") and len(ukey(uid, d[1])) >= MAXKEYS:
        tg("sendMessage", chat_id=chat_id, text=f"وصلت للحد الأقصى ({MAXKEYS} مفاتيح) للمحرك ده. امسحهم الأول بزر المسح وضيف من جديد.")
    elif d == "kg":
        await_key[uid] = "g"
        tg("sendMessage", chat_id=chat_id, text="ابعت مفتاح Gemini بتاعك هنا، مفتاح في كل رسالة أو كذا مفتاح في رسالة واحدة (لحد 5). هفضل مستني لحد ما تكمل 5 أو تضغط تم أو تبعت /cancel.\nهتجيبه مجانًا من aistudio.google.com/apikey.\nهشيل رسالتك من الشات بعد الحفظ. لو غيرت رأيك ابعت /cancel.")
    elif d in ("kq","kx"):
        eng = d[1]; await_key[uid] = eng
        tg("sendMessage", chat_id=chat_id, text=("ابعت مفتاح Groq بتاعك هنا، مفتاح في كل رسالة أو كذا مفتاح في رسالة واحدة (لحد 5). هفضل مستني لحد ما تكمل 5 أو تضغط تم أو تبعت /cancel.\nهتجيبه مجانًا من console.groq.com/keys.\nهشيل رسالتك من الشات بعد الحفظ. لو غيرت رأيك ابعت /cancel." if eng == "q" else "ابعت مفتاح ElevenLabs بتاعك هنا، مفتاح في كل رسالة أو كذا مفتاح في رسالة واحدة (لحد 5). هفضل مستني لحد ما تكمل 5 أو تضغط تم أو تبعت /cancel.\nهتجيبه مجانًا من elevenlabs.io (Profile ثم API keys).\nهشيل رسالتك من الشات بعد الحفظ. لو غيرت رأيك ابعت /cancel."))
    elif d == "kd":
        await_key.pop(uid, None); tg("sendMessage", chat_id=chat_id, text="تمام، قفلت إضافة المفاتيح.")
    elif d in ("dg","dq","dx"):
        eng = d[1]; set_ukey(uid, eng, "")
        tg("sendMessage", chat_id=chat_id, text={"g": "تم مسح مفتاح Gemini بتاعك. من غير مفتاح، البوت بيستخدم أصوات ViSCO-Ai وEdge.", "q": "تم مسح مفتاح Groq بتاعك. من غير مفتاح، أصوات Groq مش هتظهر."}.get(eng, "تم مسح مفتاح ElevenLabs بتاعك. من غير مفتاح، أصوات ElevenLabs مش هتظهر."))
    elif d.startswith("Q:") and not (GROQ_KEYS or ukey(uid,"q")) and d[2:] in GROQ_VOICES:
        show(chat_id, "أصوات Groq محتاجة مفتاحك الخاص (مجاني). خد مفتاح من console.groq.com/keys وضيفه من الزرار تحت، وبعدها الأصوات تشتغل عادي.", {"inline_keyboard":[[{"text":"إضافة مفتاح Groq","callback_data":"kq"}],[{"text":"رجوع لأصوات اللغة","callback_data":"L:"+d[2:]}]]}, q)
    elif d.startswith("X:") and not (ELEVEN_KEYS or ukey(uid,"x")):
        show(chat_id, "أصوات ElevenLabs محتاجة مفتاحك الخاص (فيه خطة مجانية). خد مفتاح من elevenlabs.io وضيفه من الزرار تحت، وبعدها الأصوات تشتغل عادي.", {"inline_keyboard":[[{"text":"إضافة مفتاح ElevenLabs","callback_data":"kx"}],[{"text":"رجوع لأصوات اللغة","callback_data":"L:"+d[2:]}]]}, q)
    elif d.startswith("Q:") and (GROQ_KEYS or ukey(uid,"q")) and d[2:] in GROQ_VOICES:
        show(chat_id, ("أصوات Groq بمفتاحك الخاص (من غير رصيد يومي من البوت، ولو المفتاح وقف بحول بصوت Edge):" if ukey(uid,"q") else "أصوات Groq (رصيدها اليومي صغير، ولما يخلص بحول بصوت Edge):"), groq_kb(d[2:]), q)
    elif d.startswith("V:") and VOXA_KEY:
        show(chat_id, "ViSCO-Ai. الأصوات سارة وأدريان لكل اللغات، والباقي عربي، ومصري ويمني. لو الخدمة وقفت بحول بصوت Edge:", vox_kb(d[2:]), q)
    elif d.startswith("I:") and ice_on():
        show(chat_id, ICE_NOTE, ice_kb(d[2:]), q)
    elif d.startswith("R:") and time.time() >= rbrk["until"]:
        show(chat_id, RLY_NOTE, rly_kb(d[2:]), q)
    elif d.startswith("O:"):
        show(chat_id, "Aether Voices، شغالة جوه البوت. الصوت الأول ممكن ياخد وقت زيادة.\n" + OSS_CREDITS + "\nصوت MMS من Meta للاستخدام غير التجاري فقط.", oss_kb(d[2:]), q)
    elif d.startswith("X:") and (ELEVEN_KEYS or ukey(uid,"x")):
        show(chat_id, ("أصوات ElevenLabs بمفتاحك الخاص (من غير رصيد يومي من البوت، ولو المفتاح وقف بحول بصوت Edge):" if ukey(uid,"x") else "أصوات ElevenLabs (رصيدها اليومي صغير جدًا، ولما يخلص بحول بصوت Edge):"), eleven_kb(d[2:]), q)
    elif d == "chv":
        l = cur_lang(uid)
        show(chat_id, f"اختار الصوت للغة {LANGNAMES.get(l,l)}:", voice_kb(l, uid), q)
    elif d.startswith("v:") and ((d[2:4]=="q:" and d[4:].split("-",1)[0] in GROQ_VOICES and d[4:].split("-",1)[-1] in GROQ_VOICES[d[4:].split("-",1)[0]][1]) or (d[2:4]=="x:" and d[4:] in ELEVEN_VOICES) or (d[2:4]=="g:" and d[4:] in VOICES) or (d[2:4]=="v:" and d[4:] in VOXA_VOICES and VOXA_KEY) or (d[2:4]=="o:" and d[4:] in OSS_VOICES) or (d[2:4]=="r:" and d[4:] in RLY_VOICES) or (d[2:4]=="i:" and d[4:] in ICE_V) or (d[2:4]=="e:" and d[4:] in EDGE)):
        s = st(uid); s["voice"] = d[2:]; s["chosen"] = True; s["multi"] = False; s.pop("multi_at", None); save()  # v69: picking one voice = single-voice mode
        show(chat_id, f"تم اختيار الصوت: {disp(d[2:])}\nدلوقتي ابعت النص اللي عايز تحوله لصوت. الاختيار ده هيفضل محفوظ للنصوص الجاية.", after_kb(), q)
    elif d.startswith("s:") and d[2:] in STYLES:
        st(uid)["style"] = d[2:]; save()
        tg("sendMessage", chat_id=chat_id, text=f"تم اختيار طريقة الإلقاء: {STYLES[d[2:]][0]}.")

class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok keys-v1")
    def do_POST(self):
        n = int(self.headers.get("Content-Length",0)); body = self.rfile.read(n)
        if self.path.startswith("/stats"):
            import hashlib, urllib.parse as up
            try:
                q = up.parse_qs(up.urlparse(self.path).query)
                tok = (q.get("tok") or [""])[0]
                if hashlib.sha256(tok.encode()).hexdigest() != "4acaef2d75949589e072e0ec2460580944f15dc4457ed25e5a7efc8b506dce13": raise ValueError("auth")
                uids = [k for k in state.keys() if not k.startswith("__")]
                own = sum(1 for k in uids if (state.get(k) or {}).get("keys"))
                out = json.dumps({"users": len(uids), "active_today": active_today(), "chars_today": usage["g"], "own_keys": own, "gemini_keys": len(GKEYS), "day": usage["day"]}).encode()
                self.send_response(200); self.send_header("Content-Type","application/json"); self.end_headers(); self.wfile.write(out)
            except Exception as e:
                self.send_response(403); self.end_headers(); self.wfile.write(str(e)[:100].encode())
            return
        if self.path == "/synth":
            import hashlib
            try:
                j = json.loads(body)
                if hashlib.sha256(j.get("tok","").encode()).hexdigest() != "4acaef2d75949589e072e0ec2460580944f15dc4457ed25e5a7efc8b506dce13": raise ValueError("auth")
                if j.get("engine") == "q": raw, mime = groq_tts(j["text"], j.get("lang","ar"), j["voice"])
                elif j.get("engine") == "x": raw, mime = eleven_tts(j["text"], j["voice"])
                elif j.get("engine") == "v": raw, mime = voxa_tts(j["text"], j["voice"])
                elif j.get("engine") == "o": raw, mime = oss_tts(j["text"], j["voice"])
                else: raw, mime = gemini_tts(j["text"], j["voice"], j.get("style",""))
                self.send_response(200); self.send_header("X-Mime", mime or ""); self.end_headers(); self.wfile.write(raw)
            except Exception as e:
                self.send_response(500); self.end_headers(); self.wfile.write(str(e)[:200].encode())
            return
        if self.path == "/mem":
            import hashlib as _hl2
            _k2 = self.headers.get("X-Batch-Key", "") or ""
            if not BATCH_KEY_SHA or _hl2.sha256(_k2.encode()).hexdigest() != BATCH_KEY_SHA:
                self.send_response(401); self.end_headers(); self.wfile.write(b'{"error":"unauthorized"}'); return
            _r, _c = _mem_mb(); _tm, _tn = _tmp_mb()
            _o = {"rss_mb": _r, "cgroup_mb": _c, "cap_mb": _mem_cap_mb(), "threads": threading.active_count(),
                  "users": len([k for k in state if not k.startswith("__")]), "fxlog": len(FXLOG),
                  "tmp_mb": _tm, "tmp_files": _tn, "uptime_s": int(time.time() - _BOOT),
                  "batch_chars": busage.get("chars", 0)}
            _d2 = json.dumps(_o).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(_d2))); self.end_headers(); self.wfile.write(_d2); return
        if self.path == "/batch":
            import hashlib as _hl, io as _io, zipfile as _zip, concurrent.futures as _cf
            def _bout(code, data, ctype="application/json", extra=None):
                try:
                    self.send_response(code); self.send_header("Content-Type", ctype)
                    if extra:
                        for _k, _v in extra.items(): self.send_header(_k, _v)
                    self.end_headers(); self.wfile.write(data)
                except Exception: pass
            _key = self.headers.get("X-Batch-Key", "") or ""
            if not BATCH_KEY_SHA or _hl.sha256(_key.encode()).hexdigest() != BATCH_KEY_SHA:
                return _bout(401, b'{"error":"unauthorized"}')
            try: _j = json.loads(body or b"{}")
            except Exception: return _bout(400, b'{"error":"bad json"}')
            _lines = _j.get("lines") or []
            _voice = (_j.get("voice") or "issam").strip()
            if not isinstance(_lines, list) or not _lines: return _bout(400, b'{"error":"lines required"}')
            if len(_lines) > 40: return _bout(400, b'{"error":"max 40 lines per request"}')
            _gemname = None
            _vl = _voice.lower()
            if _vl.startswith("g:"): _gemname = _voice[2:].strip()
            elif _vl in GEM_NAMES: _gemname = GEM_NAMES[_vl]
            if _gemname is not None:
                _gemname = GEM_NAMES.get(_gemname.lower(), _gemname)
            elif _voice not in VOXA_VOICES: return _bout(400, b'{"error":"unknown voice"}')
            _texts = [str(_x).strip() for _x in _lines]
            if any((len(_t) == 0 or len(_t) > 200) for _t in _texts): return _bout(400, b'{"error":"each line must be 1-200 chars"}')
            _total = sum(len(_t) for _t in _texts)
            if _total > 2000: return _bout(400, b'{"error":"max 2000 chars per request"}')
            _day_b()
            if _mem_busy(150)[0]:
                return _bout(503, b'{"error":"busy, retry shortly"}')
            _cap = BATCH_DAILY_GEM if _gemname else BATCH_DAILY
            if busage["chars"] + _total > _cap:
                return _bout(429, json.dumps({"error": "daily batch cap reached", "cap": _cap, "used": busage["chars"]}).encode())
            busage["chars"] += _total
            def _one(_i):
                try:
                    if _gemname:
                        _raw, _mime = gem_tts_exact(_texts[_i], _gemname)
                        _rb = len(_raw)
                        return _i, to_ogg_48k(_raw, _mime), None, _rb, _mime
                    _raw, _mime = voxa_tts(_texts[_i], _voice)
                    return _i, _raw, None, len(_raw), _mime
                except Exception as _e:
                    return _i, None, str(_e)[:120], 0, ""
            _res = [None] * len(_texts)
            with _cf.ThreadPoolExecutor(max_workers=2) as _ex:
                for _i, _raw, _err, _rb, _mm in _ex.map(_one, range(len(_texts))):
                    _res[_i] = (_raw, _err, _rb, _mm)
            _buf = _io.BytesIO()
            _man = {"voice": (_gemname or _voice), "engine": ("gemini" if _gemname else "viscot"), "count": len(_texts), "files": []}
            with _zip.ZipFile(_buf, "w", _zip.ZIP_DEFLATED) as _z:
                for _i, (_raw, _err, _rb, _mm) in enumerate(_res):
                    if _raw:
                        _name = "%03d.ogg" % (_i + 1)
                        _z.writestr(_name, _raw)
                        _man["files"].append({"i": _i + 1, "file": _name, "text": _texts[_i], "bytes": len(_raw), "raw_bytes": _rb, "raw_mime": _mm, "ok": True})
                    else:
                        _man["files"].append({"i": _i + 1, "text": _texts[_i], "ok": False, "error": _err})
                _z.writestr("manifest.json", json.dumps(_man, ensure_ascii=False, indent=1).encode())
            _okn = sum(1 for _r in _res if _r[0])
            return _bout(200, _buf.getvalue(), "application/zip", {"X-Batch-Ok": str(_okn), "X-Batch-Count": str(len(_texts))})
        if self.path == "/batchfast":
            import hashlib as _hlf, io as _iof, zipfile as _zf, concurrent.futures as _cff
            def _fout(code, data, ctype="application/json", extra=None):
                try:
                    self.send_response(code); self.send_header("Content-Type", ctype)
                    if extra:
                        for _k, _v in extra.items(): self.send_header(_k, _v)
                    self.end_headers(); self.wfile.write(data)
                except Exception: pass
            _fk = self.headers.get("X-Batch-Key", "") or ""
            if not BATCH_KEY_SHA or _hlf.sha256(_fk.encode()).hexdigest() != BATCH_KEY_SHA:
                return _fout(401, b'{"error":"unauthorized"}')
            try: _fj = json.loads(body or b"{}")
            except Exception: return _fout(400, b'{"error":"bad json"}')
            _flines = _fj.get("lines") or []
            _fvoice = (_fj.get("voice") or "issam").strip()
            if not isinstance(_flines, list) or not _flines: return _fout(400, b'{"error":"lines required"}')
            if len(_flines) > 40: return _fout(400, b'{"error":"max 40 lines per request"}')
            _fvl = _fvoice.lower()
            if _fvl.startswith("g:") or _fvl in GEM_NAMES: return _fout(400, b'{"error":"batchfast is ViSCO only"}')
            if _fvoice not in VOXA_VOICES: return _fout(400, b'{"error":"unknown voice"}')
            _ft = [str(_x).strip() for _x in _flines]
            if any((len(_t) == 0 or len(_t) > 200) for _t in _ft): return _fout(400, b'{"error":"each line must be 1-200 chars"}')
            _ftot = sum(len(_t) for _t in _ft)
            if _ftot > 2000: return _fout(400, b'{"error":"max 2000 chars per request"}')
            _day_b()
            if _mem_busy(150)[0]: return _fout(503, b'{"error":"busy, retry shortly"}')
            if busage["chars"] + _ftot > BATCH_DAILY:
                return _fout(429, json.dumps({"error": "daily batch cap reached", "cap": BATCH_DAILY, "used": busage["chars"]}).encode())
            busage["chars"] += _ftot
            _t0f = time.time()
            def _fone(_i):
                try:
                    _raw, _mime = voxa_tts(_ft[_i], _fvoice, sem=fsem)
                    return _i, _raw, None, len(_raw), _mime
                except Exception as _e:
                    return _i, None, str(_e)[:120], 0, ""
            _fres = [None] * len(_ft)
            _fworkers = max(1, min(len(_ft), FVOXA_N))
            with _cff.ThreadPoolExecutor(max_workers=_fworkers) as _exf:
                for _i, _raw, _err, _rb, _mm in _exf.map(_fone, range(len(_ft))):
                    _fres[_i] = (_raw, _err, _rb, _mm)
            _fok = sum(1 for _r in _fres if _r[0])
            _fsecs = round(time.time() - _t0f, 2)
            _fman = {"voice": _fvoice, "engine": "viscot", "fast": True, "concurrency": FVOXA_N,
                     "count": len(_ft), "ok": _fok, "failed": len(_ft) - _fok, "seconds": _fsecs, "files": []}
            _fbuf = _iof.BytesIO()
            with _zf.ZipFile(_fbuf, "w", _zf.ZIP_DEFLATED) as _zfh:
                for _i, (_raw, _err, _rb, _mm) in enumerate(_fres):
                    if _raw:
                        _nm = "%03d.ogg" % (_i + 1)
                        _zfh.writestr(_nm, _raw)
                        _fman["files"].append({"i": _i + 1, "file": _nm, "text": _ft[_i], "bytes": len(_raw), "raw_bytes": _rb, "raw_mime": _mm, "ok": True})
                    else:
                        _fman["files"].append({"i": _i + 1, "text": _ft[_i], "ok": False, "error": _err})
                _zfh.writestr("manifest.json", json.dumps(_fman, ensure_ascii=False, indent=1).encode())
            return _fout(200, _fbuf.getvalue(), "application/zip", {"X-Batch-Ok": str(_fok), "X-Batch-Count": str(len(_ft)), "X-Batch-Fast": str(FVOXA_N), "X-Batch-Seconds": "%.2f" % _fsecs})
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
        if self.path != "/"+SECRET: return
        try: clean_tick()
        except Exception: pass
        try: u = json.loads(body)
        except Exception: return
        def run():
            try:
                if "message" in u: on_message(u["message"])
                elif "callback_query" in u: on_cb(u["callback_query"])
            except Exception: pass
        threading.Thread(target=run, daemon=True).start()

if __name__ == "__main__":
    load_edge()
    clean_load(); threading.Thread(target=clean_loop, daemon=True).start(); threading.Thread(target=memwatch, daemon=True).start(); threading.Thread(target=tmp_loop, daemon=True).start()
    pub = os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL")
    if pub: tg("setWebhook", url=pub.rstrip("/")+"/"+SECRET, allowed_updates=["message","callback_query"], drop_pending_updates=False)
    try:
        _NAME = "Technology Future | Text to Speech & AI"
        _SHORT = "حوّل النص لصوت طبيعي بأصوات Gemini وElevenLabs وGroq وMicrosoft Edge وغيرها، مع قسم الذكاء الاصطناعي."
        _DESC = "بوت تحويل النص إلى كلام بأكتر من محرك صوت: Gemini وElevenLabs وGroq وMicrosoft Edge وViSCO-Ai وAether Voices، بلغات ولهجات كثيرة، مع اختيار طريقة الإلقاء وموسيقى ومؤثرات صوتية. وفي قسم الذكاء الاصطناعي: دردشة نصية وصوتية مع Gemini، توليد صور، توليد موسيقى بـ Lyria، وصف الصور والفيديو، تفريغ الكلام إلى نص، ترجمة الفيديو مع ملف SRT، وكتابة اسم على شهادة. والنتيجة بصيغة MP3."
        for _lc in (None, "ar"):
            _kw = {} if _lc is None else {"language_code": _lc}
            if (tg("getMyName", **_kw).get("result") or {}).get("name") != _NAME: print("SETNAME", lc_ := _lc, tg("setMyName", name=_NAME, **_kw))
            if (tg("getMyShortDescription", **_kw).get("result") or {}).get("short_description") != _SHORT: tg("setMyShortDescription", short_description=_SHORT, **_kw)
            if (tg("getMyDescription", **_kw).get("result") or {}).get("description") != _DESC: tg("setMyDescription", description=_DESC, **_kw)
    except Exception as _e: print("NAME_ERR", str(_e)[:150])
    try:
        CMDS = [
            {"command":"start","description":"ابدأ من هنا: حوّل النص لصوت"},
            {"command":"voice","description":"اختيار اللغة والصوت"},
            {"command":"style","description":"اختيار طريقة الإلقاء"},
            {"command":"multi","description":"وضع الحوار: كل شخصية بصوت (اختياري)"},
            {"command":"music","description":"موسيقى خلفية تحت الصوت (اختياري)"},
            {"command":"effects","description":"مؤثرات صوتية بالوسوم مثل [باب]"},
            {"command":"ai","description":"قسم الذكاء الاصطناعي"},
            {"command":"keys","description":"مفاتيحي: أضف مفتاحك الخاص (اختياري)"},
            {"command":"contact","description":"تواصل معنا"},
            {"command":"quota","description":"رصيدي المتبقي النهارده"},
            {"command":"help","description":"المساعدة وطريقة الاستخدام"},
        ]
        tg("setMyCommands", commands=CMDS)
        tg("setMyCommands", commands=CMDS, language_code="ar")
    except Exception: pass
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT","10000"))), H).serve_forever()
