# scripts

Each script is one file that uv runs: inline script metadata for its Python and dependencies, the
`#!/usr/bin/env -S uv run --script` shebang and the executable bit. Code shared by one folder's scripts is a plain
module beside them (Python puts a script's folder on its import path); folders share no code. ty can't see that path
on its own, so a new script folder goes into `ty check --extra-search-path` in `.mise/tasks/verify`.

## Landmines

- A `music/` script acts on the real Spotify account logged in at `~/.config/spotify-scripts/auth.json`. Never take
  one past a prompt that changes anything unless asked. The planning functions (`plan`, `match`, `moves`,
  `duplicates`, `steps`) are pure, so check changes to them offline on synthetic playlists.
- Every write round ends by re-reading the playlist and re-planning until it matches.
- `spread_artists.py` only moves songs with range reorders, never removes and re-adds them, so a stopped run loses
  nothing.
- Spotify's remove takes every copy of a song, so `remove_duplicates.py` puts the kept copy back in the same round
  and holds Ctrl-C while writing. It only ever removes songs it listed (`steps` refuses anything else, so a song
  someone adds meanwhile is safe) and names any song it couldn't put back.

## Verification

- `mise run verify`: ruff format check, ruff lint and ty, in about a second. There are no permanent tests.
