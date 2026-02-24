import os
import sys
import platform
import subprocess
import threading
import time

import webview
from flask import Flask, request, render_template_string, jsonify


# =========================
# ADB 基础
# =========================

def resource_path(relative_path: str) -> str:
    if hasattr(sys, "_MEIPASS"):
        return os.path.join(sys._MEIPASS, relative_path)
    return os.path.join(os.path.abspath("."), relative_path)


app = Flask(__name__)

IS_WINDOWS = platform.system() == "Windows"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
ADB_BIN = resource_path("adb.exe") if IS_WINDOWS else "adb"

adb_lock = threading.RLock()

ORIGINAL_IME_ID = None

# 注入协议缓存（action + extra_key）
INJECT_PROFILE = None

# action -> bool（该 action 在设备上是否存在 receiver）
ACTION_SUPPORT_CACHE = {}


def run_adb(args_list, timeout=10):
    """Return CompletedProcess or None."""
    try:
        with adb_lock:
            return subprocess.run(
                [ADB_BIN] + args_list,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                shell=False,
                creationflags=CREATE_NO_WINDOW,
                timeout=timeout,
            )
    except Exception:
        return None


def adb_shell(cmd_args, timeout=10):
    """adb shell ... -> (rc, out, err)"""
    p = run_adb(["shell"] + cmd_args, timeout=timeout)
    if not p:
        return -1, "", "RUN_FAIL"
    out = (p.stdout or b"").decode(errors="ignore").strip()
    err = (p.stderr or b"").decode(errors="ignore").strip()
    return p.returncode, out, err


def adb_cmd(cmd_args, timeout=8):
    """adb <cmd_args> -> (rc, out, err)"""
    p = run_adb(cmd_args, timeout=timeout)
    if not p:
        return -1, "", "RUN_FAIL"
    out = (p.stdout or b"").decode(errors="ignore").strip()
    err = (p.stderr or b"").decode(errors="ignore").strip()
    return p.returncode, out, err


def adb_health_check():
    """
    返回 (ok, msg)
    尽量把“未连接/离线/未授权/ADB不可用”讲清楚
    """
    rc, out, err = adb_cmd(["version"], timeout=4)
    if rc != 0:
        return False, f"ADB 不可用：{(err or out or 'adb version failed')[:180]}"

    rc, out, err = adb_cmd(["devices"], timeout=6)
    if rc != 0:
        return False, f"ADB devices 失败：{(err or out)[:180]}"

    lines = [x.strip() for x in out.splitlines() if x.strip()]
    if len(lines) <= 1:
        return False, "未检测到设备（请先连接电视/投影）"

    device_lines = [x for x in lines[1:] if x]
    if not device_lines:
        return False, "未检测到设备（请先连接电视/投影）"

    has_device = False
    has_unauth = False
    has_offline = False
    for line in device_lines:
        parts = line.split()
        if len(parts) < 2:
            continue
        state = parts[1].lower()
        if state == "device":
            has_device = True
            break
        if state == "unauthorized":
            has_unauth = True
        if state == "offline":
            has_offline = True

    if has_device:
        return True, "OK"
    if has_unauth:
        return False, "设备未授权（请在电视端允许 USB/WiFi 调试授权）"
    if has_offline:
        return False, "设备离线（检查网络/重连）"
    return False, f"设备状态异常：{device_lines[0][:160]}"


# =========================
# 连接
# =========================

def adb_connect(ip: str):
    ip = (ip or "").strip()
    if not ip:
        return False, "NO IP"

    if ":" not in ip:
        ip = f"{ip}:5555"

    run_adb(["disconnect"], timeout=6)

    try:
        res = subprocess.check_output(
            [ADB_BIN, "connect", ip],
            creationflags=CREATE_NO_WINDOW,
            stderr=subprocess.STDOUT,
            timeout=8,
        ).decode(errors="ignore")

        low = res.lower()
        if "failed" in low:
            return False, "FAILED"
        if "connected" in low or "already connected" in low:
            global ACTION_SUPPORT_CACHE, INJECT_PROFILE
            ACTION_SUPPORT_CACHE = {}
            INJECT_PROFILE = None
            return True, "CONNECTED"
        return False, (res.strip()[:160] or "UNKNOWN")
    except Exception:
        return False, "ERROR"


# =========================
# fallback（稳定分块输入 + 起手热身 + URL 前缀慢启动）
# =========================

