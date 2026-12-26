# Development

You need [uv](https://docs.astral.sh/uv/), and ffmpeg for the audio tests.

```sh
uv sync
uv run pytest
uv run ruff check
uv run ruff format
uv run echolot serve    # http://127.0.0.1:8490
```

## Layout

| `src/echolot/` | |
|---|---|
| `cli.py`, `config.py`, `db.py`, `locks.py` | the command line, the environment, the database, the locks the web server and the worker share |
| `settings/` | settings, stored secrets, logins and tokens, the synced playlists, `echolot.yml` |
| `services/` | Spotify, SoundCloud, YouTube, Deezer, Bandcamp and free downloads, Discogs, Beatport, Navidrome, the Soulseek clients, yt-dlp |
| `library/` | the matching rules, the audio check, tags, the catalog, filing, review, uploads, recording, lyrics, playlists, statistics |
| `jobs/` | the worker in its own process and its schedule, finding songs, reading playlists |
| `web/` | the pages and the API |

## The website

The website and its demo (`site/`, `tools/site/`) are built from the app's own pages with sample data, and CI
publishes them on GitHub Pages. The demo's ten songs keep [their own licenses](../tools/demo/songs/songs.json).

## Releases

CI tests every push that changes code, and builds the image for amd64 and arm64 when anything that goes into it
changed.

A release is a new version in `pyproject.toml` and `deploy/compose.yaml` with its notes in `CHANGELOG.md`. Once it
lands on `main`, CI tags it, publishes the notes and pushes `lordlayer/echolot` to Docker Hub. The Sockseek daemon's
image (`deploy/sockseek`, `lordlayer/echolot-sockseek`) is built from a tested Sockseek commit.
