"""tools/photo_delete.py on a temp album, a temp ledger and an in-memory bucket (nothing real is touched).

    python tools/test_photo_delete.py
"""
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import r2_photos as r2  # noqa: E402
import photo_delete as pd  # noqa: E402

FAILS = []


def ok(name, cond, extra=""):
    print(("  ok    " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(extra)))
    if not cond:
        FAILS.append(name)


def setup(t):
    backup, root, thumbs, trash = t / "Backup", t / "site", t / "thumbs", t / "Trash"
    for d in (backup / "Testland (2026)", backup / "Otherland (2023)", backup / "_meta", root / "Images" / "testland" / "Town", thumbs):
        d.mkdir(parents=True)
    for alb in ("Testland (2026)", "Otherland (2023)"):
        for n in ("IMG_1.HEIC", "IMG_2.HEIC"):
            (backup / alb / n).write_bytes(("%s %s" % (alb, n)).encode())
    (root / "Images" / "testland" / "Town" / "IMG_2.jpg").write_bytes(b"article copy")        # an article uses IMG_2
    (backup / "_meta" / "expected.json").write_text(json.dumps({"Testland (2026)": 10, "Otherland (2023)": 4}, indent=1) + "\n")
    (backup / "_meta" / "picks.json").write_text(json.dumps({"Testland (2026)/IMG_1.HEIC": {"note": "", "at": 1}}))
    for alb in ("Testland (2026)", "Otherland (2023)"):
        (thumbs / ("bk__Users_k_" + pd.thumb_tag("Backup/%s/IMG_1.HEIC" % alb) + "_17_400.jpg")).write_bytes(b"t")
    (thumbs / ("C__Users_kevin_" + pd.thumb_tag("Backup/Testland (2026)/IMG_1.HEIC") + "_16_400_0_None.jpg")).write_bytes(b"t")
    (thumbs / ("bk__Users_k_" + pd.thumb_tag("Backup/Testland (2026)/IMG_10.HEIC") + "_17_400.jpg")).write_bytes(b"t")   # not IMG_1
    ledger, be = r2.Ledger(t / "ledger.sqlite"), r2.MemoryBackend()
    for alb in ("Testland (2026)", "Otherland (2023)"):
        for n in ("IMG_1.HEIC", "IMG_2.HEIC"):
            p = backup / alb / n
            sha = r2.hash_file(p)[0]
            ledger.db.execute("INSERT INTO files VALUES (?,?,?,?,?,?)", (str(p), 1, 1, sha, "", "{}"))
            for kind, k in r2.keys_for(alb, n, sha).items():
                be.objects[k] = b"x"
                ledger.record(k, 1, "s", kind, alb, sha)
    ledger.db.commit()
    return backup, root, thumbs, trash, ledger, be


def main():
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        backup, root, thumbs, trash, ledger, be = setup(t)
        cfg = {}
        items = pd.plan("Testland (2026)", ["IMG_1.HEIC"], backup, ledger, cfg, root=root, thumbs=thumbs)
        it = items[0]
        ok("D1 the plan finds the file, its three R2 copies, its star", it["exists"] and len(it["r2"]) == 3 and it["starred"], it)
        ok("D2 ... and both machines' cached thumbs of it, not IMG_10's nor the other album's IMG_1",
           sorted(x.name[:3] for x in it["thumbs"]) == ["C__", "bk_"] and all("Testland" in x.name and "IMG_1_HEIC" in x.name for x in it["thumbs"]), it["thumbs"])
        ok("D3 not used by an article", it["used"] == [], it["used"])
        used = pd.plan("Testland (2026)", ["IMG_2.HEIC"], backup, ledger, cfg, root=root, thumbs=thumbs)[0]
        ok("D4 a photo an article uses is found (Images/<country>/...)", [p.name for p in used["used"]] == ["IMG_2.jpg"], used["used"])

        unpicked = []
        n = pd.apply("Testland (2026)", items, be, ledger, backup, trash=trash, log=lambda *_: None,
                     unpick_fn=lambda a, f: unpicked.append((a, f)) or True)
        sha = it["sha"]
        keys = r2.keys_for("Testland (2026)", "IMG_1.HEIC", sha)
        ok("A1 the album file is in the Trash under its album's name, not in the album", n == 1 and not (backup / "Testland (2026)" / "IMG_1.HEIC").exists()
           and (trash / "IMG_1 (Testland (2026)).HEIC").read_bytes() == b"Testland (2026) IMG_1.HEIC")
        ok("A2 its three R2 copies are gone from the bucket and the ledger", not any(k in be.objects or ledger.get(k) for k in keys.values()))
        other = r2.keys_for("Otherland (2023)", "IMG_1.HEIC", r2.hash_file(backup / "Otherland (2023)" / "IMG_1.HEIC")[0])
        ok("A3 the same file name in another album is untouched (IMG_5390, Australia vs Tunisia)",
           all(k in be.objects for k in other.values()) and (backup / "Otherland (2023)" / "IMG_1.HEIC").exists())
        ok("A4 the cached thumbs are gone, the others kept", sorted(x.name for x in thumbs.iterdir()) ==
           sorted(["bk__Users_k_" + pd.thumb_tag("Backup/Otherland (2023)/IMG_1.HEIC") + "_17_400.jpg",
                   "bk__Users_k_" + pd.thumb_tag("Backup/Testland (2026)/IMG_10.HEIC") + "_17_400.jpg"]))
        ok("A5 the star is taken off through the editor", unpicked == [("Testland (2026)", "IMG_1.HEIC")], unpicked)
        exp = json.loads((backup / "_meta" / "expected.json").read_text())
        ok("A6 expected.json: that album one fewer, the other the same", exp == {"Testland (2026)": 9, "Otherland (2023)": 4}, exp)
        ok("A7 the ledger forgets the file", ledger.db.execute("SELECT 1 FROM files WHERE path=?", (str(it["path"]),)).fetchone() is None)
        again = pd.plan("Testland (2026)", ["IMG_1.HEIC"], backup, ledger, cfg, root=root, thumbs=thumbs)[0]
        ok("A8 a second run finds nothing left to delete", not again["exists"] and again["r2"] == [] and again["thumbs"] == [], again)
        names = [p.name for p in r2.album_photos(backup / "Testland (2026)")]
        ok("A9 the album the manifest is rebuilt from (r2_photos run) no longer lists it", names == ["IMG_2.HEIC"], names)
        ledger.close()
    print("ok: all passed" if not FAILS else "FAILED: %d" % len(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