def _escape_for_input_text(s: str) -> str:
    # input text：空格用 %s；% 双写避免异常
    return s.replace("%", "%%").replace(" ", "%s")


def adb_warmup_for_text_input():
    """
    热身：让 TV 输入法/输入框进入稳定状态（无感）
    很多电视在“刚进入输入态”的前几十毫秒容易吞前缀字符
    """
    run_adb(["shell", "input", "text", "a"], timeout=6)
    time.sleep(0.03)
    run_adb(["shell", "input", "keyevent", "67"], timeout=3)  # backspace
    time.sleep(0.05)


def adb_input_text_stable(text: str):
    """
    备用方案：优雅但尽量稳
    - 起手稍等
    - 热身 a + backspace
    - URL 前缀(https:// / http://) 单字符慢发
    - 后半段恢复 2 字符分块加速
    """
    if not text:
        return

    time.sleep(0.25)
    adb_warmup_for_text_input()

    def send_piece(piece: str, chunk_size: int, delay: float):
        for i in range(0, len(piece), chunk_size):
            chunk = piece[i:i + chunk_size]
            safe = _escape_for_input_text(chunk)
            run_adb(["shell", "input", "text", safe], timeout=8)
            time.sleep(delay)

    if text.startswith("https://") or text.startswith("http://"):
        prefix = "https://" if text.startswith("https://") else "http://"
        send_piece(prefix, chunk_size=1, delay=0.08)      # 前缀慢启动（解决少 p / 少 s）
        rest = text[len(prefix):]
        send_piece(rest, chunk_size=2, delay=0.04)        # 后面加速
    else:
        send_piece(text, chunk_size=2, delay=0.04)


# =========================
# IME 管理
# =========================

def adb_list_imes():
    rc, out, err = adb_shell(["ime", "list", "-s"], timeout=10)
    if rc != 0:
        return [], err or out or "IME_LIST_FAILED"
    imes = [line.strip() for line in out.splitlines() if line.strip()]
    return imes, "OK"


def adb_get_default_ime():
    rc, out, err = adb_shell(["settings", "get", "secure", "default_input_method"], timeout=8)
    if rc != 0:
        return "", err or out or "GET_DEFAULT_FAILED"
    return out.strip(), "OK"


def adb_enable_ime(ime_id: str):
    ime_id = (ime_id or "").strip()
    if not ime_id:
        return False, "EMPTY_IME"
    rc, out, err = adb_shell(["ime", "enable", ime_id], timeout=12)
    return rc == 0, (out or err or "OK")


def adb_set_ime(ime_id: str):
    ime_id = (ime_id or "").strip()
    if not ime_id:
        return False, "EMPTY_IME"
    rc, out, err = adb_shell(["ime", "set", ime_id], timeout=12)
    return rc == 0, (out or err or "OK")


def score_ime_id(ime_id: str) -> int:
    s = (ime_id or "").lower()
    score = 0
    if "adb" in s:
        score += 50
    if "keyboard" in s:
        score += 35
    if "adbkeyboard" in s or "adb_keyboard" in s:
        score += 60
    if "inputmethod" in s or "input_method" in s:
        score += 18
    if "ime" in s:
        score += 10
    if "remote" in s:
        score += 8

    if "google" in s and "keyboard" in s:
        score -= 25
    if "latinime" in s:
        score -= 20
    return score


def pick_best_adb_ime(imes: list[str]) -> tuple[str, int]:
    best_id = ""
    best_score = -10**9
    for ime in imes:
        sc = score_ime_id(ime)
        if sc > best_score:
            best_score = sc
            best_id = ime
    return best_id, best_score


# =========================
# ADB Keyboard 注入：必须确认 receiver 存在，杜绝“假 ADB 成功”
# =========================

def adb_has_broadcast_receiver(action: str) -> bool:
    action = (action or "").strip()
    if not action:
        return False
    if action in ACTION_SUPPORT_CACHE:
        return ACTION_SUPPORT_CACHE[action]

    ok = False

    rc, out, err = adb_shell(["cmd", "package", "query-receivers", "-a", action], timeout=8)
    text = (out + "\n" + err).lower()
    if rc == 0:
        if ("receiver" in text or "name=" in text or "package" in text) and "." in text:
            ok = True

    if not ok:
        rc2, out2, err2 = adb_shell(["pm", "query-receivers", "-a", action], timeout=8)
        text2 = (out2 + "\n" + err2).lower()
        if rc2 == 0 and ("receiver" in text2 or "name=" in text2) and "." in text2:
            ok = True

    ACTION_SUPPORT_CACHE[action] = ok
    return ok


