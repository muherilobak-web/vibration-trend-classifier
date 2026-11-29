# Vibration trend classifier: floor split, glitch filter, spike / changepoint tests in log space.
# Thresholds are log gaps picked from the public examples (floor 1.5, glitch 0.7, cluster 0.7).
import json
import math
import os
from bisect import bisect_left, bisect_right

IN_DIR = os.environ.get("MAKEFUN_INPUT_DIR", "/input")
OUT_DIR = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")

def med(a):
    s = sorted(a); n = len(s)
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])

def cluster_med(vals):
    """Median, but if sorted values split into two levels (>=0.7 log gap,
    each side >=25%), return the median of the upper level."""
    if len(vals) < 4:
        return med(vals)
    s = sorted(vals)
    g = max(range(len(s) - 1), key=lambda i: s[i + 1] - s[i])
    if s[g + 1] - s[g] >= 0.7 and g + 1 >= 0.25 * len(s) and len(s) - g - 1 >= 0.25 * len(s):
        return med(s[g + 1:])
    return med(s)

def find_glitches(ts, ys):
    bad = set()
    for i in range(3, len(ts) - 3):
        mpre, mpost = med(ys[i - 3:i]), med(ys[i + 1:i + 4])
        if abs(mpre - mpost) >= 0.4:
            continue
        if ts[i] - ts[i - 3] >= 10 or ts[i + 3] - ts[i] >= 10:
            continue
        if abs(ys[i] - mpre) <= 0.7 or abs(ys[i] - mpost) <= 0.7:
            continue
        lo = bisect_left(ts, ts[i] - 15); hi = bisect_right(ts, ts[i] + 15)
        rep = any(abs(ys[j] - ys[i]) <= 0.35 for j in range(i - 1, lo - 1, -1))
        if not rep:
            rep = any(abs(ys[j] - ys[i]) <= 0.35 for j in range(i + 1, hi))
        if not rep:
            bad.add(i)
    return bad

def walk_back(ts, ys, start, thr):
    """Walk back from `start`; onset is the midpoint after the nearest pair
    of consecutive readings both at/below `thr`."""
    for j in range(start - 2, -1, -1):
        if ys[j] <= thr and ys[j + 1] <= thr:
            return 0.5 * (ts[j + 1] + ts[j + 2]) if j + 2 < len(ts) else ts[j + 1]
    return ts[start] if start < len(ts) else ts[-1]

def confirmed(ts, onset):
    pre = [t for t in ts if t < onset]; post = [t for t in ts if t >= onset]
    return (len(pre) >= 6 and len(post) >= 7
            and pre[-1] - pre[0] >= 10 and post[-1] - post[0] >= 14)

def slope(ts, ys):
    n = len(ts)
    if n < 2:
        return 0.0
    mt = sum(ts) / n; my = sum(ys) / n
    den = sum((t - mt) ** 2 for t in ts)
    return sum((t - mt) * (y - my) for t, y in zip(ts, ys)) / den if den > 0 else 0.0

def best_split(ys):
    n = len(ys); ps = [0.0]; ps2 = [0.0]
    for y in ys:
        ps.append(ps[-1] + y); ps2.append(ps2[-1] + y * y)
    def sse(a, b):
        m = b - a; s = ps[b] - ps[a]
        return ps2[b] - ps2[a] - s * s / m
    best, bestk = None, None
    for k in range(6, n - 6):
        v = sse(0, k) + sse(k, n)
        if best is None or v < best:
            best, bestk = v, k
    return bestk

