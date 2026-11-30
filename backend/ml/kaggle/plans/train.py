"""
Plan models v3, one free Kaggle T4 job (replaces kaggle/critic and kaggle/layoutgen):
1. Critic: a transformer over a floor's rooms scoring how real a plan looks. Real floors (ResPlan, Swiss Dwellings,
   traced Indian houses) against fakes made from them: the crude ones from v2 plus subtle "hard" ones (two rooms'
   types swapped, one room shifted, one room squashed), so it learns to notice small mistakes too.
2. Layout generator (MaskPLAN-style masked room-geometry transformer): bigger (d 192, 6 layers), trained on the real
   floors plus the pre-solved plan library (code-compliant Indian homes), mixed precision, early stopping on a
   validation split.
3. Reinforcement fine-tune (REINFORCE): the generator lays out floors the way the server does (living pinned at the
   road side, the rest filled in most-confident-first, here sampled), and is rewarded for layouts the critic finds real
   that cover the floor without rooms overlapping or leaving it. The supervised loss stays in, so it doesn't drift; the
   result is kept only if the reward improves without hurting the held-out fit.
Output: /kaggle/working/{critic.json, layoutgen.json, metrics.json}; install with scripts/install_plan_models.py.
Data: /kaggle/input/nestora-plans/*.jsonl (CC BY 4.0 / MIT, see the dataset). SMOKE=1 runs a tiny CPU check locally.
"""
import copy
import glob
import json
import math
import os
import random
import time

import torch
import torch.nn as nn
import torch.nn.functional as F

TYPES = ["living", "kitchen", "dining", "bedroom", "bedroom_master", "toilet", "stair", "passage", "balcony", "store",
         "porch", "puja", "study", "utility", "entrance", "lift", "dress", "lawn", "other"]
TI = {t: i for i, t in enumerate(TYPES)}
MAXR, BINS = 32, 24
MASK = BINS
SMOKE = os.environ.get("SMOKE") == "1"
DATA = os.environ.get("DATA", "/kaggle/input")
OUT = os.environ.get("OUT", "/kaggle/working")
dev = "cuda" if torch.cuda.is_available() else "cpu"
AMP = dev == "cuda"
rng = random.Random(0)
torch.manual_seed(0)
T0 = time.time()
BUDGET_S = 11 * 3600  # Kaggle stops a session at 12 h


def log(*a):
    print(f"[{(time.time() - T0) / 60:6.1f} min]", *a, flush=True)


def floors(path):
    for l in open(path, encoding="utf-8"):
        p = json.loads(l)
        by = {}
        for r in p["rooms"]:
            if r["w"] > 0.5 and r["d"] > 0.5:
                by.setdefault(r.get("floor", 0), []).append(r)
        for rooms in by.values():
            if 3 <= len(rooms) <= MAXR:
                yield rooms


def extent(rooms):
    x0 = min(r["x"] for r in rooms); y0 = min(r["y"] for r in rooms)
    return x0, y0, max(r["x"] + r["w"] for r in rooms) - x0, max(r["y"] + r["d"] for r in rooms) - y0


# ---------------------------------------------------------------------------------------------------------------
# critic
# ---------------------------------------------------------------------------------------------------------------
CD, CL, CH = 96, 4, 4


def encode(rooms):
    """Rooms -> rows: type id, x, y, w, d (by the floor's longer side), log area, log plate. Same as services/critic.py."""
    x0, y0, W, H = extent(rooms)
    S = max(W, H, 1e-3)
    return [[TI.get(r["type"], TI["other"]), (r["x"] - x0) / S, (r["y"] - y0) / S, r["w"] / S, r["d"] / S,
             math.log(max(r["w"] * r["d"], 1e-3)), math.log(max(W * H, 1e-3))] for r in rooms]