def _inject_candidates():
    return [
        ("ADB_INPUT_TEXT", "msg"),
        ("ADB_INPUT_TEXT", "text"),
        ("ADB_KEYBOARD_INPUT_TEXT", "msg"),
        ("ADB_KEYBOARD_INPUT_TEXT", "text"),
        ("com.android.adbkeyboard.ADB_INPUT_TEXT", "msg"),
        ("com.android.adbkeyboard.ADB_INPUT_TEXT", "text"),
        ("com.android.adbkeyboard.ADB_KEYBOARD_INPUT_TEXT", "msg"),
        ("com.android.adbkeyboard.ADB_KEYBOARD_INPUT_TEXT", "text"),
    ]


def adb_inject_text_via_ime(text: str):
    global INJECT_PROFILE
    if not text:
        return False, "EMPTY_TEXT"

    def _broadcast(action: str, extra_key: str):
        rc, out, err = adb_shell(
            ["am", "broadcast", "-a", action, "--es", extra_key, text],
            timeout=10
        )
        combined = (out + "\n" + err).strip()
        ok = (rc == 0) and ("Broadcast completed" in combined)
        return ok, combined[:220] if combined else "NO_OUTPUT"

    # 1) 先试缓存
    if INJECT_PROFILE:
        action, extra_key = INJECT_PROFILE
        if adb_has_broadcast_receiver(action):
            ok, _ = _broadcast(action, extra_key)
            if ok:
                return True, f"PROFILE_OK {action}/{extra_key}"
        INJECT_PROFILE = None

    # 2) 探测（必须先确认 receiver）
    last = ""
    for action, extra_key in _inject_candidates():
        if not adb_has_broadcast_receiver(action):
            continue
        ok, detail = _broadcast(action, extra_key)
        last = detail
        if ok:
            INJECT_PROFILE = (action, extra_key)
            return True, f"AUTO_PICK {action}/{extra_key}"

    return False, f"NO_SUPPORTED_ACTION {last[:160]}"


# =========================
# UI
# =========================

HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
body { font-family:'Segoe UI',sans-serif; background:#f4f6f8; margin:0; padding:18px; }
.container { max-width:1040px; margin:0 auto; }
.card { background:#fff; padding:20px; border-radius:18px; box-shadow:0 8px 20px rgba(0,0,0,.06); margin-bottom:14px; }
h3 { margin:0 0 12px 0; font-size:11px; color:#bbb; text-transform:uppercase; letter-spacing:1.5px; }

input,textarea {
  width:100%; padding:12px;
  border:1.5px solid #eee; border-radius:12px;
  font-size:14px; box-sizing:border-box; outline:none;
}
textarea { min-height:160px; resize:vertical; }

.btn{
  height:44px; padding:0 14px;
  border-radius:12px; font-weight:700; cursor:pointer;
  white-space:nowrap; word-break:keep-all; overflow:hidden; text-overflow:ellipsis;
  display:inline-flex; align-items:center; justify-content:center;
  border:none; transition:.2s;
}
.btn-primary{background:#007AFF;color:#fff;}
.btn-dark{background:#2c2c2c;color:#fff;}
.btn-ghost{background:#fff;border:1.5px solid #eee;color:#333;}
.row-buttons{display:flex;gap:10px;margin-top:12px;}
.row-buttons>button{flex:1;}

.top-grid{display:grid;grid-template-columns:0.9fr 1.3fr;gap:12px;}

.ta-wrap{position:relative;margin-top:12px;}
.ta-clear{
  position:absolute; top:10px; right:10px;
  height:30px; padding:0 12px;
  border-radius:10px; border:1.5px solid #eee;
  background:#fff; font-size:12px; font-weight:700; cursor:pointer;
  white-space:nowrap;
}

.meta{margin-top:8px;font-size:12px;color:#666;}

.status-pill{
  margin-top:12px; padding:10px 14px; border-radius:999px;
  text-align:center; background:#e0e0e0; font-size:12px; color:#666;
}
.status-active{background:#007AFF;color:#fff;}
.status-error{background:#ff4d4f;color:#fff;}

@media (max-width:900px){
  .top-grid{grid-template-columns:1fr;}
}
</style>
</head>
<body>
<div class="container">

  <div class="card">
    <h3>CONTROL PANEL</h3>

    <div class="top-grid">
      <div>
        <input id="ip" placeholder="电视/投影 IP（可选 :5555）">
        <div class="row-buttons">
          <button class="btn btn-dark" onclick="connect()">连接</button>
          <button class="btn btn-ghost" onclick="refreshState()">刷新状态</button>
        </div>
        <div id="stateText" class="meta">当前输入法：-</div>
      </div>

      <div>
        <div class="row-buttons">
          <button class="btn btn-primary" onclick="switchToAdbIme()">切到 ADB 输入法</button>
          <button class="btn btn-ghost" onclick="restoreIme()">切回原输入法</button>
        </div>
        <div class="meta">提示：切换输入法可能影响电视日常输入，用完可切回原输入法。</div>
      </div>
    </div>
  </div>

  <div class="card">
    <h3>REMOTE CONTENT</h3>

    <div class="ta-wrap">
      <button class="ta-clear" onclick="document.getElementById('url').value=''">清空本地</button>
      <textarea id="url" placeholder="粘贴链接..."></textarea>
    </div>

    <button class="btn btn-primary" style="width:100%;margin-top:12px;height:56px;font-size:16px;" onclick="sendText()">
      ⚡ 发送
    </button>

    <div class="row-buttons">
      <button class="btn btn-ghost" onclick="sendKey(67)">← 退格</button>
      <button class="btn btn-ghost" onclick="sendSearch()">确认/搜索</button>
      <button class="btn btn-ghost" onclick="sendKey(4)">返回键</button>
    </div>
  </div>

  <div id="status" class="status-pill">Ready</div>
</div>

<script>
const s=document.getElementById('status');

function setStatus(t,type='idle'){
  s.innerText=String(t||'');
  s.className='status-pill'
    + (type==='loading' ? ' status-active' : '')
    + (type==='error' ? ' status-error' : '');
}

async function connect(){
  const ip=document.getElementById('ip').value;
  localStorage.setItem('tv_ip', ip);

  setStatus('连接中…','loading');

  try{
    const r=await fetch('/api/connect?ip='+encodeURIComponent(ip));
    const j=await r.json();
    setStatus(j.ok ? '已连接' : ('连接失败：'+(j.msg||'')), j.ok ? 'idle' : 'error');
    await refreshState();
  }catch(e){
    setStatus('连接失败：'+e,'error');
  }
}

async function refreshState(){
  try{
    const r=await fetch('/api/state');
    const j=await r.json();
    document.getElementById('stateText').innerText = '当前输入法：' + (j.default_ime || '-');
  }catch(e){
    setStatus('刷新失败：'+e,'error');
  }
}

async function switchToAdbIme(){
  setStatus('切换中…','loading');
  try{
    const r=await fetch('/api/ime/switch_to_adb', {method:'POST'});
    const j=await r.json();
    setStatus(j.ok ? '已切到 ADB 输入法' : ('切换失败：'+(j.msg||'')), j.ok ? 'idle' : 'error');
    await refreshState();
  }catch(e){
    setStatus('切换失败：'+e,'error');
  }
}

async function restoreIme(){
  setStatus('恢复中…','loading');
  try{
    const r=await fetch('/api/ime/restore', {method:'POST'});
    const j=await r.json();
    setStatus(j.ok ? '已切回原输入法' : ('恢复失败：'+(j.msg||'')), j.ok ? 'idle' : 'error');
    await refreshState();
  }catch(e){
    setStatus('恢复失败：'+e,'error');
  }
}

async function sendText(){
  const t=document.getElementById('url').value;
  if(!t){
    setStatus('内容为空','error');
    return;
  }

  setStatus('发送中…','loading');

  try{
    const r=await fetch('/api/input', {
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({text:t})
    });
    const j=await r.json();
    setStatus(j.ok ? (j.msg||'发送成功') : (j.msg||'发送失败'), j.ok ? 'idle' : 'error');
  }catch(e){
    setStatus('发送失败：'+e,'error');
  }
}

function sendKey(c){ fetch('/api/key?code='+encodeURIComponent(c)); }
async function sendSearch(){ await fetch('/api/search'); }

window.onload=async ()=>{
  const saved=localStorage.getItem('tv_ip');
  if(saved) document.getElementById('ip').value = saved;
  await refreshState();
};
</script>
</body>
</html>
"""


# =========================
# API
# =========================

@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE)


@app.route("/api/connect")
def api_connect():
    ip = request.args.get("ip", "")
    ok, msg = adb_connect(ip)
    return jsonify({"ok": ok, "msg": msg})


@app.route("/api/state")
def api_state():
    default_ime, _ = adb_get_default_ime()
    return jsonify({"default_ime": default_ime})


@app.route("/api/ime/switch_to_adb", methods=["POST"])
def api_ime_switch_to_adb():
    global ORIGINAL_IME_ID, INJECT_PROFILE, ACTION_SUPPORT_CACHE

    ok_dev, msg_dev = adb_health_check()
    if not ok_dev:
        return jsonify({"ok": False, "msg": msg_dev})

    with adb_lock:
        if not ORIGINAL_IME_ID:
            cur, _ = adb_get_default_ime()
            if cur:
                ORIGINAL_IME_ID = cur

        imes, msg = adb_list_imes()
        if not imes:
            return jsonify({"ok": False, "msg": f"IME 列表获取失败：{msg}"})

        best, score = pick_best_adb_ime(imes)
        if not best or score < 55:
            return jsonify({"ok": False, "msg": f"未识别到 ADB 输入法（score={score}）"})

        ok1, m1 = adb_enable_ime(best)
        if not ok1:
            return jsonify({"ok": False, "msg": f"enable 失败：{m1}"})

        ok2, m2 = adb_set_ime(best)
        if not ok2:
            return jsonify({"ok": False, "msg": f"set 失败：{m2}"})

        INJECT_PROFILE = None
        ACTION_SUPPORT_CACHE = {}

        return jsonify({"ok": True, "msg": "OK"})


@app.route("/api/ime/restore", methods=["POST"])
def api_ime_restore():
    global ORIGINAL_IME_ID, INJECT_PROFILE, ACTION_SUPPORT_CACHE

    ok_dev, msg_dev = adb_health_check()
    if not ok_dev:
        return jsonify({"ok": False, "msg": msg_dev})

    if not ORIGINAL_IME_ID:
        return jsonify({"ok": False, "msg": "未保存原输入法（请先切到 ADB 输入法一次）"})

    ok, msg = adb_set_ime(ORIGINAL_IME_ID)

    INJECT_PROFILE = None
    ACTION_SUPPORT_CACHE = {}

    return jsonify({"ok": ok, "msg": msg})


@app.route("/api/input", methods=["POST"])
def api_input():
    ok_dev, msg_dev = adb_health_check()
    if not ok_dev:
        return jsonify({"ok": False, "mode": "fail", "msg": msg_dev})

    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    if not text:
        return jsonify({"ok": False, "mode": "fail", "msg": "内容为空"})

    with adb_lock:
        run_adb(["shell", "input", "keyevent", "224"], timeout=4)
        time.sleep(0.08)

        # 1) IME 注入（必须确认 receiver 存在）
        ok_ime, _detail = adb_inject_text_via_ime(text)
        if ok_ime:
            return jsonify({"ok": True, "mode": "adb", "msg": "发送成功（ADB）"})

        # 2) fallback：热身 + 前缀慢启动（解决 https:// 少 p/s）
        try:
            adb_input_text_stable(text)
            return jsonify({"ok": True, "mode": "fallback", "msg": "发送成功（备用）"})
        except Exception as e:
            return jsonify({"ok": False, "mode": "fail", "msg": f"发送失败：{e}"})


@app.route("/api/key")
def api_key():
    ok_dev, msg_dev = adb_health_check()
    if not ok_dev:
        return msg_dev, 400

    code = (request.args.get("code") or "").strip()
    if not code.isdigit():
        return "BAD CODE", 400
    run_adb(["shell", "input", "keyevent", code], timeout=4)
    return "OK"


@app.route("/api/search")
def api_search():
    ok_dev, msg_dev = adb_health_check()
    if not ok_dev:
        return msg_dev, 400

    run_adb(["shell", "input", "keyevent", "84"], timeout=4)
    time.sleep(0.12)
    run_adb(["shell", "input", "keyevent", "66"], timeout=4)
    return "OK"


# =========================
# Entry
# =========================

if __name__ == "__main__":
    if platform.system() == "Linux":
        app.run(host="0.0.0.0", port=5000, threaded=True)
    else:
        webview.create_window("LazyTV Config Ultra", app, width=1100, height=780)
        webview.start()