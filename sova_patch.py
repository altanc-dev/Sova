"""Sova patch applier.
Put patch files (*.json) in B:\\sova\\patches, then run `python sova_patch.py`
or say "apply the patch" to Sova.

Patch format:
{"edits": [{"file": "sova_code.py", "find": "old text", "replace": "new text"}, ...]}

Safety: every 'find' must occur exactly once, all edits are checked before anything is written,
a backup is saved in backups\\<time>\\, .py files are syntax-checked and restored if broken.
Applied patches move to patches\\done.
"""
import re, json, os, py_compile, shutil, socket, subprocess, sys, threading, time, glob

BASE = os.path.dirname(os.path.abspath(__file__))
PATCH_DIR = os.path.join(BASE, "patches")
DONE_DIR = os.path.join(PATCH_DIR, "done")
BACKUP_DIR = os.path.join(BASE, "backups")
LISTENER = "sowa_listener.py"
PORT = 5000
START_TIMEOUT = 150          # seconds the new server gets to open its port (Whisper loading is slow)
last_backup = None


def _safe_path(name):
    p = os.path.abspath(os.path.join(BASE, name))
    if os.path.dirname(p) != BASE and not p.startswith(BASE + os.sep):
        raise ValueError(f"outside project folder: {name}")
    low = os.path.basename(p).lower()
    if any(w in low for w in ("token", "secret", "credential", "password", ".env", ".key", ".pem")):
        raise ValueError(f"protected file: {name}")
    return p


def apply_one(path):
    """Returns (ok, message)."""
    with open(path, "r", encoding="utf-8") as f:
        patch = json.load(f)
    edits = patch.get("edits", [])
    if not edits:
        return False, "patch has no edits"
    texts = {}
    creates = {}
    for i, e in enumerate(edits, 1):
        fp = _safe_path(e["file"])
        if "create" in e:                       # {"file": "sova_x.py", "create": "full text"}
            if os.path.exists(fp) or fp in creates:
                return False, f"edit {i}: {e['file']} already exists (use find/replace)"
            creates[fp] = e["create"]
            continue
        if not os.path.isfile(fp):
            return False, f"edit {i}: file not found: {e['file']}"
        if fp not in texts:
            with open(fp, "r", encoding="utf-8", newline="") as f:
                texts[fp] = f.read()
        find, rep = e["find"], e["replace"]
        if "\r\n" in texts[fp]:
            find, rep = find.replace("\r\n", "\n").replace("\n", "\r\n"), rep.replace("\r\n", "\n").replace("\n", "\r\n")
        n = texts[fp].count(find)
        if n != 1:
            return False, f"edit {i} in {e['file']}: text found {n} times (needs exactly 1). Nothing was changed."
        texts[fp] = texts[fp].replace(find, rep)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    bdir = os.path.join(BACKUP_DIR, stamp)
    os.makedirs(bdir, exist_ok=True)
    for fp in texts:
        shutil.copy2(fp, os.path.join(bdir, os.path.basename(fp)))
    for fp, t in {**texts, **creates}.items():
        with open(fp, "w", encoding="utf-8", newline="") as f:
            f.write(t)

    def rollback():
        for fp2 in texts:
            shutil.copy2(os.path.join(bdir, os.path.basename(fp2)), fp2)
        for fp2 in creates:
            try:
                os.remove(fp2)
            except OSError:
                pass
        shutil.rmtree(bdir, ignore_errors=True)
    for fp in list(texts) + list(creates):
        if fp.endswith(".py"):
            try:
                py_compile.compile(fp, doraise=True)
            except py_compile.PyCompileError as err:
                rollback()
                return False, f"syntax error, restored the old files: {str(err)[:200]}"
    problems = run_selftest()                    # every module's selftest() must still pass
    if problems:
        rollback()
        return False, "self-test failed, restored the old files: " + "; ".join(problems)[:300]
    texts.update(creates)
    global last_backup
    last_backup = bdir
    os.makedirs(DONE_DIR, exist_ok=True)
    shutil.move(path, os.path.join(DONE_DIR, f"{stamp}_{os.path.basename(path)}"))
    return True, f"{len(edits)} edits applied to {', '.join(os.path.basename(p) for p in texts)}. Backup: backups\\{stamp}"


def run_selftest():
    """Runs sova_selftest.py in a fresh interpreter (so new code is really loaded). Returns a list of problems."""
    st = os.path.join(BASE, "sova_selftest.py")
    if not os.path.isfile(st):
        return []
    try:
        r = subprocess.run([sys.executable, st, "--json"], capture_output=True, text=True, timeout=120, cwd=BASE)
        out = (r.stdout or "").strip().splitlines()
        return json.loads(out[-1]) if out else (["selftest printed nothing"] if r.returncode else [])
    except Exception as ex:
        return [f"selftest could not run: {ex}"]