def corrupt(rooms, hard):
    rooms = [dict(r) for r in rooms]
    x0, y0, W, H = extent(rooms)
    k = rng.random()
    if hard:
        if k < 0.35:  # two rooms of different kinds swap their kinds (a toilet where the bedroom should be)
            a, b = rng.sample(range(len(rooms)), 2)
            if rooms[a]["type"] == rooms[b]["type"]:
                b = next((j for j in range(len(rooms)) if rooms[j]["type"] != rooms[a]["type"]), b)
            rooms[a]["type"], rooms[b]["type"] = rooms[b]["type"], rooms[a]["type"]
        elif k < 0.7:  # one room slid by 15-30% of the floor, so it overlaps or leaves a hole
            r = rng.choice(rooms)
            r["x"] += rng.choice([-1, 1]) * rng.uniform(0.15, 0.3) * W
            r["y"] += rng.choice([-1, 1]) * rng.uniform(0.15, 0.3) * H
        else:  # one room squashed into an awkward shape
            r = rng.choice(rooms)
            f = rng.choice([0.55, 0.65, 1.6, 1.8]); r["w"] *= f; r["d"] /= f
        return rooms
    if k < 0.3:  # sizes shuffled between rooms
        dims = [(r["w"], r["d"]) for r in rooms]; rng.shuffle(dims)
        for r, (w, d) in zip(rooms, dims): r["w"], r["d"] = w, d
    elif k < 0.55:  # all kinds shuffled
        ts = [r["type"] for r in rooms]; rng.shuffle(ts)
        for r, t in zip(rooms, ts): r["type"] = t
    elif k < 0.8:  # two rooms' positions swapped
        a, b = rng.sample(range(len(rooms)), 2)
        (rooms[a]["x"], rooms[a]["y"]), (rooms[b]["x"], rooms[b]["y"]) = (rooms[b]["x"], rooms[b]["y"]), (rooms[a]["x"], rooms[a]["y"])
    else:  # a third of the rooms stretched into corridors
        for r in rng.sample(rooms, max(1, len(rooms) // 3)):
            f = rng.choice([0.4, 0.5, 2.0, 2.5]); r["w"] *= f; r["d"] /= f
    return rooms


class Critic(nn.Module):
    def __init__(self):
        super().__init__()
        self.emb = nn.Embedding(len(TYPES), CD)
        self.geo = nn.Linear(6, CD)
        layer = nn.TransformerEncoderLayer(CD, CH, 2 * CD, dropout=0.1, batch_first=True, norm_first=True)
        self.enc = nn.TransformerEncoder(layer, CL, enable_nested_tensor=False)
        self.out = nn.Sequential(nn.LayerNorm(CD), nn.Linear(CD, 1))

    def forward(self, t, g, mask):
        h = self.enc(self.emb(t) + self.geo(g), src_key_padding_mask=~mask)
        h = (h * mask.unsqueeze(-1)).sum(1) / mask.sum(1, keepdim=True)
        return self.out(h).squeeze(-1)


def cbatch(items):
    n = len(items)
    t = torch.zeros(n, MAXR, dtype=torch.long); g = torch.zeros(n, MAXR, 6); m = torch.zeros(n, MAXR, dtype=torch.bool)
    for i, rows in enumerate(items):
        for j, r in enumerate(rows[:MAXR]):
            t[i, j] = r[0]; g[i, j] = torch.tensor(r[1:]); m[i, j] = True
    return t.to(dev), g.to(dev), m.to(dev)


def critic_eval(model, real, hard):
    with torch.no_grad():
        s_r = torch.sigmoid(model(*cbatch([encode(x) for x in real])))
        s_f = torch.sigmoid(model(*cbatch([encode(corrupt(x, hard)) for x in real])))
    return float((s_r > s_f).float().mean())


def train_critic(train, val_sets):
    model = Critic().to(dev)
    opt = torch.optim.AdamW(model.parameters(), lr=3e-4, weight_decay=0.01)
    scaler = torch.amp.GradScaler(enabled=AMP)
    lossf = nn.BCEWithLogitsLoss()
    BS, EPOCHS = (64, 1) if SMOKE else (256, 40)
    val = [x for xs in val_sets.values() for x in xs][:2000]
    best, best_sd, bad = -1, None, 0
    for ep in range(EPOCHS):
        rng.shuffle(train); model.train(); tot = 0
        for i in range(0, len(train), BS // 2):
            real = train[i:i + BS // 2]
            fakes = [corrupt(r, hard=rng.random() < 0.5) for r in real]
            y = torch.tensor([1.0] * len(real) + [0.0] * len(real), device=dev)
            with torch.autocast(dev, dtype=torch.float16, enabled=AMP):
                loss = lossf(model(*cbatch([encode(r) for r in real + fakes])), y)
            opt.zero_grad(); scaler.scale(loss).backward(); scaler.step(opt); scaler.update(); tot += loss.item()
        model.eval()
        rng_state = rng.getstate(); rng.seed(11)  # the same fakes every epoch
        score = (critic_eval(model, val, False) + critic_eval(model, val, True)) / 2
        rng.setstate(rng_state)
        log(f"critic epoch {ep} loss {tot:.1f} val {score:.4f}")
        if score > best:
            best, best_sd, bad = score, copy.deepcopy(model.state_dict()), 0
        elif (bad := bad + 1) >= 5:
            break
    model.load_state_dict(best_sd); model.eval()
    rng.seed(11)
    metrics = {n: {"real_beats_crude_fake": critic_eval(model, xs, False), "real_beats_hard_fake": critic_eval(model, xs, True), "n": len(xs)}
               for n, xs in val_sets.items()}
    return model, metrics


# ---------------------------------------------------------------------------------------------------------------
# layout generator
# ---------------------------------------------------------------------------------------------------------------
GD, GL, GH = (64, 2, 4) if SMOKE else (192, 6, 6)


def boxes(rooms, sym):
    """Normalised boxes in [0,1] of the floor's extent, after one of the 8 symmetries; and the aspect W/H."""
    x0, y0, W, H = extent(rooms)
    out = []
    for r in rooms:
        x, y, w, d = (r["x"] - x0) / W, (r["y"] - y0) / H, r["w"] / W, r["d"] / H
        if sym & 1: x = 1 - x - w
        if sym & 2: y = 1 - y - d
        out.append([x, y, w, d])
    aspect = W / H
    if sym & 4:
        out = [[b[1], b[0], b[3], b[2]] for b in out]; aspect = 1 / aspect
    return out, aspect


def q(v):
    return min(BINS - 1, max(0, int(v * BINS)))


class Gen(nn.Module):
    def __init__(self):
        super().__init__()
        self.typ = nn.Embedding(len(TYPES), GD)
        self.coord = nn.ModuleList([nn.Embedding(BINS + 1, GD) for _ in range(4)])
        self.asp = nn.Linear(1, GD)
        layer = nn.TransformerEncoderLayer(GD, GH, 4 * GD, dropout=0.1, batch_first=True, norm_first=True)
        self.enc = nn.TransformerEncoder(layer, GL, enable_nested_tensor=False)
        self.norm = nn.LayerNorm(GD)
        self.heads = nn.ModuleList([nn.Linear(GD, BINS) for _ in range(4)])

    def forward(self, t, c, asp, mask):
        h = self.typ(t) + sum(self.coord[i](c[..., i]) for i in range(4)) + self.asp(asp.unsqueeze(-1)).unsqueeze(1)
        h = self.norm(self.enc(h, src_key_padding_mask=~mask))
        return [hd(h) for hd in self.heads]


def gbatch(items, fixed_sym=None):
    n = len(items)
    t = torch.zeros(n, MAXR, dtype=torch.long); c = torch.full((n, MAXR, 4), MASK, dtype=torch.long)
    tgt = torch.full((n, MAXR, 4), -100, dtype=torch.long); m = torch.zeros(n, MAXR, dtype=torch.bool)
    asp = torch.zeros(n)
    for i, rooms in enumerate(items):
        bx, a = boxes(rooms, rng.randrange(8) if fixed_sym is None else fixed_sym)
        asp[i] = math.log(a)
        hide = rng.choice([1.0, rng.random()])  # half the time hide everything, else a random share
        for j, (r, b) in enumerate(zip(rooms, bx)):
            t[i, j] = TI.get(r["type"], TI["other"]); m[i, j] = True
            qb = torch.tensor([q(v) for v in b])
            if rng.random() < hide:
                tgt[i, j] = qb
            else:
                c[i, j] = qb
    return t.to(dev), c.to(dev), asp.to(dev), m.to(dev), tgt.to(dev)


def sup_loss(model, items):
    t, c, asp, m, tgt = gbatch(items)
    with torch.autocast(dev, dtype=torch.float16, enabled=AMP):
        out = model(t, c, asp, m)
        return sum(F.cross_entropy(o.reshape(-1, BINS).float(), tgt[..., k].reshape(-1), ignore_index=-100) for k, o in enumerate(out))


def gen_fit(model, test):
    """Held-out fit as in v2: pin the first room, predict the rest; share of coordinates within 1 and 3 bins."""
    errs = []
    with torch.no_grad():
        for rooms in test:
            bx, a = boxes(rooms, 0)
            t = torch.tensor([[TI.get(r["type"], TI["other"]) for r in rooms]], device=dev)
            c = torch.full((1, len(rooms), 4), MASK, dtype=torch.long, device=dev)
            c[0, 0] = torch.tensor([q(v) for v in bx[0]], device=dev)
            out = model(t, c, torch.tensor([math.log(a)], device=dev), torch.ones(1, len(rooms), dtype=torch.bool, device=dev))
            for j in range(1, len(rooms)):
                for k in range(4):
                    errs.append(abs(int(out[k][0, j].argmax()) - q(bx[j][k])))
    return {"mean_abs_bin_error": sum(errs) / len(errs), "within_1_bin": sum(e <= 1 for e in errs) / len(errs),
            "within_3_bins": sum(e <= 3 for e in errs) / len(errs), "n": len(test)}


def train_gen(train, val):
    model = Gen().to(dev)
    opt = torch.optim.AdamW(model.parameters(), lr=3e-4, weight_decay=0.01)
    scaler = torch.amp.GradScaler(enabled=AMP)
    BS, EPOCHS = (64, 1) if SMOKE else (256, 60)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, 6e-4, total_steps=EPOCHS * (len(train) // BS + 1))
    best, best_sd, bad = 1e9, None, 0
    for ep in range(EPOCHS):
        rng.shuffle(train); model.train(); tot = 0
        for i in range(0, len(train), BS):
            loss = sup_loss(model, train[i:i + BS])
            opt.zero_grad(); scaler.scale(loss).backward(); scaler.step(opt); scaler.update(); sched.step(); tot += loss.item()
        model.eval()
        with torch.no_grad():
            rs = rng.getstate(); rng.seed(5)
            vl = sum(sup_loss(model, val[i:i + BS]).item() for i in range(0, len(val), BS))
            rng.setstate(rs)
        log(f"generator epoch {ep} loss {tot:.1f} val {vl:.2f}")
        if vl < best:
            best, best_sd, bad = vl, copy.deepcopy(model.state_dict()), 0
        elif (bad := bad + 1) >= 5 or time.time() - T0 > BUDGET_S * 0.6:
            break
    model.load_state_dict(best_sd); model.eval()
    return model


# ---------------------------------------------------------------------------------------------------------------
# reinforcement fine-tune
# ---------------------------------------------------------------------------------------------------------------
PIN = [0.0, 0.0, 0.5, 0.4]  # the living room at the road side (y 0), as services/layoutgen.py pins it


def rollout(model, items, sample=True):
    """Lay out each floor as the server does: living pinned, the rest fixed a third at a time, most confident first.
    Returns the boxes (normalised), the summed log-probability of the sampled choices, and each item's extent."""
    n = len(items)
    t = torch.zeros(n, MAXR, dtype=torch.long, device=dev); m = torch.zeros(n, MAXR, dtype=torch.bool, device=dev)
    asp = torch.zeros(n, device=dev); c = torch.full((n, MAXR, 4), MASK, dtype=torch.long, device=dev)
    known = torch.zeros(n, MAXR, dtype=torch.bool, device=dev)
    for i, rooms in enumerate(items):
        _, a = boxes(rooms, 0)
        asp[i] = math.log(a)
        pinned = False
        for j, r in enumerate(rooms):
            t[i, j] = TI.get(r["type"], TI["other"]); m[i, j] = True
            if r["type"] == "living" and not pinned:
                c[i, j] = torch.tensor([q(v) for v in PIN], device=dev); known[i, j] = True; pinned = True
    logp = torch.zeros(n, device=dev)
    while True:
        todo = m & ~known
        if not todo.any():
            break
        with torch.autocast(dev, dtype=torch.float16, enabled=AMP):
            logits = model(t, c, asp, m)
        lp = [F.log_softmax(l.float(), -1) for l in logits]
        if sample:
            pick = torch.stack([torch.distributions.Categorical(logits=l).sample() for l in lp], -1)
        else:
            pick = torch.stack([l.argmax(-1) for l in lp], -1)
        chosen = sum(lp[k].gather(-1, pick[..., k:k + 1]).squeeze(-1) for k in range(4))  # (n, MAXR)
        conf = chosen.detach().masked_fill(~todo, -1e9)
        k_fix = torch.clamp((todo.sum(1).float() / 3).ceil().long(), min=1)
        order = conf.argsort(1, descending=True)
        rank = torch.empty_like(order); rank.scatter_(1, order, torch.arange(MAXR, device=dev).expand(n, -1))
        fix = todo & (rank < k_fix.unsqueeze(1))
        c = torch.where(fix.unsqueeze(-1), pick, c)
        logp = logp + (chosen * fix).sum(1)
        known = known | fix
    bx = (c.float() + 0.5) / BINS
    return bx, logp, m


def rewards(critic, items, bx, m):
    """Critic realism + floor coverage - overlap - spill; all on a 32x32 raster of the floor."""
    G = 32
    out, parts = [], []
    for i, rooms in enumerate(items):
        _, _, W, H = extent(rooms)
        b = bx[i][m[i]].tolist()
        grid = torch.zeros(G, G)
        spill = 0.0
        for x, y, w, d in b:
            x1, y1 = min(1.0, x + w), min(1.0, y + d)
            spill += max(0.0, x + w - 1) * d + max(0.0, y + d - 1) * w
            grid[int(y * G):max(int(y * G) + 1, int(y1 * G)), int(x * G):max(int(x * G) + 1, int(x1 * G))] += 1
        cover = float((grid > 0).float().mean()); overlap = float((grid - 1).clamp(min=0).sum() / G / G)
        placed = [dict(type=r["type"], x=x * W, y=y * H, w=max(w, 0.02) * W, d=max(d, 0.02) * H) for r, (x, y, w, d) in zip(rooms, b)]
        parts.append((placed, cover, overlap, spill))
    with torch.no_grad():
        real = torch.sigmoid(critic(*cbatch([encode(p[0]) for p in parts]))).cpu().tolist()
    for (_, cover, overlap, spill), rl in zip(parts, real):
        out.append(rl + 0.5 * cover - 1.0 * overlap - 0.5 * spill)
    comp = {"critic": sum(real) / len(real), "cover": sum(p[1] for p in parts) / len(parts),
            "overlap": sum(p[2] for p in parts) / len(parts), "spill": sum(p[3] for p in parts) / len(parts)}
    return torch.tensor(out, device=dev), comp


def reward_eval(model, critic, items):
    model.eval()
    with torch.no_grad():
        bx, _, m = rollout(model, items, sample=False)
    r, comp = rewards(critic, items, bx, m)
    return float(r.mean()), comp


def finetune(gen, critic, train, val):
    model = copy.deepcopy(gen)
    opt = torch.optim.AdamW(model.parameters(), lr=2e-5, weight_decay=0.0)
    STEPS, BS = (3, 16) if SMOKE else (2000, 64)
    progs = [r for r in train if any(x["type"] == "living" for x in r)]
    for step in range(STEPS):
        model.train()
        items = rng.sample(progs, BS)
        bx, logp, m = rollout(model, items, sample=True)
        r, comp = rewards(critic, items, bx, m)
        adv = (r - r.mean()) / (r.std() + 1e-6)
        loss = -(adv * logp).mean() / 8 + 0.5 * sup_loss(model, rng.sample(train, BS))
        opt.zero_grad(); loss.backward(); torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0); opt.step()
        if step % 100 == 0:
            log(f"rl step {step} reward {float(r.mean()):.3f}", {k: round(v, 3) for k, v in comp.items()})
        if time.time() - T0 > BUDGET_S:
            break
    model.eval()
    return model


def export(model, path, extra):
    sd = {k: v.float().cpu().tolist() for k, v in model.state_dict().items()}
    json.dump({**extra, "types": TYPES, "maxr": MAXR, "state": sd}, open(path, "w"))


def main():
    data = {}
    for f in glob.glob(f"{DATA}/**/*.jsonl", recursive=True):
        name = os.path.basename(f).split(".")[0]
        data[name] = list(floors(f))
        if SMOKE:
            data[name] = data[name][:300]
        log(name, len(data[name]))
    real_names = [n for n in data if n != "library"]
    train_real, val_real, train_lib, val_lib = [], {}, [], []
    for name, fl in data.items():
        random.Random(7).shuffle(fl)
        cut = int(0.9 * len(fl))
        if name == "library":
            train_lib, val_lib = fl[:cut], fl[cut:]
        else:
            val_real[name] = fl[cut:]
            train_real += fl[:cut] * (20 if name == "indian" else 1)  # few traced Indian houses: weight them up
    metrics = {"device": dev}

    critic, metrics["critic"] = train_critic(list(train_real), val_real)
    log("critic", metrics["critic"])
    export(critic, f"{OUT}/critic.json", {"d": CD, "layers": CL, "heads": CH})

    train_g = train_real + train_lib
    val_g = [x for xs in val_real.values() for x in xs][:3000] + val_lib[:1000]
    gen = train_gen(train_g, val_g)
    test_real = [x for n in real_names for x in val_real[n]][:2000]
    metrics["generator"] = {"real": gen_fit(gen, test_real), "library": gen_fit(gen, val_lib[:1000])}
    log("generator", metrics["generator"])
    gcfg = {"d": GD, "layers": GL, "heads": GH, "bins": BINS}
    export(gen, f"{OUT}/layoutgen.json", gcfg)  # the supervised model, kept if the fine-tune doesn't help

    living = [x for x in val_g if any(r["type"] == "living" for r in x)]
    probe = rng.sample(living, min(600, len(living)))
    before = reward_eval(gen, critic, probe)
    tuned = finetune(gen, critic, train_g, val_g)
    after = reward_eval(tuned, critic, probe)
    fit_after = gen_fit(tuned, test_real)
    keep = after[0] > before[0] and fit_after["within_1_bin"] >= metrics["generator"]["real"]["within_1_bin"] - 0.03
    metrics["rl"] = {"reward_before": before, "reward_after": after, "fit_after": fit_after, "kept": keep}
    log("rl", metrics["rl"])
    if keep:
        export(tuned, f"{OUT}/layoutgen.json", gcfg)
    json.dump(metrics, open(f"{OUT}/metrics.json", "w"), indent=1)
    log("done")


if __name__ == "__main__":
    main()
