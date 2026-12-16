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
_EMB_BRAND = {
 'sring_asteroid.ogg': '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',
 'sring_polaris.ogg': 'T2dnUwACAAAAAAAAAACK3lUEAAAAABJtPcwBHgF2b3JiaXMAAAAAAcBdAAAAAAAABYoAAAAAAACpAU9nZ1MAAAAAAAAAAAAAit5VBAEAAAC1HbEeDrL////////////////FA3ZvcmJpcw0AAABMYXZmNjIuMTIuMTAzBwAAAB8AAABlbmNvZGVyPUxhdmM2Mi4yOC4xMDMgbGlidm9yYmlzEQAAAEFORFJPSURfTE9PUD10cnVlDQAAAFRJVExFPVBvbGFyaXMOAAAAQVJUSVNUPVNhbXN1bmcNAAAAQUxCVU09U2Ftc3VuZxMAAABERVNDUklQVElPTj1TYW1zdW5nDgAAAEdFTlJFPVJpbmd0b25lAQV2b3JiaXMiQkNWAQBAAAAYQhAqBa1jjjrIFSGMGaKgQsopxx1C0CGjJEOIOsY1xxhjR7lkikLJgdCQVQAAQAAApBxXUHJJLeecc6MYV8xx6CDnnHPlIGfMcQkl55xzjjnnknKOMeecc6MYVw5yKS3nnHOBFEeKcacY55xzpBxHinGoGOecc20xt5JyzjnnnHPmIIdScq4155xzpBhnDnILJeecc8YgZ8xx6yDnnHOMNbfUcs4555xzzjnnnHPOOeecc4wx55xzzjnnnHNuMecWc64555xzzjnnHHPOOeeccyA0ZBUAkAAAoKEoiuIoDhAasgoAyAAAEEBxFEeRFEuxHMvRJA0IDVkFAAABAAgAAKBIhqRIiqVYjmZpniZ6oiiaoiqrsmnKsizLsuu6LhAasgoASAAAUFEUxXAUBwgNWQUAZAAACGAoiqM4juRYkqVZngeEhqwCAIAAAAQAAFAMR7EUTfEkz/I8z/M8z/M8z/M8z/M8z/M8z/M8DQgNWQUAIAAAAIIoZBgDQkNWAQBAAAAIIRoZQ51SElwKFkIcEUMdQs5DqaWD4CmFJWPSU6xBCCF87z333nvvgdCQVQAAEAAAYRQ4iIHHJAghhGIUJ0RxpiAIIYTlJFjKeegkCN2DEEK4nHvLuffeeyA0ZBUAAAgAwCCEEEIIIYQQQggppJRSSCmmmGKKKcccc8wxxyCDDDLooJNOOsmkkk46yiSjjlJrKbUUU0yx5RZjrbXWnHOvQSljjDHGGGOMMcYYY4wxxhgjCA1ZBQCAAAAQBhlkkEEIIYQUUkgppphyzDHHHANCQ1YBAIAAAAIAAAAcRVIkR3IkR5IkyZIsSZM8y7M8y7M8TdRETRVV1VVt1/ZtX/Zt39Vl3/Zl29VlXZZl3bVtXdZdXdd1Xdd1Xdd1Xdd1Xdd1XdeB0JBVAIAEAICO5DiO5DiO5EiOpEgKEBqyCgCQAQAQAICjOIrjSI7kWI4lWZImaZZneZaneZqoiR4QGrIKAAAEABAAAAAAAICiKIqjOI4kWZamaZ6neqIomqqqiqapqqpqmqZpmqZpmqZpmqZpmqZpmqZpmqZpmqZpmqZpmqZpmqZpAqEhqwAACQAAHcdxHEdxHMdxJEeSJCA0ZBUAIAMAIAAAQ1EcRXIsx5I0S7M8y9NEz/RcUTZ1U1dtIDRkFQAACAAgAAAAAAAAx3M8x3M8yZM8y3M8x5M8SdM0TdM0TdM0TdM0TdM0TdM0TdM0TdM0TdM0TdM0TdM0TdM0TdM0TdM0TQNCQ1YCAGQAABCTkEpOsVdGKcYktF4qpBST1HuomGJMOu2pQgYpB7mHSiGloNPeMqWQUgx7p5hCyBjqoYOQMYWw19pzz733HggNWREARAEAAMYgxhBjyDEmJYMSMcckZFIi55yUTkompaRWWsykhJhKi5FzTkonJZNSWgupZZJKayWmAgAAAhwAAAIshEJDVgQAUQAAiDFIKaQUUkoxp5hDSinHlGNIKeWcck45x5h0ECrnGHQOSqSUco45p5xzEjIHlXMOQiadAACAAAcAgAALodCQFQFAnAAAgJBzijEIEWMQQgkphVBSqpyT0kFJqYOSUkmpxZJSjJVzUjoJKXUSUiopxVhSii2kVGNpLdfSUo0txpxbjL2GlGItqdVaWqu5xVhzizX3yDlKnZTWOimtpdZqTa3V2klpLaTWYmktxtZizSnGnDMprYWWYiupxdhiyzW1mHNpLdcUY88pxp5rrLnHnIMwrdWcWss5xZh7zLHnmHMPknOUOimtdVJaS63VmlqrNZPSWmmtxpBaiy3GnFuLMWdSWiypxVhaijHFmHOLLdfQWq4pxpxTiznHWoOSsfZeWqs5xZh7iq3nmHMwNseeO0q5ltZ6Lq31XnMuQtbci2gt59RqDyrGnnPOwdjcgxCt5Zxq7D3F2HvuORjbc/Ct1uBbzUXInIPQufimezBG1dqDzLUImXMQOugidPDJeJRqLq3lXFrrPdYafM05CNFa7inG3lOLvdeem7C9ByFayz3F2IOKMfiaczA652JUrcHHnIOQtRahey9K5yCUqrUHmWtQMtcidPDF6KCLLwAAYMABACDAhDJQaMiKACBOAIBByDmlGIRKKQihhJRCKClVjEnImIOSMSellFJaCCW1ijEImWNSMsekhBJaKiW0EkppqZTSWiiltZZajCm1FkMpqYVSWiultJZaqjG1VmPEmJTMOSmZY1JKKa2VUlqrHJOSMSipg5BKKSnFUlKLlXNSMuiodBBKKqnEVFJpraTSUimlxZJSbCnFVFuLtYZSWiypxFZSajG1VFuLMdeIMSkZc1Iy56SUUlIrpbSWOSelg45K5qCkklJrpaQUM+akdA5KyiCjUlKKLaUSUyiltZJSbKWk1lqMtabUWi0ltVZSarGUEluLMdcWS02dlNZKKjGGUlprMeaaWosxlBJbKSnGkkpsrcWaW2w5hlJaLKnEVkpqsdWWY2ux5tRSjSm1mltsucaUU4+19pxaqzW1VGNrseZYW2+11pw7Ka2FUlorJcWYWouxxVhzKCW2klJspaQYW2y5thZjD6G0WEpqsaQSY2sx5hhbjqm1WltsuabUYq219hxbbj2lFmuLsebSUo01195jTTkVAAAw4AAAEGBCGSg0ZCUAEAUAABjDGGMQGqWcc05Kg5RzzknJnIMQQkqZcxBCSClzTkJKLWXOQUiptVBKSq3FFkpJqbUWCwAAKHAAAAiwQVNicYBCQ1YCAFEAAIgxSjEGoTFGKecgNMYoxRiESinGnJNQKcWYc1Ayx5yDUErmnHMQSgkhlFJKSiGEUkpJqQAAgAIHAIAAGzQlFgcoNGRFABAFAAAYY5wzziEKnaXOUiSpo9ZRayilGkuMncZWe+u50xp7bbk3lEqNqdaOa8u51d5pTT23HAsAADtwAAA7sBAKDVkJAOQBABDGKMWYc84ZhRhzzjnnDFKMOeecc4ox55yDEELFmHPOQQghc845CKGEkjnnHIQQSuicg1BKKaV0zkEIoZRSOucghFJKKZ1zEEoppZQCAIAKHAAAAmwU2ZxgJKjQkJUAQB4AAGAMQs5Jaa1hzDkILdXYMMYclJRii5yDkFKLuUbMQUgpxqA7KCm1GGzwnYSUWos5B5NSizXn3oNIqbWag8491VZzz733nGKsNefecy8AAHfBAQDswEaRzQlGggoNWQkA5AEAEAgpxZhzzhmlGHPMOeeMUowx5pxzijHGnHPOQcUYY845ByFjzDnnIISQMeaccxBC6JxzDkIIIXTOOQchhBA656CDEEIInXMQQgghhAIAgAocAAACbBTZnGAkqNCQlQBAOAAAACGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBC6JxzzjnnnHPOOeecc84555xzzjknAMi3wgHA/8HGGVaSzgpHgwsNWQkAhAMAAApBKKViEEopJZJOOimdk1BKKZGDUkrppJRSSgmllFJKCKWUUkoIHZRSQimllFJKKaWUUkoppZRSOimllFJKKaWUyjkppZNSSimlRM5JKSGUUkoppYRSSimllFJKKaWUUkoppZRSSimlhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEAgC4GxwAIBJsnGEl6axwNLjQkJUAQEgAAKAUc45KCCmUkFKomKKOQikppFJKChFjzknqHIVQUiipg8o5CKWklEIqIXXOQQclhZBSCSGVjjroKJRQUiollNI5KKWEFEpKKZWQQkipdJRSKCWVlEIqIZVSSkgllRBKCp2kVEoKqaRUUgiddJBCJyWkkkoKqZOUUiolpZRKSiV0UkIqKaUQQkqplBBKSCmlTlJJqaQUQighhZRSSiWlkkpKIZVUQgmlpJRSKKGkVFJKKaWSUikAAODAAQAgwAg6yaiyCBtNuPAAFBqyEgAgAwBAlHTWaadJIggxRZknDSnGILWkLMMQU5KJ8RRjjDkoRkMOMeSUGBdKCKGDYjwmlUPKUFG5t9Q5BcUWY3zvsRcBAAAIAgAEhAQAGCAomAEABgcIIwcCHQEEDm0AgIEImQkMCqHBQSYAPEBESAUAiQmK0oUuCCGCdBFk8cCFEzeeuOGEDm0QAAAAAAAQAPABAJBQABER0cxVWFxgZGhscHR4fICEBAAAAAAACAB8AAAkIkBERDRzFRYXGBkaGxwdHh8gIQEAAAAAAAAAAEBAQAAAAAAAIAAAAEBAT2dnUwAAgF0AAAAAAACK3lUEAgAAAPWQ8P80Mk5HQk1KQj45SE5ISDtOMj03TEJCREI9RkZFSE1MPitAOjg6OkI+RkM+SFJGNzc5NTlCOvyee5/QswMgIlLNYpUYWh40h++nw/rx9Zc+ELiIK8/LiBQXwvzRFvf1Xf0Odq3wEhoA/CL8HoOa0gcLpAPNnKzRAqAQJHK1xyOWiIV4pu7rk5REmioOYEidYm6z6z4/MuBIxHms+KErnxaR8bf0G+oPv+GWK9eGIsBzHeh+GgAALLOc7+2yD+zyADgqC2OtkcuT+nTiZIu9XJ4QKgioVsDZ0PjQ0Z4yAoDkfxFWi7NC+E3a4iOkjgvxy7HLGwDgdwQA48B7AgBEt3pytwt/8BtUBNDCDgAgFUG63sldk+wuSOpaUQAABmOpAgAA4G9hINob4wuYe8DbK7GAT2C8YLQAYPDhcdEWTgOaaltVdcQTiOpRWTcArw0IBDkUSAdpI1MAYa7LphbsAkDlldcwANuNAABxbehEAOBrAXhqPPouFlQNEgfgqy3gRjiPBfA7IwfIvAAkAJ4K22bNmN7ao/eo3r4B2AJIBDkMyCZvBAUAIM+XKwAAcY0AcLVeAIAa7RgoAIAfAHxPOZME1wOwg62ETodfASrinIDfiQDiCggAXuo6IK1YvCnRe570DcDtAoJDZmayRgAAAPsxWQAASKcC8D0F4H3FBA4A4AU4f8CnE6kaTvgLMIwAbDWGIuAkAsgHHoo6INWY3mTs1riMNwBTAckhByBNue8DAAAruZMAAPF2AeB7LQAArxQA8Bdcd6YT3gEIfkMBbB/8JWImTgC+OTqAopoH4rQ86RuA7QAMkow0JfwAAAC5e1ACAHBnAXCVVoByoQYwFM5ziiZMAPR/8Id34D0C8ABeOTqEUjeP8uitoRbcAGwBFNIIA9IpvxMAZCQdJ/CNAjilHpzQABAoAFCvi1Y1ACBgZ8C3BAGuAsCvCYAt+D1PgNeBAAAHOgAeKTpMfGpzxhbem9bCB7sFCkw+5fsEgKtCbyRkAAf8aQigHtIN+n9cTgIqf2cVoFjA7zbBnr+OFLHADwVAzP4ONODttrCb9Vcb4z0COgA+CdpCPlq7Q0le7KjSNwAqAJKMT9P3KUAKgPclKgAAazsAeNwDwNtNgATwngB86s7dWAmXB0AM+wYLADsiQcsd67WJz3kABwA+CVrF/lF75EweQP6DLcEgyAE0zEZQgAoUmBYAAPWpAPi+QwAAtps/BgDowAG8gmATxjC08kf4AED+KAK8/4SjMgEVAOgIiAI+GZpgj6oeP+NtKHEDoAAgyDBNXwAAAJ/VCgAArw4AWQD6OEmAfwWaBX4nAPsbDgCyLgP/0iODFwA8ALbYWQ22RyckL8KD3YNBkIOCdHJJAAAM5HKj4IAPPgDA9jkBgGCwx/o3ZIBPBkRH+aR4OQlw/pQAOfWPQAN8TMStNwZg/50DkOoBxLESAPSinDn2gw++EhKARCp8AqK+GAgMTNIMBgAA+osyAIPNFRnsm0PGNCvxnTsB6DkA4HiSDLXEiafsiwPoZFoEI7kVvv2/LyYcEz2Yl1vN7GF0+08cC7Go1Earvzqwq6MGoGMGsnuBv0MCX34SDBKcFEQ/nIW7m6I9JMBUAEqAT33iYU1bYvLfBG1KtQDse+OXiIwDMFwSgLQCtQUjcQCqAfRjACgCgBJaqlspj+U+LitEpsFp9oNWANbgG5EOMzgBQGVn+JM2Kk8vslfABIDpCAAAUG/rIsA0OVkB2P87KQHYGXxFFfCaAADaEABeFQA0G+gAXmqbmOO023xalHOqfUCxAYF08GwSAAD45QfAKQAAZCrwy4owBhwnMCsFflIA5t9ZBDAUjAzAoAC0EQA/AQCAHwALHipbccfxW90Z5bKe8R9sUIA1kIhJmk0AQIFvr1fwXwW8AKjT9QAAAMNTABIvWIB+FScADgC877kADJoC8BMAAHgl3tmaqKO6pHfGFp76bwBUKMAGFOIAkNJBAIAATEeCPRoAiQDwlgwAAHB8AAD4GEQAAKgMQQcaAH/sCqD4gBIAAGgrwAK+iZqIo/ut74xO3LEO2GQNNCEmFycAcICrUcABAIDBbQLvKmALwKgjcCoJLED/HFsATAD8F4BRAZYZAE4NAGQBvgB+SVoRR+Am7hZHZT1VDhjWQMLk6gDAwWXPRA+CAAAAaESVrACA0cqwCmD/TgBIAFQnYCTAjkwAzugAACABnmnaMkfiJa4Sk7JuzQebDJBroAFRACB4B1CSM8ocCoCPBkADANfrFAAA6udfABwAAPBUvC9eAuzQC2wA8GJjAPyMAACAAH4pWmFHxSnuHRukJR8MA+QaGMTGgbQLAASAMCGAumwCCADuBgAAQHA7ABD85gwAgDeGAliHAP85O+DrKgCAtNUCAHgBABI+SVoJR6DUR4ut4ouuGwAFALkGCpHmIACABLgOEpAPtgAKAMEkBQAAuBAADILTWOCfwwW2EAC6QgVAT2BUGJjXmQISQAHeGFrp9kPLnBJHLS63HrQCcACIGRIFKAA/XRHgmAxQAKjbKwAAIKd2ADASNTiQwPDwdZ8JIADS+XTIgCGu8HF+AwpgBuhgSAC++FlxB/E2n3d0spJ8sHsAOYg5fIICUIAv36bAdw8QAYAuEwB+oQI4n2pb+KMDffk1XqUBO48FYv1+GP8AgL1uYGg1lp9sJEDDa8DTAZb4mar9cBHPjEPU6gdbCyA3oNNMfVEAUJrliQuHuk8SAAEg2ykAAHA/YivAvwRPebzHxQHD7wwAhgDAtTFH4AWQexxwdcsOB2gPAHQsqZL0n56jZ8+4mL4ZBDAsorH/8mIQ5LPhf18mqOc7Ll4LAAGlA6kqTuY89bTbR+MA9MOfHwfgfuPsV8CGAFSverpntqfnFJGKEKiglm2WEiIu7y1BFicJn79IAHu1wo4AwNYIHyNwFAC6CvO6fv2KkpFUt/v88aAVgLwK0JgEBQAAfv+TBR92ZSAAj+8HMwAAYqcAAAxzgDYihpOwlQAYAQAA+BOAAwcAfsrKvDq/+qvsAa7ZX18eLICUGz2jAQAA+PhSA2zNAAvAb9YpACMARgyA9wJCiT4AaIBKAPgJwBMAAF6q6qHO5eJPRkH298YHWwuQcqMhNAAAQLWeK9B3KxAALIYqANeCOcoAwOMEUgk1gDcCQE+wTwMAHqrqieb14i+m4mvhDcAWWPCkvQsNAADAmxcBZDsFALj+4AIwGgBeAQA8HUAB3SUsAA38XwDgCvgJAN5Z6olivvgbcRD/ix7sFkCYjSz4AADAjSsBajIAAMZS0AAAz0UAvgsAwPsAM8HYYLSDVRUAPPiKRAC+aapd1q9+pmJjg/r/BmAqAMMI0DOoDwAAuLuVwMAKUA6LvV+qFQCAn5YCAATgeDRSTLDHHJ+ebfsOqAq8CjSMDAD+qarSInz76djdGn1C9mBrAdKMTKkPAABK/1XgMVCgAfjUNwAAZQD6qSKAr8gAXuq7nG89UBH4ihEAKPgNAF45KoyP/rKQ7wmob218A7AFwDFHyn0KAABovFdMkOAAI4D/mTAHAPTaZwD8WQEAlCMA+BhZ+rH23oEDAN7/EoChEzCz4QB+SSpCrF/eSveF409mBzcAUwBgAcgm0QAAAGDnbwI3BbgJcK6rDACA+pMBAADDFzD8koBXg5ZdTP44QA0Av8IfADACHvmpVawvnhC6h/jx7ebB7gGYPCUaAAAANLcpyJUALAP1dT02AOA8KgAeFwE8gKFYwriOfkdwAKC/YQ8AqAbe6JkY7+nqV2M83El7Ot8AbAUgowDAU6IBCkgAeD0sgWUBakXBL75zuxsAgFcHALD27mCNAO+B9Z78j72noA4APMMXAHAK0AHe+Nly3n12Kh0Jls+ZB22AIxVJiaDAIDS31I0Ddy3U5bDRIESjO3n5xCBdXC3WC20d0OdHJ1PS79ABH+ElJu2sQmABMLwvAHAFeBPiDALWAXRInsqapl2T8kwpr+tWYttDK8LvDVIChxJjZen/xOgAAPx1mvwxPL0HqzDVmJWKeoCvgBsNhv/b+L0TavZYw78iAPB4zwEjAL7KmqT9I+ITcgeV10p4GRREe4MA3kyFgu97FACYehh+zxrwAjT8ClfA+fPMHwl4nPCcAEC/TgFeipokfar2k1Zc5bl6DzqwIH9SUgAAAL+8PgNTK4AwdC0AoEYDPge3XA20+h8vAGjQp2YA5z0A3mmahs6s/Xy3k8r713qwAOCNTkkBAAB8+McEsq0CyvEzUACcKikVBXwCOtI5QJDe0QAw6wDzczsA3omadq2K9yo9SORN+8HWAhB0gAAAAND3/wD6ZABh60VQAPxgzI/vnT9rcgUa8wcAoLJ/JAC+eZrOTbRPZm/Ecqv1oAMLRoAYIAUAAOBJF1C9CVBEARMAAHi1FgDgDRDNbCeAEfS05hsAYFgzJgJ+aVpd91Q8FLnMrtvDgEenBLAol9IR3sMtAgAALId6/H/97zxrAOe2/o8d15Y6b9qxm3nAiMdZ7/lTxwLAwAOw6gAeupps+qjgQdpB5e32ww/QkXYKAgCgHK7fv9xVzJYFQAnaFQDoTmsAvkND9ifQzUKg8+bebvca/54AT2dnUwAAgLsAAAAAAACK3lUEAwAAAMeJYK80N049TEtTS09VUkZTWFBSTDJPN0A3Rjw7OkBCOUQ/Pkg+PzhDPD85OD48ODs/Qz9DSERERN6Zmqx7Y/CYNYnk7daDFgALTAIBAABwaG8RobAACLojNAAUXTEw/g1C3BbKAzqkmyYCULRLAwDeCFpdqjU62T0MemTIDzaAwdAMgQIICn7/X0a4zwDF6z95HgIAON6ilfFuqSUOli9tvJ7gMsKxW/yj33Y1yAXgVXwB2wASClh+aODqxQM+WZrum7P2sLtAFQwfLKCD6wD4BAAAANo7IFYAyLuUALg2LiF7EwUAvAngfEh9qDorE3xBAuA1NqIAmCUA/jiarluzcpani1xB9oNNAEYMcVEAHLy2HYFKVHBh+AsiAABPqylmPeTCR8qKrR89FFDMrjoqDNHABOv0OeAJCqAt8t8H0DqgBQQaAF4IWu3Ki5H99AbRl0o8GGBh+ENcAnDAZxKjwzQMxbbMB0CiAgH4hQBzdykXwUWFgz0yVJVihwQ12CmqgHjQwYHc8AF0i4TTPEDAAp4IWh2qFVueGFCQ/6CFAUj9IYkCDgG+vP/oxvNUIxlv8tdbuUAJaa2rHsQZDpb8tQi8qbKnm4vU9d77+OskAPD3NzsIhEL3lhQ0HNEJHgrnKDQA3hha2fXqYLNaCPRLgwcd6Bh+lwQAKsPvnf+mW8MAA2CKrzIDoKGmK1ryt4VKfWzNKh152M2I+d3F+l8CYL+Vx9SB/gAdDygsOJAAnghaXfpclNOeduz6LP0AALnRQ6IAAMz9nZaijgKw4XUtuQXgyGxbxy13HaaoAvkkCJjj4vKhQvYCGvgYEXho5R4eVuZrlvU8HZb2Qi4MAV7omQ7tr3jk3ckuT/YDwMJshCQBACDbF0WoqQEg0oyoh10ASIbbUgaLnf9yHGgQJxvg1uxLf9IUCXoJ53TNTMRpOtKxvKHnN4ZLuLejidJZrDPgHABe+Fmde1/R1tnJaal/PgAQRqOUJABQsJ51B8BswcHk23F7LwC7HJcloEIWLPhjI8HFGD4UWVcF0KAPrOC18x5MBtkbj98XRQG1P26LUkWymgIAXuhZ2XW9AFonTgweAAZDXZIAQGE6TRFALYAIV1YZHnMDAPwATqUIzAEd8lpEzke5DYzBTGAhwcG9QFtkg0NyFG9h3KEAAD74WV33vJrS7paprtYfFhj03sVEGwMgxFUAppsKUMf9cbQA6NCvMvhezMLei+B1pgELPMQ9tPgqwHlwxkNo0CJWGwDcwaQQm52diuP4uM0ObHEAPvjZ3vS8uM3d4kL+A8BC1xpAEgUAJV71KWmPYHEH90rRhWCCNDCsLi0EoHUKcp1/j+egcbGFi/h/DlUWHND+rak6zVhjQb0V31vIfgba6RN5Z/XWOihzGl4I6s2dF2xZkQi9fIFOb3RJFACA0etRySgkYODMrx9zPNwcgO2N8+Mi+NgZoxP76Uqgj3A7dlT3VgZoYOCVp73HOqAvJPIUToAOK7rA81oBXvjpb5oXMWxEsaXOfFBAx4yQRAEEgPsLUNW0UUhIjYlB+95ZgLVDLY5yEcDFLysX4OdfDTjBqXDxJyYbYwfkig7AeR2FAXQI2eritB4dYikPD1boWdl0qklGD4uutLzAYqiUJAAAl1uXHYLnZMBX9u0LEAAAEHujYoJXDKAD4CHn8bUsAYlAZQsnbgI48foqGIC817wCr+kKEgJIJAD8oHtarmaLCamRjAieWy/QfEGffjamwBo1cX8aej/ZNpJnO9d3FVZB8QdWaHiDrHzQAASnx6B3kAUYALlk/vfC8vJy0zRN0yyaBgAIgiA4+ffScqM4LmN/aiwEgfkfm4P4iZnlA5wDAADMo3Z8vmwFAOD395fNxh7Pnook/F7qAABEq3sqXAtpD/ASAJhgoIXM68j17OCapaUcqpzf6UkAAACRAQCyDBRh9z5e2luwDbSpErCW960BNK0atzrXAbQb0IPBH6YVmdpYm3+2V++raY0LwcTEBiXE8nLTNAAAAHXtTQEANMsvm399vs9wDFsqcAOURCMLADS7GyX0gocvFK2Q+oNGaIGRyM3KxQeMpp+Cfz4G+Pe9FgAAAM7o3+fTAADz+FQl9jebExLgZAfaCeTo2NEryRpE4na5aK4+kGY3AoAM4eQ0AAAeDQH4SRAAAAB2n290O/nfGAg37LbYA+Cioh2rArCXFw+n2AYEeAkA7LUEvlmz9HjhwvKlySLQLj9iAVg9IMh8UhD4qgDQr1MUyBeFAQAgWxsw1Pb+XAwWXA48FwFDt1XJ2hhhAE4Dfkmz9HjgKsc1xOJ2+hEHLFYXkGQNUpABgAi5aewAOGADAADRwi8T1L+fHZUAXdJ/AEA8LkHATgcAUAYe+SrQ8eJDGUcwCLTLS0rXDwRpgwykwMgAAJAThePsdPPp1bAuH8VOQAGP3CYB6B4qLnqCeVsCAJwEvnjqk2PHlT5rOKYdrmmlQdYgAykAwExpHo9lmFL+IwBAslp3H/Hx87kiAN4P9r/kuwCA46kyGs65t491AoBBAD6ZKtSxw8G2CjHtrOwBAFYPQNogAxmAYqkk9s3k3ox8NVHV3t1CAZKHQwAAYI/zx7b2AzCP/zUcOMcOFdMEAMBbAB4pyuy44IJ1DWfBdsiVrj7A9MlAin40DQAAPIe+uPyppfMXq2CYwyMBGgB+iRqg71MLOvDwDAAwZH74mYjjQKXWdw8m2uElFoBVAL4KQAaC+BgCOK35TvEq+H05DAAAjCmA5sMUAACwSVY+FtoY4B/ZZx5mvK+eBwC4DgMSfvhZSY8H1Wtr7AyE82d+ATrWHcB9MhB4bgBE3axSDuQIAAD4ciHeBgsJ3m0CllbxkX04f3+REhUwnAAA3iAAPuhZDceO6s3Tt5vgfPkLFNYAvEEKUn1tgOq5n1ICvKYdAADq1QFwYyw09BnArzTTALB5o8aCdQ2AyyKBDgA22NkKzW997cRdLPjy+hdYWC+A2SADoYutQOGv6xq08Lc0AABEOVWQHMf3DVtd19E5DQDxdbCVCaB31LFJA+aNIgGAKQke8wP8onvUu4bnIBUskFuQIJTWuib5vlXNmZrht61AAicpLJIXSkNQ0KhurH+GCUVdE5kr1AW/zk7NqQd4APhfBAy7e0p8rJoHkIDAN4Det+YFBA41m2sePsNleU8ofNEShSz6ogAKBtNNs6AfeHpV+nEaSvBcen86AlD0OngjABTHe/w+NroOmpwAdAEXgG8A85c4ACqgNcnc+RIIvov9AWAMAACASlaQAgAAgVnn2wMSUNQAZjYA+ljM7fi4l/sePhTmbPX3x+tScKlHkFMAlOwHAKcJ++/dioMPn0cAAADQr0W/NgDoqhnOx48LwD+AABgJrcEegLcAAN4YrIfjQYd9vkbaElv9u1wWIDWik8EnHbcAFFMDdQUAfT6F8xEA1qsSeIcAwAAqwlgBVLx5APBqAIwIAJ7Yq1vX96y0ORI/ulvdPB5gAD0apPDJAABQ7CPUewYoGgv3o8D5fgBo/ybMAPwbqAOIwH1UpP+P78CLCOALAJ6Iq8tjR8cdDSLxI6nVvaYD0IgGKXxSAADqaA9QKoLssf03CoaRBMDvGtgZqAAAnzKMUQZ8BhjtAH4Ym7TjwdN9J4oMkVZPpqVAiN4g4JP9AOCgTMMCoLGfGj0Ayp+khg4AUAI0ABqfAS5J8APAGwAAnqjqp8cHHZ7xHR5nUHnSKgBhDRANUvikEy0AjhtcrToEuQFQoOBDCOYIBweQglehqQIk+NfwBm4HO0TACAOeeOolxw8f91yjPz4MrZ5MxgH0aJDBJ30HwKUvXmeAw8/Z86cGkHkagQLgI6Q6APCvEnguLAAjAd7eBAC+mOp3x190uZ9yE2yhVicPI5ByNEhByVasAA1ucrUCgIu4gb3nEFEBwHfgBQDwKcEIBr4A9vQIAL4I662PH1zub7hgoNVJl0KB1GMVgBSU7EcBoEzmQAEAAGC2A/A/UwaA9EcZOjrwNRiqwB8mwRXAlgEAnviqx57vq9+6hmPan/IFPD2vApDBJ51oAXDmyOtkAABAgLIDAPYZfBLAbtXpQR3AvzETVIb2cF3xAPgN+EkBdqjKyXHwl3t9RWI92TqyBxhAzw0yiBQAwINBF1DvGaBAmt8xAXUCSL8W6wgA7ymb5OkngA10hYB+/JASYA8Ajtt9Agy1ezw01yM0WRogtyCRAXSNnD6nnHs7GXtc+yHpaftWCBt7h+ac2MvnMwZYi7Zo6aBYfbxdgjcH/v87GmISAATLe7rYVZ8m3RC9VqDLtg4AoAU8lOZ2rjaFp8tW4LsbBACA6N2kv/edphsOG64UKaAAACjiXQPoJ9gAiM2/WAXPDABa2Iyn48DX/XyXELdMdHhdgBCdrtEIMAI6fQsDuG5MNmszAMBhBAAAAACAvB+Ayz/OjZ0DrDzqb14BcH4AyqCooSc6xoACqgA++CwuO18v7utXCC9/j5c9KGAdfvc3BMCkAAD494xCsgEAauf3hwUATfNSGgWAf4P0zTowKtCgpuAd4GUDUAAAMNw4AF6orG+PF+Z7XiDcsrrJHiwGLvVM1wiASQEA8JgC1DsAcEzV7y4AKGoyCgDsArDxnjPRwE9F3DATZ8Q1UPAPoAMAQCkBXmisrseLpvu5ovDQRBeXBUh9+AMmPWgFCPiO2lsUAKirQZ0Aske/ehdMAYwGVMLH3PsA/gakoIfPBHCeG4ExAACUAwBPZ2dTAAD0GQEAAAAAAIreVQQEAAAA4Y8oYDRDPklFQDtFMzlFOlNKSkxMUE1NSUlDUT8wRkVERklKQkdFRU87Oy4/Nzc4Nzg2P0w4UjI8XigsjseOonv6jrSsji8PAKSe+msApAAAAF8P+AcFgO+olaQKADUJAIC+BMD5aRaA96r4DVxG2uvATwTWxQFVAACgAj4YrG+PHQulv1omdHNtaQzaYQKAz1X0owAAid/yaHtgYPi/BcAfBbCjAkW49fKiGvsEwI0iAAwDmBAAACoCXugrTsdxyuhzpCWbeNAZEHraqCClAAAQ2AL1UQBg7hJs8fqMkgAiK4xWAXCy8AYC6uRqCeAFIIFvf7PCBACEwTYBFQAA2KyQAF6Yy+djYn3P7qNwuru8pTFphxEAAAAAVCgVgN9PsJ+kAAC8ZOl2hYCHpwDs0FENjAYuqwCvpj4FrgEQ8XU1JeBbBQwKAF74qk7H5ee7bCvSLPt62QIdjeGvAZDpmwkAlcrbKgA4vwIAAAB9Q/QKALX/A3rBUwFdQhfwE4Dr54A2AaD1dQA++KpPx46mO2QTsqW0WrIFSH74HZneZgAAXfJuowDA8wmMHuBbox2R1uPVwE8EsP8agO82oDIAziirADYoi5ujovmu9FGIDvMHiwFpA8h0wAQAQLFpg6r3DIBHO/ckVWQSAAAgK9ZeMAB+Eng5bvGTBT0B7DUCYPS1AQsAgIuTAvy0yvXHZn2cBgCgv+IhAqL/xSfPveTpo72ZaAF8ur8CAPjD0UTQSZY0AKoUByAD/sMAAPy0yu6u2S8MaPUWECE8h5PlaoNLwmMijfeXEguCjdUBBgVKf76i6cVBqqclUDTA6yMCFwH4CkMEABw1n0o6dhfbQCu+ogxBs31p9GxoVq+XnoQLwEviw9kmnF0jgX2NUozh9sYUG+BXAdhfmQRsGsG9GHObfj3sCDTgd7IfAES1GsuY/sO7AAm0kcoRDEevJnSEEOJo6wIAVP27VgAA/QRRfVHssBXga4BOnZDySRgZAB+Ae+M2hA5aesP2DsPeUp5c+CfDDcBfAVDI6YB0ARhZPmASSPv4N3Rwdw0BHOB4KQJQuWUCAACAkFMAAAYDd+OcCOiTAPr7bIHL4UASiuECGKEA7ABsHLwUAF4qo9rp307y/8BKjhuAbwAI5CxAOmbnDQAAeNAE+DUAAEEOAQC9JQAAUBXsNIdzsOBcAt6rQOBeDeATMgAsPgAAYwC+ACMSugwAHjqj8jbBbvzJp9XP6RuATwFAIqcDstm5CQAA1L/7AA8KUJQQ2wCA/K0AAECdAJ+UwYLXBCArAsD8kYDdoF0EzYQA6fAALADA8Qze2dL4ngIe8vv3oCt3cAPQkAAEcnYAaR6ZtAEAQEFfD7BPJgAgTL8EAOJ9AAAAWaHfnzCj9zycigHUr0zAoB+/YRFRJQDDA+D7EgQAnqmy/C4FHsL36abHi30DcBIUGEb2AFnuJqkPAEBzxwew5waAg0H/EQCQYQMAAKAGtwAuRn5MZoRZNYD+SoBiY+iGALAlAGDupJIHAL6o6gHjxRb19QBb18vpBuAHAMXIATKzp6Q+YA4R3Di7kNHfFgAC0sG83lQA9OmYAACgo8ClA/Dab+IkgDIA1u+UgPMTqAwAXQIAfP1qtQ0AvpjqIalenOnfibh+m74BaE4Y0MDkOXMyH0C6QOy1PCG8uAUALgSrAeCggZP3ASgB8GUD66LxAPQTzmWAWbnD2QwGKACGGQCAcylRDQAe2Yqg6Ve3eb/W+rKbyw1AR0CBZOQAGU+DtAGYAKgrQQB/WQEQh/iiAQDcAwAAoMA5APbxjsebwawa+MRoA5Pur1sADAUoewDmx2cAAH5Yy4LHF8OkPxb7WDQ/bgDOoEAwScckJWsASIDu/zHA/oQAil6RZAVAgvcHAFoNOz3PAO5lYGYHGK6UEwBDGQDSFwAA+FcKAABe6MqK14sivb84PNbr6qcbgCMAYAQgy0OkDQAB4IgWgKcWAKFPZHMJAOAAAAAAGpwAbI538JOCigD6uwjg3B+wAFwOAHb+BAAAXmjqM63OVjnii7eug8sNwEHAgGSS5U6QUgASUF/KgHxrAMChQeGAtgG8/j4AoGcCVJOiSwBVAHrLAEQCfgDAl80dABaYykLOV8tfYvOnq8tsD4A+MFLAjE7KGwCkmdPx8cCVAoDfEQcA4GlloMf9e1oiSPONE4CNBOzl9XyR2msTrgugL04B+DUBE5+oAID5zbIFACS7kOV967Rn7QM4CgBKAKlPCJq4NP1ifF+Gy7khpZh/nu5LfqoA0O8ThVpWoP6F1qEcGufKBfBUANAHAFyUFkQ9PMndXR2bAlwzUKNPULm6U8f+AujbAYB3dVAAKOCYAYWE95VZKAP8JzCLANCnAFqKm5oj8duxiUnuWA+aKMAaSKTTjEwBgJpaXlzNxOFzCwAAJAIAAMDiPSosMLMD4J+bACgC4HcBfGoAAFkB8LICgO2EAAA+Olsxx/K36cwYl7yrbwCOAcAGBNLUDE4AAKDGvQBhGwAAqhsAAACmPcCuAkgEGHYLATUAvoOLw54gAEAVALwqAGg2sAD+CVtRR3dbPFvsSb/1P2gCSGtgEDNnMgAAEKxtA+rRBgAK5hQFAABg8znAD+BVAejfJgAWAKXotAk7cRfAoAD4AYCvBd65mrJjL495l6jx1H8DUMEA1kAhUvFUAADsXywB8t0CAAhZFNwVAGB+CeADPAAjxwQYAHA9nBn0KAANAD9ZAADwstsA4ACeiVo1R6JbXxknJZ+xHzQwgDUQiAOQ/TQAAEgfKlDXAAAGvT2AAgAgRwCgfjIAAAwAAWAC4O9im17gxWkIgEqQDQAA39ESAeABfllaUUe6W18eW7T1if9BMwBrIBFpVhcAQLUuAbX4sQKAC1xqAAAAyjw2wAVAALxoFOgEwHO0ZglhRzMXAGMAnCcAAGDCXasAcAC+eZqKI/AwrYxJ+gTdABQAsAoUYmTaAQBALCjAJIzZA4AD+wAAAGA+dJAA9O/iAOBE+Jvg8xLCd5tXAQaBEQAA0Md+edpKDoMiNI/uOqG39aARgDUwiDlCFADAY5/g4K+2AODQ/w0AAACekIEDLAB65GwxwRoQwOcmxB8JUCkOAGY2ALwqADAQAH5pWkmPgCGeEid1YkumBwPAGoAY2RcAcCD/ZMCvuhUAV+a7FAAAAFbtgZ8BZlUA9qtugJYcfKnzuxK47TjAzA4NAKybAV5ZmiZHdU09LXbSp6QHDSzAGoAYQ6IAAAQno4C7jQKAIpOAAgCAEnugNXACgC+jQUPpZuHl0fg0gDXdywESNABQ4HFVANYomrojneMWbet+OT1IFmAD0AiJAkADo4YFgEkKgCv9EQABAGqxmAwMjUQcMfmjQhUazdswjg14lsDoj/AzpIZx/w2AgGJQh5ageWDYCAD0ro2K5xDm6NoBAsgMSZnB8QKDwIIMX+11ChAMeogAwJwbTll0y15WE38+CNDUFevDKLkYAQwC3pAAADy9e6o/vcMAxPQJfJKwz/ZhqzN9x9Rb6fHPGye4sXSESwAQM5sR6tEHKwz8K99PNQCfUw3gVQI4YxgAVLtzLFZw3sIQkwA+qTBN/GOY0JRKzAL8pAoAAHBC40fFewPAXhEAjhINeCUAAJrqyrzv16ufFL5ma8llgdBXARoTlJYFAMCv1mYAAPxHAQBC77z5nuXVAOC1sC+wt+VkDIB9CwAAwBdwA/g1AH6q6rF+Xxc/DZ8tuSw4+ipAI+DTOUUBAO4vAAAA7xEAINH5yzIAwPMB/4DcMhLAqQgA+8QLcABeuqpJv9cXf0TM7nvpQQEkfxUghAYFAMX1rAVwHAIAEE0FAIBvAADMUTiJEgCwDGII4AooA1AAHrqamP6+Hn7AZfd7ZQ8AEI3goD4A4KqvCapwTAIA4PsuBWCUmAOA5wa+PbHOgwX4AQA/cBH4DAD+qeqbPi+Hn4mU7tfKHiQdBN4IgVIAAOeiNoBDewEA+NkWAGeKFwDgvwn8JAL2oJxqCwAHHngA/qnqu85x+BUVEvpc+YMAXPC9GxQUADK3gjkun7WCaqJdQeGlg3/mAqACAHjKmYk9+BRxAGAFcAXeqeqH1vXip3QkZffZ2YMCHLk3KAAAREDHgyxFK0kAAO9cBoCqiL845joAI7kACV73JDsAWACeeZp27a+zWwVluoWyBwN4oncRBAUAgF2jFO4tAACVOAqAZweL0XhVANzIAoDzfdv6eAAA+D/7BNABAmiMaAAeSVoJfV9mTzY/jvvsWAb2GBFdom8FAAj7TRLAdgzmbRTLLAA81syUIYP/z9KnuCtw/0sknCSsTjIdmyH7vQAKFAArgcbrGljpqcICnnnS4fuM/LyWYnmdZA8GcCg6BQCAAp6Sui1U4AAA/rAEgPEkfs2tBr7eZsIQ9jePE1sQAArwqALWGMrG//rlY96XqMLtvwfABbOPLlEAQ2B81oy0uFZj08z3AkCGfUGSv1icCwswf1xOC12Dnasf4agPADsH6IYcHMUnAMBLOt6DoFvPewA7K0gAFKN7zn52jp5dDaEIYMjBPPStTVPC01TQyOZ+dMfMBvUPw1WwIGp/1wkgwX8YiLTR2wYMqUe6lec4WHi+ZJ9gerOfBy8vW3eMj3YBYkBayzxO7dHP1ZkI8NXk/Vn3epQ4AQD95VUBYEdvGAD7/gRPZ2dTAACAeAEAAAAAAIreVQQFAAAAaYhx1Dc1Pz89PDc4O0xFQD0+QkkzP1JLUkxQTFRPVi9ON1RERj48ND5GR0tOUVVRQzI/ODU5OiotLzM2TLHzCVrZn2np3PBjgZQWuPYJG/PrSv/8xD4A16+2HWkAAAL95zUrFHVKAM8BAAA4fxLgVAS6+qpJn6B91NhJFbvZe5DAJsJvNMhIASAoeuvdy8ginRoo1OtebQQAshf2YGc6nwDs8Yf9gKEcAIBeXwDwAgB+uloR/a0S5cl3eW68BwFANNYADVICAABlXAhJhIEtAPzcDgoAUPIDRwcAZzD4B7gJonkXAF51S7AAzN8RGAM+ipqw3oDf/nSCyPvSepBAhxqdkgIAAPRf2IXBr6wKgJyIRwC81rmgeKhKGOr0LwAMf+IOgFe5hgJuJxEA3omasHpQ/uWJAQVPTDcAD8CC6XdKEAAAIC+MDMytALB9N14A0JK2719o2CHSVn9HQP6VBYDaF+D6qkAH3pmamCIon3HGQfL+cT9oAMD0O0gJAAAQHJMB37ICwMnnuAJABezTEsBnZmYxAvYdAKC4fRPQAb6JmoYs4l12OSDvi/eDRqCjAKBOCQIAAERNAdhWABCECADUJYACAKgMqidRgQL4ggQgUAOrJTAGHsqaztWg3eI9xPLetW8AfgA8zByUAAAAoBoYQAAA218KBUCTJFEhN4NAnTrpO+RhnU7S56cNgIAEUAA+SZoo/x6cfGIjz1muZA+AEwkzpkQASAFQ+68jAaMA+2u5rwLYI5JPA0YNACrb814j4MYd2P1nJB+uJ4D+Ttj88SDfDgVgCCQTNBwAHjmaCk9XFne/AH8939U3ABUATJ6KCwACQL7zBSgbADjeJQ4AVqJ/AtwIAFWlqoYMrJvz3ncA7AjgBVAAGmA20yxAHgANHjnqM3fv7rLLB3v47f4NwBnAwyQ1qUQBABCzCcB6CwDkL6ATAKrAewMAORjD8vw9AEYBPIA5wBlZ0IQuSwMsAD4p6iNPPDw5+ovCJ9/ONwBfABZMUk42AAAAarc1wLYLAE4uRiYBQAH9lwBQAXo9Dq8Csyp8JwDAUwAA1wI+KZpQ73j4ZIuPdSa+AfgA0A0jAOkkMgAAQPxSAeBKAeBhXLZfVgDgowAAACQqw6AawFYDsDcETAFGMIAKAH4p6lOPmj3p/bfYmeANQAHQFTLSaQ4EAACeI12ADQDoB80n/yqAvwJAxeAVZgcLlADYGwAO4BkAwHcAACoAI4EFAHZp6lNvPXtc+jJ+SXED0AFgCeQcIM08UwFgMDi03C7AXg0AuDlIcEkBoFkOBACAtsA6PLKcaCbArBoAr1GANxSAN1AE8HARsAA0p3qI1RB/0ADMJDAoSBKgPVhjB4A/d+MAAFBrOwSAUzH/6aEgnUtwHkdBDZ/hMyigKgAcpXoA7KcPxwnkJNBEqkCstz83peqSi9v+dV4VgOzlx89HGlEA7I/g8vptDNnDBi6vI8N7VsybAH4EHMAlnQV66Fkt/SbkauVS/cyDAjo2gKjxoAKcAm22QhQMbUQAubelhgAAgENgpwi/A53ho5OUYgrDd4iCTWwrIYBkFMBPYOJwA6AfAOeCBGLSZ5wZLAkKnvhZGf0nsVnlIQWrB81AxwHIWSEK4CogSW0AZgcAHJMpAACAgt5eHPA4JaDQjRhk0L38bdPzVAMB3itDCHgAvUTAGQQo0B/9gCYAfvhZGfxnLF/lIf0s/SCAjgUgT4kQACgET0yAR4sA0LRLKQBQ3REAAEAkx1sMbsH7848pJxv0qQ8OLyYAnEcAndJ4Cwd9CnB+tTztHGo8z6KQAF4IWlm8OzarfMSaB41Ax4wuSQAAqE0CUGURAOZuSdsABCxilFrC/BoA4OcLAOCtsOTrsR4eMsF/hF9F1wjQSAGYsRY8eHRnRb49OABe6FmZvbtpjP4ggQcDDHqucYkCALB4wQD4NqBA3zdRTrIjZ2BR39iRfHYsRPXzB23DyhN1cjsebQUAowFmmTSyp2BaHDimxQIdUOTdaUaaAj7oWZ3959QY5bgMBwQkeSpJAADkIBngrwH27zqGRiAsBP+U5fjTArhyJoKqoK86fTxr+7MC9NMkkC069wUgKBRwWBQnyTi/UJwmwQNe+Fmdq0rcrLJFV/KgEehINbkkAADeR2xUpQYGANDJHACY4d5uG8AWfn2ggc71U3hV+G1hDnq6cchzIQDkD8BJoEoETgN6KRtAeSBoVn9TV8vBLQBe6JksxaydjD6g+mz8oBlYmBqSBADAapsBsBEAiHdTAgB0KFS0krr4VAOAHfAJTG8OonNvsz2XgFMRmIPJQx5eojueQn+Ohfb0loj1CtAANthZGTOt3KzuUPKkHwQwMAL0VJIA3ACxTFLKZRsF4PUOygEA/xYUAACXXBgBfmcNOA9uvA52F9+AiQD3EuAGDaSOxqCIB7rorb7m9FDFXDvrqrDwCgD0oHv2lvNpsnsEGRFc/7xVc0HJf/4A6BO2rpLuHtnIuA3zrn6nJlCAovEgPu5JAASfg6un/QVIKJqmaZ52Lzf9YGRkKzQS2j5fNgNm83g8Ho/HlXUdoJ96WiUBP++dom55PCU67fcNSwPVLFn9//xHoB0D9eRuBT3j/2VcSTyrewi6zwNoLyCFSeZbiYGxu/9+e8cjRX7JCMfoqgBQec45J/hjtADxNbgEQwDFDFi9G9oMYg0augL9jE65H6U0F9hj9QCkw+QKoIzh3vDu+IUv/+oY3a/mUQUAAFhpRUWTCGkLBwB2zgFgpBoKgGbzYHKr/w2G4fLqLdCBmAhIWNy2i9QSM7EFsAW+abKyV70q74+IyYMIsLD6AHNwgqAAaaSR6VNrcqwaDQkFHPeBAgwzAAAAdgDwqQGAdYMxNEAV6JCjiS5wcwEwVoVXAH5Z0rQ9vvL7EwR4UACsHoB3k5SggCvpamKyxVqGjJIB5/SipomAJEUAAAB8AX5nA9jhfHqKTkABGud5YBM6FiEbgK4tPAB+WQL760A3H4WDEAc0s7oAvMFFUAAAiV0ZnDpvAwAAwL+BJYbL4hwVDsDMDkBcjkBC0RytjwhQ4NQTAEUgADZZkvBVI2X/i7ss7TigHVb3AKQNEQQAhIKduUtLVO5qAQAAcDL0SoZfcK8C7xUHUIj/rwEogIRqAphpABSjG730PtoJKgA3AQA/AkAQZKTbFne3Uth5E65OTQIArgCA+GYvAgAABHSXAC9eQHfpggIEn3tGf6fJNgIOgADQiGvSAAIyDQUA2jQA+JWdgMB81g4AACDP/fuhj2Ec9xAdQ7InYbVQWqrn72VR4fdsDfygg/YXmR8dFGCCDilSU5Vza5ZWltJ5qXJ6XTjG6OruxBhjjOoA4LctAyUqn7/icWJnYBF+hjSkraq3dEn76OPy7/UJAwAaOZLMX3/z9Ylhae140AgsrO4D+CqAJAAcTj3G0Tmk06WVaA1XhKWyM7yHOJzQAAAAAAA1uQUAaL7Ar/OAAOgFwGmABUFjAd4oiqKorzc3VYhvAB6AhfUBSBuSKIDrgOg+FbouWcmAICd3Kw1wPEkEAACAA7gWAJvXRogAweTDa6F6qGtTSinEWYj7RWuWDKFDAH4I6ruiT7fcKt3hgGB9AN6QJICGhrBvd4LIzxMLAABOwLUB1tcfaQBXsBJg7EQAse+vJgH99Sif1Xoiemmg1rVsenilKO9w+z0KwmN5AH4IKlx5ucr9UWHwoBGAdQfwLokC5VHECC+11InbohQw+FVPAuq3DQAAgPCC8cVGd4BPSwRwO6/NIAEBelgpS3a9c7wsKjSKd7D0kNTMGsFnB374KVx7vcj9VqIbHrQAKKw7IK8CSBKANBZa++zsvdFgKXDNUvz0OlwGrhoAABAAAI/vLUCA4oEqSrcMRqMJKSfBO4Eybq8LL+yhPsYyY47HWWNdAw026JmU1Wlys7sgyT1oCSx01YuUoIDK7GIMRya3SUCTlqYBNh0chw5vAHh0HDlQLpRY6A0MAg6oqjwdQh0a+viF7pRBdg80qcCTfP0DvA0BcB4Uq8cE7vezAD4AUp/4px2Zz5070a3P9gVBqOWXP/tiXwgA8MFVy+5WG4/RDeR/rIjB/OQU/9/TKgEAAMf3KQB0fa0GVLF7unL1x10ggYdZAJkWhKLe7t90Dof2HMEPCAUAHpXGgKuyXK38iSQwHAHwdwwDsgPa2uqbfkv5ac8XeW2J50EAm6B+rAKQEgAgVpaD+08cX0wpj1VQr1sRAL4CAADAH/BqwEfwX2G3Ax6ofzLAFAC+yuqbvkP705oDBU9cDxqBAfV7g5QAAAD8l7SdS8oEoK53AOAAXkSMDMAe19kEdPAHAGDkicAMAH6q6qu+rv3O1XSkcDM/GKCDNnqDFAAAcPl3gVClADAVAeAK6GIC/EiAnaMhAQvpAwBY/YkA/omamr5N+fu5Ccj7UnzQAIAaG0CDAAAA0D8TAYwGAF7/AQAAiKmAAlwUQAN4BvAbAImeEwB4nyUAtolaCX2G8i9nC0juyetBI7AQfg9SAAAXVO9T1GikJQpADAHAdwFoDng1YGQCwGgJAF75C8ACa78VASyn83n6x4G2dAQlByACrHkmntXlgBWA3xAAAEiBp+f8BJgC4DqikbbRASyp8yn+xF9tgUZ+HiBhUP8s6Be5aa2uCgAvpwEAgArOx2Qj+YYOKHCAesiABiype05/1h9PoEkKgam0NH8v1VJ6urSfPQzIzMHgKXlhq+e6TaDB19AHADi3RAcAOtqaLn1H8C6+kcht1oMG4KCGDwIAAIHvE6vhsSoMAhz/dwAeFmADqed3IgMJfKlJypMA3qmatP4SfLyxFN6xHh6wB/kNSgAAIBivt7Z6FUoBIH8UAKDheCZUjPdDnZmDBPgygRMAl24AT2dnUwAAgNYBAAAAAACK3lUEBgAAANrnA5s1RjkoPy1AOjw2NT8/Rzw7RjNGRT5bVUxPS1FKP0ZNVDI/OU5AQ0BDQkVIRk9LRjE8OjszOT/+KFpxXSLu8kgKXwEP2oBCvb8K0CAlKODRG20tUrRTJXs7ANzfHgEAAN6GIAC+AzYwsdaIa0DHNJ6Wjx1dAQDwk9UB0CgAtomazv117d0yL+VW6wFgQY76BABAjoEs/53j3rl1jAJATAsAB2T5Lq3RNxnZqgVYCfh1GzMBYBwAJKfz2X2aj5Y2BFKEwY23yTq9GPKSPQSy2gxuZ9McaxJAW8AELsAdACypR2VmfB2gTN8MRMTTq1cJT60jxnJc2iMNwTy5tw3N5iBrUK1B71Z95g9U//yFR5BAr0sBPhGAY/8LcIERAEyve0owZvyRXE4AUYTkoa92zaGgqc7DLgV+rhUAAC4q3msAeCn4nAU4qQLQAJq6yqiPfPkp8qVmCz0YoEvoDU74FKDK8D58Ff7HPBpTSffqJdP9ZWgoALxnAoCzF2X2pAHOhAD4uwecxMgAHQA+quqjfnnx156Hsp9LHgTwEhoNEQ0AiEuw3N+0QtnwCgSAzRf8XqwA8GcJ5LmMMoAzCQv4LuAk8A8AHpqqSB+/+ihrKqr6uvtBAUsgGl1EAwBQlftFQrBZcAoADAN92A/AA8D8S0APZRQAFMCZCIADOAn8MgEA3pmKrHd8+ykptJqlVz4YgEA0GoIPAASOYts2xGgMoMDnawbPBVBNAPwB2KxIFxPARAAs+F8AvlkqWD9/8THEqvVefgDoEtFoUDQAICjDthetYQ2avgDw67VsH1TAagD4F4AtIwYAC4A9AQAeKVoxLeaYHzlPwgeA0ki+3+ED8EC0OZv4OhgJjQStptWADL5DXi8CEGDZBotjLS29Gvg+UR58FwYAAKfg6wK+ieqVXbz4hShl95bsgSbgAus+JSgAIlHzw+98h9Uc1wEiAts28YWhACgA8T2kBsAy2gxAB/2XPlYGHQAEvgA+WZomvVzuP0jM0ukHA/jAeyNEAaAizuGErevk8VAfOACLFG57AYDSntB5oYuAoVxIDYCTn8FmAmgmGx0FxW82hY6ORceRAF5pWin7G+f7N+Y7unuB/kmNCApUGhFgTszXNgrQLfb2tGJ3TnB0Gg4LZsUF/sQsBhPAEvicR6nThQKgA15p6g29+tVfPi0VdPaDBfSH6KsAPgEA4AX9+bZ7VKstUAC/kK+vgeroEqp6oREASAB2RAPA9XMNEfAAthjqq5a/vJJydOeDAgi09xAhwEVxuKOarLJoA8eDzQmnUwHAAtQncYBwgNfEvNcWgLK0UhmowLewPg7QgnsFMalNoQkJAAyhe/5ktqbljS2YAOiTisSdpQkfcb//noKzbe8AeEGhaAw3zmNGtkZ3TwKsALD/jSekBBytPS7SpD1x0iCkFn/vOa/QPL1k/avdoS+eqvx+cgBsZl1fPFW54+k4Uj0fTg/QdV0ZUO/PceCpA/Df6XGwR9JH5+owkAA0t3sGHI32aIftgodUIZMPPal971ad2/xvWEwHpKARcgUjAjijR3ucbct9cREnCfZIlakrQl/Ez3EAaPrJQpJHbKUpdglMu3r0O4Q/fAFlgYeUGkGe6NcUaeJ0KxEAQI3YitKvA/AQ9Pgb7u1cGB8An1pBHa7G1wAAeu6WoBdOFrUTANp6W0laFFZM3VESvgHmN4CEBxwAz7yRAyDNreuvuJUGAMTx7/TxJnoGAAAAQP5LjgCApgqAjotwBn0ZkMXWRtqHEuAk6OAZHYAfYb9qADOxm1UDlQDZCKsWfAGeCjuU1NVgzeOoapTiDbBfAKLjAJgp9wcHgLSTVYsCAICcrLlbXAEAAADwL6sBvOeCK77Al15A5zydkA4LAJxgDE6OEcDXnAQACT0qoE1AuovfITIBfso6MHW9WClxRFXWN8B8H0DCAXwO3pAAMLit9QAAoEniy9QQAAAAgPIJ4M+Ag5E4re+DRD8JlX4x4NSMwdXgALYCjAGQXgUUQCEkAD6qOghlGNQ54lLVqEc3gFMCCFgAeOeNLgCA/aNKAgDAS1p7YQkwAQD4WgAAgGtgD1U6nDN8CjbOpwBOGoP/GyMAfYoeAwADOAE0QNPiAAD+WdoyWXXcOy53RJJ3AzjVAKrjAJiDN0IAAK3vAQAAXnCxBQEAAACAjwHgd4ODB7xiAZzAh7WjApBoDJzBAXhacD4ACGYiaADEEwCeedoy3tFw7uip59f0DaAxAQYm72pIQIQ0ivcCPZVCKgRBcFk2LzREYMHSpPx8cmmyfwIHV7iObpgZ+KR1r2uAl8bgageA71DXAOAFWADENwEeqlptWRW0Fo86JrJvAJ0AFBQAzK6GDwAE3F/yeyTmAqDnWNwFAKkAABwKAGAoOAH5VjYTUBXBLR3zJABeTQfPDgDVk8uLIoBIAv6ZWmkxwCnxqL6dvgF8BsB0bIDjnWhQAJDw1tMFAACucjYBAAAAADyUFXKAB23vDCWIcfQJABUNgMCOGgA4AZ5pmgb/qOiy+1FwXKrsG2C/AwAMM4iGKAACFrZ1AACo93j1HAAAEhg9ARIBl8H5rTcB56o8Gz0A6haAfS7aXQC41j0AkAD+CNp23tqoveNVx4SedQPMD4BYmDx4w6dASoPPDhqQBgCDS/gEaACgAfe/PAA+Z6CTBe9VJrqsXp61ZcQkzIsOjrYA8DS4DkChH6CpALYIOpxGtmM/Ko1b4AbYYwAJg2czRAFkDsYuvOngYADQmCMETbMYAmYKAEaJ+IlAJP6uyD2pq1TzXq62BagT63vA37cJAOZbCb+fFyig4CRw/oDPAQyhexjONz3hBFgDkopg87NXvyRU3t1FCk3Q45L6FP4u2vZtpdLaEGeYQdF9VAAggQcABLGcyp/Sc6TWDg4o0SfU2eiidf3fXZaJK9kAqLP2rYsOBIKHgbAC/xQKdhz0f46Dh/87TbBD430QANjvXxgHPDuM/5yXSntCM4AKgAbgowjZuxNj4l2n82J/wygApl8pAAAYZgEIFKgBzJAJ9j0S8J+ALOBUzAEAekpbSY6D344VYlKLPGfdANsZAFgF34gs5XxSAAsV90ItU5Ddi+wVKsScmQEKAFDq7aLo2BELAP43pETgAEB1Au4bgCoA3ksAAAD4DrAAfgpbccdBj2kQQ4ZP7htAA1CAVSAQgysDAJAPfQCwU3sA4WhCBAAAAFkS11ctAHwViwAm2DkA1wKgAeBkAwBtAz76WjHH8Y95tZjUhE/eN8AcAAVYBRLp5JwDAGCsxQGongrgxTSgDAAAANh+gvMTAPCcEwATAD8SsO0ALKiB9wYAKg4e6pqa42qPaXnU6FMvB7axBgoxCaUAAFh6nxgADgAAHBfu8V0FKFJkAQfvFoB+Vw8ASAD8vgfgFQBOIgBg8TcA3slaTY6n3KaRkakT+9a0B+AAWAWaEDPzFAAgRbx8ICRAAQAQfATjUQVojdEhAPDf2AIgAPCdDbA0ACRq4D0RAADPCb6pWglHd1s/R3SV7K26ATQDA1gDSanEAYAJx2dTIiUmXi0A4MpvMkABAKCiOGhAggL4z2MGAECpA2YABABOAoC2At6pWmnH9LdLycgyPMS/AeYDGMAq0ICYQRAAgLjJ8y6V60Y3AnhALzJ1hQoAAJj+hnGlBgKehz5IQAYAf6oKMEoAcIANAP6pWimP5U96nDHTQtV9AzgGBrAGkuagAgA4bPVOBJBvACg+QzuAAgBIvyeFcyAAc2y8AHg3NYC7O4A9KZ0mABiOGQB3kACgAL6JWmnH9Ld57eilQW/uG8AZAFgDHTGzBAAQnFoIkD8OkGGXCgMAAMB8y15CCWNM/AGAz81aAGxLIJxLnwac6wI0AHASADQ+SZqmx/Gny+ka+gzdAI4BgDXQaQHgEgCQsDjJL4H8SRGoMDWlEkQJNAIAyLpOhlACAABuDzaxMONc/iQB9ntLAA9QAYARFB+FWFnQUFAWlvjZSo7THtdd5BaV/fBBB3Q+siSA0oDaJCu4TO0FvE0rgCVEulICztcfC6DAgVlvTzXALIyMNwmAHd4UgREBQAdwNgKHhKVAhwQABJ+DGdyWgwQSsgAxoFleXqwur/5VrXa9+PYQ0DRNV7UaBQdZ/H2pBaUOBEEAzFfpfG7mZECtDmDheQJk0b+sBK2G/W4VAEyve0qsykEL4UwCIMy8xMNpyGIbDg+HzfmMx90ZAADmz7yAhwpfI1ADLgKnApwwKAC62rK69/XLD+drtvZ+AHD4jS6CAiAHMS4+ToyNlMf1CjTiDE+eAkBFEzD8AiAeSmwlgBrg3SgA/gGcwAOeyuqT/n4dfjiff1n9sIcFUqPRRfgAAGEntchA2SgAKDelAABvhwNglAT2U6APAFWgGwDAdwEn8BEAXrqaiv70PfsrY2W/Vz/sAEi90UX4ACAWcU2vKMypAAJwsqMAAFkWiQSgywHkvYRKAAFQAcBZwAl8BwA+quq7fq8XPyV+yq5cDw/w9EYDhA8AADxQBe7DAABc3wkAQF0WiQgAHgPiXsIBABz4DAD+ieqp/r5e/SFfs/q19LANIETvInwAQPlgeRgAHIYAelBkSQDMEUtkAvB0AHVgS2gAgC4BoAMC/wa+iarU8UEvfqmCSKpfnT/sAyB6p/ABAKofP0sWhWpZoOpPM9PcHAEwK74NRAPssY8LNSA6OErkAtDBigT4DABPZ2dTAAAANQIAAAAAAIreVQQHAAAAtBT6njZCPks2TUcwPDA/QT04N0Y+SExGRUo/R0pER1FWT1BRU1FCTUQ5TklERDA0N0NJR0hCRDAyQDmeiVpJOpfZL9JJlO6zs4cOcEm9i6AAIGP02+fSSxqkH9oAAgUqAQAGPuLntKIA7PUGLAmudHW3GgDgOwWAA7oHDwC+iZq4vl+zn5IQzup7ZQ+7B3hGD0oAAF7wOCmriesvAA7Cl/sAAOZRtnfMi+sQwI3Ga4AG3syEGjSg1wCAAD5JWkl6vw8f+4VwUvywA/Ah97RLAMDdB3bBiQn1xAQo8VxfrAoAWT7GSbeuAPpJnRsgCrwv5DJ8JdBdBOAYuXnSAGBQQAEEgAOwAN6Z6o39ri9+NvkRHWQPD3D03gAAACAu709Om8qOFSCD+vQCAMA6tY/gNQDPC7Bq0L66yLEAAB45ms49l4s3Z7sB3ACagYJLMzaAQVAKAJivGpEh9isA47j48x2F97glhAcqAACARO77yshINMDvZvBegWMkaF5dBECvp6FLABQcEhIANlmK6ucL+Ix/cSTvW+AG8AkAQu+5AwBIC+MBs0g6UO2mgeoS2pvFxAAA2OO59rYxdABOaVAGw/kqV+4qFejAf5VKlQ0AwAMUo3v+/PQO3aEkCYICYcjaGyHdg1g2bJLA5Qnuhfm3kplz/siMbGLBrALgDA7uGwcsqZLoy/fTANpTGiCchd/OhgkLc+x3Z41IeC0OL1+l5fja5pWHDGTg6Bj/9c8VEmB/PkkAABrgt/s1AhZUr/MJYDY/LYkGswApgGHwk9Cli9DA2GnBbwZKAQBAK24P+6hwHWziogwAAPj+1ACaulpJ+il8xDa9vPpxA+gDUKB+b5ABAJDd0mOlV123HzSAa3z8rQwAVL6PoO4ZNhGYx2jcA3DAnzUAYAu+EgBeqlpJ+gR8xmgnlzsx3gAqAAuxCrAGaBAAgECiPZKhkNiICQBxoACQFaBHeQUAgEqFEgCgLV/T0ACEvwMA+PUlAP6JmiZdk/YZu11VTpPeAAoAHYpByQAABLR23IShxN4VAKZ34e0AOPEUFE703v9zQAMk+oQZAKh0AGifBAD+qZp0na69d+vRkrfoG0AjAI+IACkAAFBcLRLgugGArQ9UBICeHRIm4GMkrgZUQIy+DikAvvxOAd6Jms6dqr1LllG51b4BdAJgIaJBCQAAQGdrAHbTAgAdAQMA8p+zodBxKr6BBmpN3n+Q4AogKwCeeZoOzao8pZQCudW+ARwGQEe4TgkKgIwi3nYUKSXOFk2jBEH6tpA0ADQ+mfeBf51H7vq97CsGE8IZqw94wwKgvAQcAaAB3pnqL2WNbry7k8Ju3QBOALAQ0aAEAIAL4vtsuEVgugNFXGOgAIqZ+3avjW0HWZ3MgQ3hlAdJ36M4CBwADwBeaZp2sWu3/3q7KHAD+ARAx4juCwAAWJzcxa0nU4sAkNcrDgCgH+qukDiFroWYzZ39HFkBFXhndgfvXkNWTADe3yRS0MB4CAAeKZo6n4p3+/WrJI8bwBEAsAEu9yBEAUBaV+OKEFgYAC7NlxASAAAAghXp/1SYKTWOW9aPeVQFs1Q300PRlgHQrycLkAAkDQogQcMB/jiaCp+o7zgVr6vpiW8AvwHo6OoNSQAAL401AIcANATL+BIAAB2eBGDxyg9QgfMEbJ12AMB/RxsNALoBLAHgUUDSObaMAP4YmiDvrm/u6K+Sfp8bYL8AgIhGSALA4OmvA4BbgRrh5iW8pQBk+XcCMONIqMOrApK9AfwnMFA3QHM4gPZAY/kAwOsOAP4omhBP17cs69dBv8UN4AzAwhqA9yEJAODxwx4JuWUFWHAyoowCAAAAKv4Kks6xh4pInWogcCMAlC0DoBkeYAboADQ8IIPGADwAnmmasFiVte5+HfRb2TeAUwLQMeRzCgEA/A50JFJYb4K4cPI5JQCgE2vLCYA/4geod5wq8JyYA3Y8wAINSA8AflmaEv+Islc/Lvr97qcbwCEAOnpfBQtTogAA5TuZEbBRAGXrJXEFbAFAhdilAAB6+TsBAMIIMGGHBtgSAGABXeDQADQQEJteaZoQv4hC6W+qfruDdANoBGBhA4iGqRAAgLbNlQb0ADjDFQAAAABQ5VMiAAyF9vAuAOnfCDTAlgAAC/iaF4GOMxPgFShQJk+AAh556jO/qjjZb4p+f/JvAJ0AgK6GqRAAwC8dR4RAFAB4vIsSACCRXA8A+AEqC0YDhHkN5oAtAQDmwKMDmEMEDTr4/EEC/ojqU78AO1d/kvT7B/ANMJ8A6FgD9IaphgAA7voQAZQAWkzDUgYAABQA8N0AgOYYAcY7OAeArABzgBIAoAHoAIAdFcaADAA+aNoifmJ8LUnfmr0HYCqw9oYpPwCkooadE+86W25F1MGq++2/MAEAxyxqug77wpQCIL9OGsxqONcTFvs4cAXcHwcAMAbwI4DNf04AZtZwSQI++Jl2rYsYPMUFHnYA0KOHJADc+fuOR5OGQVlcwKrbtwUnB6AOCY2Htz7/NaGB915AZQeuxmQqhYv3AeBUMGFud4dVfAuojFECYtRq7nl/jjxNRrtCA1742V7aL+Lh6cGJ+WEPsNBzQxIFwL1W+vdWFqFlgYjQt7HpAAC5+l6Kt9d5L2zIhm70A9mBbly+3xqHA5QFtHdkO4te84BSVZ7nWBTS6gBeCFpZ2idX7O5irxEeAKCPLokCoBD32z+NitiJgJfLKzEDAOx5tLxYkkkAcyQbOJVSnEgc9/PuJwFQBgeMT3nFIhL4eN3hjYNynIN4wkOnAF74Wdn0XM3i7DSVYQFYA1ZuSFI4JBS9b60jmwAAgMMm2Td2YCn8vDkDRYAOS7+BBDgP98bfJzzUsA2nn2xhK5VCKc1pViuQVnBCyiz8v8SRAF74WV33vJrN2RVcjy0LAGuA6JJ0LwDI9npFAQAoXNE25RIX6TewOXWcDcDnZI1rLCjnwREF5jgoQBGtCkTEx+yQ4r1TaS+c5tTle1cDHXGOgEgANgha2XReXCFLup5ltMBCjy5JU6WohpqkKIA2j6zf86GOsCAh73XO3weAX/dMKDj7HNh83bMvVwdgu9wC5gUAbnSy15W6UVywXx3RrQNcAQsABJt7tKuZ7jSEBr4kAfWuy4Yar2R/KZqAzaFExrZzxK9VIah71ZUWjYK/BgAAzFsMDcYYCEV6r9Y9PFUHBALYuW1TNKt7rlY2HUArYIJ9EhZu18OrP9cvhNqNcB4eZRizV9CI5liOqCggKqN2nwIzx0PxU74dAnolYC+r+T7FI2PAXsGZf/VnBCB8fHExAgBEvRvWY7HTHgUfAQAsFzagAQyYGoYWu3+1bUepk0Zp3ROAAAAA0K3/7jKa+CAmAABQyOLzl8wAIJrzGQCA5RejgY5fADS/Gu6PbqM9DM4AgMkKoAE0gFCH0+nlre1AGlZalO4kAAAAAODuTvCrMAAAAEB3GHAUNOBdIQCAB9rp46Ln+sXbys9yqqCe8wVg9QBjAQgyEIEVauo0X0YAshEVAAAAAACA3zQg6NFuR6ouxhsNeAx8TgBwUVkowaRCerVyY3wCAHgbCwC4At7Jw6LP/MXKGcRpFVTHHx4Aqw/oaScDAeBKxc9dpO/ub6FQi/peJshAtGYAAACwgKcDqwY0jWZeCgA887uA7cdjAVwBAK8JADp+WZOsz/Eiyw7ipAqKSh2A1Q4Yo5MCADSBnO4zXcteZX97AAAAqko46uH2aXoMAPSPBT8ZAIMegQR4NfwugQWYAWBQADbJktD78iVH280jKsirxEMBYPUAYzRIAQCyyvd9KcfEZmFQNA1b3xUNQO0DAAAAAMh3A/gdALSvGhLg5QtvFQAAGAMADLEbpY7t+6gJtAEmD1IAgUv2sEpgjJIu+7QAFAAAQF0BSANAv6sgAN0/AQAA8BcBDLEbpY7zb9rTPPAAAKkfAIDiiyz9o+iio7dMnwsCEAAAAAAA/FUA3ldGnwKKJxIgngIAAByxe+qO/X8AzYAWwA8oANL68G179/scMqXP+XxqE2h5odAI5QhsmVCvEgEAAIA/Dlo90P4HAABaCePu94rkclFEBXkVLzhj9QBpYxWAAACIMPhJ8re/EurJX2EFAADI9goAAEAJApqs8jMtz4UCI4F+DACYw7kMgDEAXgiry2qflXRlUgXl0A481h2QYxWAFAAQQ3zzMQ/Hpyk87GejAIAX4mIPAAAAR4Gj+e8pD2WgZyNENv/O48tLBOfimymAUcJQAF7YqpPOZVZatrAnVVAEfjhAx7oDel4FIAAAwJ9uR/FoV4dGAVWzvUwdGP5tAAAAld0eAAAAABUiAvTvKvBJAM+OUQKAncEMftiKZWe6sJbKpApyzvYA9IF1B/RYXQACABAIGrqKRc/B9vpUAQAA2OoCQAAAdoTe7Xyfe3VQgLMSmi5Ww8s74JkfWgA0MAEAXqjKaeuYZaooTqogr7QbQAcAsC7AoA0CAADwiki6R2FeC8AIwST6QpiHCgBAADIGegLwE5y3zQH7V8XvigkA4MIBNriqyvb5sMRDuGCroEZTN4ACAPSh1QIQAACJxW5UWT0NbFsy4MFrGyjwY6sAAAD8/oUEsFwG1AFA6QDviYAWAGUdeAAErXvejv1+qARAy4EIIODjcbrakbaWvTRvX7QH0HghCgAAs61CIAB+HwAjAACgHwAUqxvnjtV2zIJGQAcgQkD52HX1YlILt4F4LgQiFAiAAOR3AQwBQC+wHXZXAQAArAvAA/y8GjWfXuuwoAlAA3wiewDwenFy2M42tDDGReRTm0hBUUSJv91ALG8kTm+opWGB/G0VAACYOgGzqQbYUV4BfAT8vhqNzy7rKIwEOpQDoFVBDcB9almkdpnT5sMipLMAqADAwx0AACDXrV5JOGGFoAHgTwHALwEAuAdPZ2dTAACAkwIAAAAAAIreVQQIAAAAGR1MmTVNQ0pMTk1BQkBANTFIP0tKSUVJRktIRUhPPD1LRFtdVFBVXVFJT1NFTD1HPU1ISE5CRj9HRVqYi3P762y9XiItVoEL/P+wAAsHICUHQMMnA6DwxOmw8jHZtwFnny5SmGfI39oCAKBxhgAQ3x0AAAD9X4D/5cFFZL4CAAD6MV4hAPACPnird33nyToue6NkO//85we6NzIpVgF8AgBgmm6Xeo8FAAAA3v22rT3yb1RbTu6/2AkABWirYAfQ+mGB/yUAzwUwBF54q9ZdPdrTFGnp1r8/f1gedByAlJQ2fFIAhPrzN0Z+D8kIDjVkOlkqUcHXGQAAIPhs2ADKAdZvC3D5RQHAfw7oAADg/oxRAVQBXnirju1z57pG4YgKhhduAAUA2BZgcLoGoAQAwN6yC10dxgG8g8EvcwjwBAsAAAoBAAAA+EWAqgEgS6AbxIgAegIXiUUoRQM4wAJQAF5Yq/atqcpQY1CyPb6f3wAOAIDzgGxiDViUAAAHdWYNheBMQiB2uk42y0ZqceLLAACgRAAAANAuAOCtwe/szLHSNhFMAdi3AwAdmAOoAj4oi3PzcnDRxTmpwkP7AJqB0wEp9zslBQDoHNSkM9cj29oCABRQYQzg+Or5lEBQYAHAZ8HfscHxGZl3AArw+F0xDAUAAPenoAM7ACoDXhjzY+trttWkQoXf8LAPgA0gSNEpAACsk9POVUZMwA/z4leu0gD7RwAAoGgA2ir4RBvGfsM5sEmIAAB9Ah3YBwBeCKuXrtfgVK9d2CPt9ft+2CpAx0jJsAoAAgCoD/dBwEYZmCBYtfaHFgAAAADevf8fAQCARsFuEoBXVUoA8B0AUABe6CrWva/R4iscx+3639+BfWwHSMkgEAAAtE0zvdX9gQIAKEEuxrFPufjnaHTgVAHDNwq8ZCcA+JQAgIugAzQAVpjyY9f3YehreEirYO7jA9s4AJMUPgUAEBxaHdSqpIYCAADA/4DzfQ5/pnItAYB9A0BXlQCK2S8Ahq8CwEtxAAStGtKfM/6PXDAAJSBBg1BcZPOQcoZ3/gwV0wJAD9TzFmkAAfD+0a5xWJNgIAK8C4A/AFwB/Koa1n9fVzkMBQgKaGBg+lfzZhviZPKL1ij/tAAAcHurN7wnKCmAru9joxYD4ANAAvxMPJXXnTwAoNBGjk4EAFChgvqBly58oHncjN9vAtvwSKngO2OizxPw5fCreKASEkgBgA5kvXnlsxWwoc2n3iMOlckCfDWeAAzVYid3E30AFSjsGFDuowAAGgKABkJ7G966fr3o4PjWlydIAXC3hVZBL/4rrgyBDAWAPMs4QwEAAAUIAK4HAFpYjfo4Tkj5hfv+qC9y4PEAAP5aB4hVEoAUAISrDzXXUXidpQAAHADpApi3HQBqWgoAAICPjqUBADzNX5b1XIetQIP3AGqACWCEAV5IzXB8i0M+0vbzQvBhBwr4BQCgxwKIVQKAFAAU6+xUCfiPCSZlQhsQOwqgAACgXwDQBQAQRQAAAKBeAgAHbwenhoa3BEAN2gQAXijN6Pi1QstPXJ866GEPAAsA3XSAtIMUACD0agIG8NGgQuQkUChY2CvgawEA5lQEAAC+hzILAHionYpFMCsC8s8GgL2ASWgTAF7ozOz4FTO1W1QNtejADg4ATUk7SAEA2hcRdYNv20YBAAD4X0mvHrMB/o2a2F8EwL/xjxIBQd/eKABoNbA3AcsJTkCbAF6oLMLxLUFsTXJAeAq+ARTAALOnZB2kAACNEoGZoJq3BkywUgXcRykCAG4rgvcHAKBfAzjA192OCIDnBQB8JQADIDhN/gvaBAA+mKzG43XiWlxUjft4D0AF/gAAPRMBUgCAsUIINZATKQAAAMAegJACIK+UKZnj6iIA8AqggJf4AiNIvZUImBBAuu7EgTYBXkgs0uMt7tJWuDo6vmZuAAVQwAKglOiUFABAMwMqift3AA3BkMZBAXsF2AoAeD0AAODVAd6H7bgvEAA9XgbAHLg4AIpOsBQQYHgAXhjM7HhLUeUM1+36p9oDcACcBaCZtIMAAGg5FVgluT7QNIADALTTkh1Y6CBGwGkJgFJ0K/YJ4Oz+0dYB2wXeihLY8TLEFsYAXsjLcDzldOUJT9v9Vj9swwAPoHhgEAFSAICfbwVXqNcCAxdioX71m5VCAQDgQQBqkwAAW50AIPGrRuAUODHyMw4LhgcAXpjL6viVZdZD3HpdcOBxHkAzaaekAODE8TSgNO8OAABAGivrBz2e52pCH2PgM0oAEPxXnRHI+olEYGYFOgHuFSZsCHqH0xYAVojL4Xh9k8cO985nVQ8dClhAgKlOSQGgaL4MBFHEfxSGsONNEihIAIB0lwLf71KyPCSYCtUJANR9Pn8nANKCz0F9fhIaRJ8mo3mCBz+VAQS3ImlG3fZg3wC4ADyAJKH0b0q3d8syPlwjAYAABTeXtO4SAAAA8I+rAFCWfhSog6qZYEdxk+QFgD9gAPS2UPGKbcLhmgEAMpW63rPU8vqTMLY0Yqs+qYACAIB6DysALlsCLjYNQlJfz+OrAmYjtgYrHPquAMDlSAIsrUcgO9+zz3YAMAMgyzBv3Tk2kgef7wT4zp5QMLWKAED8Y837n0TPy9Jq1FAGgvhZH0da/gh875n72TEbIZw3PsVY67gooPbFBgBMt3uyuJknugk3MCYCogJibR2jAfWboivdUelt2yZ5ur8CoEJBlDXgXkaflLMMDRcj3FbpicC8rjSeJ3c3/maSBMCWAZo6W0k6untr/xIjUjewXwCAyL3R0yAFWFw1PaulWR+DqPF9SQAgJncLq4lqBcREbpW2Bh4FNEDN69GVIvMCil8JYhOxHMBopHSXzho4+vjCPei79ub4A1a3DABeClsN9Rg8tZTeEbkBvwAAb+aecyYDMGbaNQAA/t4AADXsAPxOCFsGgFei2/5q4bRhVAYMBXv1NzwADYYOMJdYuo3NSXSCD0ajUGci3UpvxZuTjlaD4CsA/brPAAA+epuW1RjddZXe4AZ8DgC83vtIRQaAu1UqIQAAf+0EAAoFvBUg7BXgGpzdtAQ+CY0FOcXYq4AanjucHg+gv4LOGtnIaRksFtJeIEoBcBnuAf0NAAD+KVtJqzG4u5VpLPEG/AJA4o0+GpwLgMhZrwEMQLfsFABqxxZwlIC+EfA3sF2QBF4JDXBmON0SAP93kFB3At8FYEKcRPqPAj5gZwAOfD9PAJ4p2+6SNq1byUZ8A44BSMgDkHvPnAwABocrAAAKGwUAnqQAwL0A4B8aBcAXaI0gG9pkphhqR38KmHDON2EBc5YAEp7/AjZ7mL2Mm025WBgKsMcIAACeOTvoytg0slRkCTfgFwAS8gEA5uhByQBEPp/XAQCgzmwUAA8Mm5YqyE8LcOlbiQAAsPjfIyAuI4LguCFACUzgYbueXwCU7dwfBsD8FADG8B5h11UoYxAf4C1rAADe2dpOOh2/OEq2vK65AZ8DAG/mqYAJQOzn15G/UqUrAP9OBABq2wRcKUN7GAWA/UXg6YKKYVhA4XQVbyEAB9eLCTwYSwiYhVSbkIAR9jMEAAC+CVsdmrV6RyvVc/O7AQ8AIOVDPjgAIr/7oQlIoPmJAABJ9vA5spwDcH7POuA5cRpeCngrDrZOBGj61/ZhNQQwAmDd8Mfwv44A3vjaKv377HdZhbFpD3rfgCMAgAWAZzXAATDHqUsDATD/FQAAfJkIAADYCwC4BhBMLELBoNTM199bMgpYu9/BoOOe1Xk3Aw3AVsMVX3qPAB7Zmqb+ffb5lqLIm+sGfAIASHN0TskASLVjCACAXNkBAKyzhV0FTROA++Mj2P/TQ5iVmYOC+oPk2MBnpyCG/06BTsA+YGdCqCeiTLwLEvbHPAAAHvk6GGP0nSUWtfgZcQOOAABGRIM2SAHgR7kLAEC/bQMA8Lk9sDcsQXGIACriM0gxA166FwDbAWJ0FoAXMMb+iwYwxygAtujaKr1r36fEVobIG/UG5gMAoOdYtQD5pIDBj4NdpACA6GsAADnQqdAkAQAAwEYJBpHgXAz+BtQ5zkjg2/LrBSAB0PGAMVaBbngmAASveyo8KXbHccImRtteQNsBAUT/FsNIMDgUj+Rdc39R0AgAgNylAAA4sJY2Kgxc/hLfdHj6jbPXEwCgKwAUKZr+PJM7IOnbDWgBegAqsPiBCSGOK8vP/59Yk1MaBiO5aRolCKToFgCA0lLku22hBQCA/A+dMeiZnm/LIXpIv2djXCuxBkSxey6YYadDyiMBQAsQQNvXfhgejn5K0MrZHBe229wBABx7bQcAqsDnFAAAIFBSBoCIZ0Gek26fBwCA+wSa+vLwq4N/RC4n+dgHB4m00Xn3BXgcjn5m7G6Ht8MeY4yyX1SFepjUKzCvg2xzRwL21xrIWWYvAeBbYASAz0AA2PcXj5NqIwM8gAtLAF6asvI/F4iT+70u+lzz6ABgBGiMTikpgILt5DaP+0UojokWAOp7jygAALBeBECACXwCoJz6JoDgFWwinZ4nAD0BD8BFPGAIAB6qsvLfC6TuTeV6r197HzsABCNAY6pTAgCvT5MmGpozwHTRAICYrgAAUJNwgAcMmfAMkCPJAAC2ejcaMCgAOgCArzqAPXARAP65qkzX/BonwjVTe27AGYDkBpmfSj4pgNlsd0KBRABbfQcA/L5mBYCrz+MF9ZcfqLoW1ySWHIAxPersPTqO7AA4ALZit58FPPu6wI4BAL7pKkLneD3kPFJo6b0BxwAkkvx0FQA+AQDu4Uo1QADbg0kA0JoYFalvFAcAgM4CtLp/AG5bJgKI9j0bfTivDHQOAH4Zq9POy3V/LOES6Rv62AMA0bwKgAYBoHUYD1rO2ptWAYuxVfDAg6+f0VI4pkIDAAAnLMBsZp/A7/VjAZrSy1TAuSIA8AD+CSvS9uNrf6el/Ce+BwCayNcqABoEQDXB/3lZ1Fu9Ro7bqQqA3AoDyCQQAADAAl3wOXDw9usA1IH+tQyAwgGemcquz+v3/tAlnjqPA6ARb/RG9gmACu7NQYc3h2oCoVuiAMQcAbwCZuvM468B1Ankta5pAKyCI/70DwAA/8wOsFu2bQQFAN5Impr2y2V/rEuGjuglfh97AGA2ciMgAIY3NZ7LXBoB2GxaAMLv/6cKmA8AsKMHKCXQgF9VAMOsULf9zQIADK0CYCU+AE9nZ1MAAIDxAgAAAAAAit5VBAkAAABoh30eNUJEOUU+SjxPTUVKVUtFUlA2N0FLPkNMTExKU0lRSzo5NUhIRkJHUFFISFxLNjtEU01GSkxMflmqXZ/ri99V7xSaNu8bcAxAIpAD+LnhQwDk975P09JxAWJgBwB5XigAAGAHwKcDbLGQAiNw0U5n+yQAAHgtHAgAdkiaqvrL7PfiJUNH28XvDfg+AJBMymlAAKk8f9yOiABoTuZdANi+OJsgYg+AHh2MA/AdAnaydKy3mWwCAB9UAPCHBAD0pnoY78H5uAndAABKACRiTvBF4ch++Zxijc4gLUAFgMMXr/AZAGDx/sTaoipAB+DeIHZsHADtfDX0poMdjhZ7IADeBqAHEKG/Gstn7f00+e/OD9XeKAHHBgD/sFKfWwAAEIA/pgIAAIBJ86xGYNkfZR65oL6+Bs4Ap+qwzgJEsXsaVt7OBMoBsEBKC+5q9OAaH7cu/fOprVibQs4O4ACu1I/ZlQElA4a0Z5owcnn/rhMAADqP5wO6ZjgVAboaq0XfGvyubVNR3EriAaAVa4BGb/AOgHJ33V2sXJTTCsdFV8bvn+RyAAAA6BIARLT9lwBqgN1f7acBB0Q+LQAABGu/RwAlABgDnvqaqP4BPl/O11te4C2wgR6NhnyAoRn4vQgKgNh871RoMxaA12gAJpdPRhyQANaHOzAc/wcAQOIA9csAHoqaqv5O4n2oLdOF3eweewALqT8bnBIAkL4rLEEfA8CvNg3QbGlFgGMOBwF1AF2XyvaDQLqaQWP4g1sAOPe/IjJ2+jUBACRmWwF+E5w/AN7Zmrj+cShryrzSb7Wi89gB6DCCwp894AMgutskZogOhC+bwOl+IAXUWgMAvg4GpsJjgN8BE1Dn3yyALedlFgbU6O8gAbAHwHsNALIDvimbhP5elD3vLeuvryX3sQcABTBgjgAFgKA5HBQRgOObA1dfQQDmFQDgZVEBcC1gC8cLAD4vLjYA9ahpAIBdAeBzAEAFvtmapP2dlfdlFGp/bi+3jwNYMOkIDh/Ag2urLzemBwE0eTwUUK1eXQp46VdowGhVlcEB0OgPAC//0+016AwL4AqAgWzlUQBmZQBeiVptnQnl2+Ty2pt5AGjFVDKyTwEP53pperp1bYYlCxtTKqf/u0t6EQBE6huQmIA/DYGLDYB9gHsffMEaAPnkvaH5MvfjOUWADuD43M9ZA3GnAKAKPtqaDP0JtC8T63VLnscBtGID6HkNQH0AgDwh52nScgMM0wCP63EAAABo7ACu4sYOHAAAKSoX+zcAwAnQt/wnD+zkklhMPAAPRgAAXsmaJv0OmUMt9HqrN/LYByisQSdiFYD6ACg313lICSuRWogV/GmDNwAAAMypAsSm1Q0AAAAaXxEBToDOR+BpAA/nbgUA3lialL2vmr5clPWwPcsNOAKAVhzQyamfqQBg4afrDvy4AIcnEfhOxc3eAIACKFsBAIj4ZdgPDQDvOZj9egEA+xxg1K9iBOAk4J+tge2JACQWABapmrSeF8VfesvVRVtyHw8AG0BPGwEfgGZxR/bWPgAIPRXg6qWmohoAAMDZOgHgjBCapT8BALgCqZcCXBz3r7+rprXRVef3AwAQ/lZ0ALIAHK8bXx02GR9AcgF0SqBIoUKWT/w0MRr4iusJBDgA1UJGyuKAA8CvjEGNJsDzAAAAX4cG3DcA7Kwc7dN386BLwEIDDCTUchnXfY/WhO4KrTuoU3WUAGQCbF/UKq+TBgA+RgUpgPvAoWY1Ec7rAES3Gu07Jz6wyw6wiUoDQKS/Tw8mngbhh9R/RsNZombXEuWQZutzG+eM7RToFQCw2YF9qlh5AbouPPFAOq8C3oQA2mrbGvqH354X4Uf3H/oAaATTn+rUB8BZ0rLrCI/XnHGNzXkvQAp4ywa6eCuCOcoAowOgn4sy7gAAyjACIMGsznZ+HGADoNcnAmQDvhrbTvsnv/eBxqdaSV0wYPqj4fu03EXlQDECAICnc73iuAgeOgRQDvhjBMDvdBfQEX6yQjUAGGkCOz0ATgJeCjuc9id570Hu86AX8B5sCQrSRu+0AQBgCT79uhSKCjx1zwCAaLdVowMosclzAgDYV9hswOMF/B8AMAeOk2D3GA0APro61PUnu+UlBt3ATfGgg4EDOhpdPgBAE6XGbMQBZuAmEwYDAAAA7wQA4HpdeY+eBYAG4K2gcwGd+7ofpJu/JgBowIOD/Rwu7r0UAL55Olz2sQcTQaIVzYMH4AEAYjYypQDgAjd3mQogET5TlnAwAQCAeAkAAID63d4l0O8AmBBAlzQA1OJPlynQPfY3ANiAjwm+CJZJAAJ+2TrUdYUP1b1LtFOa+8ECCQdAswd8ACRoNfVn24UqNgN0jbgozWwFAADmVwAAblBVxB6AAkBJdgPoCtE5aXjtqKkBUIAavFrTAcgOvvk6mHv0zeaU57o6DzoImDTzDB/Amb2Mw8/7aRaJYZqlO7QUzMZZAfiqMME+SfAX1RMnAJ6tcsC/8sxVdd8aAvCGoQP/TgTAqQh+6To0dPmj1qixrRc92C2QsICBTp76PoCrT7Pe3yGKwKKCaCcVhmAWAHsFqLdsKA460afwCwDyXgYAhrF65JYlyyQA6w4ARh+NjWEB+Oe2QQCqBn7oOpQW0x6Y7qLWLekHCwSkvjYA2qCAOzIR9wsmANOw1AvkLsiA8BoAAACwOuOn3LD9LkFN8jkA/GgG9NVUF/xhAPDgfAoASAA+qDqUxnnNXYhNmV6KC2zJbOS1BahBAF7qadGbvwHUg/MAAADAtaf+X7xtrG1DgMuAH5GgBi3sc9SfAAB8C/CwpnHlPCx4JMA+Ud+vjiQAEAD2yDo0N/u5NdBbtFtu3d8HHRRManZSCMBpRoNgxS4LwHag86+TCEo74B7k5fWhwRiQZv5f/JoATweo5Xm85LaScH4GAFhA6h3QAA0Erxr7z6HJD3ow/S4A2xNAhoDMgKcY1e3Xy0fvQAsAQIGkpKevCgAAAHAsvNuH+d98NQCYee+Fi3AADLdx+C9FHlAAqDJUBmPG4rF967M9W/FrsGipB4HQnJ1bbfAc/AAHhzrg36PzjuW/a6wGmNHMzggCRL/LA6MufoDpA9DAoqZQMS9D0Rn7sTp0EikBAPk/GSpxsS/BF54+OugKSA1lOAOgwVbEtQB6att2/b4fOoxg2vcudA+gAOMCEINn+AAg+OjNf1kgxqGBFygAjC4JAIilgWeKElzBAvi39wSohwPGAt4G8DmMA/gLbpXA5wheGttO+37dFNI+rKpv0QcLHSAHoJMs+z4AONTNSQFga48rAIIw74sPCqCfZ2JvdgBQXVERAPljO5AAxP4CALzIArkcEyTAzAL+GTswvS8P6bQS2/eyPQ8WBjACxBqAU58CAFr6+wUARRuEAQAD4COAcxQAAHhVVwDgga8lAKCD19TkoFDAqRiAqzmMyAECninbVj2vD3UQ6fviKetBxwCmHwOrHACAgFHph5AoUGNWSqgwuGcA/FcAIAMS+sf9K0Cvbn8TADQ7BQrgXwIAtGEAHilbFa2v2zGt7o6dCfqNz4NWAMxG76Q+BVAhTPx+QQBI21NpSvA2VxCw100A3irsfwAA8B0NYOFVcLOsAxZ4JgK8itEDwAOe+NpS1dfb61w01i39frAAMOnspFQAaLNUurvSNE3TtOJkH4QcD3p10/flBDgB6Hr7PNrgBICvBABduY9+OWv3Cob8FAaLFAA1gHd8DkAAFH752h57vm7zYSGy7pN/H0ABXgSg3EkhgCw5yspPoiWXCGkrRICiTPhSAHA2AQzPPFgXSwMuSgAsWF66LoCVdr7zNlw5/6W52E1woF/wA0hAA37p2h56Xk/6VVqJnYrm/aCjACNg0dlJQQAAx6B+x8UBbwQAAWaTKgsAEBMcteGvIAHQx+80AfCtc4Oo1+45YXkqgR1UBN4BDV752hrbr/cA6XFbTqfvBx0FmDQHAQGU+o3rVkcB+FkGwYuSoysvGduvMcBR0rdX/RYQy8u0WaB+vuIpBinvcJngYAh+AF4CCh7YWlWH4WLuc6Tb1xsuUBQ84E+eNihALXFQ0k8XhgK52TahIDdGdANYuwS+Qp8GRlwI4CIRPmWIgGY/jyYAOOmqlXCmCwm8osC8v2AWQsOOrbekHRdPqwQcwCsAVig7EMeCj+lVR7qqvh2PBQYo6IAfQ6sAAHrq5CoHfQagXu2VgjTSihl08KUVAAcAAE0BAAKOT/bAT7MAfGrAWw30HD0BAMMCEqADBLHK1a4Z87GwzQngEP0BAuiXpIm+dm6ltxHXlQAA9UvR0EAqAACehU8JAPA7sBzxGqMXABwA/C7EGxS72ISwBQgo33PZ8vK6y0FuvXw6dJ3tVQEAN4EAo4/hPL4WmBX0KQEA6BP+ZfsguT/8GkgAIAAsMYztZhvTHhLgtQH4KUAJIIDbwrGe3f85GAQt3EVobh7/j8JQgDGCn28FGDEBdoAAwAGcn+8AAH4lkaJWle8KAADcAjrqWjHHd/z4lvSJce+aeYAG/gxOCckAAPXkxwHM41+MxxFub/5/xSFJAgK5QNebnx4+AjBcH+0XE0CPww4Feo4k7Ph+ggUFNEA7m29Wf94OAOgAXsqakuNve3v1FWy09BYK8MAAdHp4EAT1/7LHhAIBEAAAgKstAAAA+gDNqQD1yjIAAOVDdeZuCbAvre0YzjcTHlGZXEwo1ED/rADA0AAeqpqi47d5vMryCy37WwpwgEY0zWTQI6XgIDguAAAAzY8CEPfoOQoagKPA6yMBhl8HwE13NY3vi4TVyGzyXEAZADaAEUAD/omasuM7vr2GFnL6xd98IAAWDkDmEAAAkAMBAADIAm4HwOtQAQAgefH8A/2nUmBqWidUiWLlPjrEnn8mgGhXEQC8fgABXI4A5gDe+ZqY42lvL7FEJv2PfbAA2IBmflKcEgAgR9AZwLRDwEFBMAEAALY/AR6RrYOu9zc7wM6tAhAg+Nrp+CBsbgKr4J8Ah5nykti1Ag4AflmbumP5x2VSUVnpf6kHB8ABSqMPNQCUKoMgePgJqMUfGxEABGoeAACA8PjUAX8XkUTq0GUAAPt3fQD493rjSv8EANAmoAEc4F4BAE9nZ1MAAIBPAwAAAAAAit5VBAoAAAD7c+ufOE9QTkpNNj5EWlFPVFBJTUlLST9IS0tOUU9TVjZMNjNHPDxQODxMV1I3QT1MRUtCQ0hFTTU5OkpGHvlaUQfRdu0hSqv7n+pBBxAPOg7wY6ABIHuMjceB5qX8cJJeAIB6bdVkAgAAuPSjAP4MoEAQ+PIzgLOjXS/gqmyYD3/XAADDI9Xxv8eABJ6ZWi2P7k/XGqKnZPuiD3ZlAAdc8kcmpRyAUoWTl1G4rBkAhL76LgcAANrvBOiRAtB9wrYnANh4bQkA82/SVfh3AAqzDRfYDdjJKmqApCoA3qiamMOKmSc09OvmgMUBH/yUk9IAytXTVWfJCgUAAITXAxcjZzysFPn7CekeaM/HLF2bXQJA29UAzof5o0SNfwAwKm2Fwk7FFQroElAA/shaSY7AKVxdhz7r98FWMUAeINEZpKAAkMOw9T/Au1WFKkVQ9w4FAABSLIAgoX6L6fchAPTNT10MAEk3Sb9qXh7VksCiMrgAXgAWyZq2g8joL4uuOrFf9XcDMAUAecBBJCkpAJhEKE7j17XARJLtAggpEcm/AwUAAH+8XaABd0NBn8vwoPyHdwHUDbzwqXvX08tF6hXsDPysxP1z5MYHlQSLC1DICESqEuw/WXLj6VZtANyvR6ECmtfWANQ19HEejnlbHgQAIm19XwGQAPyujcEzxejYUwzgdwAKnziNsWj9XPSE6HF0AI0H7y0KKPRm1wAAAAeA30u1IV4Rg17PX1+gBAD4o/WnSAAAHDdH0vQ5tMc+4CgA4IsU6Q/ZHh7sXLQj6P0+6dzoB8/1Y8KL8Eqcv4tclloANEe/3O8EmwbKQgxGYIi4M1HRaS0FdQAaiovo4Ogu6bFV1b0UD0o7gFjjofEcAAcdQQHHC4aPL+Znf7sq4IWaqDR7A9cs+HC7gQIA6L/nUeFYAAXRAIAfB4Vae0P3KuA4AU74J5+rCQB8BpiRFw4ALgL+aavYUbfMVJTSRuc9WBYgNhw01gCa4QOoAmxn4sVGD0BRDmw6BQBYSYQMAMDHMUOYBQAG4+Syegjw90QiWAE6gEm3owAA7BcAsJ5jWAcAIwzeGavEkRslFh0FONoPNm0AZ8OCmHTIBwBVeN9Hf2pEAJwC+G4DAGJvB24FdDRbW98strCaCCyAhxNIgAD+BQkH/RggLNLPcQN8eEYkACMM3umqyVFHqGEaaf3vQZsN4DweYNA3HmjQBlDgwNu4DMVSABQVgDMDANXRQIUFgALqtUqEDEC9LQEAYJjA7wTwBYEXiavwAFecywCcMeoB6EkBsCUAnrmqyVE3KRRUqNM96DaAs4ODmBq0AXg5iFmXqh/YFQCuJZT/3akA4BNSATsBAaDVEgUyRbBJAA7A31UAWAH8Tr0ggC92BIBbvO00AVgAlACeicr6qFtNMI8ehNQvegB1sBPwB1JKAXKuQjDp3RYcr/iTKk1MFlgNVOBQTguwwiuejfwkAC7KAJzA1xLsBCBiBmCrcS4UAPcA/miq8cGiKDI65nveAdSGg8b0o0GByNTD0aeGb+/dOA0+53++phWt4ugDz2EstNxOoVZhZxFwWQLwe+tGAwD/FQQSwAuABV9g+CQAFAAeaaph/+amsmKbTb9mNkDrBgl/+mpQwEUdcKEvewGAmxUoBVo6VQ0bQgQ3g/70iuFgAlerjw0WYML+XbzFahXyLABQgH0DADMAfkkq8FG3mqmVKNY0bsQGqA0SjUmjQQFXpAqg7zsAgK0RpSxAC8k+JRFcqBCfScCjQIPvyiIksJvgqZFyspUUdgPQoYD64X0BncACXkmq8NG3tzBWuKFoA9QGCf8AUNMHAGBAKb1nLwB/OlR8VgDgGxQAKDQzLB4IddeWzwPc+gm2JfxxHpIrsK8Dn5EF2AnWOit9AF4ZyupYN6k2jzK+Jg6gNnRoZAxQAICihH5YAOD7J0PdcpCCb120OtjHdbXRS4L7KeA/p+BEHgm8AQBb/AbAAR4JquCYW8N0r6QgWXsOoA4WwV/AAxMEAEgIELwxAEC3BGQ9AGTtAXhXiPIIvopxpMI5QRL3+pOIxURuSwi4GEka/A54JQCQAL7oqemRo2CX6AH5B1BrPPgTmQqgdHhSQTUevJQOAJeTPd2B9O1Au03+xHVEWuiGF1Rj8XWmoP8oHgAwQRfK2CQCzw0FTXhY6AA6AD7omZijexfC6DKy1/d5pTcyzT4BAJrRUzlJDSkOD/FbyHhHAs3OMDV1hSLRy84DEygG0GXAdvQjk+LkeJvkkz44+BrAhGHxtgGgAD7o6YejD67qjIp2/VYfwNqwoE8/fAFe8BwPBGxsACjdibBpgOe8GunILZixqYNieB/AZRF0AIx91wUEoBPJyxbZSQQ/AWjgV/wboEMCAD4YqtnRR6d9RXZV3KgdQI0+/EEFgBo7oCaBJZGopLe7JLCUhlkhOQpFSpGmZTNkncBXZ2RoALR/7yJEgrswchDRzsBwEgAgCXYTuQTA8ClnAT746SVHjKl7iYnoPwdQayzwB82iACq+KMrp21MA4KqjEw6vBOq445Vdk5tKMmt+mJyL5wHoYt74PjWQPs22npeOxtIlgJlPYQiAQgJkPzxeyKnD0beczhXVRU6jB5AbdqAxCUkAxRwmEAP+swMAVhJBVg1kiMDLeZzhHzHSl87KAP18C6D/Lp3qGqA3oY6n524DjgA7sQkz7KY0HVhAv/NAAlboqcPRxya2Fb05AOkHDMAG0DgAClEAgTZwrXmlZnHw19DAxIUEAKBeFtAwAHi91BoBF4AmtFQ2gIR+eg3gNaDroQA4JEaBLy+A0C51fR4WQBccyckF/J4aYHe3d9gG+wAVEQ9ihf+6lOD9w6gjGmS7x5+xQI0GA4V7QP3IYidvga7u10oH0HMJJgQA/J4bDPdsdVgWOpB0ABjom6ME/5wEnjSXBx5oY23SdYI22qgTwDzdHIbH2q/yvyfNkfKVOgEx18WCzkMCd0bZeDg32iqUkXvpS5b+AASfS6CPjvw+9js4eFTfAD4SAFC+P219eWfb8bILBiqPoQIAJqZmAML61Zvf/q4BBeA1yjjAAhSpIpqPzvUfe2tgHx40vgH2C4CByjer8noh6HiCCPCFTSkANU1UAEC+lM0BgfGTASxAB9J4otX+WE7SXHTkJ0+lXvACyzw6gAcNcm0AKABAUDVzNX2iglBTe0A2AAUAVH1IVKAZtzUEAADuTEz4TtfszJ6Fv+e8AgAkDCvW52O3fTu2twF4om+APdQDMIDxt3FsRV8ZSqtRmtXpuectAN7sFSCjQck8mlxsCAP88/nhxngJcAYBBDve6iO54lj7gE1ogcU3gN43AINKNG7tO+BuezyZBlFzSb0lRwWm9goAAOTbLQAgDfN6Hnz0AmcGD6AOkgiUcR9XfOspDkRVxuu+QLceEADkcKDkdABSAFBQ0++Jkj61yQC1CBtAHX4eAQAAsVcAALyPtgAwLyXuPk8DACCNmJB/5PrOJZsS8KoAtHX0Qt6zY998/Dm8XaEHim+APe4BWpCbPJpt1nUsvktKgA9VJx8ACGwBAAC8LAAASHldIiQSwwOArPQ6LNTtXB8esJAt0Mof9hqghZcZuv3Wbme7n18OqjWQJrBWb2pQ6lt2DgAA+FNbAABk6eE3DPAGBYCTBSy3egYMUsen3bUJNINuwg5kOAm2E1Ma33kf6e53U0QU4tRdp6GWJisAQH3/P+8UNFgDm3g97ikaWJZBHduj8Xp/ISMBXjnvMFAZvgLa2lsNLTNPDdFDSfQNcwOwFVC8BYB0ktFVAAIAhVD0jTO/K7qzFByXHaAG4wAA8kWyu6ICABu7qAAAaNg4AZsEEIUsxJvbBR4wfHXatMnHDkjAl2RHRwGWmtt2LSnuqrpHlOiX7xuA1wIMb4FGkA1Sv0EAALB7NuYIk1OA4OICqKsxAQC4KCG6kgE0RI4EgH8AjK50vowGKrJ46dH8fTSLCR0YCrzuADoaNL17GM9ZXx/8AioCaOILaQFRt2VAJUfnJZ9BAFAC9MMdDQNAoSKoK5KLBHTDVyRNcGoNVsDXACS9nN9P7PjgCLaFAJKih+1NAizNcb3OBucerAMEADKg+8dsQPncz/1i7Z3HsZYoMCj9Yw6NoqEgTH7AReUnAAACJL960j+7bB8cFlAQQAM/gC4AOgCCRBuoP2iy8EBkqAoA3gCHT+JYpv87GwLlIAAAgPmFF0AD8AIOXAMACbrp20qiiUcd8bYWcfsKP2gDiZjEJKMNAgAgL+35whHzUIoYPpgBQpuFARjAvgF4/0l0QYN/AK9P92UA/NhdRQC7t39NAAB/fACADQB+2dsKfsrcuscnNO337oPdAgGTGKTUJwAAYOkLwTUAyPsDuLyuE0AN/ADw16MfwoI94OsHAlDJi0Sc57lFAHD1FbEGCgBe2VsJPkrbGaLHRL//PtgAOKYmKfUBgAfAC/8rw8ANWn75XCDg8clZA/xShVB/Xx/1duY2C4AC+H1bPpYOiC/0uwFgjF8BAHQ7BwB+qdtKvbX2oceFm2lf0QebIDgmMUmpDwARB5pXBTkRhS0VAPPECqAO2OcICRgB+7ktShEB/c5mqATMKiMQAPD3Wwe+idsq/bV5U+PBHblfex60gYRUg5Q2AOAAlT8TikMFtg8ClNkeAFxVAHjPsQZ2AMgEXpENkF7n79eAWekVAMAVLzQAPnmbOpvoMeJrg+uXnBsABYBXAFAmpT4AEAC1fcFaXjaBacsEZgYhAICmizINANOMVeObABNCSxtOTCEtH1QdmxGiEgHQ/VUA/lg7CD6qeHSIEzqh/3seFICYxCSlPgBwwM2vsGT7LsDxLoBKGEsVkLamX95Y8O9V9xdAJKx3nSABeF0FaPU2HQD+hsYA1hibtjRHj/7qyyT1RfNggUBMZTLqAwClKb3rdg+uu9sNvB7+RYGO9k4BFtyPbxb8eL+UAr6AnRsK+v1q7k9H6pEAjvhUAgC4weexMgD8snsCPllysi8YauATkPs9a/a397NUNp8V2KxR+fTby7RwxgxXctCsqA4AFEYqAV/wHWMAAPS0nPvnCMXy2wZqpEWpHi9O/Hs+9/KewdVSJ0D5cTk/Vc1fn2cC0DiOi2C3+3/BJqDjcQA+wu8FADSxGoT7di7tcQPgAAC0AESfVFGn2+fuDJtZNyErLmG3sDAMwZUGyM4lA2A0nYF0ImY+sqxA+TU+EwBaCltRxynF1CQm9aYW6QMUWNbgC3E4QEZ9AoAC/N/LEOODA5gA3jlp4ACAA28XIgDwa3SYAABeQgD0CQDeZMS1UwkA6IkbexHgAV76mpDjlNN1tBg17RO8D4ACayBgcuoDABLoWwQYAAAgU4GfZQBIKQCk+IUMgvoB9mfldQD6lMwEBGDz9gx5APyz/v54JwBPZ2dTAACArQMAAAAAAIreVQQLAAAA567HADJHRkdET0hKRko3RTVHRD48QUlHSUhDP0k/RDNBOkFAQ0tIRjxNSExPTEpFTUpKTEVJRj4am6rjKss0LNJl6c4HuwVw1kAiBmlvAAAAuBbQczZAOcBxeNIGAACw/QDgNMAC+OsxBuCTTuTjd2u17QAAMNIBLd6Gvh4A/tlaEcf0p2MQM8m358EGA1gDhRgmbQAAcPi3U/Hm1QBKAOak0VUAAIDjIQCVPXAA+1w1ADhaUnYOQO/fEQEAoOM0srIBAN75mqpjlWXaMSqlHRkPthnABjQhJhltAADIcPgSePNmAgCAzeFkAIACBncBmFVNoAH8EQuAEVt4W2BSuW+VAADu2YJPYSYAnplaFcdTtr5COEn7qWnZgERMUuoDAADwjSqAgSvvGSsvZAIAAOA24o98QN/nABZgP6UGQEE/PNfAefPVXAcALO/v1wMeqZqqozdXR4hEvLseAHgbEPjgtAGgcAzEmppzMHxTXPOJCfT1PoIAABDr79sjmEt0oYACtAnYH8cwBKBvYGgCmwCs/kKbAQAD7Gdf9QIAvqmahOP4Zm41hjh1PegUYA20ISYZbQAAAElHcL8vgC2AfvU+CQBAAE+0F3CGq56wAJ5zrA8NMKP0yALeXH4AALg5de1f7AAAvsmaDsdVmtpipEhqogcokDagwyTzfQBACQwvCY1/NwAzQNlpigAAAPNNWIBrhl4Cnb97RAIYs+V7Ecg9dnh0Y6IBwK6l2/ynnQFeiVrpjqcVU7tKWC8AB+iIQer7eG0Hqgc4jrIGAACAf2wBqHfz8xS3A0D0fgfgB8D6KhwS2Jy1XCYMYwgRgLn9bl/6kykANnmalsfTiqkcqmE+HQvAASCdZLSB104FskAdx7YEACACut4CYMagn/aT+gw4rkfUCNgtgMuvrWEBcr/HGvS2fVcFAOCx4etLAgAEqRrrz3WTDtdIIIDawgIt0MZv/M/U4sU8uQWgUwGY2swiAEAd3nlSAgCX8VwF7juOxoHbCkUADK+D3s59Dhg0YsrihQtm0w82oZGrPcbxwt5mzHNITpM04Pj/l5fnZoDMbHz1WgADMLLAbM6CN29944ADjs8AgPqpGgAATL17Gj7roQU+JgECklqRw441p0k5neV9MsDPXWEFANx5PtGrv0aXAMAogMzwHdDhDQCNAgC6SuO29/LtYyNf67Z2twdC7n2ANuqClERLlpKZDACAk0D5/EBcFgErAEaPAP3XAwAcr4kDAFaA5xkAmI8q/Duyc/MQ5gkAAJ7aqqG/14u/pJilvRcgbACrUOgZPp12AxTA25kAAADAVwUAgD8mAIBm99cnGx0Qhkb5CvYMAB3mZQCPnzR6R/21AFcAfsrqkz4vhz8Wkuyv7QcLcPRVAD+jAQAcwA1wGbMFiADfLwEAAF8VAADQzwle6bx5UGBWAs4bzNMFsH+HBgBequqb3pfDH8IlS9aDRYHEGz6HTwEApO4TwP3bBCiAGBXAaXAaEQH8HoD30GXgVIHFD12C2g2rr89E/AEemuqpfi+Hj6kgZ31vL+CZjcGpj9uMAgC4ehkAmviqTGcA2NME4DFDEQD/APmCuQCckwhVoP71LZoAwnfb+3UjAL55mqi+x+Fj7Fj4X9QeCLMxTOrTP2khkACo70AAANAdX16GEelUAJjvAOhMXxLgOJ4bHbzYJADYUQMUYOsYGRYAwDNspXUJFgC+eeqbnsvFT2gy8dXQHmzTe+bw0ZUYFUqo/PxBAQCA0DX4jqeTQwAb/QsJTCiAnW9FGijgba/pAxbP64jogMXWbQV6P/cLAP6J6nX9jqs7TLtRVtFfwKXZO5kauFEAADfTCkCs8x/FyHMCIK8Bln0v9wDg72IAMEzeLtMwdALQFRg+Va8MAIB/ALhv8Wq8BgBeOcqmz/eXR/WmiZx2p4memvDBGRjxGCyPOsePPXwfePQrIGrD7QI51HQZAPXIQAMinAreWwCrhyxNQA1YX3lZ2QBs8ynflA2+eeqP/a4X79Z3JMQLENLopLSBHStQPUA2BICN9VymBzCrDtA/zR+1TsfMHoBTwZ9y65AA+L3hg35HBgA03OvbqmcAfknqD/1eLnbOfqbEhYIbY4gUDfzBgQL4fgXQXa0LuwiAfUtgiDsLAG8AuO8qzqlOHAMebNMzQnuAjvPV+pUAVlnyofX9bTVarHKSDzpAGjPI5AMAr4DgQzdaFTYABoDq7QEAQAXgZ1PLA5RqAKBfZ6DV6Z3gnSl8qh6dzOsNALjuJKBca75NBByle7aZ8UwWhIW08IEsd43s+dWtah4mFiFfx5Hq9cq6Y+YFfH+UTK9WX292HgdgbOxJAARMdVJJz1yOVi/eA0S9e14/PZ9tAA0WwA8AxjvTT0KT57Z+77TPaf4uHzYZiM00j2oGkGr6z+4MlQLABCnoT3Dbl4ZffvGEAE4QkM8AAOAEVMfz4X/Cz95yaObnAQUtcNHTpd010pj2aQCu9QkAJQCqtk79fWXyHIBPjGAAwNtoAKAS2lrstb4B/7CaVHJtGbwfAAbqvUFGBgAA4fUrvfubAEjeuhgAgAFg4QXUgyMAdKBvX+1cBDzwHQEA/fYoAAAAlAC+Gu1t+nblz9kil2v6YAEdoe6TAxAAAIChKu7bFgCYqgCApwIAAAAMC0rnBdkBroCLv+kEHPgYAWAEXvrrl30n8VtnUcrrk/4eAGD0LlJSAFAo9b1VUmzaADLXL4ICFoDvMTArdygG7PIHAA/gHZ0AyP8CjAo4FQHAqAD+yeuXPRP+tjtB5fpFvw86sKDeRUoKAESBHUMo3W4DULaXlKnC4RgODqxNwS2w03cAOMDG+2iAjuwdUADZAGAkngmcDO0zfvlpscv1G86DAiDtPRMEAECBxzMgXhkAcP8RhgqHaa6IKUA9HdWBM8D+SAB/YD0dACvxGDJw81pwagBwAz65mw7Nw6y8OzHI63++HyygY0QXKQGAVj+N2Qw6omioFRINKsrvcxcEDLZB7fEhoNmntprUrT0TwdFB8pe9akDHzrsH3hXosgLAGH5oW0mKa/XIis7mtmz9LcAY0UVGikcLJS7571k3LzcORGeEv9/DLgvSOv6UC9r8nv8FP5UBXEHkw/XQCxD4bwCYNqAuAQBgKF5Zm+56ZtzK23HK63/+fAHouYuUwIOKgvLbQwRAYp//ShwGgJ1Pa9lR/4bhaVqijwWIv0EWv//OvZRAC9r4AKoBZnYAeAD+GZvs+lTtXaTFLtfVfw8W0GGKipQAAIDKwoK6GCYAzEMBoIORAPyahmw+wlatAwvExcLpgDhg9gMA/gl+SZvuW0F5yC5ECl3+PWgDOqbbAERKCgBFKd7v0r6XTQMA+hIAUM6CyVNVDwEYAOzXLiJY1w33cSiF6dIdgF89ijqBOOqANhjMigBgZz4Jm8xJ45RWDiv03/8/6MAmSEYPUgIAANC3Cb2qqYDW7iSFghsADr83AvbT6kHoYw4mlwMLdkZhHtfJBHwbvtYBriMgEQB2AH45m57rVbnx0kVe5+/BrsCA5xGcAAAI5Y+fl6BuAuTmegwaYCHsXJG27mI8vWI1SwaY3m2sHE7/azsAXhrpPuiAV+sBgPNo6wEAEwT+GJvsqhftEe8BkNevfT9YQCF1g5OSAsCRyqI3JsKbiSMqPy8KEagR9leEgQX6qagLiUtGSD8JcDPkofLi8ncvgPce6j2gq4cMfq8HAMMXvgibbpqHsiy7Y9Ljfv3nQQcWZu6clAAAAHI6UfDQqwCksV2jlYAgYQP9IyMBWZ5Oi0hGc2n7wAdgZu7rKzruAMlbAWjzWfBoCwCMEj7Zmh6bVTmVdGfRz333eQAYjN45JwAAQHz9J3uRmAG8rsahAAEW3hWBwW9jywSvAMBPhz27CBUj6k5gd/QbAAYPAPAuH1MOABcPntha3cUJxbJskelT7gMWo5dBSgoAANAGqvkqQhgt7YjkAJL7DYE52gcCwHOuBDgQTCL8NSwGUDysT0bA/GKC13wnALwK3mha2dcvyhPpjlSuX/n7YIBCAUClSAkAUABXH5XSwArg/mDL7CgKAM3HKjEjrMLtOvLBufgdsHAqcVxftzsCNSXYd0DvNw58GADObwG+qFrZFxW3sj5Acn3K+0EHCgUYqIuUAAAAlScJBBsToPwIhEoBAPKNQhR4UOd/7qNlxD8BXw88zIeTsHdQrOD/BzgbgaunAICLEn4omo5JK00kLtaXfcLPHxRQmH2IlAAAAJ7/avREh2ag6jR/1qvnAhcga+L/ATBaUU8Avg8SYA+4uNe/FtMACviKBVCA3awcAXAKXviZjt4oZ5R4jd76+2ABhAIUYoogAACAx2UNpjqqjlBVttZF8iIEAFDfQwKAV5lh62U3x+9EQAG1Pfqtsi3QAPB9ACZoYHRpAnBGAV5IWln8Mat6vFimb/w7YGtZADQJUgIAAHD1H/QmAFDdKQ7AKwJn9z+sLVEDcC0bXgJ6Qmj7ZMwAWADs21HA/i9iBMAPAD5IWpnLq9vKepDL9D//HnSgY/YuggAAAuiKYeDaGCiO1KoIgeCTS2M8f6sD6Of/n1EPMIA9ARL2EGzGtSQBC+P7BAyBXgGAXwFeCJrM2dW5Zx9WmX7nzx8UALPRRUoAAID6/qHQ+4xCCy7hC23wAjr53wRw+VT2ZwyA/gJou/2nHmyC8hKugDMFlncBAHYST2dnUwAAgAsEAAAAAACK3lUEDAAAANS9iME2TTA/NktMRklFTUVDSEBDRDZCPFBSRz89R0U8Q0UwNUA5T0lGTD9FRkVFRU4wOkc/U0lJRktOViiazP5zMDzL5ZZ95++DBZBGrAEkAgAA1Sx3qpZPzQgS6FP7piZgKghU6A2CArCgg/pkPGG2/lGt5r1KBAQaj2sHvBsAwJsO0gBwQwIEo3vS/48Z+wTNQIAKFQbw/Pevn4RUR0VFbcgROP/lzakdTqnruI/MbKC2sNMCoAEkrUfmlVkfC+xOwAQthEzCQrkZ2fesBaMufxI+hEOlAkE1MQAAAK4v3CEKHBfvMX+OgyPBjgBfzQkAJ/zpkABEsxrymEY7wSMBpQIAPShEKtRlVL5RJxOKToOydkAmAAIAAMD/tAFYzNbObsAIA34jAAeUJQAaGuM2C1/au3ThFF+3PNgEFlZ3AKSDjBM+AFOBw81WOKL30hQ4nuTeXh51jSsAAAAjEwDM/ePG6E1wstEfQAOAU9paHuArF8623QDeebK+qq/Kp4QbD8sNwDYDLKwfYPbMCQoAQC49UhKmJkBm7lIXBOkqAAAAoGFdA4BPAQD03dgNYUigCtbd4SsjE4DTu9mDBRiJOdQBXikqdMZF+ayoSI/kB7sFwPoAfA3ASQkAIIC3fSG4EAEi35OVxg3cIwAAAACNGZxNAioCTKjxBfidB9DAKPHpAVht6wDIAj75ydafq/a+4zShTs4NgAoAB4B3MlKCAgDA218SE1uBA7l+eiX2GeztAAAAAHiFBjxgTVaArcee3xdsHQSC/RGAANtcNgAsOAu+6OlxT5yN8xcn0ov+PthaAM4DiDUAKQEAAFDmH0UlWgCF6SUIbdqZ2zIAAAAAiqx7UAAA7P/CAc6Gg4AqMMzVCOx2UQB+2FlFnhit8Y430Bv/bgC2ACzyAPAhUhAAAHD4SQCNUUDAHFJfqF0/diAxCAQUHACw7ysKdKU7wOJ1AtR1cZRCAKoGPhF0WB14JASgAx75qZB3uBrnE1eki3PAbnE6IM0iBQAAwLgsVPNrLwAAAHzVkP5dxb1sAp5K0NmVCTDqgAW4j5Y2ISv4i4Y3T+DyX7oAAJ7Y6TNLZq2UeBrt7PsGQAXgbQMgTQlSEAAA8HqrkswrAiX1m8F4Ha2rFwUAAIDIGSGwTBYfQT9uEYwlAPvcAH8noAG+2OkjJ5ORLT6ddmEfbC3A+w6AAWkqUggAgGr9UUCkIBAORyjjdZIcRgcAoNQBAOq9AQCyhldBW5YErgLABw0aIJetABYOQAC+2Km5oQ43Ht9OrboB2AKAmMQCABMAAIDHFwQmGwRQuV4DeXbBDwIAAHw8fwFwAYBRygBNBzzHLKABCEO+NgAA3tipuVMf3tqTL6Serx60AogFgNQkMgQAgKf/EyArUHBjC2waAQB4DQDAnwBsRoOdwad7oAoA5y9YACe7a7IFADoWHNb4iVrRr97B4t8yfhIPdg9wMclSdRAAAAz8Y0uRrfYCGuIAHzu8hK8AAAA/CwDo5AtwBi3ATQDkuwBABwBUo28GUAIAFKPE1eoAPvgDYACBBgAVAbPYYrQo0rImYjsjgQgKkPsA8PQUBGwB5AeYUB0AzqtPAuxBAYYAFC/sqKvZDz4BjATILexuMwqQGb/tKMIUilONxZc6JMBBoP8bUIKRkZFgcUe+stbycguoRCJrs1zvwJp1CQCw708AHL8a4R8gP+iUgDEA2TeA/S5AQBZ+aFI3M3PtGXzWAIDC/CUgANy61+tVPra4LmgrtMI6MHRr79UTAKgAutjzxqhf96dxXHHwHkkPNgDapwCDmZIzAA1SAIA4uvhXlXwvOBSBTc7juVMBAF4bAICa7ktnAAB2juhSAKAEgE8CxvQFHfgJgF48mQBgGAAeyJt2tp7c+jvGTF4LH+wAhGZmJhqkgMcSqr/r2f5m5WlUKNQXvHYPx+M+LgKsTqCfXPI8JQ0ceBXHlvqJVX7W7MCU8gQwlgB4zwEAnCQAqAwAXqirNoW6OserdqTtfB60AetYHyA6GRoAAKBCDbpo2gKAjVeK/14A+HYAABxYrA2Wl4IdoAGEfvjCvcbNJMjh3dVYAPwJAABeeItLc369n7EpA6g8mT7oAKn7QYoGAQAAl6eiU92yOFBSSq8KhgXoP4KOifWbdOAH6V3BCFMDeIUAnwAABQA+OMtzeTnu3baUUiqb8QHFjE4KHwAA+PRZQdCltdZnxH3URlRMgDsaOJ4qbj0RwWecBEBusCUsgGEGviICPhgrhuJ68R6vKhP/xT1YgGdEJ0MDAAAEt56bQJ8gCtKcpNkkY8rwlNSgvsAzchtZ9xI78G+oAlxwdQZbCiYEWF81ACgHAAA+2KrG4uXl/sYQg1BJjg82AR/StJOiAQAAmtcvwIkGgMvhGK/7Y7IJmNdXbw3213DRuIGdgVeSACjo28AJqoBZFcAPAAB+CCt25fX1/sofYiMj/yV60AECH0EKHwAAcDgQnIUBACftIFnpIBpOWykBACjBuxvY7503LGOAdQ18BgBemJqs68d0f2W7dMfXC1xgt0hzJ4UPAAC4/1KoehEAAL9/wvcvCHgrxQkHsH8fGwD8H3SJHeBiyKuLV2AwwCsF/jMAVliqh67X+T6n7+TEeeEHC4DBgwwNAgAA/WgHcBQUcs3rQm/rUfZJAPRDUnPb5WcBTvIidqBryM1r0QHs23AAoK8lAHgABKlzDH+sXh5dYADQ+KQFyGDcbLrBf6+6zR0TKFfAd3ML+pMGgEbQW/jv/Qd8LQEA/KZ7XH963lp2JKnwSQvAHywjHY3WntEOE3IJICAAf8/fQpz9wnNhX4zpWtiAhXBNBj8BZgD8yBp/V53HyQsy+ttKIAAt/Qmbd1CxfWFnjvyZLSthoxU0Q1Fp/L+KEHD71MB29c+iBgDmNqPp52kdAH1//+4A/MQa5z+7p8k2aC3AN9MHgF6AB5D9XH41S3Nv63BjKgAAINOpF3AjSAAQEwAAqM9GKUNAjy2AkwgAWiiMu+JSTx/syvYmW8yDAiBtNFaRgAcAHAUAIJ78VQTu7QCx7kfrZ9s9Ah5fPmgBAADiyzYAAAAAAAD1++WYxHE7gx5OCQA7kgD4AEAVAF54LE7VqvegSw+iJm3egwV0YQTtOAAAAICbTsW1TwbIHCbLob0AwB8bAADYUQoAWx+0YAQ6OFmAfYJvLpAU/37/3QbgEwAA+AI+CLTraq/3fkWRqIlxPTiAMHqjY2MABQDAv/8POPGNCRC5fgarQgE1AAAAPJQAOotgM8IAfQKAawCeEwCYe/8TAAoAfEwAXrgrjj062JfvcNykrngAgBmNDQPYACgAALX0T6secBNg5i3F3+xQcMjH97QAAABP7AEAoP6XAD4JoP6XBHjPDgjAW+gAcL4IAH9rAF7o612bIdw9QQ/SJnqJOWDRO+3oAACAha0ixCno34/88WjT/qkBdBFcLybAXgcang7/AOD7jw4AgwB4LgIAOF7Iq8/NiLNfe5A26iXOgy0B0mg01ghABwAANfiGgC0TKGXTjXeVFgCHLwkAgPcB2LoIdqgK4F4NLPhgAvi9BtB/BACAB17Iq6/tQd/fjEsqd70He8ACyfDXCECnAACw8loMg20HELyLY2opgFN3KQBAkbD4Hgcg/xQAs2ocCHBLrIEdAMUSAIB9AgBemKvP7Z377qgTeX6fxYMFwOyNNQrQAQAAzcKsBdsiAMyTOQ5EAWj4AQBgPwvgJoD11wIAzqcJGk4AnhMADATAfxMAQAFeiKtOzSre/VrK8/vF+2ATWJi9EegAAIDNDpU9WgB3ZrvKXcC9qpgI7EgCuPZ+ANiRBAn7ALwFADZGoxGwvSGAHwkAYBteWMubzqHdY+oEp3kO6GwdwP01DxAAAKD+2s0gMlkBAAAA4tL7cYEIAEMJjv08O0qdUI9hEd8NuAGvBvA3gOUWMNoBIAFWWPNLa1bOMXdC0viAzhog7R1rAAqA+yAYXH7Ecw3XGwAI4AYA/u4AAHCUAtxvFPEt4XpxsNgvwwfwlQDwAQDAI+rcz6kdAgwjADCvAAD8tsvFZ3k6DgMA/QEC2HL5P538g6dfzbD5IwALAGlKgcXLJkA/A2DGwkuA/wHANgD8tBtSn/ATL3jAQPYHaAHAFsL3ef8krTh0Q0nF/5wCIgDUGwAAQF1zMmHFBFz/wE5nxFoMoyaxLpAAHLN6RtN8+EhAK4AWohEjKZXZvXdrKZz0TqxIFw3KoWLnrYUXAAAA6T9J2P6u+4MkRvpVAqUSgPq1Vi8jqAtAfwU1wCauAQBEvXtI2ip80ARgAJ0DdASkCgjz8plv5SJxrg5IAQDgUjsAAAC+AuTUbcsUyl6AWQAhkacCnUYFACTKoE4fAAB6eiP+vs17yP9AqzZxA3AQACRy9gDZ5P7wAUQYYrrxScJcVzMAMcbY2gJwsqyfcwYA4HoA/DEmC0g4jxYAogRAw3fEsQLkDQHAfg2AMQDf8fYjAD4KY737sdEnx//EG6/W8A1AAwACOQfIhkmjAQBA4b8+AACgDnkcAKjVCAAA/ACwBRsArwm857GcxHlLPUgAZgCvaXQANxKcAAD++UL1ffDeuf4XrrxSBG8ATgIAch6QjU47BQDAWysHcAEAV/xfAIA9AAAAbwA+YdHgBegqDuh9C4BB7ZaoGRRA/x4BAPBD+BUAvglD9f3E4lPa/1jr1Zq8AfgBQCHnAM+dDgoAkJuHXQAVAAcr9Q0AsIgAAOgAlWFwEe/Z4SQAPJQCsGOAMYC8Wg0A4GssAH6Zwr3bxHuP8b2t9ZAXvAE4AsAgB+B90kkBABBOG0AZADBbCW4HAPgtAAAsgIpgNEmArggcgC3dXICVw88jAKgBuB8nAAAA+yMcAJ7oylbai738PxB/fVfqG4CDACCRA5CNjgNAgcQEuM9BDlHUGAA0eUDrkypFQL0pAAAAP1kBAECeArhIjQU7AszsgOHiJAHYCAAAP8frAE9nZ1MAAIBpBAAAAAAAit5VBA0AAADzMxeRNElJTVI2OEA3SUVJREdNTktPQEszPTY8Ozc5Ojg/PjUzPE0yPjw+OTo8OTxBN0dMS1VNUEv++IqS5KtV/KvQ/OWEHjQBYKSAmScmBQBALmoJTVAAqIB+WigA/r0eAADwprAAdCRgeAnwRCKcCgCXLwBNvwEAXT0AAAD2/B0APqnS8jYHz8j/geXPww3AMQCXTDN3HAAKAECkdQAKAMD07xQA6N9CAAAAFvAX1QA4AEoNUOhg8q2s0JINUA+nE6C/QQEA2FJXAL6o8lzzL08p/weaP89EbwB+AeAwMoCnHYMCiASUsy4gVAGcEv9OAwDXLQAAeHBwAHdVwaMtJ0znlgUwdBkA4l1LINtlAI9KAABzkHUAVpjy1ilf7pZ9xfaXNcuDDcBhBCDrg04KVASCzeuQkOd7B5hrtgS/qQIAnwoAAPYJ0OOXgM2PADCdAFEBXD6tGyBshhFAB9BfVwIAAPT5MzYEAASxxO3nBB9UgACSoAUIAMuH8bhGYjsvTY8DBRBHJAOwPVkAJAMgAPXEpzqtIDyAoTIAOP8vABytGwEry/8wDYABIGgVEEHa3pGKFvLk+pcAACDfGVIAvu8uQBsUAMBQo76WoHGA/YwB0E99JQIAJDss4tnzPVwD2F5AA3BRpKyh3eZsqbpMaTadXi41fOn8RSMLzVEUWKwCsFAg/gO/Y5SsD+y5MoH/C5wI8w0pADy/YqHnvGloz9IMMBUAtQcIqGmdHOB9qcCxjQnY6EYFALABBfhaAAALzEy4AE/3ATiZC4ARDgB6SpuYY/m3y4pRxV3rgPayBhqRTpNnCpDFmV48yQbICAAAD3dH5T0qJsBFKSHATwqAX/MSgD4A8K8GiDIAgAaAn6x1AOAMoiQAfipbCceFT3VJlMq6RD9opABrIJCmJqlJAQAIj0egnxUAAJ0EAAAAkhaggJMAsPMvDdAAeE7G0CM0AA7wu5wBAAB/JA0APvpadcdVTn2VyMl6xn7QBBDWQCKd4pMCAJDesgB+mwUAAL+UAQUAYPsfgBEwJgD2nwEAEwBPwqvAAiBhAj+VHF8DAADwvbUAAB76mrjjaY95ZVQZ9hnxoBmANVCIlBMZABAhfKsF0LIDAMAXChQAAMczgC84ATD0sgEJgJPUwc4XLeABL9umcgBgO1EA3tmamKO6x7FH7OLJ/0EDA1gFmhALgIiUAgAg38lAvVsAACCsUI0CAAQfBQADAAB4PwDwuxugajRI4BkCwEu4vQoAYCTqTgCeqVoxR3VbXx4l9Am6AbhgAGsgEakjBgXISBruJMVxRL9pFAAgaFMgUAAAXSw3igQCZnTPAXAA4LtHSrkBwNlPAeCFHZ4LAABV+9UJAP6JWk2P5U5xZEzqxMr1oMUAaQ20gxiDSCkAACwvC14P9gCAoikKAADA3J2gIClcWuDA/pu1tKCr4UVxvGDrzwJ0Ix8A8EIZ0gAAnrk3AP6ZmrbjlNs0WoxywbwBOAOADRhEOhAUAIBeHQngMBUACmaN6gAAgFeqQp1IpA/AkBfPb6kDdB8A3so/WFsFcKobBWF1hAJg+EkCAJ5pWh2OxKd6SkzpxMm+ATgCAJ1vAIGgABIwO+AH8j4RAEqoLgCAt6FZQgwADWBPR4VrOQmqoC9EtOmnHb7/AmZWzsAus0FAmM8TALVhAgBeadoajkCnaVn0ksx/kAxgDQQiMgIAIKDNClCvYQBA4AUAAQCAl6zAAzQYFp/bagFO8JHdm1eBKy8DWN0tALh/Njmalke67dgtuo9cSQ8CgDVQiLEBICgAgBj3phTNtwIAQkVFAQAAnkaIwHD45gUA8DECZVAYE/Z7bCYWBgLskNbDBzD/UQDwgwIAFKPQcc9Wx9IANAFJK4JjdsW2vxQW00leAK/vQkkGAKymKscRz5r7TYqt7tiKmQAMCRABDKU9VTsHPmgGEjza+oSR0HGPbu+pxsfmZsRYqAe6pLAwhdLkv4+/wxTARTxU7CUjQRwFAqAqUdz+VwRgF0Svey5W5rAD5XOSwGeAJ6fzwXD7i2lGtU8pJZ/OOeMIgPvkO8acCb+ONkcHgHMBAK/AMwBIALrqyvj4wKsfwmdrWAt4otHghI9zXQBQTNOvCmCoGt76NdqYTmAw+CYA5i82kK8x5jOAMwCAV1sFSIwaAH7ampDe1yPiIc3StB8MA0JvBCcoAKAgJs6BUq8CAMBDFADAjoCzAgD/VwDeE2ZlKMA6TQXA7xqQ+CYAPrqasK7rEYOFNEvnftAAENQIjgYACqDO2QL81Q4AwNaJABDYbgDYa4A3ZlMBdEBKAO8R7DsAAB6amqj+vs5+mJj9bnqQgCP3EBoAoCDNgQDwT4kAAPy+pABmAtYkpgAoB0ADn4MqAHjydQBrAY8BAN5Z6ou+r4ePSMiy9FoLkEbvQgN3BAAALI8qgA15/FdAA6ArgDQRADtaAgTwFsQAAHB9fnYAD3A9AACeWeqr3teLXxI0vtoPgoEnN7rQAIBTDaEvDUF5LQAAPtwOgFN1vGcA4DrA66AnAA98Hw3AA/wVAL55mnady+xdgzy7RfQgAR9ybwg+AG8MQz0mSCh7vL0AJUO8rd0B/M54GPXuAAz/NgFAuXxa6h0AdK8K4MDHCH55mrbOy8WvhnCU1dvZgwF86j0oQQFQg6IS7nQB32sAANTlUwUAdCng5joHoE8TAM56GYlfHAAPoG8I0MEC/qnqLZ3p1TvMkZDVZA+KgU/qDQoKAAD3Piio9zQAAK8TAKCGVQXA3hBA4mSfVnErAVCAHQB+aerN1enVmzkGaLIHA/igCAoKAICK6zOQl2wBAK0PLwNA4gpwxlggYDVP1isMFuhowAJeWarH5uXFW+YYooP8QQA0Ue+UEABAifnWRIAxWwAoJdgfAAfuAwCGMgC8T/L+RN+PAho0AAWwHAJAoQH2KKqS46Avf/FIzNv/QQI0SqN3QhQAXA62JuHgW+0KBBTEewC8Z0D+q4EGLdspVOs4Lb+2xgHggH40+3dVAQCsQB/E08uaaTwFrbmFBfSeewJ2Fpp0jURKIoU0EyWuid6U8QILz4/wfSDZewkCRE5lR7Lg6mtBAVwfPTvvHI0CFKF7Xq485YAhJwEUMG5jBi9skvYEjcfQRRog4dGFgjcA0TNiqfbPo4q7NL59m+leXBRe56eGCMAeP4sArw48rXueP9lTB9h0DQAeKGjhz4bmmpvl0PiTV2uK8n+JZxRUAFBj+Gf7o1IRF9DrZHT4SGi0bQCA+FkEkAW62qpN36A9PXcq192WeB4AFhS9QUoAcMi1GH6fpqGexqIi9b1XAQCSMgajBnomDwDEU4MYATzwBwBg/gYUAH6qWkn6G8VP1i4qr5XwgwJAdDZIAQCAsVCHkXvqRwHg52IoAKhRgIuwCbDzb4YyABoohe8AAG4/AB56moa+k/aXtVPKuXEPEuiIxqCkAACgZ/GiNoD7MADImTAEwNaq0wT4AMc6B0Dun+gqAGblPUD3AwDeiZqWvYfyGaMdXN4z5MEACxGdkgIAQH2oQVPA0QFguEIhAM5giRdwTSRzS0ADGlv/QALg5ucFuP3eIgC+iVpZemflgxemvM1+mAAg6KAEAQAK/zjdz4pTjwIA96/UFABpQs2pw8EED+dl5hsNAFUQ4DoLoAGeeVoZ+160e5cdlz6v9kMV0NH9oAQBAKj55OYRquE0EMCRZcEBAKbRG/pC+xoS+mWG8xsA5VHAuzaAHgC+iVpZdwXliVYc5H3NehjAQvSgpADgmjMfwl8ah1lHhzmXx6byEghASoW0lLavwLkENDVwgLT+Qp0KAN4hgF/nAf6Zmm56g/LG20Hldv1QzcBCUB8EAEBpvaBdBlCjNgAB9xPUGwCsIDj+g2GEGzlC/vYMBZxfCwA+WVpdmpNyc3dC6vMAH5oCgNG7TwoArqqDl7N1vQJDG4BWfbWFCADwVmsrvjyNhYeZwJBl4MHTrY8fb446ABDfSny/HNQvAN4YWp3rh2jsHhF5PGQjsNCjdy4KACzf1SdRCtgAtGnaDgwBYGv+dQFcEhAclT+AByfmYY/3jW3kHQCD5qtIZwI0kMCC15ED4EhIsAJeCNpuWXfJGaMyljdAsQAWeu+SKACYR6pqLIQkDXBbcD0JLwBg/XFecCLRwAYnQE88e2nn+XGuSxqgDJ1ddYClAegJHfAa6FpfogA+2Dk8pN6osrsTDcToBjgAQGGkIwgJIKXwnopSicRGGoAfvhMQEwqAv3MAf3NwJ2ew/ycCLwBnvcRDxdzbIwB421GEkkadAjq9z6z39Ae6iKcCBe4AvgjaGrNqWHccqoNH4kNDgYIxQ6SiAMBSW9MdEnW5UaR4Foxe0EABGvDbBEPBAtiRbMBlAeC7cxbjaw4A2yLrD1M68BvwgCu+za2tTgPeGNoqi8l5+/UWqctrwkPzAIUNIO2SKABw89eJZHIMRgB4QeZxPAAAAYDvigAjO1gxxK8KOALgGexTTQ8BCPzsfgvApgQ8+yoczzbMPEEkCd4Y2kqybmz9o2tdal0P1QACNoA0JFEA4P6jX4oF/m4ATI637KAAAAB4FwEYGuB0GIEbcJsA37jTCgINfN69Ah2OAh28gAU6cqHDA09nZ1MAAIDHBAAAAAAAit5VBA4AAAAmnt9UM0tKSUlOVF1USDRIP2NXVVBOVFxUXFBQVEsuPjc4MzI1NDVQTj01VTE9Njc1NjZSTjsxTL4IupBk8bzqVG/RsehZD00JwAYwqSQKAFzPzcE2B4Y2AJNlYeA9gAAA/BABvhZgWwJdUQPqBHgKzz78oNcp/gAjFOgdgH4I3Gs6AP4YOuwyGVee0DUUXX0DdOgC6NgAUnFCFADYvS9WaQGwAbhb51S8AAAAeHcB+A1WC770AM4A/UFzsAj8xcJoZASFQAceKr6IU5gDHik6HDKeGzZ1FqKrb4BiAMAGMJUJggIAPqrVDIOyAHwUVogAAAD4DwB8ToK5AahgAoYAeIo3d5JF3TI64KsCKWcAXLBVMPcEAF5JOqQye9PnW4/VdedDczMY2ABSmaSiAMDo582IBcAtAFe4QRUAAEB9dAB+QN2C794E3AHZ36iQLOga4KIEAPCeAA3gpz0qaACeeToUCnnos8RFEb9iPzQEKNjAMHNKKgEAh+3BgxWgMQCeOC0KAAAAvxgA3gEC2HIegJlA9gsViAyG4D0MBTgFAHTvOQCJl/+9UjgABQC+qTpsqvbGWaLApF0jboB1DDCwgSI1M8EFICKbrQc/PBEmEMA/UhEyAABArXcA/gJN+OB3BGeA/gYSz2DhgWEBHwDMBUzIeolfL2wzQ92wY2QBDQAeiToc/GXRW5TJPn7cAOMBFBwwzDQleADGwNso210hlYzELEow/5oYEAYAAMrvlACAfQaA8wE2T/acwOUC+l2kTSfibSGhTr8Y4EYAgPFdwAwP83eob0Eu6vMCmAIe6NlithbFRozNUWvdABwBgGmmXEyAuZl4qz0vJCJC5MyHPxwvAkxI4ul1APwPAPSJ+wIWwFCN2g+ArQYcwI4yAMygYlNpCxqBWjPe3BKRYTU90QE2+JkIQ+CseMJ2fVfeANQAgMkzIYICAJljSoAAOy6Dy8V+bTSHkwUAth9HAzwNAAhfpFAV+JvCxyoYNlAxBYaaIxhaLgRzbgAMpQRzGN8fNAAjAKSiCFjHU4UFm/Z/nQ6iABqAcTuAgAAw2gH3AnQZsKK6egGNwMBrdE4DJDWa3m9Nj13BPmAA+CRhYR4mrx2kFzGYNTD+vr1zJC97aG7N0mggjQelAS5/Lm325Zajc57wzyJYhQHP14K+EmBrkOOxxK0DPLcaW6442gkqAFMBgANtAIiRauruNyb7zJXeam7E+XaJJEliqiVCBQRgFqsogBoJvANABKi4oWABAMWoRpsAWpnzhTtcrHvpUPz3AegnnAMYebABmEFGAa9XZhhqTjxerxRDe0UBAAUA6m1RAAAAhe+/JNB3CDnvleGmXwU6flYo7B+dMNATLzYAhCrwJgzclgPIQoCUijE/LQDwKemfATwA3jirs6Ynu7U4zBnWDcAxgMLCAyMSeg9OgRQCcLsNATQGgPvPQdLnAQDeCwAAANKTAADwZ9UAwA0AbOU+NTpe40ArgHioXsAveDU0mc1GtQaABC8/FYEEfsmy2RNejD36Y0ZB3wA8AEv6BwCkYwwOAAeQedcFmA2ARb23oRMAggYAAAAAPjgAAP4NgGeATZDn/850jwpOVgBzlExgVxE5+A64HAPGFAEQ4Mw2Ah5ZKgpnvFjvER8blMQNwBEAwjmAOXknFYABOLd+gKMBlLNp1zwE+CsRAFAAwP8AMAPAawFoxL4bo3cAYBQACrQehwb+WoQESAADEnG+saADnnjqa4vZOTIem7zgDcABAMYknVoDEAEYCaiPdQAODYBMnMzwSwA+mAAAAN5bA0IA/CIAfE6iTwfHlsbpowDg/AOAAnU8RkkBjAW8ChQA3qjqSTtc7NPjxYMJ3gD0AVAmaQESpJ0IwECCck4rgMYCQQCVm8d/PQgAUBo7BYArjytrjkTDAb8AgO7Zy0LTSeheI11TqwI05k+VAIAF6MAHEcwAvmiaaG/djd2U1MMbwJxMAMIpgGkl1gDoQF20CPKmETjNJjmpChlAo4cXDOn/PjXBgRIAJT6sA3AAwKD/rrw+B63p6joA3h0NYK3hJu2Tgd+jDCxwOi4D7AkAZgCeGOrpOM3W+4wOuOwDhvUOwOymRIFiriDNQxZwvUgBAAB4q8C6R76HvScIYy5PBkD8/d8EgHB+KXKRmXBuxBwugG+FBoAhz5ganrACHdAshVO2LQA+GOrLdA32unuI6rLeetAAdGw9gJFDEuCMlnb6hfFGABuAoQfLVBh4uCsVAA8yCpzkV98ct+5XAgAfALb0Bk7OZbBlGXi66vAj9OQE5fGsGcm+p07nd0/nhVgKAH74KXjxdRjPqU3yQQKwfkDuIyQAirxDWhRYGACHDO2RFAQ0AwAAQE/oXjFEgW0SADYvRhZDg5cFME8GgMqRkZgpCZCNsJCnPYXKQxy08jIAPviJ3v/rYr13dOLhdUATawDeuUQBGmCa7VsK9Cn2AAAI8ClAF2d1lv8HXirt1a6HBi/yAK1HraJ3LOAlMBF2SfiN05xmAQ1uE5b1WIL6AAA26Cls9j27308PKKV9gWJ9gHSNB1OiAECzG40o0PT3JgBSXqAA4P2bARTCiwAQ6yxPTz8bwAIX98s+wLsGAFmBvgMjNLiEpkppwMEUdKw/6ZiV4x78mnpyV/h+lADAAXhAgTAI/XOmgfrJWvtQXlj/rC4vz6biAx+ERkKBBC6N4kFgZwRBCfmOwA0BKmZ4PSjUwP58knIdRzntAnJglAlEq/NZMOPXQn5KUwCNTyf2TVKQ4wsJMEXTz7/RE3AUgPzfUQ6o4b8yAAAg3t8AusoqTF+iN3BKq7k9tIFGb5AB09EIOU8v3ykAAADgHj9SffFvlAfO8jHiw/vwTYDdeQM+AbjCXqtKAMClDwB+upqW/Vz7tdZMkXdQftAIdNAcDVIAAMCbtE1EwASArZcA4AroAr4WMLMCt/+HFvCgywCAF38EPqrqhX4SfPZoJike04MmYEGNHqQAAIAE+9EgZBMARlUBeAGJBTYCYEsA20+lGQtAvgBMCLDzDwD+qep3fS16j2wqKSzyQQEHP6WUFAAAdOHdBiZsFAAO/wMA2YAfuCUAnwbA+3G0dADO7wD+mZoM/Um0z8gmqbzFfgCA4D4IAABowsHXLgdO2gFg6z8AeAewT+hVCGqVgIahJxa8AJ55WnH9DeJznzukvOF+UMCCzE4QAACIJDR/pCmtwASAGFIAQKA9YHkE2O8JADACCzwoAEsA/qmapP1F+6zBK4z3gwE6NBoUAADqAWd3jB03MFAA9PglAFwD51Aa8N0JEOB3BgA/kIEDAN6Zmsz9QvBe2QKVt1oPGoAOpT4lAACgxuXvsAKbAoD+XwFAAIBzGyD+DUCXAbB8SyzHFUAC3hiatuakPNm6AylM94MENhARnQRRAAEs9aGjgO3SAuLvHgD4W41cpdr9RQEzg3/j5IaNJuZa30vpizgJfwMAC3CbTwwTUCif/wuvwtMPCgB++FkJRVSec5WuCnV5wBBp74QoAIWH63zLncFLov36H/DlRiW9tEXefuPgC7ltdKB9jQCAzOF7aHk53nBgP4ENgA0BRI0imgNvhtOIsAAWOVod2gPe690FJY8HBSxwnjsAABcYkGQfZNgIQIEBACdhTc6rj+CuJSvw5QZ0rDfkftbgPQ+fOgggmQIAFKN7uv0sHz27osEEBSKUH8cbf4m5fq0g3rh6KX60KajWiFqm5nn8oUFiDJ4O99xXgpblAQD0nsekRTufQDpQbD8QJTC4eF/iC+f6nTE5H3eMoDGvk/5eq8HgoYNaLF/933ZbJ+UBeEDpk6Preo9Ub+RBHQDq+B4/rEUxsGlWfL419jtzkG5dcwI7TK97SqzsQQuccwEAkBbcpnqwKzQxnJfy6X0GOXnBIwBA/1YPEaAAgJMdjMBL4DA4ANrqkrZXfflI8nVby24PLmEVYHCCohU2AFidFH9XFAAA7QYAAEDFqm3wz7Q+n4V8LVsCkBXgJgC89wAnsQeeqpL4X8F+Gr+7fB4EQMIqQBfhAwCQvrdPfjBiPEYA6jujCQoAAOsAgP4N4wACcABgBXASrwJ+yuLyX8P+yoLust+7D2gEjS7CBwBA5qLTpTD5KEZg/z7793QA+oYBxGtRCaAOOAUArwMnsQMAXqqi8K85H0WToutduR8MQEBviPABABCu0wpUKggDgNFwOFEA4C8BvAb5lvQBQALgAE7iLwD+ibLoP4APyq/11nv9BwUQiN6gRAMAOFhkxTbIjTwoAHgigwsCUADwJwCZ4JWoG0AVAAfYFwC+ifKor/72L/Byfe/sAYBE9AaFDwC81P6aDjnX+ECqgQBveL1IAQKA/nsmIBK8EkcDvALwAwB++DlE6jXen6Y8qVMeFAB2bwyJAq6PBrXf99lX3RrqNAcOGXP4+fV4xADIj8v2s3PJAQAYiqUBIKHPN6bPlZCLeW0BwMSLAgeAKDpwENbi35YG/hjqs5568Q8fMSL08AMsia0BVgGGKAUgaFw/7U3uqxkO54gAc0h9SQAAQLsAQJv1Di0VQAFoVOekt4+giFfA+QYJoGZiviX1APACVyAAnnkqyr7h20d1Pt1R9qAAgkaDEgAAqjT8tZMYF7vhVgHOcciWKoAG15t3DwB9HwHQKOiqUqtvJhoHAATembLlf8A+TLxMkz0YgER0HwQAAFD5y3D+lMhAAWBqEMcEQANg+ARgGBC3aPFXAxoAtvipXMu+I0MJD6IDP7J6lwSAEoyNvGy70MBYTAUoqru5Gs0wQVZmF2vZoO8yKNYKsPMmn4dKAE4J+lwWQthNhwdA/MEDgIKWALQDAE9nZ1MAAIAlBQAAAAAAit5VBA8AAAAGxtCdNkA4PjpgT05GQklLRkdHSjFCOT5NRkVFRk5HREBJTTBCNUtHSERGTUNIS0ZTND06RTg/S0tRTRyp89lcGVfPPvClEKHYe718+wIw7m/32om8tN6OHqw4flQWWx+TSywdPW+T5HKimNi30C9Cvd/DHLenC4DvkgQcrXq642r22ISAfRwAsI2KMIc/5DOLbeOBD5YFANCfN9ECAAA0/ZIDAAAArs+fBsMEYJ80AMA1ABQxmlhrp5QFoD0AALjISDWNUos/46uqAAhNgwcfWgIAIAEAazZAvv038uEXo3T89/8vf+zxewT41ADgy6kANLN6Elrme7QXARJ+wAqqTKHnQoO9e8OkB7saPTrAp44xAFAAAKB+RKBb9O8dg4sZNIAKAABGMiunEVoq23Yt1ZhXuY6/dzfAHgPcwAMODLwA9pAfPpCOViOP9cW0uVNrHi2jtXR/lTi8BBEQFCiJCOCtwE8VIPcfw5oBAADkNgXAF58zIxKS/vYNpJQHLIAdWKwKfhIBsIAxA94a2wo9sfGiI8W2s3MDOA2gERZQmAWwkB8+AMDhDxESAKC522sv1QLamAgATB0AAAC4MwAAAH8eXIETYw3Ab73CAWsBPE2oOPwkAVCAbADeylo1PaGxoqPUvk+OG0BnAE2wgIEXQEcNUQCAicgkCQAEH0tsqDHAxAIAfMwAAADASxkAALwPXITH27QKot+xAjzQFgBn4ASgBoAC1AG+utpyPXGxpqPEvo/gDaABQCM8AABP1QAFABjXSJkAAPoXvgwFAAAAAK/q7QDAJwXw8HB7M1QDdWIDAPDegAMsACboMgAKnso61HrVzVaIclX5aN8ADgMQkJop9SkFAFjRFgIAgLxEjYIAgFcLLgA3DnBwBV31AiD4mNgCADwGD/A19isCAUADPso6nHbCqQ0i3dpX/g2gGUDCATAnfFCAKIqiH8604ak5jgDonZQFMgDgAABB8NXFzQhwkuDROujCazwBwCstAAA3TBjqzDYCFD66OhT6cOIsKluL/7APDExzqkEAAAly66ta0k0rukPTfNZsLSAEAmhgGIWEPI7rAB7ozC4nQMILAAD7/WMYWu9gLQBd0WHjfF8AJF7aOtT1hpsXj1JbPb+4AZwAAFIzpb4PAEQvlWsf6RoA1P3nDCOeBtBFvtqESpJZ4QOBAzjC6AB4bwcA9lUDUKw6YZ0DJABeOTrsslp40XGpjuUH+waYD4CfjgNAZsKnFCAl7s0UCQBQ13eW29MrAOBKAcD3afQCT78C0BkVAYStAADOPxYE835h1QAoAP6ZOjy27CFNqdv2y/8G2GMAYAEwAqTUpwCQCHvZqQzAAebP8CnuACgAfDcCABCUvQIAACnAVwVVgPYxAQDnG9ZwAP9DE7wEtmk63DXLo7lrW/8GbgCnAYBJVgCgDQAAqL2rrVVEZA6w9bWqBwEAAKC3Mxw6A6zE/mKdQ9P8PROwx7/rAMvTCTXaFTS2kJB/RwIcoXpUOws94XOgLiLSApver0sSr6bYwwL/mwXuFxIOuP/doCHgf+UFoHIcvSf2waMXFDUfdhP90C0AFIlPUJp9n325L3T42ZgCgF/8xaQ+FAjpwprUv6wK9tEByR5P/u8Xxg+or1QCPiUHd7Q75zQBEFcCPL3Q5e6mDjfgBqiRFnXeSMfRP8yHkzYS3T0y3B6zIBAVYDX4V2fjjN3SqAmyHID/RNlruCYDZtUARL1KYm2eLWkPjQBTAUwAGgAwBOHXljzV6HdfyEQAbg7GEQAAlPy/Q8UCAFAAYPoxxYuvpwc8CurhdxUBQAJ6ypu6Y29vc5aYT6yC8OhhYQBroFGjAJDJAQAAJPrysqVvJE9fAbSXOQQAOAAA93dHFHISAFSYYbQHAMBOAAABAB4DX/VPMgwpgMECAB5qm4pjb4+jrJAOrYKM0W4ABQBYA6HPIAMALFP6HMcFJvOrFeBQZhFvAKIAAMgMAgIAPB0QAP7QADiArsRfDhdwGQDQowHeaZuqY5Xb1HZkGqpQ+Q2gAgBrII00SAEADLSPNBIkhj3AmZaBJwMIAADbT0AVjAHAXwOCBODZ3QEGYHgX/DE8YAaAYQG+aVsNx8I/l3JGeayChMA3gAIArIHSZ5ACAEiIzZYhpV22BzBMCrcAaIEDcLwHwAIAf0pwAsDfAGACe9x4/RuhgAWA1gB+OZuGY/nHUUYMmapgwHIDqEAB1kCTkQYpAIAjaVFCQWL3VsBHnW00BCAAAARfClUSCwDiBzATgI+JgAR2R011Ww6wAFABnimbJEd129EyuidVEMBDB8AaSGMB6KQAoNIMSEcjnDbz8G2hQKUZMVgFggIBAL1zjIIKaAB+jtfKKBgBgBdYfc8B+KNjAf82FgAWACoAfnmbdsd0hS4tKlGhk4eFAqyBLpudAIDqQ85rirUo8V8ToDH6X2oUKBQAIF9sKyTcAed3nvRN/YH/IA0A9Gijcf8qAAALAAX+2Noqj6c0U0klKow/LGBgDYx0dgIAcDMGFQ4oxG+sAG8w0awuAQAAwEfbQOIAPj2J1j0CAPYzAADgcqRj52cCAAmAAt64mpbHKk1dqFBBzlMHOsI0GwQAUDncHB6TpRD/tQzPw/2K4QMLuBrllACOe3Aunk8BMN4JALCjPdiHrwQAYBveqFptx/FDKRkFqKB88WEHBZhzNggAwIPYzAenTi/+o0D9aUAqFdAAu++q/Cztcwj0GADAK4AhhzIA8JZHALBgh7jO8Z0AAPwBtsjaXh+X30JJOSpYGz/soQAHIDWCIQgAgEaCPYel3uO/ArBHKaoN+s8sjQJAPSYKAgBAvf77h/LDYyxeAPwDyC0nAP7w+meTYAiAiwD8rhqD59iuozSDBykJIMbfsN+6U65+535h5kbhyhLVgXaAvtfsloEFmn1aKwBghAQcq8fQX64OBS0EUFZACB5tQ2c/KTJMWOvBYnjpjtLgqEHpyKyDRfwmDjMXP4kwRKkztQbphWsbaZURdQAwSxkU0AE0sRtLT1/lwaDFgB5AhuDtncOdPVebZuERZXcdMCdAAQIAlIJf2Svg6xMr86tnlkgAmENgAfqZiqT1/SLPJYmb7wEKsLoHyJOTggKzxz7sk5Q+huN9VIW78Y6cHSq/XAAAngHwGT5XAjDd6Dp2ABvQv14dChH7k2BIY9bAEiaCAJ7pyqr1dZH3HVLB9uLnBx7rHYCZBikAlOHiV59LbFD0vAMA9GGQ95Zwf2eYLA4MgsW5D+CoAIDH/5IKAN5Kphx6CTAGwPYAfpkqWPvrwfYZjuLu/f+wgwGsHzBTEQDg0hdPD3dhDtdrAccEmgAikLtaAAB9AQcKCKC/Ezj23wJgfhUT1ABsV1hhXIAGgDkAXunK6njRhZ9vv6GCrNNuAAVAwPoApikCAJDASuuSXRO3K4A9JWAAnhAGAFAHJA/gAsBnAIAfGgDEj+OXcQx9ATMA7AA+mcrmuNzB9ymiQo/2ABwA6wWIKVIAAFHC23ch9Ir5QRsAgBLghoHzIzuoD7wAwNJSzkAA9MzrZQCAfv+V8ZkbJcABQGUAHhnqqeZ357vJab4HGMAaYBbAQQkACHZ2xvLvRgmCBPlQUItkPO30gVT9B9AABAUAAoCf/ne3ykbjkDQs3iYQXhcAGMV/zmADAN4PFQB+meq31uvE96lEhR60B1jvAMyUEkBCsoJ34UWGqPFZAABAAwDQ/J6eF5vviAAaoDdkD+8SAKvPmwAA/Wh2x2cMwLkIvmiadseCKluLRLEKJiztYWF7wJwigFcT8IniXeoFVIoAAMwODQDIvalu33YhjfTgDA4C2KcDmCUAgOoJAODn69Gx3QBVAPwAPkhaadWXoDRKaaC99ucPe4CFDSCnIAAAtiJbnzeN97nftgL5CXMKvQL9nVYAcKaC18lC01MIOrx5Nka+XWXgroZEADhHeXzQOF8AvmjKrfnywrLJYxUuHFhYH2AWAEAAAE0UP/c6p3Jl9o4AACAA4AAMJ9rH3utVEa7l3xcu4eHMATAMfwJta6MGADMdLPBuA1Y4qtLm18GzKKtThUsPHQCtH2AUACgpAOAjCUHbRaM2QbSlt1c0OGyxTo7qCn+OCgBQUEABwMP3iMJimOgkECDl82cHuj8Oo+rAXa01gg0AmC8J/KAam12DOajFAqTQAgAQQ58f5fm/3tyuIdGxtdpAe6Wt4AAAALD40EDC7wNdBLYKSPt0Dfykgx6/b7Wg40sBaqEjEybU6jO/Pfm5NRhAZtwgoxQbpHNwf9KV8cc86ATkebkqHK0BsP2fsM4AAPa/8RpMrXtOMHuuB8K1FwCQwnArvF1PpnF3NNiTrPV5QpiqDAoACO/BRYpDgBCvSx26uPj+AAAAuN2/BnAauuqauP4KPhMbVF0q8QCwgR69QUoAoFwZbsdnF81K0MqC9PH3IACIEQAdyeDj4TOs0o4E0P7HuQhYCr4AAOenrX14DmYAfsqamv4G/OLYJevclnAWWFCMBimwsQKADhQAgGZ0n7AS+pHAv+F/AQqAHn7TCbhxsvhTAgC4bwDeaVoh/T3EP547ry7bMr4LAL2PBimwsQIE/GwAgDTc95fZZwPAE77NAVUA+y8TXgPQ+TedgOl+yPkCANCNGgHeCFrFPVcz8mlhqdd96/0A0LE9wD8ADVIAgCB6nJhTHPEbE/AFP8sCAG8hAIAaUxQA8rvjClBXoqS8HD72EwAvw3Gu8w0AwOd1KgA+OJriY2Ix2qfLhF7i/5a1AOIANAiAPfYCAPhh1QAAgm8BADDj/PjYeT6I/pYA8jv0r2CyaJw6ZuwMo2fBJACgmMXhcdFXAgCcXwE+CNqC8ks5y19Ji/97AIANgD8AQIMAABpre3MyFHt3Cd5Bm2bKIIpWqfJyWkAEIKylAMCrAwAAANS6xGy2WgntNLVbjToGatjLAvEaAADezQkeCdpKug6x67uFSa7/8fP2UOj94IESgNvkKtTPOgQBAJzmLc/iAACQ7azj83dz5n1S2RLshdiXuz6F7wAYehDYAgBS9UPWe3MAOBczAU9nZ1MAAICDBQAAAAAAit5VBBAAAABhEmA/NURLQktPUU9MTEdLTkhESFM5OkQ7OjMvPjg0MzY+Pzs3NTlGQTxGQkVBPEZEQ0NJSTdBQFBRnilaKfvN4q3P3Uqu/7MPAB29d0oKAABsNmZXOMOiTYpSwskCwI4FQP8ga1MkYwD5cQxQGwQgb+M5ASB2rX8GwGMU7QD++Nkq24Nb3KVEXu/5HhZgEDEbpABADIrF19v/LqyiIYGibj0BEA4tZtbFUzJKcH1w/UsXnawB9Hc/imEPAKAq32aH7wQAWPNpvQJ+OZqOvVF5aO1I5Lrbh+0FDEZ0SgoAgCJPKvAy87IBYNT1XgCwQOIVnnwp2rQaSwDPBmw2AJujJQ1ggsr8C8DjEwEeCZoM7bN2s7tYFFr7/4d9QMcYqU8KAICUdfVxD43XsQV4GEsLANQJi/4XbpS9MpX3yQMg4jTgQ5wC295LrAHgZ/2/3LH/RQC+iwDe6Fkp6wdWG73B9evW7A3gSAAUNoB0AaCkIABI2PnlKctUyLYA6t/LgAO9AACQhTcAANixi0J4P8lgsKbgYwdReDWAxByGZ4CPBDBbSwIoXshZDXE2mS0ukWvuG8AHAIkxFgCfDARABJz4jLQRmmhgVS/d82iz1wEFHABKz9tlcv0jCODWUR5njoLV6AboMuglAgxbHAkdiaERAIRygsYBvthZbdlsBncfUXld3TeACwC0DviZUlIQAADrbjgLEWJgKsUiv7gWANwWAAAdpXnTJ4SEMJUTYAsNKA2bAAlCiw4A93jyf0X5EQB+nk5BA974WU2zLkp79xHR183cAM4AbGDkKVJQAICjIOs0C9lSAPcfOwBwH4eGEtcSkaZOEv6Z5yQmMR8wSDH3FAB8bjz2fEYDOgDzDSAH4AB+yFlx3srZuPsVktdy9w3gGIDCBjieUlIQAABbOypaXWEIQOZEAEC3TAAEsIr/rmiglZQPANlqnKza1/gAFri9Wf2oIPcFwBnIAkgPfthZMd4Bapx9iei3Wua+AZwGYKHzBQyUFAQAwGnQyKXCRhTAVdMAAACAv60tRbzVAIL/BRr20KHRGqqRBkfEKNABcGuEAwCe2OkTT9T0vvtVUvNbpjeAkwB0DHOKFAIAuNsIYeCaLbTwOrwLAHQJoJexRCQxgz9QEgA9wXY7jwYs4Jc3vpMXAAoAj1+6AmjAPQCeyJlgny5Xv60fFTWr5Z4bwCEAOtYAfAYpBACwdBUlSAwToOdqPShQC0MAAIbwWsGguEKD3XdwCjZW/QgA+Dl8iuu+AQWAM9wkwF9PLAAeCZqSWNXlbf24qkhqmb0BdAZgIfgGFuIQAMD+yHFEKK1XcET6FQAYAACO2ymwGsD/Ag2/QIeEARwHS8QIlFMACgCXJAAkEAA+CZog/wr9/Pup1O/3FewBaACG2YNDAAA+nmo8SqxO9IN/f4LkGwD8NRGwhwWUbQ3oMcD6rgJwaAKtMwMoAMovA2gJB345mkCKivo8fbk6LqrqBnAYAB1rANKuQQUA0KLO4olgo0DBoAUABAoAAPBWALQ9FPMADL6ugY7OCFxgBuA8OgDAoACSBs+DBHZ5WmWZCPXsvtIdk16MN8CekAALg68B8toCFABgzqme68kUhgLA5kUFIAwACFt2AkB1NQAAAACQ5SwA0CH7XTgWMCxobVYEQD8JeAEKgMvH3DUAJK16alfQfTgowAAPSgBKAAg2tqKpWhEpTr0AAKVVoEAI0EsCAgB8AACgRIFNOJ/64SdPPhFAwCQADKd6hksffkkgAzykCgRCzt/0wqRnJ8CEC+DBPntVAMAddYX3LUqBCsklUBEJ2eD/AmAb4DS86dtcHfSakuCO5lx2g2ZJRKjpxacrhtXfW5+ty5KA+7L2hKtqJwB6yDnj8ulVKFbg2RZeIDQ4I5F9fcDA8PdynBwFp1iO53oZ/Jp7SCuP59gWApASGali52Rvgr32nX9MJAiBY/+YlUoBKhMLJ/ejIeD/Lu6hUV8++YiCvw6oOMB3IR48q3t+rDxFC4hzDQBAFCFk8vnKZjqcjk53v5yWz/fH7AAA9WYTvhMnCLKiwP39/T3sKMCJgGanRtABVDHqA/40Tv48hB+QkIRBjh9emDCpiozKtuEWcMqNv/8zQ4Xf7wsAhgDeb0fwEjwWYEcDVDFCcT7Bbf6AOBKAS9BABZX8YWK6vZm6v5cAw1MFAKCuxBsA8GcpAOArATX4rgWaCqP839n5KXYS11sFAwceLACIVYAUPkgBANi+WlkEVLbGRrBUqb+fFwAA6kNYAYCGN0+QAaD/LACA3YAKAH4K86TP9O0X2InqtgrGAwsA0SjgAQ0QYgW8KOXmkgIA8JoBAIB+38NvA1ABoP8H+JwgBwCAEhgCXtrS7N+O/NQk1tvtuf8vQFIjwwfpwASwUk4TUgDIG57fMxrAgSoAriXw6UEE7BAB+AeoDB7q0uT3jvxEhVO9VkGu4AMWRCOFDwIAoCxNC+BVxFZS8O9XwBiALgfwHgQA+g0AsDMIAN7Z0uJXAH8LnQjLqSBX8YMtAYIaAz4IAADPr3cDXJkASm+QmwyAA3MA9jHACxIAPicAsAMoAP6pKkJLffmoKcg1SwWZDA864CDtGRQEAAoMB0taMlg0sRGnIvnnIKBumBUBdF6rCr2gtIa3hwaA/+UBuAcNXomKpAhf/lVicD2rYBZ2wO7hPcMHAZCnAvnxC8niF1UdiWdu2AIw3Lq8WG8EdwD9rsQGoGHb8wcwh2YA2BkE3onS6rsjbz19Cuiy2nN+/mABBLMx4YMAAKjRk8lhBsQWgLKBeTIA+AfgvwAAKgC8K0oAAJ4cEgCGggL+iZLJV8cedf0Gg0u3w/P/g60CCKTBQQEAAF+6+j+oQEYiUIH3Sr8KwIgOzFYDFl41ANZOBOAe3nni4Ws677x+E6NCu7+fP+gAkPUMHwAA0NSRFRGhCQDPCmxfAgB+AwA+ALjHT4gALxIB2BleSfLhDfCRa2yT157fvwcFgMlN+AAACpIy/6tIMEC0NAyR+lwVwAE4LQB4o4ECPgEbBAD6VQQAdgI2KJoYb65RT30wyqhgXH6wAN/MzAM+CKBmFO1Ue5PAx3NTSC8snu8eWNhyUAYpCoC/DwA/Twqo/YWhrJgJACMjNeA7Xh0AJK16vl6Zb48W4AELdFQSmpj61qSXpWTxGigApQjM3f9Z2eUVkH202vinXzw1PsXdbIBXx0HySqw6jAA+0azVcQBEu/MBrLy3H4A9DICtQgMSJFSoibMVoVtFJxdsrQAAAPBpSYEH66mif5UHiYswTw28MXBrND54j8wqagDaitsq+1PbfrUE37hNNQ+ABjCCgWZkGgAA/Jl2eEl2ofLBFyKADSAAAP6eAYAKmIE6sUJhO8l78ifJ5/pkGAreQQJQARIAnnrbKvub2z+u4Bu3he6CZjAC0EkzaAnQHyjATQEBAODNAQD8YqQfmWAVrhzAXpQN0eCrXlDgXgIauO18cAE+A0wAfko7aP2p3T76bt4mr036PDxQYNJJOwIAgDtmM89pKQHyPw7UCQBd9QDwfxN8SYDf6R6QuhjW5gYlYAGqFAhgBByAKlAAXjrb7vpHWf763MtSbdJ5OCDBVD0GAgCgDgZVCAsB/D8BGFEAyh6A6gQHIAH4zV2Ay0R0XDSgUhUBtgTeAQYDDQAeajs09Cd/+6g7IWlLj4cHAkylyKAAAK65sghZwPNdCrgIAE4CuGGARxUk4HOArQi6phceLyZ+B3gPgCr++dru+idb/taaiej/88MBCUYApRgQAMBiE9hPt6baC7ivEYT+DFAUAA+9CACQf3ttCgdgk5AiqiA/iwTaCIAieA+ACaAAPto6mPtHOT1qNdPo9/PDAwHkABroEABQg4vzzy3KTQF3UwGsCgoo4K9JAmBRhQMAJQn0KNdWX+Z4hI0TEqgTVgA2gAYeujoY+idbfvVspmXav+dhB0gwldIOAYB4pcxzPI3aCzBMA8xhADwA/L4DSDgAFwkIl6P00vUygQIwGAFoCS8ABQoA/qg63PpTSO9gvJFKzdwAzgBAqowBCoBhSxdWx0Jh5gbU70aBmgRAndZ/RQB/ukEC3oMD8AsB/g8jAZQAPsUAq9kAQ95IOpT2i+mtrZ2xSas6fdgBgBEeKgAgIwCoOab6sKKoqgH1e0tQ/CCgWtkBfS8BUHuAigAALPaFZEIQgG8GsBkJG/BqBnC/EADWWDoY+lNYPpEiPJj2f/cGiD6AgBkZGQEAVW3VASkHoWQ2oOYzqYgmA2AT1DwXJYvqB4BHdngB+PYA20k+WQ2GwkCEjwUwEgwBBKt6ephnPx8uUCxAKwU0EKAWe+nKgaNc2nlxAAAtcP/7S9fzOwXyrnl1Yf8ugSHYZzAeOBsmABTNcwx/tL76IcEUADo/GEADFZBBq0dR3apY+Y0CAFCac7VeEsamz60SOJ83YACG7BIIe+SFeu6hI+ADzy5cB/0BFN1zDP0zLfTDA9MDANrASwCggAbYikJWOoEBvvFrQQFAxb9z69uVFs35FkMIRwJALUcIXyeYCfLtfRIAAP04AToJXnX9qb9fd0gTbPvxLw/bCySkMclWAUAKANRfARcFhYdR4TgGMDUB8PhlAADg2jnCRSs7puhzMWAvc8FKzlrBA9g/BgC8AQAA/UcABgUA3shdTfvN6/4L5XO05fv68OCB6W8A5ACrDAAZACg353IoL0WQI/U6BMFtKUD+EQAAaAAA/mQAgJJPGQCglPNa72tnjBbwN4CPy3g9u1bAKwEAT2dnUwAEANwFAAAAAACK3lUEEQAAAHr5whExSlJJSERERUhENENEPFdRUFNVWFFXVExOOUA7VFJQWUtQUVJOTFFZPj1JRk1GSU9VPl7InZZdL8WvPTFpbrviz+YGcAEepDQl6yAFAPhUZ3sCQLLW64wbBPYKOrrTyh/T+UDm7wSwHdgN8FUEAAD+WgbQv1YBVG0ADAoAnpjdOva93B4r7Uombel+1g3gSUBAGik5FAKkAICYBXZLVQklW1rT/XEYJAIAAF/DAHA8jmgH00iy+2g0ILX6DYMDeNkA8z4CWwNwD/4F+GNQAF5o3Tr1OT5a81JKWzY/68AhN0wygQCA4mRiOqFECFcLfv1rSMMh/TsVTTuHtRZ/6YcMBrzLmcCsg4cyAADw9BLguw1b4IZgBgBeOF297fMyrFlKyfq1p3962C0gIaUmOQwCBADA15XhOgWcE0FtBIExAADgKgPAqhr5HwTsjSeAxKmN4RUqggBwDh+btQkQzABeuFy99r2YfXg4dTmXWTeADgCAEyZZgBQAsLNrtWgInEMl/9MCfJ0AHGUP30AATly0DeVpGegJAPC4DKgn7wkTHIwKAF64XN31vjRjaqW0W/uM9dCBAiMAUnIoNEAKACAvNbvmAGBL4akDmymgIACkAAAAwLcCAAez5TUOKD8MkAA4L9AlwhgAXrhc7fr7+ij9LNJOpt+cPawOBlKkpB2kAADx2ugWV4rtgP5NiMQN6E5yM9Jepw7onwu8PoCvyIAAwHAA9Cngvttgj+cCXmicDP2+k6IVkTOiZcVDB4CJlBwGHWQAVDU7fw+bAoqFQe3vVJ2sFQAAagMA/A/Arwv7G/ClA+VrJ3MWDgAUAc9mJBT0cwMANjjsLX2+tUoRVfNTrIcFDBgBQJLUBykAVN9a27KCKjxAvizE5gcF/LUB4AEAoCGM/koAVtwYXTwSACM6rOK0+nZeCwD8wBtevF7p4AAL0AJQQIVZ1xnh0bZn8+X+O1UBADQI/LIJ1FQAeTM4TASARLpRYYEAYzgC9EB87MNsHADNOg5wW1MCVGgAy/vumK7+jNgc793LR45fdAaFVdkOoJQCACk3lp/8ufkrCkE1AgBABTDeT6sEADwnABQ7/AlYzQ+2oSEB7ZgKAFChUm8TOi3LNbo+rUYjKsO/n05YeHk7VBDSMFb3AMhIAED/hALbwfYWBkxQB2hgbxwAfF0ALDfsqCPLBwcF0B4EUwEAEhp88BYKRkYufzZRkQC8T7QFEACBrSXAFuT/BoWvYBeAsCABAFLKqRgA9i8Bmmk7RP15qHxvqO1J3uPBAYcD80hAmZICPhzdpYaje/eOj46OxuF3xgEAAPAeDysAMEiKYKIAAGfgcyzQY1vW8BRorzIAdBkAFhcBNEiE4yVBAKSXPh8Avmk7gGa4ib+7uNtkbsAxgAM2DsxNAtwEKZD1vvtUDyMhBQDfRQGgAICfs3MTAGBjAAYAADLUu4dX3AeN/gaoCIDRgc4XIAtU4eU/AMA63QkAXsnbhmoY14TFWzJ8A84ADjh8QLpJQBmkQDqDw9fruiUSwH9bRAAUAKjPWwMrAMAmBSgAAPgAKjbIDI9KYFYEoGV0YLEAKgB+KjaagFHbjgD+uNvmWVjXrRaPVtEbcAwAcHgwNwA+QQoA2xYLiQAKv+nWKQAmAFCVdhMAYGCvEAEAALCjSnDeHtPwGKAMQDMrCHD2XAGGBzTAvs+rCgD4/ZURAP6I28ZFPK/pbEfRKnwDzgAkODyYmwRME6QA0Fg9cAEB4G6jDgoKANQeezcBAPoUQBAAgAVmdUNdn7MTGAHcywDcWwG4ZRgDwNcBcHCt/BEAwPtdAQD+qDtwRdh8+hTFRcY34BiABGskzL4BcJ8UAGOxkRGOATSznRYFKIDIfO6pxU0QAZTfFgAAAJxbzg+ZEkQ1EF9VAPRrZGUC7IZjK4AzGFBB620C/ETw7AsAfqjbQj41eXhyhY1HvQfMGWDNgdE7p6QAKf9YJBu709CrADV90URxwQPJvle+NzthAJyF63kAHPCoAgzvAgBq3cMhygCANwOw7Q0FBy/A2SkBHqnbJll4pP4Xjysf3HuAkwBrOkjXAhgmJQVI278yKQEAuHrJ3Uov+BkEtgIFAFDS/1VDWLjFwYsRV/OoAPsJAO73EodXGagrAacqJwlI7xKggQDvoxEAXnnbJs34cPXptLjIznED+gAeWLNA9GlSUgC8yr9eJADAq6UcAAAA/SzBFYeaCJzFXV1EZQwGXr8AAC4B0ANweQKA/Sy2QHS0Xg8BztVB4gC/rwMAvjg7wEU9mf4Ub6tc0h6gA2CVB7GWQOcgBSDSBjkAAEAdlivAdIJQSQoAAND27woxoQOfQVZMAD6f6wGGAC4qAEwIAdzwD9GLr3IHADZIO4SzetJ5Nymueu0bcAiAAKtIyGnmIAVA+E6akFIBUOayl4ASPAMFcLcNJuBbK/y734lsGB787l0K6h1xzxULAMMMVALgFHw9jP6cAPy0GrvPlODjK2AKsBSkERqYHgqSQKivt5EAIbHqYxqgFDKi9ej4hOUzAMNFNsCWQd+RUhgCANUNAAS1HNyTjIPNAYAaoVLLlww42f/7Y6OtapqmultNozv7xoIgFBBeVXl3/54ceVEHNg8Idf0eleg+A6vNkmKnSgM8vRpQRg58gD0CoEVQTARAJXeuMjYcHo5NXSkBPGqM4YP2Ii4AQN8N0BgAKEMp7p89AqoB8EcBQGsEAHrK23b9fX3okoVs24v1b8ARgA4se4AYI9MAENn9s2hx15EI+N++AAAAuS0LAFgBAN83MCQWIlYIc2a4SPybswrAyxwAMJQD/AQA/mU2AJgBnwMeAF4q21J9vx+MLI5t/W+6AR8ABlgWIA5A+JQDIO1jTAoAKMkgAADEzwCAeQ8ADO2BtNmbAAD+fW0CpBHPEBuAZcPXJgCcZsOrAbDTwQL2QTdsBgDe+doWva9vQ2UL4YbvDTegGcAAM3rv4AC4YtFvBgC1xzYDAADg63ckSe3rrwv0Xw/QRYxxkTkN3zdIfg9nQFcCAOAxIAEAbIUGgBnm/5MAAH75OmBdL2+oXzjhJr0BBwAWcBDQx+CUA4B3roNEALDUZuIABQDAdXugABRukEC/JXZ/IVngtGEVcHsaXBYa0BK71gp4UgN6fAR8seIAZMUBzhTASd760AIAPvnaVu3XtzqNdsBmL0HcgAJgATNiFYA2yABI0aoFEABbbQEFMAPAt4IDVK8A3t0vEuDGAAk+gt1BwGobjYgUaADo8BsAfe/KMgAAXrg6QNnXaaoeDngheAMqgA3gAERv0AYpAN3mablPw3Ecxwm2ntmcKAocBgAI6AEX3EGI90gAMDLANjjA5QYfAA3A5xrABoAO5RIAY1926gD+qNpmza9H796phhciB3uwPCD6qg4QDROodD44Yo5XMCooiWkAAAAg2wMAMIP8hVIR7EYwa9F//8Iu4D+BiAN8colDADuABODiPQMAELQfQAA+idpGxxceUe98s3avfAOOAQywAER0UVIAeg54YlSuBMoFFKAEYJIJAFULFxwUbvgA8KnogVbhHvweEr0C9hsE6fsEsAYgALjQSE9Y1wa++xMBHpnaxn2+31R9t8Bst13luQFnAAPMqO8BUgDRO9NRvS4MoD7ZKgWAArDvTm8B+hTQfy6EHDVAq9EBr6QBtBgxzQDwGQDmAgWAXwfA2wsAnmg64F3fP9I/7YCbtoX/7QGOAQ4ATXsDZACuDUa1TuEVCSjwNbyIAAr6FyumhK6hGuD9O/EF4T07sAW+7HAMAN8BIEEHAMCIfi0AAD44Wi3qXw+lP5HQ0JbwvgGnARQw/akAASCE50L82TVCwNc+BLQpji8UAnnEpwR4KAH22rtqgK4qjnINAIKtI68FjXqDL6wCwH++mLYC/rMCADaoquPRUSMvd6Sm2q7YG5jPAQAOQK8P6hOAob0ac7apCABO/iq2RQS3B0AkOJCepgstnL+LAJdd0/tcA8RFwgj43AYAGHhbzyQ/t76hJBkLBADLfE0ivA0A9K6E99lzNT2bxQ2gA0SfVI1bnJPPP/31kBgKKBsAAAFgaS1ulCPMutLyrH/XdW0zkyt7OvoDuN89ANcTAABEsRp9nxtdH4D2KQBoNQGoEbjWte7w66lw6w0BACCk8N2d2PwoAAAAtLrqZBxQ+UQH9G3xVQIAXw0ATqIa2hrbSvuHPp2HB2uOtqg+DjBg+tNv+BQAatVVPx/VLEWH+u7EDADAP4Nr1QkgKwbsEAGWi6LfGgDAqImRoI/906DfJoDnBsALAJ7q2nL9qW+fL9/LU25+jwelwPRHo+FTAOBADTw7AM+F6ooAAOyT4rOAfQx2DpBSD+k5DYUE4GRlVQMgiffhXARY09YANAB+qjpI+qfp9ruWZkmqLQM/dgADRlA0RqNTAgB40ZdLAeA+o18KAEBFAMB/HHDeFsX+jAZYSOnFQ2GCqOYnKc0vACR5Q3QR+FQBThXoAD56Ogj9U7y9L6Pp0gn9p+fRAQEmHY0GBAD1EsFQASgvyXsVAAAbp6UA4P0BPSHYyvQK/6JBZ/hQZMO+pQUslCDBnuHAJADeSToU+id7PMcKeifbL3gWJKQ0/KCSmsuINgIAAKiYP2Ms5jZ/3zyRhcsCwLWEK2hm2+8JVfCrCaTT6/uTQYtXHfynAFAAPLgCfik6cP3TcdvTaIp0dv9jFwRM2qSDCgyz5N8GAADI6viljswEWzJ4+IXUnQHo8s1TtQUKvugCAADZD9Xc7eCCBb2jxgJ9vYoaIABO0d8GAFZpOtz6p/lDXrIQjFuRHwAJG0BUG/IBgGevl4QTw1CNLfJwxRUAaADcQOo3WYHtwv3lvb1ZACTYrcY5L5dFAAAznz35eF/q8D023oCGB3o+QHod5AEUp3u60rKa7gC8AtsGCPwBoO7mSRvd6dtGHNjTDQAAAASfNwAAAM7wGXZrS37RFygkoBthyT89KiQA8NzXAA==',
 'sui_call_connect.ogg': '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',
 'sui_call_end.ogg': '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',
 'sui_keypress.ogg': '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',
 'sui_lock.ogg': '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',
 'sui_tick.ogg': 'T2dnUwACAAAAAAAAAADa1jzcAAAAAEq/KnsBHgF2b3JiaXMAAAAAAcBdAAAAAAAABYoAAAAAAACpAU9nZ1MAAAAAAAAAAAAA2tY83AEAAABH8JCvDkD////////////////FA3ZvcmJpcw0AAABMYXZmNjIuMTIuMTAzAQAAAB8AAABlbmNvZGVyPUxhdmM2Mi4yOC4xMDMgbGlidm9yYmlzAQV2b3JiaXMiQkNWAQBAAAAYQhAqBa1jjjrIFSGMGaKgQsopxx1C0CGjJEOIOsY1xxhjR7lkikLJgdCQVQAAQAAApBxXUHJJLeecc6MYV8xx6CDnnHPlIGfMcQkl55xzjjnnknKOMeecc6MYVw5yKS3nnHOBFEeKcacY55xzpBxHinGoGOecc20xt5JyzjnnnHPmIIdScq4155xzpBhnDnILJeecc8YgZ8xx6yDnnHOMNbfUcs4555xzzjnnnHPOOeecc4wx55xzzjnnnHNuMecWc64555xzzjnnHHPOOeeccyA0ZBUAkAAAoKEoiuIoDhAasgoAyAAAEEBxFEeRFEuxHMvRJA0IDVkFAAABAAgAAKBIhqRIiqVYjmZpniZ6oiiaoiqrsmnKsizLsuu6LhAasgoASAAAUFEUxXAUBwgNWQUAZAAACGAoiqM4juRYkqVZngeEhqwCAIAAAAQAAFAMR7EUTfEkz/I8z/M8z/M8z/M8z/M8z/M8z/M8DQgNWQUAIAAAAIIoZBgDQkNWAQBAAAAIIRoZQ51SElwKFkIcEUMdQs5DqaWD4CmFJWPSU6xBCCF87z333nvvgdCQVQAAEAAAYRQ4iIHHJAghhGIUJ0RxpiAIIYTlJFjKeegkCN2DEEK4nHvLuffeeyA0ZBUAAAgAwCCEEEIIIYQQQggppJRSSCmmmGKKKcccc8wxxyCDDDLooJNOOsmkkk46yiSjjlJrKbUUU0yx5RZjrbXWnHOvQSljjDHGGGOMMcYYY4wxxhgjCA1ZBQCAAAAQBhlkkEEIIYQUUkgppphyzDHHHANCQ1YBAIAAAAIAAAAcRVIkR3IkR5IkyZIsSZM8y7M8y7M8TdRETRVV1VVt1/ZtX/Zt39Vl3/Zl29VlXZZl3bVtXdZdXdd1Xdd1Xdd1Xdd1Xdd1XdeB0JBVAIAEAICO5DiO5DiO5EiOpEgKEBqyCgCQAQAQAICjOIrjSI7kWI4lWZImaZZneZaneZqoiR4QGrIKAAAEABAAAAAAAICiKIqjOI4kWZamaZ6neqIomqqqiqapqqpqmqZpmqZpmqZpmqZpmqZpmqZpmqZpmqZpmqZpmqZpmqZpAqEhqwAACQAAHcdxHEdxHMdxJEeSJCA0ZBUAIAMAIAAAQ1EcRXIsx5I0S7M8y9NEz/RcUTZ1U1dtIDRkFQAACAAgAAAAAAAAx3M8x3M8yZM8y3M8x5M8SdM0TdM0TdM0TdM0TdM0TdM0TdM0TdM0TdM0TdM0TdM0TdM0TdM0TdM0TQNCQ1YCAGQAABCTkEpOsVdGKcYktF4qpBST1HuomGJMOu2pQgYpB7mHSiGloNPeMqWQUgx7p5hCyBjqoYOQMYWw19pzz733HggNWREARAEAAMYgxhBjyDEmJYMSMcckZFIi55yUTkompaRWWsykhJhKi5FzTkonJZNSWgupZZJKayWmAgAAAhwAAAIshEJDVgQAUQAAiDFIKaQUUkoxp5hDSinHlGNIKeWcck45x5h0ECrnGHQOSqSUco45p5xzEjIHlXMOQiadAACAAAcAgAALodCQFQFAnAAAgJBzijEIEWMQQgkphVBSqpyT0kFJqYOSUkmpxZJSjJVzUjoJKXUSUiopxVhSii2kVGNpLdfSUo0txpxbjL2GlGItqdVaWqu5xVhzizX3yDlKnZTWOimtpdZqTa3V2klpLaTWYmktxtZizSnGnDMprYWWYiupxdhiyzW1mHNpLdcUY88pxp5rrLnHnIMwrdWcWss5xZh7zLHnmHMPknOUOimtdVJaS63VmlqrNZPSWmmtxpBaiy3GnFuLMWdSWiypxVhaijHFmHOLLdfQWq4pxpxTiznHWoOSsfZeWqs5xZh7iq3nmHMwNseeO0q5ltZ6Lq31XnMuQtbci2gt59RqDyrGnnPOwdjcgxCt5Zxq7D3F2HvuORjbc/Ct1uBbzUXInIPQufimezBG1dqDzLUImXMQOugidPDJeJRqLq3lXFrrPdYafM05CNFa7inG3lOLvdeem7C9ByFayz3F2IOKMfiaczA652JUrcHHnIOQtRahey9K5yCUqrUHmWtQMtcidPDF6KCLLwAAYMABACDAhDJQaMiKACBOAIBByDmlGIRKKQihhJRCKClVjEnImIOSMSellFJaCCW1ijEImWNSMsekhBJaKiW0EkppqZTSWiiltZZajCm1FkMpqYVSWiultJZaqjG1VmPEmJTMOSmZY1JKKa2VUlqrHJOSMSipg5BKKSnFUlKLlXNSMuiodBBKKqnEVFJpraTSUimlxZJSbCnFVFuLtYZSWiypxFZSajG1VFuLMdeIMSkZc1Iy56SUUlIrpbSWOSelg45K5qCkklJrpaQUM+akdA5KyiCjUlKKLaUSUyiltZJSbKWk1lqMtabUWi0ltVZSarGUEluLMdcWS02dlNZKKjGGUlprMeaaWosxlBJbKSnGkkpsrcWaW2w5hlJaLKnEVkpqsdWWY2ux5tRSjSm1mltsucaUU4+19pxaqzW1VGNrseZYW2+11pw7Ka2FUlorJcWYWouxxVhzKCW2klJspaQYW2y5thZjD6G0WEpqsaQSY2sx5hhbjqm1WltsuabUYq219hxbbj2lFmuLsebSUo01195jTTkVAAAw4AAAEGBCGSg0ZCUAEAUAABjDGGMQGqWcc05Kg5RzzknJnIMQQkqZcxBCSClzTkJKLWXOQUiptVBKSq3FFkpJqbUWCwAAKHAAAAiwQVNicYBCQ1YCAFEAAIgxSjEGoTFGKecgNMYoxRiESinGnJNQKcWYc1Ayx5yDUErmnHMQSgkhlFJKSiGEUkpJqQAAgAIHAIAAGzQlFgcoNGRFABAFAAAYY5wzziEKnaXOUiSpo9ZRayilGkuMncZWe+u50xp7bbk3lEqNqdaOa8u51d5pTT23HAsAADtwAAA7sBAKDVkJAOQBABDGKMWYc84ZhRhzzjnnDFKMOeecc4ox55yDEELFmHPOQQghc845CKGEkjnnHIQQSuicg1BKKaV0zkEIoZRSOucghFJKKZ1zEEoppZQCAIAKHAAAAmwU2ZxgJKjQkJUAQB4AAGAMQs5Jaa1hzDkILdXYMMYclJRii5yDkFKLuUbMQUgpxqA7KCm1GGzwnYSUWos5B5NSizXn3oNIqbWag8491VZzz733nGKsNefecy8AAHfBAQDswEaRzQlGggoNWQkA5AEAEAgpxZhzzhmlGHPMOeeMUowx5pxzijHGnHPOQcUYY845ByFjzDnnIISQMeaccxBC6JxzDkIIIXTOOQchhBA656CDEEIInXMQQgghhAIAgAocAAACbBTZnGAkqNCQlQBAOAAAACGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBC6JxzzjnnnHPOOeecc84555xzzjknAMi3wgHA/8HGGVaSzgpHgwsNWQkAhAMAAApBKKViEEopJZJOOimdk1BKKZGDUkrppJRSSgmllFJKCKWUUkoIHZRSQimllFJKKaWUUkoppZRSOimllFJKKaWUyjkppZNSSimlRM5JKSGUUkoppYRSSimllFJKKaWUUkoppZRSSimlhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEAgC4GxwAIBJsnGEl6axwNLjQkJUAQEgAAKAUc45KCCmUkFKomKKOQikppFJKChFjzknqHIVQUiipg8o5CKWklEIqIXXOQQclhZBSCSGVjjroKJRQUiollNI5KKWEFEpKKZWQQkipdJRSKCWVlEIqIZVSSkgllRBKCp2kVEoKqaRUUgiddJBCJyWkkkoKqZOUUiolpZRKSiV0UkIqKaUQQkqplBBKSCmlTlJJqaQUQighhZRSSiWlkkpKIZVUQgmlpJRSKKGkVFJKKaWSUikAAODAAQAgwAg6yaiyCBtNuPAAFBqyEgAgAwBAlHTWaadJIggxRZknDSnGILWkLMMQU5KJ8RRjjDkoRkMOMeSUGBdKCKGDYjwmlUPKUFG5t9Q5BcUWY3zvsRcBAAAIAgAEhAQAGCAomAEABgcIIwcCHQEEDm0AgIEImQkMCqHBQSYAPEBESAUAiQmK0oUuCCGCdBFk8cCFEzeeuOGEDm0QAAAAAAAQAPABAJBQABER0cxVWFxgZGhscHR4fICEBAAAAAAACAB8AAAkIkBERDRzFRYXGBkaGxwdHh8gIQEAAAAAAAAAAEBAQAAAAAAAIAAAAEBAT2dnUwAETwUAAAAAAADa1jzcAgAAAEP736oFU1BQZkv8voKObnMBaumCeWNomfK8ncFvZ0iV3tZ1gyWbzePxOPsQLePW4C1Gd8MKn3Vw/LomocHr0u3hF7JsqeOHa+HoGtR1uKIBoMy7/+z9P0WEQ8IIAPzSGjxHjwaQapWw3FDNcvOrn53+88HAbEzOwYr4m9lGq8+ThC2ouAE0M6SsP/c7IQCYxsHfz7E9jNrHsKOKun9eGr/iGjMbv76hRvMAH2oX9MxQx9w7oMNVCXfbUoe9+fV/g4MH3ez+pRKf3Q02/PGR6uyPcmcFAGAxn/3c9c0XnQF9XMv3C7r//DTXX2U/z4B03jCfw+fM3cf5SePyohkaqNvEEk2OiYeVNswx2xbgyyp0VFWprh7XOCmrThXVe3SxF0F95fxe0NVKdH6JYvaubarfGkX1xmwMBhuSFJa2yHVj+BmosjbthWRToC0I4Pwiwq1BboRBGVu0edrZh/UCDyi+eBpeaPrzEcDEY0kiHicxCaDNs5O7p2icX0i+X+6eAoD5YMMEPKfUenl8g5kXgMFOMusEP6OrcqoBqt+c8QxPH/ANFx9fJ/IYK/gGZAM=',
 'sui_touch.ogg': 'T2dnUwACAAAAAAAAAAB+uriKAAAAALpCivsBHgF2b3JiaXMAAAAAAcBdAAAAAAAABYoAAAAAAACpAU9nZ1MAAAAAAAAAAAAAfrq4igEAAACGHCnmDnT////////////////FA3ZvcmJpcw0AAABMYXZmNjIuMTIuMTAzBAAAAB8AAABlbmNvZGVyPUxhdmM2Mi4yOC4xMDMgbGlidm9yYmlzDQAAAFRJVExFPUFfVG91Y2gOAAAAQVJUSVNUPVNhbXN1bmcNAAAAQUxCVU09U2Ftc3VuZwEFdm9yYmlzIkJDVgEAQAAAGEIQKgWtY446yBUhjBmioELKKccdQtAhoyRDiDrGNccYY0e5ZIpCyYHQkFUAAEAAAKQcV1BySS3nnHOjGFfMcegg55xz5SBnzHEJJeecc44555JyjjHnnHOjGFcOcikt55xzgRRHinGnGOecc6QcR4pxqBjnnHNtMbeScs4555xz5iCHUnKuNeecc6QYZw5yCyXnnHPGIGfMcesg55xzjDW31HLOOeecc84555xzzjnnnHOMMeecc84555xzbjHnFnOuOeecc8455xxzzjnnnHMgNGQVAJAAAKChKIriKA4QGrIKAMgAABBAcRRHkRRLsRzL0SQNCA1ZBQAAAQAIAACgSIakSIqlWI5maZ4meqIomqIqq7JpyrIsy7Lrui4QGrIKAEgAAFBRFMVwFAcIDVkFAGQAAAhgKIqjOI7kWJKlWZ4HhIasAgCAAAAEAABQDEexFE3xJM/yPM/zPM/zPM/zPM/zPM/zPM/zPA0IDVkFACAAAACCKGQYA0JDVgEAQAAACCEaGUOdUhJcChZCHBFDHULOQ6mlg+AphSVj0lOsQQghfO89995774HQkFUAABAAAGEUOIiBxyQIIYRiFCdEcaYgCCGE5SRYynnoJAjdgxBCuJx7y7n33nsgNGQVAAAIAMAghBBCCCGEEEIIKaSUUkgppphiiinHHHPMMccggwwy6KCTTjrJpJJOOsoko45Saym1FFNMseUWY6211pxzr0EpY4wxxhhjjDHGGGOMMcYYIwgNWQUAgAAAEAYZZJBBCCGEFFJIKaaYcswxxxwDQkNWAQCAAAACAAAAHEVSJEdyJEeSJMmSLEmTPMuzPMuzPE3URE0VVdVVbdf2bV/2bd/VZd/2ZdvVZV2WZd21bV3WXV3XdV3XdV3XdV3XdV3XdV3XgdCQVQCABACAjuQ4juQ4juRIjqRIChAasgoAkAEAEACAoziK40iO5FiOJVmSJmmWZ3mWp3maqIkeEBqyCgAABAAQAAAAAACAoiiKoziOJFmWpmmep3qiKJqqqoqmqaqqapqmaZqmaZqmaZqmaZqmaZqmaZqmaZqmaZqmaZqmaZqmaQKhIasAAAkAAB3HcRxHcRzHcSRHkiQgNGQVACADACAAAENRHEVyLMeSNEuzPMvTRM/0XFE2dVNXbSA0ZBUAAAgAIAAAAAAAAMdzPMdzPMmTPMtzPMeTPEnTNE3TNE3TNE3TNE3TNE3TNE3TNE3TNE3TNE3TNE3TNE3TNE3TNE3TNE0DQkNWAgBkAAAQk5BKTrFXRinGJLReKqQUk9R7qJhiTDrtqUIGKQe5h0ohpaDT3jKlkFIMe6eYQsgY6qGDkDGFsNfac8+99x4IDVkRAEQBAADGIMYQY8gxJiWDEjHHJGRSIueclE5KJqWkVlrMpISYSouRc05KJyWTUloLqWWSSmslpgIAAAIcAAACLIRCQ1YEAFEAAIgxSCmkFFJKMaeYQ0opx5RjSCnlnHJOOceYdBAq5xh0DkqklHKOOaeccxIyB5VzDkImnQAAgAAHAIAAC6HQkBUBQJwAAICQc4oxCBFjEEIJKYVQUqqck9JBSamDklJJqcWSUoyVc1I6CSl1ElIqKcVYUootpFRjaS3X0lKNLcacW4y9hpRiLanVWlqrucVYc4s198g5Sp2U1jopraXWak2t1dpJaS2k1mJpLcbWYs0pxpwzKa2FlmIrqcXYYss1tZhzaS3XFGPPKcaea6y5x5yDMK3VnFrLOcWYe8yx55hzD5JzlDoprXVSWkut1ZpaqzWT0lpprcaQWostxpxbizFnUlosqcVYWooxxZhziy3X0FquKcacU4s5x1qDkrH2XlqrOcWYe4qt55hzMDbHnjtKuZbWei6t9V5zLkLW3ItoLefUag8qxp5zzsHY3IMQreWcauw9xdh77jkY23PwrdbgW81FyJyD0Ln4pnswRtXag8y1CJlzEDroInTwyXiUai6t5Vxa6z3WGnzNOQjRWu4pxt5Ti73XnpuwvQchWss9xdiDijH4mnMwOudiVK3Bx5yDkLUWoXsvSucglKq1B5lrUDLXInTwxeigiy8AAGDAAQAgwIQyUGjIigAgTgCAQcg5pRiESikIoYSUQigpVYxJyJiDkjEnpZRSWggltYoxCJljUjLHpIQSWioltBJKaamU0loopbWWWowptRZDKamFUlorpbSWWqoxtVZjxJiUzDkpmWNSSimtlVJaqxyTkjEoqYOQSikpxVJSi5VzUjLoqHQQSiqpxFRSaa2k0lIppcWSUmwpxVRbi7WGUlosqcRWUmoxtVRbizHXiDEpGXNSMueklFJSK6W0ljknpYOOSuagpJJSa6WkFDPmpHQOSsogo1JSii2lElMopbWSUmylpNZajLWm1FotJbVWUmqxlBJbizHXFktNnZTWSioxhlJaazHmmlqLMZQSWykpxpJKbK3FmltsOYZSWiypxFZKarHVlmNrsebUUo0ptZpbbLnGlFOPtfacWqs1tVRja7HmWFtvtdacOymthVJaKyXFmFqLscVYcygltpJSbKWkGFtsubYWYw+htFhKarGkEmNrMeYYW46ptVpbbLmm1GKttfYcW249pRZri7Hm0lKNNdfeY005FQAAMOAAABBgQhkoNGQlABAFAAAYwxhjEBqlnHNOSoOUc85JyZyDEEJKmXMQQkgpc05CSi1lzkFIqbVQSkqtxRZKSam1FgsAAChwAAAIsEFTYnGAQkNWAgBRAACIMUoxBqExRinnIDTGKMUYhEopxpyTUCnFmHNQMsecg1BK5pxzEEoJIZRSSkohhFJKSakAAIACBwCAABs0JRYHKDRkRQAQBQAAGGOcM84hCp2lzlIkqaPWUWsopRpLjJ3GVnvrudMae225N5RKjanWjmvLudXeaU09txwLAAA7cAAAO7AQCg1ZCQDkAQAQxijFmHPOGYUYc8455wxSjDnnnHOKMeecgxBCxZhzzkEIIXPOOQihhJI55xyEEEronINQSimldM5BCKGUUjrnIIRSSimdcxBKKaWUAgCAChwAAAJsFNmcYCSo0JCVAEAeAABgDELOSWmtYcw5CC3V2DDGHJSUYoucg5BSi7lGzEFIKcagOygptRhs8J2ElFqLOQeTUos1596DSKm1moPOPdVWc8+995xirDXn3nMvAAB3wQEA7MBGkc0JRoIKDVkJAOQBABAIKcWYc84ZpRhzzDnnjFKMMeacc4oxxpxzzkHFGGPOOQchY8w55yCEkDHmnHMQQuiccw5CCCF0zjkHIYQQOueggxBCCJ1zEEIIIYQCAIAKHAAAAmwU2ZxgJKjQkJUAQDgAAAAhhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQuicc84555xzzjnnnHPOOeecc845JwDIt8IBwP/BxhlWks4KR4MLDVkJAIQDAAAKQSilYhBKKSWSTjopnZNQSimRg1JK6aSUUkoJpZRSSgillFJKCB2UUkIppZRSSimllFJKKaWUUjoppZRSSimllMo5KaWTUkoppUTOSSkhlFJKKaWEUkoppZRSSimllFJKKaWUUkoppYQQQgghhBBCCCGEEEIIIYQQQgghhBBCCCGEEEIIIYQQQgghhAIAuBscACASbJxhJemscDS40JCVAEBIAACgFHOOSggplJBSqJiijkIpKaRSSgoRY85J6hyFUFIoqYPKOQilpJRCKiF1zkEHJYWQUgkhlY466CiUUFIqJZTSOSilhBRKSimVkEJIqXSUUigllZRCKiGVUkpIJZUQSgqdpFRKCqmkVFIInXSQQiclpJJKCqmTlFIqJaWUSkoldFJCKimlEEJKqZQQSkgppU5SSamkFEIoIYWUUkolpZJKSiGVVEIJpaSUUiihpFRSSimlklIpAADgwAEAIMAIOsmosggbTbjwABQashIAIAMAQJR01mmnSSIIMUWZJw0pxiC1pCzDEFOSifEUY4w5KEZDDjHklBgXSgihg2I8JpVDylBRubfUOQXFFmN877EXAQAACAIABIQEABggKJgBAAYHCCMHAh0BBA5tAICBCJkJDAqhwUEmADxAREgFAIkJitKFLgghgnQRZPHAhRM3nrjhhA5tEAAAAAAAEADwAQCQUAAREdHMVVhcYGRobHB0eHyAhAQAAAAAAAgAfAAAJCJAREQ0cxUWFxgZGhscHR4fICEBAAAAAAAAAABAQEAAAAAAACAAAABAQE9nZ1MABBYGAAAAAAAAfrq4igIAAACKOqbuBlpWRgEBAQTX03UovaEBMDqb4ACgGg8d/+/cSa9ef7l0YZPw8kVbCQUEQv/I/eL5y5vsP+v2x7qT8BFbxkqHj19fxmpGrZLqOC8pKftG2mhd+XmKcjfqTezExlW8CtfLAfzQEw0mfIBhBzAXIPn4aHi4xGt6Z9eDJeqdhoQVAAB4/2xvOEbz9L/BRK0Mg6aLTPac5S8LJAGAPz69eidHvs9YYxjszeh0+fQ0mDN6w5CDf4lYmC9i/Ka3xjoUzQvg6clPQmEAAADou33aS+oePGnKk4bK5fs1UADgzu+yv4xPZGCfObc4hSb19fsYPaCHBZwY4M1HonnPFNSNJgoODg==',
 'sui_unlock.ogg': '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',
 'xring_candy.ogg': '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',
 'xring_celesta.ogg': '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',
 'xring_digital.ogg': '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',
 'xring_fairyland.ogg': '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',
}
def _emb_write(fn):
    """v147: brand sounds ship inside bot.py and are written into the fx pack dir on first use"""
    b = _EMB_BRAND.get(fn)
    if not b: return None
    try:
        d = _fxp_dir(); os.makedirs(d, exist_ok=True)
        p = os.path.join(d, fn)
        if not os.path.exists(p):
            open(p, "wb").write(base64.b64decode(b))
        return p
    except Exception:
        return None