def validate(patch):
    """Dry run for proposed patches: returns (ok, message) without touching real files."""
    import tempfile
    global BASE, PATCH_DIR, DONE_DIR, BACKUP_DIR
    tmp = tempfile.mkdtemp()
    try:
        for name in os.listdir(BASE):
            if name.endswith(".py"):
                shutil.copy2(os.path.join(BASE, name), os.path.join(tmp, name))
        old = (BASE, PATCH_DIR, DONE_DIR, BACKUP_DIR)
        BASE = tmp; PATCH_DIR = os.path.join(tmp, "patches"); DONE_DIR = os.path.join(PATCH_DIR, "done"); BACKUP_DIR = os.path.join(tmp, "backups")
        try:
            os.makedirs(PATCH_DIR)
            p = os.path.join(tmp, "check.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(patch, f)
            return apply_one(p)
        finally:
            BASE, PATCH_DIR, DONE_DIR, BACKUP_DIR = old
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def apply_all():
    files = sorted(glob.glob(os.path.join(PATCH_DIR, "*.json")))
    if not files:
        return "There is no patch waiting."
    out = []
    for f in files:
        try:
            ok, msg = apply_one(f)
        except Exception as ex:
            ok, msg = False, f"could not read patch: {ex}"
        out.append(f"{os.path.basename(f)}: {msg}")
        if not ok:
            os.makedirs(os.path.join(PATCH_DIR, "failed"), exist_ok=True)
            shutil.move(f, os.path.join(PATCH_DIR, "failed", os.path.basename(f)))
            break
    return "\n".join(out)


def undo():
    if not os.path.isdir(BACKUP_DIR) or not os.listdir(BACKUP_DIR):
        return "No backup to restore."
    last = sorted(os.listdir(BACKUP_DIR))[-1]
    d = os.path.join(BACKUP_DIR, last)
    for name in os.listdir(d):
        shutil.copy2(os.path.join(d, name), os.path.join(BASE, name))
    shutil.rmtree(d)
    return f"Restored files from backup {last}."


# --- self restart with automatic rollback ---
def _port_open():
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=1):
            return True
    except OSError:
        return False


def _launch():
    kw = {"cwd": BASE}
    if os.name == "nt":
        kw["creationflags"] = 0x00000010      # CREATE_NEW_CONSOLE: the new server gets its own window
    return subprocess.Popen([sys.executable, LISTENER], **kw)


def _restore_dir(d):
    for name in os.listdir(d):
        shutil.copy2(os.path.join(d, name), os.path.join(BASE, name))


def watch(backup_dir):
    """Helper process: wait for the old server to exit, start the new one, roll back if it fails."""
    for _ in range(60):                       # wait until the old server released the port
        if not _port_open():
            break
        time.sleep(1)
    time.sleep(1)
    proc = _launch()
    t0 = time.time()
    while time.time() - t0 < START_TIMEOUT:
        if proc.poll() is not None:           # new server crashed
            print("[PATCH] new server crashed, restoring the backup")
            if backup_dir and os.path.isdir(backup_dir):
                _restore_dir(backup_dir)
            _launch()
            return
        if _port_open():
            print("[PATCH] new server is up")
            return
        time.sleep(1)
    print("[PATCH] new server did not come up in time, restoring the backup")
    proc.kill()
    if backup_dir and os.path.isdir(backup_dir):
        _restore_dir(backup_dir)
    _launch()


def restart_soon(backup_dir, delay=6):
    """Start the watcher, then close this server after `delay` seconds (time to send the reply)."""
    def go():
        args = [sys.executable, os.path.abspath(__file__), "--watch", backup_dir or ""]
        kw = {"cwd": BASE}
        if os.name == "nt":
            kw["creationflags"] = 0x00000008 | 0x00000200   # DETACHED_PROCESS | NEW_PROCESS_GROUP
        subprocess.Popen(args, **kw)
        os._exit(0)
    threading.Timer(delay, go).start()


# --- voice entry (called from handle_text) ---
APPLY = ("apply the patch", "apply patch", "apply the update", "apply the changes", "install the patch")
APPLY_RE = re.compile(r"\b(?:apply|applying|play|get|put|supply|reply|upply|install|run|use)\s+(?:the\s+|a\s+|that\s+|this\s+)?(?:patch|patches)\b")
UNDO = ("undo the patch", "undo the update", "undo the last change", "revert the patch")


def handle(low):
    if any(p in low for p in APPLY) or APPLY_RE.search(low):
        msg = apply_all()
        print("\n[PATCH]\n" + msg + "\n")
        if "applied" in msg:
            restart_soon(last_backup)
            return "Patch applied. I'm restarting now, back in about a minute."
        return "I could not apply it. " + (msg.split(": ", 1)[-1][:150])
    if any(p in low for p in UNDO):
        msg = undo()
        print("\n[PATCH]\n" + msg + "\n")
        if msg.startswith("Restored"):
            restart_soon(None)
            return msg + " Restarting now."
        return msg
    return None


if __name__ == "__main__":
    if "--watch" in sys.argv:
        i = sys.argv.index("--watch")
        watch(sys.argv[i + 1] if len(sys.argv) > i + 1 else "")
        sys.exit(0)
    print(undo() if "--undo" in sys.argv else apply_all())
