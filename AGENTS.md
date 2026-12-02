# scripts

Each script is one file that uv runs: inline script metadata for its Python and dependencies, the
`#!/usr/bin/env -S uv run --script` shebang and the executable bit. Code shared by one folder's scripts is a plain
module beside them (Python puts a script's folder on its import path); folders share no code. ty can't see that path
on its own, so a new script folder goes into `ty check --extra-search-path` in `.mise/tasks/verify`.

## Landmines

- A `music/` script acts on the real Spotify account logged in at `~/.config/spotify-scripts/auth.json`. Never take
  one past a prompt that changes anything unless asked. `plan`, `match` and `moves` in `spread_artists.py` are pure,
  so check changes to them offline on synthetic playlists.
- Playlist edits only move songs with range reorders, never remove and re-add them, so a stopped run loses nothing.
  After applying, the script re-reads the playlist and re-plans until it matches.

## Verification

- `mise run verify`: ruff format check, ruff lint and ty, in about a second. There are no permanent tests.