def _fxp_file(fn):
    p = _emb_write(fn)
    if p and os.path.exists(p): return p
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


# ================= v147: brand sounds (OEM system media, credited in /credits) =================
FX.update({
 "callstart": ["بداية مكالمة", ["بداية مكالمة", "بدايه مكالمه", "call connect", "call start"], "fxp:sui_call_connect.ogg", "pack", 1.2, 1.0, "Samsung One UI Call_Connect", "Samsung One UI system sounds (OEM)"],
 "callend": ["نهاية مكالمة", ["نهاية مكالمة", "نهايه مكالمه", "قفل المكالمة", "call end"], "fxp:sui_call_end.ogg", "pack", 1.2, 1.0, "Samsung One UI TW_Call_Disconnect", "Samsung One UI system sounds (OEM)"],
 "phonetouch": ["لمس الموبايل", ["لمس الموبايل", "لمس الشاشة", "تاتش", "touch sound"], "fxp:sui_touch.ogg", "pack", 0.6, 1.0, "Samsung One UI TW_Touch", "Samsung One UI system sounds (OEM)"],
 "phonelock": ["قفل الشاشة", ["قفل الشاشة", "فتح الشاشة", "lock screen", "unlock screen"], "fxp:sui_lock.ogg", "pack", 0.8, 1.0, "Samsung One UI Lock", "Samsung One UI system sounds (OEM)"],
 "ringsamsung": ["نغمة سامسونج", ["نغمة سامسونج", "نغمه سامسونج", "رنين سامسونج", "samsung ringtone"], "fxp:sring_asteroid.ogg", "pack", 8.0, 0.9, "Samsung One UI Asteroid", "Samsung One UI system sounds (OEM)"],
 "ringxiaomi": ["نغمة شاومي", ["نغمة شاومي", "نغمه شاومي", "رنين شاومي", "xiaomi ringtone", "poco ringtone"], "fxp:xring_candy.ogg", "pack", 8.0, 0.9, "Xiaomi MIUI 14 Candy", "Xiaomi MIUI 14 stock ringtones (OEM)"],
})
FX_VARIANTS.setdefault("phonetouch", []).extend([_fxpv("sui_tick.ogg", "تكة لمس"), _fxpv("sui_keypress.ogg", "لمسة كيبورد")])
FX_VARIANTS.setdefault("phonelock", []).extend([_fxpv("sui_unlock.ogg", "فتح الشاشة")])
FX_VARIANTS.setdefault("ringsamsung", []).extend([_fxpv("sring_polaris.ogg", "Polaris")])
FX_VARIANTS.setdefault("ringxiaomi", []).extend([_fxpv("xring_celesta.ogg", "Celesta"), _fxpv("xring_fairyland.ogg", "Fairyland"), _fxpv("xring_digital.ogg", "DigitalUniverse")])
# ================= end v147 =================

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

_AFX_STEMS.extend([
 ("callstart", ["بدايه مكالمه", "بداية مكالمة"]),
 ("callend", ["نهايه مكالمه", "نهاية مكالمة"]),
 ("phonetouch", ["لمس الشاشه", "لمس الموبايل"]),
 ("phonelock", ["قفل الشاشه", "قفل الشاشة"]),
 ("ringsamsung", ["نغمه سامسونج", "نغمة سامسونج"]),
 ("ringxiaomi", ["نغمه شاومي", "نغمة شاومي"]),
])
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
FX_UNIVERSAL = {"callstart","callend","phonetouch","phonelock","ringsamsung","ringxiaomi","streetcrowd","traffic","pen","dooropen","fireworks","reload","door","steps","rain","thunder","car","horn","phone","bell","applause","cheer","dog","dogs","cat","birds","wind","water",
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