def classify(ts_in, vs_in):
    pairs = sorted((t, math.log(v)) for t, v in zip(ts_in, vs_in) if v > 0)
    if not pairs:
        return "insufficient_data", None
    tmin, tmax = pairs[0][0], pairs[-1][0]
    logs = sorted(y for _, y in pairs)
    active = pairs
    if len(logs) > 1:
        g = max(range(len(logs) - 1), key=lambda i: logs[i + 1] - logs[i])
        if logs[g + 1] - logs[g] >= 1.5:
            cut = 0.5 * (logs[g] + logs[g + 1])
            active = [(t, y) for t, y in pairs if y > cut]
    if len(active) < 15 or active[-1][0] - active[0][0] < 14:
        return "insufficient_data", None
    ats = [t for t, _ in active]; ays = [y for _, y in active]
    glitch = find_glitches(ats, ays)
    clean = [(t, y) for i, (t, y) in enumerate(active) if i not in glitch]
    if len(clean) < 7:
        return "no_change", None
    ct = [t for t, _ in clean]; cy = [y for _, y in clean]
    k0 = max(1, int(0.2 * len(clean)))
    base = cluster_med(cy[:k0])
    # Rule C: only a short elevated tail at the very end.
    tail = 0
    for y in reversed(cy):
        if y > base + 0.35:
            tail += 1
        else:
            break
    if 2 <= tail <= 5:
        first_tail = ct[-tail]
        if not any(y > base + 0.35 for t, y in clean if t < first_tail):
            all_ts = [t for t, _ in pairs]
            pre = [t for t in all_ts if t < first_tail]
            if pre and ats[-1] - 0.5 * (pre[-1] + first_tail) < 7:
                return "insufficient_data", None
    # Spike check, before changepoint/step.
    n = len(clean); peak, pw = None, None
    for i in range(n - 6):
        m = med(cy[i:i + 7])
        if peak is None or m > peak:
            peak, pw = m, i
    final = cluster_med(cy[-k0:])
    if pw is not None and pw >= 1:
        pra = cluster_med(cy[:pw])
        if peak > pra + 0.45 and abs(final - pra) <= 0.30:
            elev = [t for t, y in clean if y > pra + 0.35]
            rec = [t for idx, (t, y) in enumerate(clean)
                   if idx > pw + 6 and y <= pra + 0.30]
            if (len(elev) >= 6 and elev[-1] - elev[0] >= 2
                    and len(rec) >= 6 and rec[-1] - rec[0] >= 7):
                onset = walk_back(ct, cy, pw, pra + 0.20)
                onset = min(max(onset, tmin), tmax)
                if confirmed(ct, onset):
                    return "spike_recovery", onset
    # Two-segment changepoint, then two-point walk-back.
    k = best_split(cy)
    if k is None:
        return "no_change", None
    onset = walk_back(ct, cy, k, base + 0.20)
    onset = min(max(onset, tmin), tmax)
    if not confirmed(ct, onset):
        return "no_change", None
    pre = [y for t, y in clean if t < onset]
    post = [y for t, y in clean if t >= onset]
    pre_m, post_m = cluster_med(pre), cluster_med(post)
    mad = med([abs(y - pre_m) for y in pre])
    sig = 1.4826 * mad
    z = ((post_m - pre_m) / (sig * math.sqrt(1 / len(pre) + 1 / len(post)))
         if sig > 0 else (float("inf") if post_m > pre_m else 0.0))
    change = (final - base >= 0.30
              or (final - base >= 0.10 and post_m - pre_m >= 0.12 and z > 2)
              or (peak is not None and peak - base >= 0.45 and final - base >= 0.10))
    if not change:
        return "no_change", None
    post_pairs = [(t, y) for t, y in clean if t >= onset]
    mid_t = 0.5 * (onset + ct[-1])
    sl = slope([t for t, _ in post_pairs if t >= mid_t],
               [y for t, y in post_pairs if t >= mid_t])
    span = ct[-1] - onset
    q1 = [y for t, y in post_pairs if t < onset + span / 4]
    q4 = [y for t, y in post_pairs if t >= onset + 3 * span / 4]
    qdiff = med(q4) - med(q1) if q1 and q4 else 0.0
    if sl >= 0.01 or (qdiff >= 0.5 and sl >= 0.003):
        return "sustained_rise", onset
    return "step_stable", onset

def main():
    if not os.path.isdir(IN_DIR):
        return
    os.makedirs(OUT_DIR, exist_ok=True)
    for name in sorted(os.listdir(IN_DIR)):
        if not (name.endswith(".in") or name.endswith(".json")):
            continue
        with open(os.path.join(IN_DIR, name)) as f:
            case = json.load(f)
        label, onset = classify(case.get("timestamps", []), case.get("values", []))
        out = name.rsplit(".", 1)[0] + ".out"
        with open(os.path.join(OUT_DIR, out), "w") as f:
            f.write(json.dumps({"label": label, "onset_time": onset}) + "\n")

if __name__ == "__main__":
    main()
