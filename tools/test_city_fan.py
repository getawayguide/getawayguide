#!/usr/bin/env python3
"""Unit test for city_map.fan_shifts ("fan": true): stacked pins stand in a clean row with leaders.

    python tools/test_city_fan.py          (no browser, no network, no map data; a second or two)

1. A stack of pins comes apart: no two pin heads overlap after the fan, on desktop and phone pin scales.
2. A pin that sits clear is never moved, and a pin with a hand-set shift stays exactly where its shift puts it.
3. The row stays inside the frame and off the key and the title boxes, also for a stack near the top edge.
4. The row reads west to east in the pins' own order, so the leaders don't cross.
5. The Cartagena case (2026-12-30): the old scratch fan looked its config up by file name (cartagena.json, slug
   cartagena-field-notes) and failed; fan_shifts works on the projected points, so a map's names don't matter.
6. A config without "fan" builds exactly as before: the build code only calls fan_shifts when "fan" is set.
"""
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import city_map as cm

FAIL = []


def check(ok, msg):
    print(("  ok   " if ok else "  FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


def heads(pts, sh):
    return {i: (x + sh.get(i, [0, 0])[0], y + sh.get(i, [0, 0])[1] - 17.7) for i, (x, y) in pts.items()}


def overlaps(pts, sh, ps):
    h = heads(pts, sh); ids = sorted(h); bad = []
    for a in ids:
        for b in ids:
            if a < b and math.hypot(h[a][0] - h[b][0], h[a][1] - h[b][1]) < 16 * ps:
                bad.append((a, b))
    return bad


def boxes(pts, sh, ps):
    return {i: cm._pin_box(x + sh.get(i, [0, 0])[0], y + sh.get(i, [0, 0])[1], ps) for i, (x, y) in pts.items()}


W, H = cm.DESK_W, cm.DESK_H
KEY = (W - 260, 0, W, 330); TITLE = (0, 0, 180, 60)

print("1. a stack comes apart")
for ps in (cm.DESK_PIN, cm.MOB_PIN):
    pts = {1: (300, 260), 2: (304, 262), 3: (298, 266), 4: (309, 258), 5: (301, 255), 9: (520, 400)}
    before = overlaps(pts, {}, ps)
    sh = cm.fan_shifts(pts, ps, W, H, [KEY, TITLE])
    check(len(before) > 0, f"ps {ps}: the test stack really overlaps ({len(before)} pairs)")
    check(overlaps(pts, sh, ps) == [], f"ps {ps}: no two heads overlap after the fan")
    check(set(sh) == {1, 2, 3, 4, 5}, f"ps {ps}: exactly the stacked pins move ({sorted(sh)})")

print("2. clear pins and hand shifts stay")
pts = {1: (200, 300), 2: (205, 303), 3: (600, 420), 4: (420, 380)}
fixed = {4: (430, 380)}
sh = cm.fan_shifts(pts, 1.0, W, H, [KEY, TITLE], fixed)
check(3 not in sh, "the lone pin 3 is not moved")
check(4 not in sh, "the hand-shifted pin 4 is left to its own shift")
check(set(sh) == {1, 2}, "the pair 1+2 is fanned")

print("3. inside the frame, off the key and the title")
pts = {1: (40, 30), 2: (44, 34), 3: (48, 31)}            # a stack under the title, at the top edge
sh = cm.fan_shifts(pts, 1.0, W, H, [KEY, TITLE])
bx = boxes(pts, sh, 1.0)
check(all(b[0] >= 4 and b[1] >= 4 and b[2] <= W - 4 and b[3] <= H - 4 for b in bx.values()), "every fanned pin is inside the frame")
check(not any(cm._hit(b, TITLE) for b in bx.values()), "no fanned pin under the title")
pts = {1: (W - 300, 120), 2: (W - 296, 124), 3: (W - 292, 118), 4: (W - 289, 121)}   # just left of the key
sh = cm.fan_shifts(pts, 1.0, W, H, [KEY, TITLE])
bx = boxes(pts, sh, 1.0)
check(not any(cm._hit(b, KEY) for b in bx.values()), "no fanned pin under the key")
check(overlaps(pts, sh, 1.0) == [], "and they still don't overlap")

print("4. west to east, no crossing leaders")
pts = {1: (300, 300), 2: (290, 302), 3: (310, 298), 4: (296, 305)}
sh = cm.fan_shifts(pts, 1.0, W, H, [KEY, TITLE])
order_true = sorted(pts, key=lambda i: pts[i][0]); order_new = sorted(pts, key=lambda i: pts[i][0] + sh[i][0])
check(order_true == order_new, f"row order {order_new} follows the true west-east order {order_true}")
ys = {round(pts[i][1] + sh[i][1], 1) for i in pts}
check(len(ys) == 1, "one straight row")

print("5. Cartagena: the guide's Walled City stack, off its WALLED CITY label")
# the guide's true desktop spots (tools/city_maps/cartagena-guide.json, proj_lock): 4, 5, 7 and 1, 13 stack
pts = {1: (182.3, 305.2), 2: (272.4, 165.7), 3: (87.8, 273.7), 4: (147.2, 306.9), 5: (152.2, 291.2), 6: (239.4, 154.2),
       7: (148.1, 302.4), 8: (262.1, 355.1), 11: (216.9, 251.9), 13: (176.2, 297.9), 14: (230.5, 219.8)}
LABEL = (151 - 55, 254 - 11, 151 + 55, 254 + 2)
sh = cm.fan_shifts(pts, 1.0, W, H, [KEY, TITLE, LABEL])
check(overlaps(pts, sh, 1.0) == [], "the Walled City stack reads after the fan")
check(set(sh) == {1, 4, 5, 7, 13}, f"only the stacked five move ({sorted(sh)})")
check(not any(cm._hit(b, LABEL) for i, b in boxes(pts, sh, 1.0).items() if i in sh), "no row pin covers WALLED CITY")

print("5b. Osaka: two pairs and a loner in Namba, no leader under another pin")
pts = {1: (292.3, 242.9), 7: (296.6, 244.1), 10: (308.9, 273.8), 4: (318.5, 276.4), 9: (295.6, 287.6),
       11: (249.8, 228.7), 6: (318.1, 325.9), 5: (239.0, 314.8)}
sh = cm.fan_shifts(pts, 1.0, W, H, [KEY, TITLE])
check(overlaps(pts, sh, 1.0) == [], "Namba reads after the fan")
bx = boxes(pts, sh, 1.0)
crossed = [(i, j) for i in sh for j in pts if j != i and
           cm._seg_hits(pts[i], (pts[i][0] + sh[i][0], pts[i][1] + sh[i][1]), bx[j])]
check(crossed == [], f"no leader runs under another pin {crossed}")

print("6. no \"fan\" = as before")
src = open(cm.__file__, encoding="utf-8").read()
check(re.search(r'if cfg\.get\("fan"\):\s*\n\s*_pts = ', src) is not None, "fan_shifts runs only under \"fan\"")
check('SHIFT = {i: p.get("shift_mobile" if mobile else "shift")' in src, "the hand shifts are read as before")

print()
if FAIL:
    print(f"FAILED {len(FAIL)}"); sys.exit(1)
print("all passed")
