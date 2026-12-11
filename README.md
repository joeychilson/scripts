# scripts

[![CI](https://github.com/joeychilson/scripts/actions/workflows/ci.yml/badge.svg)](https://github.com/joeychilson/scripts/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Small scripts for one-off tasks, each a single file run with [uv](https://docs.astral.sh/uv/).

| Script | What it does |
| --- | --- |
| [`music/remove_duplicates.py`](music/remove_duplicates.py) | Removes duplicate songs from one of your Spotify playlists, including the same recording on another release |
| [`music/spread_artists.py`](music/spread_artists.py) | Reorders one of your Spotify playlists so each artist's songs are spread far apart, even on repeat |

## Running

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). Each script lists its Python version and dependencies at its top, and uv sets them up on the first run:

```sh
uv run music/spread_artists.py
```

## Spotify

The scripts in `music/` log in to Spotify through `music/spotify.py`. The first one you run walks you through it:

1. Create an app at [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard).
2. Add the redirect URI `http://127.0.0.1:8735/callback` and tick Web API.
3. Paste the app's Client ID into the terminal, then log in in your browser.

Spotify only allows this for accounts with Premium. The Client ID and login are kept in `~/.config/spotify-scripts/auth.json`, readable only by you.

Each script asks before changing anything:

- `remove_duplicates.py` lists every later copy it would remove and keeps the first. Spotify can only remove every copy of a song at once, so when the same song is in twice, the first goes back in its place, dated today.
- `spread_artists.py` shows how far apart it can get each artist. It only moves songs, never removes them, so a run you stop halfway is safe to run again.

## Development

Needs [mise](https://mise.jdx.dev).

```
mise run verify     # format check, lint and type check, in about a second
```

A new script starts with its own dependency list:

```sh
uv init --script music/new_script.py
uv add --script music/new_script.py <package>
```

## License

[MIT](LICENSE)
