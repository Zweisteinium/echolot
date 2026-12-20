<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/banner-dark.svg">
    <img src="docs/banner-light.svg" alt="Echolot: your eternal music archive, in the best quality there is" width="100%">
  </picture>
</p>

<p align="center">
  Your playlists and likes on Spotify, SoundCloud, YouTube Music and Deezer,<br>
  kept as a music archive on your own server. Every file is checked:<br>
  the right recording, in the best quality Echolot can find.
</p>

<p align="center">
  <img alt="Status: beta" src="https://img.shields.io/badge/status-beta-1f6bcf">
  <a href="https://github.com/Zweisteinium/echolot/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/Zweisteinium/echolot?color=1a8f9c"></a>
  <a href="LICENSE"><img alt="License: AGPL-3.0" src="https://img.shields.io/badge/license-AGPL--3.0-555"></a>
  <a href="https://hub.docker.com/r/lordlayer/echolot"><img alt="Docker image for amd64 and arm64" src="https://img.shields.io/badge/docker-amd64%20%C2%B7%20arm64-1f6bcf"></a>
  <img alt="Plays in any Subsonic app" src="https://img.shields.io/badge/plays%20in-any%20Subsonic%20app-1a8f9c">
</p>

<p align="center">
  <a href="https://zweisteinium.github.io/echolot/demo/index.html?tour=1"><b>Try it out live</b></a> ·
  <a href="#get-started">Get started</a> ·
  <a href="#why-echolot">Why Echolot</a> ·
  <a href="#how-echolot-compares">Compare</a> ·
  <a href="#works-with">Works with</a> ·
  <a href="https://zweisteinium.github.io/echolot/">Website</a>
</p>

<p align="center">
  <a href="https://zweisteinium.github.io/echolot/demo/library.html?tour=2"><picture>
    <source media="(prefers-color-scheme: dark)" srcset="site/img/library-dark.webp">
    <img src="site/img/library-light.webp" alt="Echolot's Library: every playlist as a cover, with its songs and a bar of their quality" width="100%">
  </picture></a><br>
  <sub>Try it out live: the real app in your browser, on sample data. Nothing is downloaded.</sub>
</p>

## Why Echolot

