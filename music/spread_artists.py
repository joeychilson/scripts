#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
"""Reorder one of your Spotify playlists so each artist's songs are as far apart as possible.

Gaps are measured around the loop (the last song is followed by the first), so
the order also works on repeat. The order is chosen to have as few back-to-back
same-artist songs as possible, then as few two apart, and so on. An artist with
c of n songs can't do better than gaps of n//c, and the search stops early once
every artist reaches that. Featured artists count. Songs credited to exactly
the same artists keep their current order relative to each other.
"""

import random
import sys
import time
from bisect import bisect_left, insort
from collections import Counter

from spotify import Spotify, SpotifyError, status

SCOPES = {
    "playlist-read-private",
    "playlist-read-collaborative",
    "playlist-modify-private",
    "playlist-modify-public",
}
ITEM_FIELDS = "next,items(item(uri,type,artists(name),show(name)))"


def main():
    sp = Spotify(SCOPES)
    me = sp.get("/me")["id"]
    lists = [
        p
        for p in sp.pages("/me/playlists", limit=50)
        if p and (p["owner"]["id"] == me or p.get("collaborative"))
    ]
    if not lists:
        print("You have no playlists you can edit.")
        return
    w = len(str(len(lists)))
    for k, p in enumerate(lists, 1):
        print(f"{k:>{w}}  {p['name']}  \033[2m{songs(total(p))}\033[0m")
    while True:
        pick = input("\nPlaylist number: ").strip()
        if not pick:
            return
        if pick.isdigit() and 1 <= int(pick) <= len(lists):
            break
        print(f"Type a number from 1 to {len(lists)}, or press Enter to quit.")
    p = lists[int(pick) - 1]
    name, pid = p["name"], p["id"]

    entries = fetch(sp, pid, f"Loading {name}", total(p))
    uris = [u for u, _ in entries]
    status(f"Spreading {len(entries)} songs…")
    target, before, after = plan([a for _, a in entries])
    status("")
    if not after < before:
        print(f"{name} is already spread as far as it goes.")
        return
    bound = max_gap([a for _, a in entries])
    (g0, c0), (g1, c1) = closest(before), closest(after)
    same = g0 == g1
    print(
        f"Same artist closest together: {apart(g0, c0 if same else 0)} → {apart(g1, c1 if same else 0)}"
        + (" (best possible)" if g1 == bound else f" (limit {apart(bound, 0)})")
    )

    want = [uris[i] for i in target]
    steps = moves(match(uris, want))
    answer = input(f"Reorder {name}? {len(steps)} moves [y/N] ")
    if answer.strip().lower() not in ("y", "yes"):
        return
    try:
        for _ in range(3):
            apply(sp, pid, steps)
            uris = [u for u, _ in fetch(sp, pid, "Checking", len(want))]
            status("")
            if uris == want:
                print("Done.")
                return
            steps = moves(match(uris, want))
        print("The playlist kept changing while reordering. Run again later.")
    except KeyboardInterrupt:
        status("")
        print(
            "Stopped. The playlist is partly reordered, nothing was removed. Run again to finish."
        )
        sys.exit(130)


def fetch(sp, pid, label, n):
    """[(uri or None, artist names)] for every playlist entry, in order."""
    out = []
    for e in sp.pages(
        f"/playlists/{pid}/items",
        limit=50,
        additional_types="track,episode",
        fields=ITEM_FIELDS,
    ):
        it = e.get("item") or {}
        if it.get("type") == "episode":
            names = [(it.get("show") or {}).get("name")]
        else:
            names = [a.get("name") for a in it.get("artists") or []]
        out.append((it.get("uri"), tuple(sorted({x.casefold() for x in names if x}))))
        if len(out) % 50 == 0:
            status(f"{label}… {len(out)}/{n}")
    return out


