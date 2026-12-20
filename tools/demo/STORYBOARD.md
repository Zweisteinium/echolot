# The README video

`docs/echolot.webp`: Echolot in about 40 seconds, full frame at 1920 x 1080 (a 1920 x 1080 browser at 1x, so it
looks like Echolot on a 1080p screen, frames lossless until the encoding), dark mode, real time, a soft pointer doing what a person would. It is made again for every minor release (x.y.0), so it shows the Echolot that is
released. This file says what it must show; the code (`scenes.py`) is one way of showing it and may change.

```sh
uv run --with playwright==1.65.2 --with pillow==11.3.0 python tools/demo/make.py --audit /opt/echolot/data/echolot.db
# look at ~/.cache/echolot-demo/sheet.png (a still every 2 s) and the WebP, then:
uv run --with playwright==1.65.2 --with pillow==11.3.0 python tools/demo/make.py --publish   # into docs/
```

Once on a machine: `ffmpeg`, and `uv run --with playwright==1.65.2 playwright install chromium-headless-shell`.

## The scenes

Each scene makes one point; the pointer moves calmly and stops long enough to read what matters.

1. **Quality** (`/quality`): the library grows by itself. The pointer reads the song graph along (the values
   follow it), drags across a stretch to zoom in, then switches to Quality and reads the shares and counts over
   time, and opens Spotify under Quality by playlist. Needs an established library with six weeks of history: the
   songs on the playlists rise in steps (a new playlist, an evening of likes), the files follow each step within
   hours and stay close (the playlists about 99 % complete), and the FLAC share sits near 90 % and slowly rises
   (lossy first finds upgraded later, a dip after a SoundCloud burst).
2. **A playlist** (`/lists/spotify:playlist:demo1`, NCS Releases): every song of a playlist has its file and quality.
   Scrolled slowly; the first rows show every quality, a few lossy, two fake FLACs.
3. **Upload** (`/missing`): you can fill a gap yourself, and Echolot checks what you give it. Four files dropped
   on the dialog, each read as its check is done, one of each outcome: a missing song that "Looks right", the
   original Macarena taken for the playlist's Bayside Boys Remix ("1:11 longer", "Sounds different"), an MP3 "Better
   than your 128 kbps" and an AAC "Not better than your FLAC". Import 2: the two worth it. `pools.UPLOADS` lists
   them; data.py makes the files, the copies they meet and the previews they are held against (in `refs`, so the
   check asks no service for a fingerprint). The checks take seconds: those waits play four times as fast
   (`Recorder.lapse`), the rest in real time.
4. **Review** (`/review`): a doubtful download waits for a decision. Perfect match on the one in "Please
   confirm" (Fade), and what that did.
5. **Jobs** (`/jobs`): it all runs by itself. A FLAC upgrade counts on in its tile (serve.py's made-up run: the
   demo runs no jobs), then ⓘ tells what the job does.

Left out on purpose: Search (it asks Deezer and Apple live), the accounts (none in the demo; the services in the
sidebar are hidden), anything slow to read.

## The data

Made up (`data.py`, `pools.py`): users rick (admin, the one recorded), sam and jo; a dozen lists on Spotify,
SoundCloud and YouTube; about 5,000 songs, 4,600 files; six weeks of activity, review decisions, searches.

The songs that show are music that is fine to show in a project like this one: NCS releases (NoCopyrightSounds,
free to use), a Fun list of songs people play for a laugh (Never Gonna Give You Up on top), some techno and trance,
and Open Classics, Kimiko Ishizaka's Bach recordings she released into the public domain. No chart pop: a download
tool's README full of chart hits invites takedowns. The songs nobody sees, which only fill the numbers, are by
invented artists.

- Real songs are welcome, also from real lists, but no demo list may mirror a real playlist (its songs or their
  order). `audit.py` checks that against a real database (read only) and prints only counts.
- As little as possible is faked, so the video shows Echolot's real behaviour (and its bugs): the instance is
  this checkout (`serve.py`), the history is replayed hour by hour and counted by Echolot's own
  `history.collect`, the upload and the review really check, import and decide. Faked: the rows themselves, the
  audio (made-up recordings, a seeded synth: each song its own fingerprint), and the running job in scene 5.
- The job messages (`JOBS` in data.py) use the jobs' own wording; the Jobs page reads counts from them.
- What the scenes rely on is checked at the end of data.py (the contract); `tests/test_demo.py` builds the data
  on every CI run and loads each scene's page.

## When Echolot changed

- **CI fails in test_demo**: the data no longer fits. A new required column: add it to that table's rows in
  data.py. A column gone: data.py says which; take it out there. The contract names a scene's missing piece.
- **make.py stops before recording** and names a scene's missing element: that page changed. Fix the selector
  or the steps in scenes.py so the scene still makes its point above; change the point here first if the page
  now works differently.
- **Something new worth showing**: write its scene here first (the point, the page, the data it needs), then
  code it, keeping the video near 40 seconds.
- **Look at every result** before publishing: the sheet, then the WebP once through. Numbers must agree between
  scenes (the upload's missing song leaves Missing: 16 before, 15 after), nothing may flash an error or an empty
  page.
