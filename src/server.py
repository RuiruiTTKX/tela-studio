# -*- coding: utf-8 -*-
"""tela 出片台 · 多卡版（含操作日志）。"""
import json, os, re, shutil, subprocess, threading, time, urllib.parse, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.abspath(__file__))

CFGFILE = os.path.join(ROOT, "config.json")
DEFAULTS = {
    "port": 8770,
    "tela_exe": r"C:\tela\bin\tela.exe",
    "tela_models": r"D:\ComfyUI\models",
    "comfy_models": r"D:\ComfyUI\models",
    "ffmpeg_dir": r"C:\ffmpeg\bin",
    "project_root": r"D:\my-project",
    "output_dir": r"D:\my-project\output",
    "log_dir": r"D:\my-project\logs",
}


def load_appcfg():
    """读 config.json；容忍记事本 / PowerShell 造成的 UTF-8 BOM。"""
    c = dict(DEFAULTS)
    try:
        with open(CFGFILE, encoding="utf-8-sig") as f:
            c.update({k: v for k, v in json.load(f).items() if not k.startswith("_")})
    except Exception:
        pass
    return c


APPCFG = load_appcfg()
PORT = int(os.environ.get("WEBUI_PORT", str(APPCFG["port"])))
TELA_EXE = APPCFG["tela_exe"]
OUTDIR = APPCFG["output_dir"]
HISTFILE = os.path.join(ROOT, "history.json")
LOG = os.path.join(APPCFG["log_dir"], "tela_serve.log")
PROJ = APPCFG["project_root"]
EP_ROOT = os.path.join(PROJ, "短剧项目", "剧集")
VID_ROOT = os.path.join(PROJ, "视频")
FFDIR = APPCFG["ffmpeg_dir"]
STEM = os.path.join(PROJ, "短剧项目", "_当前状态.md")
CREATE_NO_WINDOW = 0x08000000
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")
for _d in (OUTDIR, APPCFG["log_dir"]):
    try:
        os.makedirs(_d, exist_ok=True)
    except Exception:
        pass

DEFAULT_CFG = {"checkpoint": "minimax_h3_ref2va_pruned_int8_convrot.safetensors", "quant": "int8",
               "lora_pika": 0.7, "lora_realism": 1.0, "lora_camera": 0.4}
ENGINES = {
    "1": {"device": 1, "port": 8765, "enabled": True, "proc": None, "state": "stopped"},
    "3": {"device": 3, "port": 8766, "enabled": True, "proc": None, "state": "stopped"},
    "0": {"device": 0, "port": 8767, "enabled": False, "proc": None, "state": "stopped"},
    "2": {"device": 2, "port": 8768, "enabled": False, "proc": None, "state": "stopped"},
}
CFG = dict(DEFAULT_CFG)
LOCK = threading.Lock()
LORA_FILES = {"pika": "pika_h3_flex_ref2va_v1_bf16.safetensors",
              "realism": "h3-realism-people-t2v-i2v-r2v.safetensors",
              "camera": "camera_motion_h3_lora_v1_1000_pruned.safetensors"}
START_TAGS = ("subject_definitions:", "integrated_multimodal_description:")
META_RE = re.compile(r"^(SKILLS SCANNED:|Q[1-6]_[A-Z]+:)")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
SHOT_RE = re.compile(r"^(?:S)?([0-9]{3}[A-Z]?[0-9]*)[_ ]")

OPS = []
MAX_OPS = 200


def op(who, action, detail=""):
    OPS.append({"t": time.time(), "who": who, "action": action, "detail": detail})
    if len(OPS) > MAX_OPS:
        del OPS[:len(OPS) - MAX_OPS]


def clean_prompt(text):
    lines = text.split("\n")
    start = 0
    for i, l in enumerate(lines):
        if any(l.strip().startswith(x) for x in START_TAGS):
            start = i; break
    end = len(lines)
    for i in range(start, len(lines)):
        s = lines[i].strip()
        if s.startswith("non_diegetic_music:"):
            end = i + 1; break
        if s.startswith("[") and CJK_RE.search(s):
            end = i; break
    out = [l for l in lines[start:end] if not META_RE.match(l.strip())]
    return "\n".join(out).strip()


def load_hist():
    try: return json.load(open(HISTFILE, encoding="utf-8"))
    except Exception: return []


