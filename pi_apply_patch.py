"""Pi patch applier (run on the Pi):  python3 pi_apply_patch.py 16_light_brightness_pi.json
Same safety as the laptop: every find must exist exactly once, a backup is made, the file must compile or it is restored.
Then restart the service yourself:  sudo systemctl restart sova
"""
import json, os, py_compile, shutil, sys, time

BASE = os.path.dirname(os.path.abspath(__file__))


def main(path):
    patch = json.load(open(path, encoding="utf-8"))
    texts = {}
    for i, e in enumerate(patch["edits"], 1):
        fp = os.path.join(BASE, os.path.basename(e["file"]))
        if not os.path.isfile(fp):
            return f"edit {i}: file not found: {e['file']}"
        texts.setdefault(fp, open(fp, encoding="utf-8", newline="").read())
        n = texts[fp].count(e["find"])
        if n != 1:
            return f"edit {i} in {e['file']}: text found {n} times (needs exactly 1). Nothing changed."
        texts[fp] = texts[fp].replace(e["find"], e["replace"])
    bdir = os.path.join(BASE, "backups", time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(bdir, exist_ok=True)
    for fp in texts:
        shutil.copy2(fp, bdir)
    for fp, t in texts.items():
        open(fp, "w", encoding="utf-8", newline="").write(t)
    for fp in texts:
        try:
            py_compile.compile(fp, doraise=True)
        except py_compile.PyCompileError as err:
            for fp2 in texts:
                shutil.copy2(os.path.join(bdir, os.path.basename(fp2)), fp2)
            return f"syntax error, old files restored: {str(err)[:200]}"
    return f"OK: {len(patch['edits'])} edits applied. Backup: {bdir}. Now run: sudo systemctl restart sova"


if __name__ == "__main__":
    print(main(sys.argv[1]) if len(sys.argv) > 1 else "usage: python3 pi_apply_patch.py patch.json")