def apply(sp, pid, steps):
    t0 = time.monotonic()
    for k, (start, length, before) in enumerate(steps):
        left = (
            f", about {duration((time.monotonic() - t0) / k * (len(steps) - k))} left"
            if k
            else ""
        )
        status(f"Reordering… {k}/{len(steps)}{left}")
        try:
            sp.request(
                "PUT",
                f"/playlists/{pid}/items",
                body={
                    "range_start": start,
                    "range_length": length,
                    "insert_before": before,
                },
            )
        except SpotifyError as e:
            if not e.transient:
                raise
            return  # unsure whether it applied: the caller re-reads and re-plans


def plan(arts):
    """(new order as current indices, gap histogram before, after)."""
    names = sorted({a for t in arts for a in t})
    ids = {a: k for k, a in enumerate(names)}
    canon = sorted(range(len(arts)), key=lambda i: (arts[i], i))
    order = spread([tuple(ids[a] for a in arts[i]) for i in canon])
    queue: dict[tuple, list[int]] = {}
    for i in reversed(canon):
        queue.setdefault(arts[i], []).append(i)
    target = [queue[arts[canon[t]]].pop() for t in order]
    nums = [tuple(ids[a] for a in t) for t in arts]
    return target, histogram(nums, range(len(arts))), histogram(nums, target)


def match(current, want):
    """want[k] = current[perm[k]]; equal items keep their relative order."""
    slots: dict = {}
    for i in reversed(range(len(current))):
        slots.setdefault(current[i], []).append(i)
    return [slots[u].pop() for u in want]


def moves(perm):
    """Fewest single-item moves turning range(n) into perm, as Spotify
    (range_start, range_length, insert_before) triples. Items on a longest
    increasing run stay; every other item is moved right after the item that
    precedes it in perm."""
    n = len(perm)
    keep = longest_increasing(perm)
    live = list(range(n))
    out = []
    for k, x in enumerate(perm):
        if x in keep:
            continue
        p = live.index(x)
        before = live.index(perm[k - 1]) + 1 if k else 0
        if before in (p, p + 1):
            continue
        if before == n:  # "to the end" as moving everything after x in front of it
            out.append((p + 1, n - 1 - p, p))
        else:
            out.append((p, 1, before))
        live.insert(before, x)
        live.pop(p if before > p else p + 1)
    return out


def longest_increasing(seq):
    tails, prev, idx = [], [-1] * len(seq), []
    for i, v in enumerate(seq):
        k = bisect_left(tails, v)
        if k == len(tails):
            tails.append(v)
            idx.append(i)
        else:
            tails[k], idx[k] = v, i
        prev[i] = idx[k - 1] if k else -1
    out, i = set(), idx[-1] if idx else -1
    while i >= 0:
        out.add(seq[i])
        i = prev[i]
    return out


def histogram(arts, order):
    """Count of circular gaps of each length between same-artist songs."""
    order = list(order)
    n = len(order)
    where: dict[int, list[int]] = {}
    for p, t in enumerate(order):
        for a in arts[t]:
            where.setdefault(a, []).append(p)
    H = [0] * (n + 1)
    for L in where.values():
        if len(L) > 1:
            for k in range(len(L)):
                H[(L[k] - L[k - 1]) % n or n] += 1
    return H


def max_gap(arts):
    count = Counter(a for t in arts for a in t)
    return len(arts) // max((c for c in count.values() if c > 1), default=1)


def closest(H):
    g = next(g for g, c in enumerate(H) if g and c)
    return g, H[g]


def apart(g, count):
    s = "back to back" if g == 1 else f"{g} songs apart"
    return f"{s} ({count}×)" if count else s


def total(p):
    return (p.get("items") or p.get("tracks") or {}).get("total", 0)


def songs(n):
    return f"{n} song" + ("" if n == 1 else "s")


def duration(s):
    return f"{s:.0f} s" if s < 90 else f"{s / 60:.0f} min"


