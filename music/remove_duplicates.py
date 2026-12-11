#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
"""Remove duplicate songs from one of your Spotify playlists.

A duplicate is a later copy of a song already in the playlist: the same Spotify
song, or the same recording (ISRC) on another release, like a single and the
album it's on. The first copy stays. Local files are never touched.

Spotify removes a song by its link, taking every copy at once. So when the same
song is in twice, the script removes it and puts the first copy back in its
place, which makes that copy's date added today.
"""

import signal
import sys
from collections import Counter

from spotify import Spotify, SpotifyError, pick_playlist, songs, status, total

SCOPES = {
    "playlist-read-private",
    "playlist-read-collaborative",
    "playlist-modify-private",
    "playlist-modify-public",
}


def main():
    sp = Spotify(SCOPES)
    p = pick_playlist(sp)
    if not p:
        return
    name, pid = p["name"], p["id"]

    entries = fetch(sp, pid, f"Loading {name}", total(p))
    status("")
    dupes = duplicates([key for _, key, _ in entries])
    if not dupes:
        print(f"{name} has no duplicates.")
        return
    uris = [u for u, _, _ in entries]
    labels = {u: label for u, _, label in entries}
    dropped = {d for d, _ in dupes}
    want = [u for k, u in enumerate(uris) if k not in dropped]
    gone = {uris[d] for d in dropped}
    back = [u for u in want if u in gone]

    w = len(str(len(uris)))
    print(f"Duplicates in {name}:")
    for d, first in dupes:
        print(f"  {d + 1:>{w}}  {labels[uris[d]]}  \033[2msame as {first + 1}\033[0m")
    if back:
        print(
            "\033[2mSpotify removes every copy of a song at once, so the first copy"
            f" of {songs(len(back))} goes back in its place, dated today.\033[0m"
        )
    answer = input(f"\nRemove {songs(len(dupes))} from {name}? [y/N] ")
    if answer.strip().lower() not in ("y", "yes"):
        return

    # Ctrl-C between a remove and its put-back would lose songs, so it waits.
    held = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        current = sync(sp, pid, uris, want, gone)
    except SpotifyError as e:
        status("")
        print(e)
        try:
            current = read(sp, pid, len(want))
        except SpotifyError:
            current = None
    finally:
        signal.signal(signal.SIGINT, held)

    if current == want:
        print("Done.")
        return
    lost = back if current is None else missing(want, current)
    if lost:
        print("These may have been taken out and not put back. Add them again:")
        for u in lost:
            print(f"  {labels[u]}  {link(u)}")
    else:
        print("The playlist changed while removing duplicates. Run again.")
    sys.exit(1)


def fetch(sp, pid, label, n):
    """[(uri, key, label)] for every playlist entry, in order. key is the
    recording's ISRC, else its uri; None for local files and removed songs."""
    out = []
    fields = "uri,name,artists(name),show(name),external_ids(isrc)"
    for it in sp.playlist_items(pid, fields, label, n):
        uri = it.get("uri")
        isrc = (it.get("external_ids") or {}).get("isrc")
        if not uri or uri.startswith("spotify:local:"):
            key = None
        else:
            key = isrc.upper() if isrc else uri
        by = [a.get("name") for a in it.get("artists") or []]
        by = by or [(it.get("show") or {}).get("name")]
        out.append((uri, key, " · ".join(filter(None, [it.get("name"), *by]))))
    return out


def read(sp, pid, n):
    uris = [u for u, _, _ in fetch(sp, pid, "Checking", n)]
    status("")
    return uris


def duplicates(keys):
    """[(position, position of its first copy)] for every later copy."""
    first, out = {}, []
    for k, key in enumerate(keys):
        if key is not None and first.setdefault(key, k) != k:
            out.append((k, first[key]))
    return out


def sync(sp, pid, current, want, gone):
    """Change the playlist from current to want, re-reading after each round.
    Returns the playlist as last read: want, unless someone else changed it or
    three rounds in a row made no progress."""
    best, stuck = None, 0
    while current != want and stuck < 3:
        plan = steps(current, want, gone)
        if plan is None:
            break
        left = len(plan[0]) + sum(len(us) for _, us in plan[1])
        stuck = 0 if best is None or left < best else stuck + 1
        best = left if best is None else min(best, left)
        apply(sp, pid, *plan)
        current = read(sp, pid, len(want))
    return current


def steps(current, want, gone):
    """Spotify calls turning current into want: the songs to remove (every
    copy), then [(position, songs)] to insert, in order. None if that would
    touch a song outside gone, which means someone else changed the playlist."""
    extra = set(Counter(current) - Counter(want))
    if not extra <= gone:
        return None
    left = [u for u in current if u not in extra]
    inserts, j = [], 0
    for k, u in enumerate(want):
        if j < len(left) and left[j] == u:
            j += 1
        elif u in gone:
            run = inserts[-1] if inserts else None
            if run and run[0] + len(run[1]) == k and len(run[1]) < 100:
                run[1].append(u)
            else:
                inserts.append((k, [u]))
        else:
            return None
    return (sorted(extra), inserts) if j == len(left) else None


def apply(sp, pid, remove, inserts):
    path = f"/playlists/{pid}/items"
    calls = [
        ("DELETE", {"items": [{"uri": u} for u in remove[k : k + 100]]})
        for k in range(0, len(remove), 100)
    ]
    calls += [("POST", {"uris": us, "position": at}) for at, us in inserts]
    for k, (method, body) in enumerate(calls):
        status(f"Removing duplicates… {k}/{len(calls)}")
        try:
            sp.request(method, path, body=body)
        except SpotifyError as e:
            if not e.transient:
                raise
            return  # unsure whether it applied: the caller re-reads and re-plans
    status("")


def missing(want, current):
    return [u for u in (Counter(want) - Counter(current)).elements() if u]


def link(uri):
    kind, _, sid = uri.removeprefix("spotify:").partition(":")
    return f"https://open.spotify.com/{kind}/{sid}"


if __name__ == "__main__":
    try:
        main()
    except SpotifyError as e:
        status("")
        sys.exit(str(e))
    except (KeyboardInterrupt, EOFError):
        print()
        sys.exit(130)