Echolot does one job: it gets the songs of your playlists and keeps them right. It is meant to work beside the tools
you already run, not to replace them (see [Works with](#works-with)).

Most downloaders take the first file that looks right. Echolot would rather leave a song missing than keep a
wrong recording or a broken file.

| The usual problem | What Echolot does |
|---|---|
| A downloader takes the first match. Sometimes that is a cover, a remix or a live take. | Artist, title, version and length have to match. Then the sound is held against the release's preview. |
| A FLAC can be an MP3 in disguise. | A spectrum check and lossprint find files made from lossy ones. They count as lossy, and the search goes on. |
| When a tool is unsure, it guesses. | Echolot asks. A doubtful download waits on the Review page with the reason, for you to give it a listen. |
| A lossy file stays lossy. | The FLAC upgrade searches again twice a day. A genuine FLAC of the same recording replaces the lossy copy. |
| Songs disappear from Spotify and SoundCloud. | Your copy stays. The Availability page shows what is gone and since when. |
| Most tools never look at the artist's own page. | Echolot fetches the artists' free downloads from Bandcamp, Hypeddit and Dropbox, and shows the Bandcamp price of tracks for sale. |
| Playlists live in one app. | Echolot plays them in the browser. Each one also becomes a Navidrome playlist for its user, so any Subsonic app plays it. |

## A look around

| | |
|---|---|
| <a href="https://zweisteinium.github.io/echolot/demo/index.html"><picture><source media="(prefers-color-scheme: dark)" srcset="site/img/home-dark.webp"><img src="site/img/home-light.webp" alt="Home: your playlists, the songs added lately and what waits for you"></picture></a><br>**Home.** Your playlists, what you played and what came in lately, and what waits for you. | <a href="https://zweisteinium.github.io/echolot/demo/lists-spotify-playlist-demo1-19a42b5a.html"><picture><source media="(prefers-color-scheme: dark)" srcset="site/img/list-dark.webp"><img src="site/img/list-light.webp" alt="A playlist's page: its songs with their files and quality"></picture></a><br>**Playlists.** Play or shuffle one. Every song with its file and its quality. Show only what is missing or lossy. |
| <a href="https://zweisteinium.github.io/echolot/demo/quality.html"><picture><source media="(prefers-color-scheme: dark)" srcset="site/img/quality-dark.webp"><img src="site/img/quality-light.webp" alt="The Quality page: how complete the playlists are, how the library grew and a ring of its quality"></picture></a><br>**Quality.** How complete your playlists are, how the library grew and how good its files are. | <a href="https://zweisteinium.github.io/echolot/demo/activity.html"><picture><source media="(prefers-color-scheme: dark)" srcset="site/img/history-dark.webp"><img src="site/img/history-light.webp" alt="The History page: files added, upgraded and rejected, each with its reason"></picture></a><br>**History.** Every file that came in, and every one turned down with the reason. |
| <a href="https://zweisteinium.github.io/echolot/demo/review.html"><picture><source media="(prefers-color-scheme: dark)" srcset="site/img/review-dark.webp"><img src="site/img/review-light.webp" alt="The Review page: two downloads waiting for a decision"></picture></a><br>**Review.** A download Echolot isn't sure about waits for you, with the reason and a player. | <a href="https://zweisteinium.github.io/echolot/demo/buy.html"><picture><source media="(prefers-color-scheme: dark)" srcset="site/img/buy-dark.webp"><img src="site/img/buy-light.webp" alt="The Buy page: songs with their Bandcamp price and free downloads"></picture></a><br>**Buy.** The artists' free downloads, and the Bandcamp price of tracks for sale. |

## Get started

You need Docker with Compose, and a music folder with enough space: a song in FLAC takes about 30 MB, so 10,000 songs
take about 300 GB. For Spotify playlists, one person needs Premium to create Echolot's Spotify app.

```sh
git clone --depth 1 https://github.com/Zweisteinium/echolot.git
cd echolot/deploy
cp .env.example .env
nano .env    # MUSIC: your music folder. PUID and PGID: its owner (id -u, id -g)
mkdir -p data/echolot data/sockseek data/navidrome
docker compose up -d
```

Create the first account in Navidrome at `http://<host>:4533`, then log in to Echolot at `http://<host>:8490`
with it. Everyone else logs in with their own Navidrome account too. Echolot creates its Soulseek account by
itself. Soulseek shows your IP address to other users. To hide it behind a VPN, see Setups.

> **Status:** beta. Echolot runs every day on a library of over 15,000 songs. Expect the odd rough edge until 1.0.

## What it does

- **Syncs your playlists.** Spotify playlists and liked songs, SoundCloud likes and sets, YouTube Music playlists and
  Liked Music, public Deezer playlists and Loved Tracks. New songs arrive within minutes. From your YouTube and
  SoundCloud likes, Echolot takes the songs and asks you about memes and long sets. You can leave out any song of
  any playlist.
- **Finds every song.** It searches Soulseek, preferring FLAC, then YouTube and SoundCloud. You can also upload
  files yourself, or record songs from Spotify with [Mitschnitt](https://github.com/Zweisteinium/mitschnitt).
- **Gets the free downloads.** Many artists give their tracks away on Bandcamp, Hypeddit or Dropbox. When a
  song's SoundCloud page links to such a download, even through a short link, Echolot fetches it by itself: from
  Bandcamp in FLAC, from Dropbox as it is. One click on the Buy page gets all Hypeddit downloads, without going
  through each gate. Tracks for sale are listed with their Bandcamp price.
- **Checks every file.** Artist, title, version and length have to match, and the sound is compared with the
  release's preview. Damaged files are rejected, fake FLACs count as lossy. When Echolot is unsure, you decide
  on the Review page.
- **Gets better over time.** Echolot keeps searching for FLACs of your lossy songs. A genuine FLAC of the same
  recording replaces the lossy copy.
- **Keeps what disappears.** Songs taken down at their source stay in your library.
- **Plays in the browser.** Home, the Library and every playlist play right in Echolot, and the music goes on
  while you browse. Away from home it streams Opus at 160 kbps, less on a slow line.
- **Plays everywhere.** Every playlist also becomes a [Navidrome](https://www.navidrome.org) playlist for its user.
  Likes show as hearts, and the lyrics come along. Any Subsonic app plays them on your phone or computer.

### And the rest

| Feature | What it does |
|---|---|
| Review | Doubtful downloads with a player and the reason, decided with a click or a key. A FLAC that would replace your copy can be played next to it. |
| Missing | The songs not found yet. Upload a file for one and see how it checks out before you import it. |
| Unreleased music | A friend's songs or an edit deleted everywhere else, kept with the audio untouched in playlists of their own. |
| Buy | Lossy SoundCloud songs with their Bandcamp price and their free downloads. |
| Lyrics | From [LRCLIB](https://lrclib.net), synced where available, only when they surely belong to the song. |
| Tags | Players show Echolot's names, cover and lyrics. A file's other tags are kept, cleaned or reset to the release, and its original tags stay saved. |
| Downloads | A playlist as a zip with a playlist file, tags and covers, in Opus 256k or the format you pick. Split into 4 GB parts for FAT32 sticks, and shared by a link that works without login. |
| Search | A field on every page finds the songs, artists and playlists of your library. The Search page also finds any song on Deezer, Apple Music or SoundCloud to wish for. |
| Quality | Growth over time and quality by file, song and playlist, also as Prometheus metrics. |
| Discogs | Optional. The releases of your songs that Discogs lacks, with what to submit for them. |

## How Echolot compares

Each of these does things Echolot doesn't. Aurral and SoulSync also follow your playlists, and add discovery and
more sources. Lidarr follows artists' albums. Codetta fixes and plays the library you have. Audarr manages albums
from Usenet. Echolot keeps your playlists, song by song, and checks every file.

| | Echolot | [Aurral](https://github.com/lklynet/aurral) | [SoulSync](https://github.com/Nezreka/SoulSync) | [Lidarr](https://github.com/Lidarr/Lidarr) + [Soularr](https://github.com/mrusse/soularr) | [Codetta](https://github.com/gavndev/codetta) | [Audarr](https://github.com/apristel/audarr) |
|---|---|---|---|---|---|---|
| Follows your playlists by itself | ✓ Spotify, SoundCloud, YouTube Music, Deezer, likes included | ✓ Spotify with Liked Songs, public YouTube Music playlists, Last.fm, ListenBrainz | ✓ Spotify with Liked Songs, Tidal, Qobuz, Deezer, YouTube, ListenBrainz, Last.fm | ✓ Spotify, Last.fm, as albums | – one import of a Spotify data export | – YouTube Music likes, read when you ask |
| Gets the music from | Soulseek, YouTube, SoundCloud, the artists' free downloads | Soulseek, Usenet, torrents, Tidal, Deezer, YouTube | Soulseek, Tidal, Qobuz, Deezer, YouTube, SoundCloud, Usenet, torrents | Usenet, torrents, Soulseek | your downloads folder, Soulseek by hand | Usenet, Soulseek, CD rips, YouTube by plugin |
| Checks the recording by its sound | ✓ against the release's preview | – | ◐ AcoustID, off by default | ◐ AcoustID when tags match poorly | ◐ AcoustID to identify | ◐ Shazam lookup by hand, by plugin |
| Finds fake FLACs | ✓ spectrum check and lossprint | – | ◐ spectrum check, off by default | – | – | – |
| Upgrades lossy songs to FLAC later | ✓ | ◐ off by default | ◐ off by default | ✓ | – by hand | ✓ |
| Several users with their own playlists | ✓ in Navidrome | ✓ | ✓ profiles | – | ✓ listener accounts | – |
| Finds new music for you | – | ✓ discovery and flows | ✓ discovery and mixes | ◐ new albums of your artists | – mixes from your library | ✓ Discover |
| Plays it | ✓ in the browser, Subsonic apps through Navidrome | ✓ its player, Subsonic apps | ✓ its player, Subsonic apps | – | ✓ its player, Subsonic apps | ◐ in the browser |
| Works with the library you have | ✓ read-only, or copied into its own folder | ✓ also read-only folders | ✓ | ✓ | ✓ | ✓ |
| Keeps | songs | songs, albums, artists | songs, albums on request | albums | albums | albums, songs on request |
| License | AGPL-3.0 | MIT | MIT | GPL-3.0 | AGPL-3.0 | GPL-3.0 |

As of 11 December 2026 (Echolot 0.17.1, Aurral 3.3.0, SoulSync 3.7.2, Lidarr 3.1.6 with Soularr 1.2.3, Codetta
0.19.5, Audarr 0.9.21), from each project's documentation and code. "Off by default" means you turn it on.
Lidarr's plugins, such as Tubifarry, add YouTube and more sources. Something out of date?
[Open an issue](https://github.com/Zweisteinium/echolot/issues).

Also worth a look:

- [Wondarr](https://github.com/wulfftech/wondarr) is the closest idea to Echolot: single songs from your playlists,
  checked by AcoustID, upgraded later. It is young.
- [octo](https://github.com/winters27/octo) sits in front of Navidrome. It streams songs you don't have and keeps
  the ones you heart or play.
- [Explo](https://github.com/LumePart/Explo) turns ListenBrainz's discovery into playlists. It pairs well with
  Echolot, which doesn't recommend music.

## What it doesn't do

- It doesn't recommend music. Keep your streaming service for finding new songs. Echolot keeps the ones you found.
- It isn't a music server. Your phone and other apps play the library through Navidrome.
- It never changes your playlists or likes on Spotify, SoundCloud, YouTube or Deezer. It only reads them.
- It keeps songs, not albums.
- It doesn't break copy protection.

## Works with

Echolot keeps the songs of your playlists and plays them in the browser. Everything around that, other players,
albums, tagging your other music, stays with the tools you already run.

| | |
|---|---|
| [Navidrome](https://www.navidrome.org) | Echolot is built on it. Your Navidrome accounts log in to Echolot, each user's playlists become their Navidrome playlists, and their liked songs get hearts. Navidrome only reads the music folder. |
| Subsonic apps | Symfonium, Feishin, Substreamer, Amperfy and the rest play the library through Navidrome, each user with their own playlists and hearts. |
| ListenBrainz, Last.fm | Navidrome sends each user's plays, once they connect their account there. |
| [Lidarr](https://lidarr.audio) | Albums in Lidarr, songs in Echolot. Give Lidarr its own root folder and let Navidrome read both. A song you have in both shows twice. |
| [slskd](https://github.com/slskd/slskd) | Echolot can use it for Soulseek, so it shares what you share. Beside Echolot's own Soulseek client, it needs another Soulseek name. |
| Jellyfin, Plex | They can read the same folder. Jellyfin shows the playlists to everyone, Plex shows none. Neither gets the hearts. |
| Picard, beets, Mp3tag | Use them on your other music. Echolot names, tags and replaces the files in its folder itself, and finds each song by its file name. A file renamed or moved there counts as missing and is downloaded again, and tags edited there don't last. To fix a song, use the Review page or upload a better file. |

Echolot needs a folder of its own, and Navidrome for its logins.

## Where it's going

For now Echolot gets and curates your library, and plays it in the browser. A bigger idea, not planned yet, is
Echolot as the whole app: its own Subsonic server that also recommends music.

## Roadmap

| Status | Plan | |
|---|---|---|
| In progress | 100,000 songs | The pages stay quick at 117,000 songs. The upkeep jobs come next. |
| In progress | Genre and BPM from the audio | Tags are often missing or wrong, Spotify's too. A pipeline on the audio models MAEST and EffNet works them out from the sound itself. Its benchmark, genre-bench, is private, access on request. |
| Next | Apple Music | Public and shared playlists, read from their page without a login. Your own library would need a developer account at 99 dollars a year. |
| Next | SoundCloud with Mitschnitt | SoundCloud songs that are also on Spotify become recordable, as YouTube songs already are. |
| Later | Notifications | A message when downloads wait in Review, a login expires or a job keeps failing. |
| Later | Faster YouTube search | YouTube's JavaScript challenge takes about half of the 16 s each song needs. A faster JavaScript runtime should cut most of that. |
| Later | Tidal | Another source. |
| Later | Plex and Jellyfin | Navidrome fits this stack best. The others need a lot of compatibility work. |

Later comes sooner if someone asks nicely.

## How it's made

Echolot is built with help from AI: Claude writes much of the code. Its author designs it, reviews every change,
and tests the checks against real recordings. The sound check's thresholds in
[When is a file the song?](#how-it-works) come from such measurements.

## Accounts

**Spotify.** One person creates a developer app with a Premium account. It is free, takes two minutes, and the
Sync page has the steps. The app serves its owner and up to five others, whom the owner adds in its User
Management. Only the owner needs Premium (see Spotify's
[access tiers](https://developer.spotify.com/personal/documentation/web-api/concepts/access-tiers)). Spotify's
own playlists (This Is, editorial) are read from their public page, which may cut a long one short. Spotify may
withhold playlists by other people: copy their songs into one of yours.

**SoundCloud.** SoundCloud hands out no app keys, so Echolot uses two cookies of a browser login. The Sync
page shows where to find them. Log in from a private window and close it without logging out. Echolot renews the
login every day.

**YouTube Music.** Public playlists need nothing: sync one by its link. Your library, private playlists and Liked
Music (as YouTube Likes) need the cookie of a browser login. Copy it from a private window in Firefox. Chrome and
Edge may tie a login to the computer, and a copy of such a login ends within hours. The cookie logs in to the whole
Google account, so Echolot keeps it encrypted and only reads with it. Liked Music also lists every music video you
liked on YouTube, unless you turn off "Show your liked music from YouTube" in YouTube Music's settings.

**Deezer.** Deezer takes no new apps, so there is no login. Paste the link of your public profile on the
Sync page. Its public playlists show there, Loved Tracks as Deezer Likes.

**Which songs.** YouTube Likes takes releases, official videos, remixes, bootlegs and live versions, and asks you
about the rest on the playlist's page: memes, talks, DJ sets over 12 minutes. SoundCloud Likes takes uploads up to
12 minutes and asks about longer ones. Each YouTube or SoundCloud playlist can change this under **Which songs**.

## Setups

<details>
<summary><b>Genres and BPM from the audio</b></summary>

Optional and off by default. An extra container hears each file with audio models and Echolot stores what it
heard: the genre, the tempo, and how the song feels second by second, which the player's visualizer draws from.
Add `sense.yaml` to `COMPOSE_FILE` in `.env` (`COMPOSE_FILE=compose.yaml:sense.yaml`), create `data/sense`, and
start as usual. Then switch it on under Server settings, Genres and BPM:

- **Standard** gives each song the style the model hears most, one of the 400 that Discogs names.
- **Full** runs Echolot's pipeline on top. It needs its model file `genres.npz` in Echolot's data folder.
- **BPM** counts each song's tempo.

The models are [Essentia's](https://essentia.upf.edu/models.html), from the Music Technology Group in Barcelona.
Their weights are CC BY-NC-SA 4.0, so they are not in the image: the container downloads them, about 360 MB,
once you accept that licence in the settings. A file takes about 40 s of one CPU core and 1.7 GB of memory while
it is heard, and each file is heard once, right after it arrives. The container runs on 64-bit Intel
and AMD machines only.
</details>

<details>
<summary><b>With a Navidrome you already run</b></summary>

Set `NAVIDROME_URL` in `.env`, and turn off the bundled Navidrome in a `compose.override.yaml` next to
`compose.yaml`. Compose reads that file by itself, and `git pull` leaves it alone:

```yaml
services:
  navidrome:
    profiles: [disabled]
```

Give Echolot its own folder inside Navidrome's music folder, for example `MUSIC=/srv/music/echolot` when
Navidrome reads `/srv/music`. Echolot puts a `.ndignore` into its `inbox/`, so Navidrome skips the downloads.
With Navidrome 0.58 or later you can add that folder as a second library instead. Songs you already have in your
own library will show up twice.

Navidrome has to import playlists (`ND_AUTOIMPORTPLAYLISTS`, on by default). It imports them all as its first
admin's, and Echolot then hands each one to its user. Echolot never touches playlists it didn't write.

For the hearts, Navidrome has to let Echolot act as each user. Set `ND_EXTAUTH_USERHEADER=X-Echolot-User` and
`ND_EXTAUTH_TRUSTEDSOURCES` to Echolot's address as Navidrome sees it, and nothing else. Never trust the address
of a reverse proxy or a Docker gateway there, because other people's requests come from it too. Put both on a
Docker network of their own with Echolot at a fixed address, as the bundled `compose.yaml` does.
</details>

<details>
<summary><b>With a music library you already have</b></summary>

Echolot keeps its own files in `tracks/` and can read a library you already have beside it, without ever
changing it. The library goes into a folder of the music folder, read-only for Echolot. Mount it there in a
`compose.override.yaml`, for Navidrome too if it lies elsewhere:

```yaml
services:
  echolot:
    volumes:
      - /srv/music/library:/music/library:ro
  navidrome:
    volumes:
      - /srv/music/library:/music/library:ro
```

Then enter the folder, `library` here, under **Server settings → Your library**. The Your library job reads its
files by their tags right away and then every hour. A song of your playlists found there is not downloaded. It is
matched as strictly as Echolot's own files: by artist, title, version and length, or by ISRC. Choose what
happens to such a song:

- **Play from there:** its playlists play your file, and its heart goes to it. For a lossy one, Echolot still
  looks for a FLAC and keeps that in its own folder.
- **Copy in:** Echolot copies it into `tracks/` and keeps it like a download, with its names, tags, covers,
  lyrics and FLAC upgrades. Your file stays as it is. While Navidrome reads both folders, such a song shows
  twice.

Songs on none of your playlists stay where they are. Echolot keeps the songs of your playlists.
</details>

<details>
<summary><b>Soulseek through a VPN</b></summary>

Soulseek peers see your IP address. In `.env`, uncomment `COMPOSE_FILE` and the VPN lines, fill them in and
start as usual. [gluetun](https://github.com/qdm12/gluetun) (`vpn.yaml`) then carries the Soulseek traffic.
YouTube and SoundCloud stay on your own connection, as they don't like VPNs. With a provider that forwards a
port, peers behind a firewall can send to you too. If you have a `compose.override.yaml`, add it to
`COMPOSE_FILE` as well.
</details>

<details>
<summary><b>slskd as the Soulseek client</b></summary>

[slskd](https://github.com/slskd/slskd) is a full Soulseek client. It shares, so fewer peers turn you down. In
**Server settings → Soulseek**, choose slskd and enter its address, its web login or an API key, and its
downloads folder as Echolot sees it. That folder has to be on Echolot's music volume (`MUSIC/inbox/slskd` is a
good place), and slskd has to run as your `PUID:PGID`, or Echolot can't move the files it downloads. Share some
music in slskd: Echolot's `tracks/`, read-only, does the job. The bundled daemon is then unused.
</details>

<details>
<summary><b>Behind a reverse proxy</b></summary>

Set `FORWARDED_ALLOW_IPS` in `.env` to the proxy's address, so Echolot trusts the proxy's headers. Over https,
the Spotify login comes back to Echolot by itself. Over plain http you paste one address back, and the Sync page
shows where.
</details>


## How it works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/how-it-works-dark.svg">
    <img src="docs/how-it-works-light.svg" alt="Echolot reads your playlists on Spotify, SoundCloud, YouTube and Deezer, gets the songs from Soulseek (through Sockseek or slskd) or from YouTube and SoundCloud, files them into your music folder, and Navidrome streams them to Feishin, Symfonium or any Subsonic app" width="100%">
  </picture>
</p>

1. **Playlists.** Echolot reads the playlists you sync and keeps every song once. A song the library already has under
   another name is linked, not downloaded again.
2. **Search.** A missing song is searched on Soulseek. Every result is judged by its name and length before
   anything is downloaded. The best one is fetched, and if it stalls, the next one. SoundCloud songs come
   straight from SoundCloud.
3. **Fallback.** What Soulseek doesn't have is searched on YouTube, the official audio first, then on
   SoundCloud. Songs found nowhere are tried again regularly, with looser terms after a few misses.
4. **Check.** Each download is repaired where needed. WAV, AIFF and ALAC become FLAC with the very same samples.
   FLAC above 48 kHz becomes 44.1 or 48 kHz at 24 bit, unless Server settings keeps hi-res. Then it is checked
   for being made from a lossy file, with a spectrum check and [lossprint](https://github.com/maxdjohnson/lossprint),
   and identified by name and by sound.
5. **File.** Into `tracks/<Artist>/`, tagged as the song in your playlist.
6. **Upgrade.** Lossy songs are searched again for FLAC, the longest waiting first. A new copy replaces the old
   one only if it is the same recording. A file from the artist's own free download or shop stays, even as an MP3.
7. **Keep.** Once a day, every song is checked at its source. Whatever was taken down stays in the archive.
8. **Navidrome playlists.** One `.m3u` per playlist, in its order, with its cover, in `playlists/<user>/`.

<details>
<summary><b>When is a file the song?</b></summary>

- **Same song:** the same artist (any of the song's artists, ignoring case, accents and punctuation), the same
  title once the noise is gone ("(Original Mix)", "(feat. X)", "[HAK003]", "- 2011 Remaster", "(Official
  Video)"), and a length within 10 s, or 4 % for songs over about four minutes. Version words (remix, edit,
  extended, VIP, live, a cappella, Pt. 2) and other featured artists keep songs apart. A cut from a DJ mix is the
  song at any length.
- **Before a download:** a result is skipped when it names another version or lacks the one asked for, has
  another song's length, was marked wrong before, or doesn't name the artist as a name of its own ("HK", not
  "HK Gruber").
- **After a download:** an exact match is filed. A probable one, the core title with the length within 3 s (6 s
  from YouTube and SoundCloud), is filed too and listed on the Review page to confirm, unless all it adds is
  noise. The rest is rejected, and near misses wait for review.
- **The sound:** with 0.8 or more of its fingerprint in common with the release's preview, a download is the
  recording. Up to 0.7 it is another one, which sends even an exact name to review. A file tagged with the song's ISRC
  counts as the recording.
</details>

## Configuration

Every setting has a default, and nearly all are in the web app under **Server settings**. `echolot.yml` exports
all playlists and settings for a second install, without passwords or tokens, so back up `data/` too. `.env` only has
the basics:

| Variable | Default | |
|---|---|---|
| `MUSIC` | required | your music folder |
| `PUID`, `PGID` | `1000` | the user and group the containers run as |
| `TZ` | `UTC` | your time zone, for the job times |
| `ECHOLOT_PORT`, `NAVIDROME_PORT` | `8490`, `4533` | the ports on the host |
| `NAVIDROME_URL` | the bundled one | your own Navidrome |
| `HEARTS_NET` | `10.253.53` | the network of Echolot and the bundled Navidrome (`.0/29`), if that one is taken |
| `VPN_*`, `WIREGUARD_PRIVATE_KEY`, `SERVER_COUNTRIES` | | only with `vpn.yaml`, see the [gluetun wiki](https://github.com/qdm12/gluetun-wiki) |

<details>
<summary><b>What the Echolot container reads</b></summary>

`compose.yaml` sets the first ones for you. Set others in `compose.override.yaml`, under the `echolot` service's
`environment:`.

| Variable | Default | |
|---|---|---|
| `ECHOLOT_LIBRARY_DIR` | `/music/tracks` | the library. It must end in `tracks`, with `inbox/` and `playlists/` next to it. |
| `ECHOLOT_DAEMON_DIR` | `/daemon` | where Echolot writes the Soulseek daemon's login |
| `ECHOLOT_NAVIDROME_URL` | `http://navidrome:4533` | Navidrome's address, unless Server settings has another |
| `ECHOLOT_DATA_DIR` | `/data` | the database and Echolot's own files |
| `ECHOLOT_SECRET_KEY`, `ECHOLOT_SECRET_KEY_FILE` | | the key for stored passwords and tokens. Without one, Echolot creates `secret.key` in its data folder, so a backup of `data/` holds both. Set it before the first start: a new key can't read what the old one stored. |
| `ECHOLOT_WORKER` | `on` | `on`: the web server starts the jobs in a process of their own and starts it again if it stops. `off`: no jobs, for a test copy, or run them apart with `echolot worker`. |
| `ECHOLOT_LOSSPRINT` | `on` | `on`: lossprint and the spectrum check decide together on every FLAC. `off`: the spectrum check alone. |
| `ECHOLOT_HOST`, `ECHOLOT_PORT` | `0.0.0.0`, `8490` | where it listens inside the container. `ECHOLOT_PORT` in `.env` is the host's port. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | the reverse proxy whose `X-Forwarded-*` headers count |
</details>

## Running it

- **Jobs** run on their schedule from **Server settings**, which warns when one runs so often that a service may
  block Echolot, or so seldom that songs wait. The **Jobs** page starts, stops and pauses them.
- **History** lists everything filed and rejected. `docker compose logs echolot` has the details.
- **Users** are Navidrome's accounts. Navidrome admins are admins here too, and the **Users** page gives others
  more rights. Locked out: `docker compose exec echolot echolot user admin <name>`.
- **Backups:** `data/` and your music folder. Stop Echolot first for a clean copy. Echolot backs up its database
  itself before every update that changes it.
- **A music folder half gone**, such as a disk not mounted, is not taken as deleted: the library job keeps the
  last scan until the files are back. If you removed that many files on purpose:
  `docker compose exec echolot echolot library rescan --accept-missing`.
- **Soulseek's server** bans a client for 30 minutes when it searches too often. Echolot keeps to 34 searches
  every 220 seconds, so a long playlist takes a while.
- **Updates:** read the release notes, then in `deploy/`: `git pull && docker compose up -d`.

<details>
<summary><b>The jobs and their defaults</b></summary>

| Job | Default | What it does |
|---|---|---|
| Spotify playlists | every 3 min | reads the playlists that changed |
| New SoundCloud songs | every 5 min | reads the playlists that changed and downloads new songs |
| Deezer playlists | every 15 min | reads the playlists that changed |
| YouTube playlists | every 30 min | reads each playlist in full |
| New songs search | after Spotify, YouTube and Deezer playlists | the library first, then Soulseek |
| YouTube & SoundCloud search | every 2 h | the songs Soulseek lacks |
| Missing songs | 20:00, weekends also 15:00 | Soulseek again for songs found nowhere |
| FLAC upgrade | 14:00 and 20:30 | FLAC-only searches for lossy songs |
| Availability check | 05:30 | whether your songs still play on Spotify and SoundCloud |
| Library upkeep | every 5 min | rescans the files, applies review decisions, writes the Navidrome playlists |
| Your library | every hour | reads your own library, off until a folder is set |
| Lyrics | every hour | lyrics from LRCLIB for the files that have none |
| Bandcamp offers | after New SoundCloud songs | new songs' Bandcamp prices and free downloads |
| FLAC upgrade for all songs, Covers, Lossy check | off | started by hand |
</details>

## API and metrics

Scripts use an admin's API token from **Your account**: `Authorization: Bearer <token>`. `/api/docs` describes
the API.

| Endpoint | Returns |
|---|---|
| `GET /metrics` | the library, songs and playlists for Prometheus, with a token or without one if Server settings allows it |
| `GET /api/stats`, `/api/stats/history?metric=…` | the latest hourly numbers, and one of them over time |
| `GET /api/stats/downloads?days=30` | filed and rejected per day, source and format |
| `GET /api/jobs`, `POST /jobs/<name>/run` | the jobs, and starting one |
| `GET /api/config`, `PUT /api/config` | everything as `echolot.yml` |

## Development

You need [uv](https://docs.astral.sh/uv/), and ffmpeg for the audio tests.

```sh
uv sync
uv run pytest
uv run ruff check
uv run ruff format
uv run echolot serve    # http://127.0.0.1:8490
```

| `src/echolot/` | |
|---|---|
| `cli.py`, `config.py`, `db.py`, `locks.py` | the command line, the environment, the database, the locks the web server and the worker share |
| `settings/` | settings, stored secrets, logins and tokens, the synced playlists, `echolot.yml` |
| `services/` | Spotify, SoundCloud, YouTube, Deezer, Bandcamp and free downloads, Discogs, Beatport, Navidrome, the Soulseek clients, yt-dlp |
| `library/` | the matching rules, the audio check, tags, the catalog, filing, review, uploads, recording, lyrics, playlists, statistics |
| `jobs/` | the worker in its own process and its schedule, finding songs, reading playlists |
| `web/` | the pages and the API |

The website and its demo (`site/`, `tools/site/`) are built from the app's own pages with sample data, and CI
publishes them on GitHub Pages. CI tests every push that changes code, and builds the image for amd64 and arm64 when anything that goes into it
changed. A release is a new version in `pyproject.toml` and `deploy/compose.yaml` with its notes in
`CHANGELOG.md`. Once it lands on `main`, CI tags it, publishes the notes and pushes `lordlayer/echolot` to Docker
Hub. The Sockseek daemon's image (`deploy/sockseek`, `lordlayer/echolot-sockseek`) is built from a tested Sockseek
commit.

## Credits

- [Sockseek](https://github.com/fiso64/sockseek) by fiso64 searches and downloads on Soulseek for Echolot.
- [lossprint](https://github.com/maxdjohnson/lossprint) tells a FLAC made from an MP3, AAC or Opus file from a
  genuine one. After a lot of research and testing, it is by far the best tool for this that I have found.
- [Navidrome](https://www.navidrome.org) serves the library to your apps, and Echolot uses its accounts.

## Fair use

Echolot sorts, checks and de-duplicates audio files and keeps them in step with your playlists. What you get through
the sources you connect is your responsibility. Use it for music you are entitled to, and stick to the terms of
those services and the law where you live.

## License

[GNU AGPL v3 or later](LICENSE)