def spread(arts: list[tuple[int, ...]], seed: int = 0) -> list[int]:
    """arts[t] = artist ids of track t. Returns track indices in play order."""
    n = len(arts)
    count = Counter(a for t in arts for a in t)
    arts = [tuple(sorted(a for a in t if count[a] > 1)) for t in arts]
    if n < 3 or not any(arts):
        return list(range(n))
    # Construction: most-constrained artists first, each laid on evenly spaced
    # targets (best of a few phases) snapped to the nearest free slot. A track
    # belongs to its artist with the most songs.
    owned: dict[int, list[int]] = {}
    for t, a in enumerate(arts):
        g = max(a, key=lambda x: (count[x], -x)) if a else -1
        owned.setdefault(g, []).append(t)
    free = Free(n)
    order = [-1] * n
    for g in sorted(owned, key=lambda x: (-count[x], x)):
        ts = owned[g]
        if g == -1:
            for t, p in zip(ts, free.remaining()):
                order[p] = t
            continue
        k = len(ts)
        step = n / k
        phases = [step * f / 8 for f in range(8)] if step > 1 else [0.0]
        phase = min(
            phases, key=lambda ph: sum(free.dist(ph + i * step) for i in range(k))
        )
        for i, t in enumerate(ts):
            order[free.take(phase + i * step)] = t
    return Search(arts, order, count, random.Random(seed)).run(budget=200_000 + 400 * n)


class Free:
    """Free slots on a circle with nearest-free lookup (union-find jumps)."""

    def __init__(self, n):
        self.n = n
        self.r = list(range(n + 1))  # r[x]: free slot >= x, n = none
        self.l = list(range(-1, n))  # l[x+1]: free slot <= x, -1 = none

    def right(self, x):
        r = self.r
        root = x
        while r[root] != root:
            root = r[root]
        while r[x] != root:
            r[x], x = root, r[x]
        return root

    def left(self, x):
        l = self.l
        root = x
        while l[root + 1] != root:
            root = l[root + 1]
        while l[x + 1] != root:
            l[x + 1], x = root, l[x + 1]
        return root

    def nearest(self, t):
        n = self.n
        c = int(t) % n
        r = self.right(c)
        if r == n:
            r = self.right(0) + n
        l = self.left(c)
        if l == -1:
            l = self.left(n - 1) - n
        x = t % n
        return (r % n, r - x) if r - x <= x - l else (l % n, x - l)

    def dist(self, t):
        return self.nearest(t)[1]

    def take(self, t):
        p = self.nearest(t)[0]
        self.r[p] = p + 1
        self.l[p + 1] = p - 1
        return p

    def remaining(self):
        return [p for p in range(self.n) if self.r[p] == p]