def save_hist(h):
    with LOCK:
        json.dump(h, open(HISTFILE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


HIST = load_hist()


def call(port, path, method="GET", body=None, timeout=900):
    url = "http://127.0.0.1:%d%s" % (port, path)
    req = urllib.request.Request(url, data=body, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.headers.get("Content-Type", "application/octet-stream"), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", "application/json"), e.read()
    except Exception as e:
        return 502, "application/json", json.dumps({"error": str(e)}).encode()


def health_of(e, timeout=3, max_age=3.0):
    now = time.time()
    cached = e.get("_h")
    if cached and now - e.get("_h_ts", 0) < max_age:
        return cached
    try:
        c, t, d = call(e["port"], "/health", timeout=timeout)
        h = json.loads(d.decode()) if c == 200 else None
    except Exception:
        h = None
    e["_h"] = h
    e["_h_ts"] = now
    return h


def build_args(dev, port):
    a = [TELA_EXE, "serve", "--device", str(dev), "--port", str(port),
         "--checkpoint", CFG["checkpoint"],
         "--quant", "dit=%s" % CFG["quant"], "--quant", "vae-video-dec=int8", "--spark", "on"]
    for key, name in (("lora_pika", "pika"), ("lora_realism", "realism"), ("lora_camera", "camera")):
        w = float(CFG.get(key, 0) or 0)
        a += ["--lora", "%s:%s:%s" % (LORA_FILES[name], w, "branch" if name == "pika" else "fold")]
    return a


def start_engine(key):
    e = ENGINES[key]
    if e["state"] in ("starting", "ready"):
        return
    e["state"] = "starting"
    try:
        env = os.environ.copy()
        # 三个路径全部来自 config.json，换机器只改配置
        env["COMFYUI_MODELS"] = APPCFG["comfy_models"]
        env["TELA_MODELS"] = APPCFG["tela_models"]
        env["PATH"] = (os.path.dirname(TELA_EXE) + ";" + FFDIR + ";"
                       + env.get("PATH", ""))
        tela_cwd = os.path.dirname(os.path.dirname(TELA_EXE)) or "."
        p = subprocess.Popen(build_args(e["device"], e["port"]), cwd=tela_cwd, env=env,
                             stdout=open(LOG, "ab"), stderr=subprocess.STDOUT,
                             creationflags=CREATE_NO_WINDOW)
        e["proc"] = p
        t0 = time.time()
        while time.time() - t0 < 240:
            h = health_of(e, timeout=3)
            if h and h.get("ready"):
                e["state"] = "ready"; return
            if p.poll() is not None:
                e["state"] = "crashed"; return
            time.sleep(3)
        e["state"] = "timeout"
    except Exception:
        e["state"] = "error"


def stop_engine(key):
    e = ENGINES[key]
    p = e.get("proc")
    if p and p.poll() is None:
        try: p.kill(); p.wait(timeout=10)
        except Exception: pass
    e["proc"] = None
    e["state"] = "stopped"
    e["_h"] = None
    e["_h_ts"] = 0


def probe(path):
    exe = os.path.join(FFDIR, "ffprobe.exe")
    try:
        r = subprocess.run([exe, "-v", "error", "-show_entries",
                            "stream=codec_type,codec_name,width,height,pix_fmt,channels,sample_rate",
                            "-show_entries", "format=duration", "-of", "json", path],
                           capture_output=True, text=True, timeout=60, creationflags=CREATE_NO_WINDOW)
        return json.loads(r.stdout or "{}")
    except Exception:
        return {}


def qc_video(path):
    checks = []
    if not os.path.exists(path):
        return {"ok": False, "checks": [{"name": "文件", "pass": False, "detail": "找不到"}]}
    info = probe(path)
    streams = info.get("streams", [])
    v = next((x for x in streams if x.get("codec_type") == "video"), None)
    a = next((x for x in streams if x.get("codec_type") == "audio"), None)
    dur = float(info.get("format", {}).get("duration") or 0)
    pix = (v or {}).get("pix_fmt", "")
    checks.append({"name": "8bit", "pass": pix == "yuv420p", "detail": pix or "无视频流"})
    checks.append({"name": "音轨", "pass": bool(a), "detail": ((a or {}).get("codec_name") or "无")})
    checks.append({"name": "时长", "pass": 6.0 <= dur <= 12.0, "detail": ("%.2f s" % dur)})
    frames = []
    try:
        for i, t in enumerate([0.1, dur / 2.0, max(0.1, dur - 0.15)]):
            out = os.path.join(OUTDIR, "_qc_%s_%d.png" % (os.path.basename(path)[:20], i))
            subprocess.run([os.path.join(FFDIR, "ffmpeg.exe"), "-v", "error", "-y",
                            "-ss", "%.3f" % t, "-i", path, "-vframes", "1", out],
                           capture_output=True, timeout=60, creationflags=CREATE_NO_WINDOW)
            if os.path.exists(out) and os.path.getsize(out) > 1000:
                frames.append(os.path.basename(out))
    except Exception:
        pass
    checks.append({"name": "抽帧", "pass": len(frames) == 3, "detail": ("%d/3" % len(frames))})
    return {"ok": all(c["pass"] for c in checks), "checks": checks, "frames": frames, "duration": dur}


def preflight(body):
    problems, warns = [], []
    pf = body.get("prompt_file") or ""
    refs = body.get("refs") or []
    shot = (body.get("shot") or "").strip()
    frames = int(body.get("frames") or 192)
    if (frames - 5) % 17 != 0 or not (22 <= frames <= 345):
        nxt = ((frames - 5) // 17 + 1) * 17 + 5
        warns.append("帧数 %d 会被 VAE 改成 %d（规则 17n+5，22~345）" % (frames, nxt))
    try:
        text = open(pf, encoding="utf-8").read()
    except Exception:
        text = ""
    nums = sorted({int(x) for x in re.findall(r"<Picture (\d)>", text)})
    if nums:
        need = max(nums); have = len(refs)
        if have < need:
            problems.append("提示词引用到 <Picture %d>，实际只给了 %d 张参考图" % (need, have))
        elif have > need:
            warns.append("给了 %d 张参考图，提示词只用到 %d 张" % (have, need))
    if shot and pf:
        base = os.path.splitext(os.path.basename(pf))[0].upper()
        if shot.upper() not in base and base not in shot.upper():
            warns.append("镜头写的是 %s，提示词文件是 %s" % (shot, base))
    ff = (body.get("first_frame") or "").strip()
    lf = (body.get("last_frame") or "").strip()
    if ff and not os.path.exists(ff):
        problems.append("首帧路径不存在")
    if lf and not os.path.exists(lf):
        problems.append("尾帧路径不存在")
    return {"ok": not problems, "problems": problems, "warns": warns}


def pin_job(job, note):
    job["pinned"] = True
    job["pin_note"] = note
    job["pinned_at"] = time.time()
    save_hist(HIST)
    try:
        with open(STEM, "a", encoding="utf-8") as f:
            f.write("\n- **定版** %s / %s · %s · %s%s\n" % (
                job.get("ep", ""), job.get("shot", ""), time.strftime("%Y-%m-%d %H:%M"),
                job.get("file", ""), ("　理由：" + note) if note else ""))
        return True
    except Exception:
        return False


def scan_shots(ep):
    shots = {}
    pd = os.path.join(EP_ROOT, ep, "制作成果", "prompts_" + ep.lower())
    if os.path.isdir(pd):
        for fn in sorted(os.listdir(pd)):
            if not fn.lower().endswith(".txt"): continue
            m = SHOT_RE.match(fn)
            if not m: continue
            key = m.group(1).upper()
            st = shots.setdefault(key, {"shot": key, "prompts": [], "videos": 0,
                                        "versions": 0, "pinned": None, "wasted": 0})
            st["prompts"].append(fn)
    vd = os.path.join(VID_ROOT, ep)
    if os.path.isdir(vd):
        for d in sorted(os.listdir(vd)):
            fp = os.path.join(vd, d)
            if not os.path.isdir(fp): continue
            key = d.upper()
            st = shots.setdefault(key, {"shot": key, "prompts": [], "videos": 0,
                                        "versions": 0, "pinned": None, "wasted": 0})
            try:
                st["videos"] = len([x for x in os.listdir(fp) if x.lower().endswith(".mp4")])
            except Exception:
                pass
    for h in HIST:
        if (h.get("ep") or "") != ep: continue
        key = (h.get("shot") or "").upper()
        if not key: continue
        st = shots.setdefault(key, {"shot": key, "prompts": [], "videos": 0,
                                    "versions": 0, "pinned": None, "wasted": 0})
        if h.get("file"): st["versions"] += 1
        if h.get("wasted"): st["wasted"] += 1
        if h.get("pinned"):
            st["pinned"] = {"file": h.get("file"), "note": h.get("pin_note", ""), "at": h.get("pinned_at", 0)}
    out = []
    for k in sorted(shots):
        st = shots[k]
        st["status"] = ("定版" if st["pinned"] else
                        ("已拍" if st["versions"] > 0 else
                         ("有片" if st["videos"] > 0 else "未拍")))
        out.append(st)
    return out


def archive(job):
    ep = (job.get("ep") or "").strip(); shot = (job.get("shot") or "").strip()
    if not ep or not shot or not job.get("file"): return None
    src = os.path.join(OUTDIR, job["file"])
    if not os.path.exists(src): return None
    d = os.path.join(VID_ROOT, ep, shot); os.makedirs(d, exist_ok=True)
    dur = "_%ds" % int(round(int(job["frames"]) / 24.0)) if job.get("frames") else ""
    dst = os.path.join(d, "%s_%s_TELA_%s_720p%s.mp4" % (ep, shot, time.strftime("%Y%m%d_%H%M"), dur))
    try: shutil.copyfile(src, dst); return dst
    except Exception: return None


def watcher():
    while True:
        time.sleep(2)
        dirty = False
        for job in HIST:
            if job.get("status") not in ("queued", "running", "pending"): continue
            e = ENGINES.get(str(job.get("device")))
            if not e: continue
            c, t, d = call(e["port"], "/v1/videos/" + job["id"], timeout=15)
            if c != 200: continue
            try: j = json.loads(d.decode())
            except Exception: continue
            for k in ("status", "progress", "elapsed_s"):
                if k in j: job[k] = j[k]
            dirty = True
            if j.get("status") == "completed" and not job.get("file"):
                c2, t2, v = call(e["port"], "/v1/videos/" + job["id"] + "/content", timeout=600)
                if c2 == 200 and v:
                    fn = "%s_%s.mp4" % (time.strftime("%Y%m%d_%H%M%S"), job["id"][-8:])
                    open(os.path.join(OUTDIR, fn), "wb").write(v)
                    job["file"] = fn; job["bytes"] = len(v)
                    a = archive(job)
                    if a: job["archived"] = a
            elif j.get("status") == "failed":
                job["error"] = j.get("error", "")
        if dirty: save_hist(HIST)


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass

    def actor(self):
        return self.headers.get("X-Actor") or "ui"

    def send_bytes(self, code, ctype, data):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try: self.wfile.write(data)
        except Exception: pass

    def qs(self):
        return urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/index.html"):
            self.send_bytes(200, "text/html; charset=utf-8", open(os.path.join(ROOT, "index.html"), "rb").read()); return
        if p == "/api/setup/check":
            items = []

            def chk(name, key, path, kind="path"):
                ok = os.path.exists(path) if path else False
                if kind == "file" and ok:
                    ok = os.path.isfile(path)
                items.append({"name": name, "key": key, "value": path, "exists": ok, "kind": kind})

            chk("tela 引擎", "tela_exe", APPCFG["tela_exe"], "file")
            chk("tela 模型目录", "tela_models", APPCFG["tela_models"])
            chk("ffmpeg 目录", "ffmpeg_dir", APPCFG["ffmpeg_dir"])
            chk("项目根目录", "project_root", APPCFG["project_root"])
            # 下面三项程序会自动创建，不参与"必须存在"判断
            for _n, _k in (("输出目录（自动创建）", "output_dir"),
                           ("日志目录（自动创建）", "log_dir"),
                           ("ComfyUI 模型目录（可同上）", "comfy_models")):
                items.append({"name": _n, "key": _k, "value": APPCFG[_k],
                              "exists": os.path.exists(APPCFG[_k]) or True, "kind": "auto"})
            self.send_bytes(200, "application/json", json.dumps(
                {"ok": all(x["exists"] for x in items if x["kind"] != "auto"), "items": items,
                 "config_file": CFGFILE}, ensure_ascii=False).encode())
            return
        if p == "/api/health":
            ready = [k for k, e in ENGINES.items() if e["enabled"] and health_of(e, timeout=2)]
            running = [x for x in HIST if x.get("status") in ("queued", "running")]
            self.send_bytes(200, "application/json", json.dumps({
                "ok": True, "ready_gpus": len(ready), "running": len(running),
                "devices": [{"device": ENGINES[k]["device"], "port": ENGINES[k]["port"]} for k in ready],
            }).encode()); return
        if p == "/api/engines":
            out = []
            for k, e in ENGINES.items():
                h = health_of(e, timeout=1, max_age=3.0) if e["enabled"] else None
                if e["enabled"] and h and h.get("ready") and e["state"] != "ready":
                    e["state"] = "ready"
                elif e["enabled"] and not h and e["state"] == "ready":
                    e["state"] = "stopped"
                running = [x for x in HIST if str(x.get("device")) == k and x.get("status") in ("queued", "running")]
                out.append({"key": k, "device": e["device"], "port": e["port"], "enabled": e["enabled"],
                            "state": e["state"], "health": h,
                            "jobs": [{"id": x["id"], "status": x["status"], "progress": x.get("progress", 0),
                                      "elapsed_s": x.get("elapsed_s", 0), "shot": x.get("shot", ""),
                                      "seed": x.get("seed", 0)} for x in running]})
            self.send_bytes(200, "application/json", json.dumps(out, ensure_ascii=False).encode()); return
        if p == "/api/ops":
            self.send_bytes(200, "application/json", json.dumps(OPS[-80:], ensure_ascii=False).encode()); return
        if p == "/api/shots":
            ep = (self.qs().get("ep") or ["EP001"])[0]
            self.send_bytes(200, "application/json", json.dumps(scan_shots(ep), ensure_ascii=False).encode()); return
        if p == "/api/qc":
            jid = (self.qs().get("id") or [""])[0]
            job = next((x for x in HIST if x.get("id") == jid), None)
            if not job: self.send_bytes(404, "application/json", b'{"error":"no job"}'); return
            if job.get("file"):
                fp = os.path.join(OUTDIR, job["file"])
            else:
                e = ENGINES.get(str(job.get("device")))
                if not e: self.send_bytes(500, "application/json", b'{"error":"no engine"}'); return
                c, t, d = call(e["port"], "/v1/videos/" + jid + "/content", timeout=300)
                if c != 200: self.send_bytes(500, "application/json", b'{"error":"no file"}'); return
                fp = os.path.join(OUTDIR, "_qc_tmp_%s.mp4" % jid[-8:])
                open(fp, "wb").write(d)
            res = qc_video(fp)
            job["qc"] = {"ok": res["ok"], "checks": res["checks"], "frames": res.get("frames", [])}
            save_hist(HIST)
            op(self.actor(), "质检", "%s / %s → %s" % (job.get("ep", ""), job.get("shot", ""),
                                                     "PASS" if res["ok"] else "FAIL"))
            self.send_bytes(200, "application/json", json.dumps(res, ensure_ascii=False).encode()); return
        if p == "/api/config":
            self.send_bytes(200, "application/json", json.dumps(CFG).encode()); return
        if p == "/api/history":
            self.send_bytes(200, "application/json", json.dumps(HIST[-150:], ensure_ascii=False).encode()); return
        if p == "/api/prompts":
            q = self.qs(); ep = (q.get("ep") or ["EP001"])[0]
            d = os.path.join(EP_ROOT, ep, "制作成果", "prompts_" + ep.lower()); out = []
            if os.path.isdir(d):
                for fn in sorted(os.listdir(d)):
                    if fn.lower().endswith(".txt"):
                        fp = os.path.join(d, fn)
                        out.append({"name": fn, "path": fp, "size": os.path.getsize(fp),
                                    "mtime": int(os.path.getmtime(fp))})
            self.send_bytes(200, "application/json", json.dumps(out, ensure_ascii=False).encode()); return
        if p == "/api/epshots":
            out = {}
            if os.path.isdir(EP_ROOT):
                for ep in sorted(os.listdir(EP_ROOT)):
                    vd = os.path.join(VID_ROOT, ep); shots = []
                    if os.path.isdir(vd):
                        shots = sorted(x for x in os.listdir(vd) if os.path.isdir(os.path.join(vd, x)))
                    out[ep] = shots
            self.send_bytes(200, "application/json", json.dumps(out, ensure_ascii=False).encode()); return
        if p == "/api/prompt_status":
            f = (self.qs().get("file") or [""])[0]
            base = os.path.splitext(f)[0]; zh = base + ".zh.md"
            def mt(x): return int(os.path.getmtime(x)) if os.path.exists(x) else 0
            def ln(x):
                try: return len(open(x, encoding="utf-8").read())
                except Exception: return 0
            zmt, emt = mt(zh), mt(f)
            self.send_bytes(200, "application/json", json.dumps({
                "zh": {"exists": os.path.exists(zh), "mtime": zmt, "len": ln(zh)},
                "en": {"exists": os.path.exists(f), "mtime": emt, "len": ln(f)},
                "stale": bool(zmt and zmt > emt)}).encode()); return
        if p == "/api/prompt_zh":
            f = (self.qs().get("file") or [""])[0]
            base = os.path.splitext(f)[0]
            for c in (base + ".zh.md", base + ".zh.txt"):
                if os.path.exists(c):
                    self.send_bytes(200, "text/markdown; charset=utf-8",
                                    open(c, encoding="utf-8").read().encode("utf-8")); return
            self.send_bytes(404, "application/json", b'{"error":"no zh"}'); return
        if p == "/api/prompt":
            f = (self.qs().get("file") or [""])[0]
            raw = (self.qs().get("raw") or ["0"])[0] == "1"
            try:
                txt = open(f, encoding="utf-8").read()
                if not raw: txt = clean_prompt(txt)
                self.send_bytes(200, "text/plain; charset=utf-8", txt.encode("utf-8"))
            except Exception as e:
                self.send_bytes(404, "application/json", json.dumps({"error": str(e)}).encode())
            return
        if p == "/api/img":
            f = (self.qs().get("path") or [""])[0]
            if not os.path.exists(f) and ":" in f:
                for i in range(len(f) - 1, 1, -1):
                    if f[i] == ":" and os.path.exists(f[:i]):
                        f = f[:i]; break
            ext = os.path.splitext(f)[1].lower()
            if ext not in IMG_EXT:
                self.send_bytes(400, "application/json", b'{"error":"not image"}'); return
            if not os.path.exists(f):
                self.send_bytes(404, "application/json", b'{"error":"not found"}'); return
            ctype = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}[ext[1:]]
            self.send_bytes(200, ctype, open(f, "rb").read()); return
        if p.startswith("/files/"):
            fn = os.path.basename(p[len("/files/"):]); fp = os.path.join(OUTDIR, fn)
            if os.path.exists(fp):
                self.send_bytes(200, "video/mp4", open(fp, "rb").read()); return
            self.send_bytes(404, "text/plain", b"not found"); return
        if p.startswith("/api/video/"):
            jid = (self.qs().get("id") or [""])[0]; dk = (self.qs().get("dev") or ["1"])[0]
            e = ENGINES.get(dk)
            if not e: self.send_bytes(404, "application/json", b'{"error":"no dev"}'); return
            c, t, d = call(e["port"], "/v1/videos/" + jid + "/content")
            self.send_bytes(c, "video/mp4", d); return
        if p.startswith("/api/videos/"):
            rest = p[len("/api/videos/"):]; dk = (self.qs().get("dev") or ["1"])[0]
            e = ENGINES.get(dk)
            if not e: self.send_bytes(404, "application/json", b'{"error":"no dev"}'); return
            c, t, d = call(e["port"], "/v1/videos/" + rest, timeout=20)
            self.send_bytes(c, t, d); return
        self.send_bytes(404, "application/json", b'{"error":"not found"}')

    def do_POST(self):
        p = self.path.split("?")[0]
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"

        if p in ("/api/engine/start", "/api/engine/stop"):
            b = json.loads(raw.decode("utf-8"))
            k = str(b.get("device"))
            if k not in ENGINES:
                self.send_bytes(400, "application/json", b'{"error":"bad device"}'); return
            act = "启动" if p.endswith("start") else "停止"
            op(self.actor(), "引擎" + act, "GPU" + k)
            if p.endswith("start"):
                ENGINES[k]["enabled"] = True
                threading.Thread(target=start_engine, args=(k,), daemon=True).start()
            else:
                stop_engine(k); ENGINES[k]["enabled"] = False
            self.send_bytes(202, "application/json", json.dumps({"state": ENGINES[k]["state"]}).encode()); return

        if p == "/api/config":
            b = json.loads(raw.decode("utf-8"))
            CFG.update(b)
            op(self.actor(), "改配置", json.dumps(b, ensure_ascii=False)[:120])
            self.send_bytes(200, "application/json", json.dumps(CFG).encode()); return

        if p == "/api/setup/save":
            b = json.loads(raw.decode("utf-8"))
            allowed = {"port", "tela_exe", "tela_models", "comfy_models", "ffmpeg_dir",
                       "project_root", "output_dir", "log_dir"}
            try:
                cur = json.load(open(CFGFILE, encoding="utf-8-sig")) if os.path.exists(CFGFILE) else {}
            except Exception:
                cur = {}
            for k, v in b.items():
                if k in allowed and isinstance(v, str) and v.strip():
                    cur[k] = v.strip().replace("/", "\\")
            cur["_说明"] = "换电脑/换盘符时，只改这个文件。路径必须用双反斜杠或正斜杠。"
            with open(CFGFILE, "w", encoding="utf-8") as f:
                json.dump(cur, f, ensure_ascii=False, indent=2)
            op("ui", "保存路径配置", "%d 项" % len(b))
            # 立即重新加载，让自检与后续操作都用新路径
            global APPCFG, TELA_EXE, OUTDIR, LOG, PROJ, EP_ROOT, VID_ROOT, FFDIR, STEM
            APPCFG = load_appcfg()
            TELA_EXE = APPCFG["tela_exe"]
            OUTDIR = APPCFG["output_dir"]
            LOG = os.path.join(APPCFG["log_dir"], "tela_serve.log")
            PROJ = APPCFG["project_root"]
            EP_ROOT = os.path.join(PROJ, "短剧项目", "剧集")
            VID_ROOT = os.path.join(PROJ, "视频")
            FFDIR = APPCFG["ffmpeg_dir"]
            STEM = os.path.join(PROJ, "短剧项目", "_当前状态.md")
            for _d in (OUTDIR, APPCFG["log_dir"]):
                try:
                    os.makedirs(_d, exist_ok=True)
                except Exception:
                    pass
            self.send_bytes(200, "application/json",
                            json.dumps({"saved": True, "restart_required": False}).encode())
            return

        if p == "/api/preflight":
            b = json.loads(raw.decode("utf-8"))
            self.send_bytes(200, "application/json", json.dumps(preflight(b), ensure_ascii=False).encode()); return

        if p == "/api/waste":
            b = json.loads(raw.decode("utf-8"))
            jid = b.get("id"); note = (b.get("note") or "").strip()
            job = next((x for x in HIST if x.get("id") == jid), None)
            if not job: self.send_bytes(404, "application/json", b'{"error":"no job"}'); return
            job["wasted"] = True; job["waste_note"] = note; job["wasted_at"] = time.time()
            save_hist(HIST)
            op(self.actor(), "废片", "%s / %s：%s" % (job.get("ep", ""), job.get("shot", ""), note or "（未填）"))
            try:
                with open(STEM, "a", encoding="utf-8") as f:
                    f.write("\n- **废片** %s / %s · %s · %s　原因：%s\n" % (
                        job.get("ep", ""), job.get("shot", ""), time.strftime("%Y-%m-%d %H:%M"),
                        job.get("file", ""), note or "（未填）"))
            except Exception:
                pass
            self.send_bytes(200, "application/json", b'{"wasted":true}'); return

        if p == "/api/pin":
            b = json.loads(raw.decode("utf-8"))
            jid = b.get("id"); note = (b.get("note") or "").strip()
            job = next((x for x in HIST if x.get("id") == jid), None)
            if not job: self.send_bytes(404, "application/json", b'{"error":"no job"}'); return
            ok = pin_job(job, note)
            op(self.actor(), "定版", "%s / %s%s" % (job.get("ep", ""), job.get("shot", ""),
                                                  ("：" + note) if note else ""))
            self.send_bytes(200, "application/json", json.dumps({"pinned": True, "written": ok}).encode()); return

        if p == "/api/prompt_zh":
            b = json.loads(raw.decode("utf-8"))
            f = b.get("file") or ""; content = b.get("content") or ""
            zh = os.path.splitext(f)[0] + ".zh.md"
            open(zh, "w", encoding="utf-8", newline="\n").write(content)
            op(self.actor(), "保存中文", "%s · %d 字" % (os.path.basename(zh), len(content)))
            self.send_bytes(200, "application/json", json.dumps({"saved": zh, "len": len(content)}).encode()); return

        if p == "/api/render":
            try:
                b = json.loads(raw.decode("utf-8"))
                pf = b.get("prompt_file") or ""
                prompt = clean_prompt(open(pf, encoding="utf-8").read()) if pf else ""
            except Exception as e:
                self.send_bytes(400, "application/json", json.dumps({"error": str(e)}).encode()); return
            if not prompt:
                self.send_bytes(400, "application/json", b'{"error":"empty prompt"}'); return
            if pf:
                zh = os.path.splitext(pf)[0] + ".zh.md"
                if os.path.exists(zh) and os.path.getmtime(zh) > os.path.getmtime(pf):
                    op(self.actor(), "拦下", "%s / %s：中文已改，英文未重出" % (
                        b.get("ep", ""), b.get("shot", "")))
                    self.send_bytes(409, "application/json",
                                    json.dumps({"error": "中文已改过，英文还是旧的"}).encode()); return
            pfres = preflight(b)
            if not pfres["ok"]:
                op(self.actor(), "拦下", "%s / %s：%s" % (
                    b.get("ep", ""), b.get("shot", ""), "；".join(pfres["problems"])))
                self.send_bytes(422, "application/json",
                                json.dumps({"error": "预检未通过：" + "；".join(pfres["problems"]),
                                            "problems": pfres["problems"], "warns": pfres["warns"]},
                                           ensure_ascii=False).encode())
                return
            seeds = b.get("seeds") or [int(b.get("seed", 42))]
            want = str(b.get("device", "auto"))
            ready = [k for k, e in ENGINES.items() if e["enabled"] and e["state"] == "ready"]
            if want == "auto":
                if not ready:
                    self.send_bytes(409, "application/json",
                                    json.dumps({"error": "没有已就绪的显卡"}).encode()); return
                ready.sort(key=lambda k: len([x for x in HIST if str(x.get("device")) == k and
                                              x.get("status") in ("queued", "running")]))
                target = ready[0]
            else:
                if want not in ready:
                    self.send_bytes(409, "application/json",
                                    json.dumps({"error": "GPU%s 未就绪" % want}).encode()); return
                target = want
            e = ENGINES[target]
            op(self.actor(), "提交", "%s / %s · GPU%s · %d 条 · seed %s" % (
                b.get("ep", ""), b.get("shot", ""), target, len(seeds),
                ",".join(str(x) for x in seeds)))
            created, errs = [], []
            for sd in seeds[:8]:
                payload = {"prompt": prompt,
                           "size": "%dx%d" % (int(b.get("width", 1280)), int(b.get("height", 736))),
                           "frames": int(b.get("frames", 192)),
                           "steps": int(b.get("steps", 6)), "seed": int(sd)}
                if b.get("refs"): payload["refs"] = b["refs"]
                if b.get("first_frame"): payload["first_frame"] = b["first_frame"]
                if b.get("last_frame"): payload["last_frame"] = b["last_frame"]
                c, t, d = call(e["port"], "/v1/videos", "POST", json.dumps(payload).encode(), timeout=120)
                if c in (200, 202):
                    try:
                        j = json.loads(d.decode())
                        created.append(j["id"])
                        HIST.append({"id": j["id"], "status": j.get("status", "queued"),
                                     "device": target, "prompt_file": pf,
                                     "ep": b.get("ep", ""), "shot": b.get("shot", ""),
                                     "size": payload["size"], "frames": payload["frames"],
                                     "steps": payload["steps"], "seed": int(sd),
                                     "refs": b.get("refs", []), "created": time.time(),
                                     "progress": 0, "elapsed_s": 0, "prompt_head": prompt[:200]})
                    except Exception:
                        pass
                else:
                    errs.append((sd, c, d[:200].decode("utf-8", "replace")))
            save_hist(HIST)
            self.send_bytes(200 if created else 500, "application/json",
                            json.dumps({"ids": created, "device": target, "errors": errs}).encode()); return
        self.send_bytes(404, "application/json", b'{"error":"not found"}')

    def do_DELETE(self):
        p = self.path.split("?")[0]
        if p.startswith("/api/videos/"):
            jid = p[len("/api/videos/"):]; dk = (self.qs().get("dev") or ["1"])[0]
            e = ENGINES.get(dk)
            if not e: self.send_bytes(404, "application/json", b'{}'); return
            c, t, d = call(e["port"], "/v1/videos/" + jid, "DELETE", timeout=30)
            self.send_bytes(c, t, d); return
        self.send_bytes(404, "application/json", b'{"error":"not found"}')


if __name__ == "__main__":
    threading.Thread(target=watcher, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print("tela webui multi-gpu -> http://127.0.0.1:%d" % PORT, flush=True)
    srv.serve_forever()