#!/usr/bin/env python3
"""Bake a chosen set of Quaternius models (CC0) into two small files the painted map loads: kit.json + kit.bin.

    python3 bake.py /path/to/unzipped/packs

The packs are low-poly OBJ files coloured by material, no textures. Each chosen model is turned to stand on
the ground (z up), centred, scaled to its size on the map (a square is 100 across), and stored as corner
points with a colour each: 9 bytes a corner. The map shades the faces flat, so no normals are kept.

To add a model: add a line to MODELS and run this again. Names on the left are what painted.js asks for.
"""
import json, os, struct, sys

# name: (folder, file, size, how)   how: 'h' = this tall, 'w' = this wide (the longer side on the ground)
NATURE, RUINS, DUNGEON = "OBJ", "OBJ-2", "OBJ-4"
MODELS = {}
for i in range(1, 6):
    MODELS[f"tree{i}"] = (NATURE, f"CommonTree_{i}", 165, "h")
    MODELS[f"pine{i}"] = (NATURE, f"PineTree_{i}", 180, "h")
    MODELS[f"tree_snow{i}"] = (NATURE, f"CommonTree_Snow_{i}", 165, "h")
    MODELS[f"pine_snow{i}"] = (NATURE, f"PineTree_Snow_{i}", 180, "h")
for i in range(1, 4):
    MODELS[f"deadtree{i}"] = (NATURE, f"CommonTree_Dead_{i}", 150, "h")
for i in (1, 2):
    MODELS[f"bush{i}"] = (NATURE, f"Bush_{i}", 62, "w")
    MODELS[f"bush_snow{i}"] = (NATURE, f"Bush_Snow_{i}", 62, "w")
    MODELS[f"berrybush{i}"] = (NATURE, f"BushBerries_{i}", 62, "w")
for i in range(1, 8):
    MODELS[f"rock{i}"] = (NATURE, f"Rock_{i}", 60, "w")
    MODELS[f"rock_moss{i}"] = (NATURE, f"Rock_Moss_{i}", 60, "w")
    MODELS[f"rock_snow{i}"] = (NATURE, f"Rock_Snow_{i}", 60, "w")
MODELS.update({
    "stump": (NATURE, "TreeStump", 40, "w"), "log": (NATURE, "WoodLog", 80, "w"),
    "barrel": (RUINS, "Barrel", 40, "h"), "crate": (RUINS, "Crate", 38, "h"), "cart": (RUINS, "Cart", 150, "w"),
    "bookcase": (RUINS, "Bookcase_Full", 96, "w"), "statue": (RUINS, "Statue_Stag", 120, "h"),
    "pillar": (RUINS, "Column_Round", 140, "h"), "chest": (RUINS, "Chest", 46, "w"),
    "pot": (RUINS, "Pot1", 30, "h"), "skull": (RUINS, "Skull", 18, "w"),
    "table": (DUNGEON, "Table_Small", 96, "w"), "bigtable": (DUNGEON, "Table_Big", 170, "w"), "chair": (DUNGEON, "Chair", 44, "h"),
    "sacks": (DUNGEON, "Bag_Standing", 36, "h"), "vase": (DUNGEON, "Vase", 34, "h"), "bucket": (DUNGEON, "Bucket", 22, "h"),
    "wall": (DUNGEON, "Wall_Modular", 100, "w"),            # one face of a wall square: bricks in relief
    "pedestal": (DUNGEON, "Pedestal", 60, "h"), "horse": (DUNGEON, "Statue_Horse", 120, "h"), "coins": (DUNGEON, "Coin_Pile", 40, "w"),
})


def read_mtl(path):
    cols, cur = {}, None
    if not os.path.exists(path):
        return cols
    for line in open(path, errors="replace"):
        p = line.split()
        if not p:
            continue
        if p[0] == "newmtl":
            cur = " ".join(p[1:])
        elif p[0] == "Kd" and cur:
            cols[cur] = tuple(float(v) for v in p[1:4])
    return cols


def srgb(v):                     # the packs store linear colour; keep it as sRGB bytes so darks survive 8 bits
    v = max(0.0, min(1.0, v))
    return round(255 * (12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055))


def bake(folder, stem, size, how):
    cols = read_mtl(os.path.join(folder, stem + ".mtl"))
    verts, tris, col = [], [], (0.5, 0.5, 0.5)
    for line in open(os.path.join(folder, stem + ".obj"), errors="replace"):
        p = line.split()
        if not p:
            continue
        if p[0] == "v":
            x, y, z = (float(v) for v in p[1:4])
            verts.append((x, -z, y))                       # y up in the file, z up on the map
        elif p[0] == "usemtl":
            col = cols.get(" ".join(p[1:]), (0.5, 0.5, 0.5))
        elif p[0] == "f":
            idx = [int(q.split("/")[0]) for q in p[1:]]
            idx = [i - 1 if i > 0 else len(verts) + i for i in idx]
            for k in range(1, len(idx) - 1):                # fan: the packs' faces are flat quads and triangles
                tris.append((idx[0], idx[k], idx[k + 1], col))
    lo = [min(v[i] for v in verts) for i in range(3)]
    hi = [max(v[i] for v in verts) for i in range(3)]
    span = (hi[2] - lo[2]) if how == "h" else max(hi[0] - lo[0], hi[1] - lo[1])
    k = size / span
    cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
    ext = max(max(hi[0] - cx, cx - lo[0]), max(hi[1] - cy, cy - lo[1]), hi[2] - lo[2]) * k
    seen, pos, rgb, index = {}, [], [], []
    for a, b, c, colr in tris:
        cb = tuple(srgb(v) for v in colr)
        for i in (a, b, c):
            v = verts[i]
            q = (round((v[0] - cx) * k / ext * 32767), round((v[1] - cy) * k / ext * 32767), round((v[2] - lo[2]) * k / ext * 32767))
            key = (q, cb)
            if key not in seen:
                seen[key] = len(pos); pos.append(q); rgb.append(cb)
            index.append(seen[key])
    return ext, pos, rgb, index


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else "."
    here = os.path.dirname(os.path.abspath(__file__))
    blob, out = bytearray(), {}
    def put(data):
        while len(blob) % 4:
            blob.append(0)
        at = len(blob); blob.extend(data); return at
    for name, (folder, stem, size, how) in MODELS.items():
        ext, pos, rgb, index = bake(os.path.join(src, folder), stem, size, how)
        big = len(pos) > 65535
        out[name] = {"n": len(pos), "tris": len(index) // 3, "ext": round(ext, 3), "from": stem,
                     "pos": put(struct.pack("<%dh" % (len(pos) * 3), *[c for q in pos for c in q])),
                     "rgb": put(bytes(c for q in rgb for c in q)),
                     "idx": put(struct.pack("<%d%s" % (len(index), "I" if big else "H"), *index)), "big": big}
    json.dump({"v": 1, "models": out}, open(os.path.join(here, "kit.json"), "w"), separators=(",", ":"))
    open(os.path.join(here, "kit.bin"), "wb").write(blob)
    print(len(out), "models,", sum(m["tris"] for m in out.values()), "triangles,", len(blob) // 1024, "KB")


if __name__ == "__main__":
    main()