class Search:
    def __init__(self, arts, order, count, rng):
        self.arts, self.n, self.rng = arts, len(order), rng
        self.ideal = {a: self.n // c for a, c in count.items() if c > 1}
        self.load(order)

    def load(self, order):
        n = self.n
        self.order = list(order)
        self.P: dict[int, list[int]] = {a: [] for a in self.ideal}
        for p, t in enumerate(order):
            for a in self.arts[t]:
                self.P[a].append(p)
        self.H = [0] * (n + 1)
        for L in self.P.values():
            for k in range(len(L)):
                self.H[self.gap(L[k - 1], L[k])] += 1

    def gap(self, x, y):
        return (y - x) % self.n or self.n

    def move(self, a, i, j, rem, add):
        """Gaps removed/added when artist a's song moves from slot i to j."""
        L, n = self.P[a], self.n
        c, k = len(L), bisect_left(L, i)
        pi, ni = L[k - 1], L[(k + 1) % c]
        m = bisect_left(L, j)
        pj = L[m - 1] if L[m - 1] != i else L[m - 2]
        sj = L[m % c] if L[m % c] != i else L[(m + 1) % c]
        rem += ((i - pi) % n or n, (ni - i) % n or n, (sj - pj) % n or n)
        add += ((ni - pi) % n or n, (j - pj) % n or n, (sj - j) % n or n)

    def delta(self, i, j):
        """(removed, added) gaps of swapping slots i and j, each sorted."""
        au, av = self.arts[self.order[i]], self.arts[self.order[j]]
        rem: list[int] = []
        add: list[int] = []
        for a in au:
            if a not in av:
                self.move(a, i, j, rem, add)
        for a in av:
            if a not in au:
                self.move(a, j, i, rem, add)
        rem.sort()
        add.sort()
        return rem, add

    def swap(self, i, j, d):
        u, v = self.order[i], self.order[j]
        au, av = self.arts[u], self.arts[v]
        for a in au:
            if a not in av:
                self.P[a].remove(i)
                insort(self.P[a], j)
        for a in av:
            if a not in au:
                self.P[a].remove(j)
                insort(self.P[a], i)
        for g in d[0]:
            self.H[g] -= 1
        for g in d[1]:
            self.H[g] += 1
        self.order[i], self.order[j] = v, u

    def flagged(self):
        """Slots in a gap outside its artist's ideal {q, q+1}, q = n//c,
        most harmful first: a short gap g hurts at level g, a long one means
        the artist has extra gaps at its own level q."""
        sev: dict[int, int] = {}
        for a, L in self.P.items():
            q = self.ideal[a]
            for k in range(len(L)):
                g = self.gap(L[k - 1], L[k])
                if g < q or g > q + 1:
                    v = min(g, q)
                    for p in (L[k - 1], L[k]):
                        if sev.get(p, v + 1) > v:
                            sev[p] = v
        return sorted((v, p) for p, v in sev.items())

    def candidates(self, i, everywhere):
        n, gap, out = self.n, self.gap, set()
        if everywhere or n <= 160:
            return [j for j in range(n) if j != i]
        for a in self.arts[self.order[i]]:
            L = self.P[a]
            c, k = len(L), bisect_left(L, i)
            pi, ni = L[k - 1], L[(k + 1) % c]
            mid = pi + gap(pi, ni) // 2  # best slot between its neighbours
            w = max(range(c), key=lambda m: gap(L[m - 1], L[m]))
            far = L[w - 1] + gap(L[w - 1], L[w]) // 2  # middle of its widest gap
            for base in (mid, far):
                for o in (-2, -1, 0, 1, 2):
                    out.add((base + o) % n)
        out.update(self.rng.randrange(n) for _ in range(16))
        out.discard(i)
        return sorted(out)

    def descend(self):
        """Best-improvement swaps from flagged slots until none helps."""
        while self.spent < self.budget:
            todo = self.flagged()
            if not todo:
                return True
            improved = False
            worst = todo[0][0]
            for v, i in todo:
                if self.spent >= self.budget:
                    break
                if not self.arts[self.order[i]]:
                    continue
                best = None
                for j in self.candidates(i, v == worst):
                    self.spent += 1
                    d = self.delta(i, j)
                    # Leximin: swapping gaps rem for add helps iff sorted add
                    # beats sorted rem; d beats best iff add+rem' > add'+rem.
                    if d[1] > d[0] and (
                        best is None or sorted(d[1] + best[0]) > sorted(best[1] + d[0])
                    ):
                        best, bj = d, j
                if best is not None:
                    self.swap(i, bj, best)
                    improved = True
            if not improved:
                return False
        return False

    def run(self, budget):
        """Descend, then kick flagged slots and re-descend while budget lasts."""
        self.spent, self.budget = 0, budget
        if self.descend():
            return self.order
        best_H, best_order = self.H[:], self.order[:]
        stale = 0
        while self.spent < self.budget and stale < 30:
            todo = self.flagged()
            for _, i in self.rng.sample(todo, min(len(todo), 3)):
                j = self.rng.randrange(self.n)
                if j != i:
                    self.swap(i, j, self.delta(i, j))
            optimal = self.descend()
            stale = 0 if self.H < best_H else stale + 1
            if self.H <= best_H:
                best_H, best_order = self.H[:], self.order[:]
                if optimal:
                    break
            else:
                self.load(best_order)
        return best_order


if __name__ == "__main__":
    try:
        main()
    except SpotifyError as e:
        status("")
        sys.exit(str(e))
    except (KeyboardInterrupt, EOFError):
        print()
        sys.exit(130)
