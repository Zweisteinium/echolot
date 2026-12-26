# Setup guide

The [README](../README.md#get-started) has the short path. This page has the details, to look things up.

**Start:** [What you need](#what-you-need) · [First start](#first-start) · [Sources](#sources) ·
[A library you already have](#a-library-you-already-have)<br>
**Fit it in:** [Navidrome](#navidrome) · [Soulseek](#soulseek) · [Access from outside](#access-from-outside) ·
[Users](#users) · [On your phone](#on-your-phone) · [Notifications](#notifications) ·
[Genres and BPM](#genres-and-bpm)<br>
**Run it:** [Backup and restore](#backup-and-restore) · [Update and go back](#update-and-go-back) ·
[When something doesn't work](#when-something-doesnt-work)<br>
**Reference:** [Configuration](#configuration) · [Jobs](#jobs) · [API and metrics](#api-and-metrics)

All commands run in `echolot/deploy`, the folder with `compose.yaml`.

## What you need

| | |
|---|---|
| Machine | 64-bit Intel, AMD or ARM, with Docker and Compose. With 15,000 songs, Echolot takes about 1 GB of memory. |
| Music folder | About 30 MB for a song in FLAC, so 300 GB for 10,000 songs. A replaced file stays in `inbox/` for 30 days. |
| Data folder | A few GB: the database, its backups, saved covers and up to 5 GB of smaller copies for streaming. |
| Accounts | None to begin with. Spotify playlists need one person with Premium. Echolot creates its own Soulseek account. |

Echolot makes its own folders in the music folder: `tracks/` for the songs, `playlists/` for the Navidrome playlists,
`inbox/` for downloads on their way, and `exports/` for playlists you download as a zip. It writes nowhere else in it.

## First start

1. **`.env`**: `MUSIC` is a folder that exists. `PUID` and `PGID` are the user and group it belongs to. `id -u` and
   `id -g` show yours. Set `TZ` too, as some jobs run at fixed times.
2. **`mkdir -p data/…`** before the first start. Docker would create the folders as root, and Echolot could not write
   to them.
3. **`docker compose up -d`** starts Echolot first, then Navidrome and the Soulseek client.
   `docker compose ps` shows Echolot as healthy after about half a minute.
4. **Navidrome** at `http://<host>:4533` asks for a name and a password. That is the admin's account.
5. **Echolot** at `http://<host>:8490` takes the same login, and its setup guide opens. Each step shows whether it
   works, and what to do if not:
   - **Music folder:** whether Echolot can write to it, and how many songs still fit.
   - **Navidrome:** Echolot needs an admin's account there to give each user their own playlists and hearts. Click **Use
     my account**, or set another one later under **Server settings → Access**.
   - **Soulseek:** the account Echolot made, or your own.
   - **Your country:** Spotify's catalog differs by country. Echolot guesses yours.
   - **Music you have:** [the library you already have](#a-library-you-already-have), if any.
   - **First songs:** connect an account, paste a public playlist's link or search for a song.

The **Jobs** page shows what runs, and **History** each file that came in. Your name at the bottom of the sidebar opens
**Your account**, **Users** and **Server settings**. The settings only few people need are under **Advanced** there, and
**Setup guide** opens the guide again.

## Sources

Connect accounts on the **Sync** page. Each user connects their own. Echolot only reads there.

| | Without an account | With it |
|---|---|---|
| Spotify | – | your playlists and Liked Songs |
| SoundCloud | public sets and likes pages by link | your likes and sets, private ones too |
| YouTube Music | public playlists by link | your library, private playlists and Liked Music |
| Deezer | public playlists by link | your public playlists and Loved Tracks |

**Spotify.** One person creates a developer app with a Premium account. It is free, takes two minutes, and the
Sync page has the steps. The app serves its owner and up to five others, whom the owner adds in its User
Management. Only the owner needs Premium (see Spotify's
[access tiers](https://developer.spotify.com/personal/documentation/web-api/concepts/access-tiers)). Over plain http,
the browser shows an error page after the login. That is expected: paste its address on the Sync page. Spotify's
own playlists (This Is, editorial) are read from their public page, which may cut a long one short. Spotify may
withhold playlists by other people: copy their songs into one of yours.

**SoundCloud.** SoundCloud hands out no app keys, so Echolot uses two cookies of a browser login. The Sync
page shows where to find them. Log in from a private window and close it without logging out. Echolot renews the
login every day.

**YouTube Music.** Your library, private playlists and Liked Music (as YouTube Likes) need the cookie of a browser
login. Copy it from a private window in Firefox. Chrome and Edge may tie a login to the computer, and a copy of such a
login ends within hours. The cookie logs in to the whole Google account, so Echolot keeps it encrypted and only reads
with it. Liked Music also lists every music video you liked on YouTube, unless you turn off "Show your liked music from
YouTube" in YouTube Music's settings.

**Deezer.** Deezer takes no new apps, so there is no login. Paste the link of your public profile. Its public
playlists show there, Loved Tracks as Deezer Likes.

**Which songs.** YouTube Likes takes releases, official videos, remixes, bootlegs and live versions, and asks you
about the rest on the playlist's page: memes, talks, DJ sets over 12 minutes. SoundCloud Likes takes uploads up to
12 minutes and asks about longer ones. Each YouTube or SoundCloud playlist can change this under **Which songs**.

## A library you already have

Echolot can read it and never changes it. A song of your playlists found there is not downloaded.

1. The library has to be a folder inside the music folder. If it is one already, go on with step 2. If it lies
   elsewhere, mount it there read-only, in a `compose.override.yaml` next to `compose.yaml`:

   ```yaml
   services:
     echolot:
       volumes:
         - /srv/other/library:/music/library:ro
     navidrome:
       volumes:
         - /srv/other/library:/music/library:ro
   ```

   Then run `docker compose up -d`.
2. Echolot finds it by itself and offers it in the Library. Click **Play it here**. Or enter the folder, `library`
   here, under **Server settings → Your music folder**. A dot (`.`) takes the whole music directory, all but Echolot's
   own folders.
3. Choose what happens to a song found there:
   - **Play from there:** its playlists play your file, and its heart goes to it. For a lossy one, Echolot still
     looks for a FLAC and keeps that in its own folder.
   - **Copy in:** Echolot copies it into `tracks/` and keeps it like a download, with its names, tags, covers,
     lyrics and FLAC upgrades. Your file stays as it is. While Navidrome reads both folders, such a song shows
     twice.

Echolot reads the files by their tags right away and then every hour. They are matched as strictly as its own: by
artist, title, version and length, or by ISRC. Songs on none of your playlists show in the Library too, for everyone.

**Library → Your music folder** shows what each file is. Where a file is nearly a song you miss, Echolot asks instead
of guessing. You can also say yourself which song a file is. The page lists what was left out, like formats the player
cannot play, folders Echolot may not open or files without readable audio.

## Navidrome

Navidrome has two parts: its accounts are the logins for Echolot, and it plays the library in any Subsonic app.
Echolot's own player reads the files itself. In a Subsonic app, enter Navidrome's address and your login.

### With a Navidrome you already run

Set `NAVIDROME_URL` in `.env` to its address, like `http://192.168.1.10:4533`. `localhost` would be Echolot's own
container. Turn off the bundled one in a `compose.override.yaml` next to `compose.yaml`:

```yaml
services:
  navidrome:
    profiles: [disabled]
```

**Folder.** Give Echolot its own folder inside Navidrome's music folder, for example `MUSIC=/srv/music/echolot` when
Navidrome reads `/srv/music`. Echolot puts a `.ndignore` into its `inbox/`, so Navidrome skips the downloads.
With Navidrome 0.58 or later you can add that folder as a second library instead. Songs you already have in your
own library will show up twice.

**Playlists.** Navidrome has to import them (`ND_AUTOIMPORTPLAYLISTS`, on by default). It imports them all as its
first admin's, and Echolot then hands each one to its user. Echolot never touches playlists it didn't write.

**Hearts and plays.** Navidrome has to let Echolot act as each user. Set `ND_EXTAUTH_USERHEADER=X-Echolot-User` and
`ND_EXTAUTH_TRUSTEDSOURCES` to Echolot's address as Navidrome sees it, with `/32` behind it, and nothing else. Never
trust the address of a reverse proxy or a Docker gateway there, because other people's requests come from it too. Put
both on a Docker network of their own with Echolot at a fixed address, as the bundled `compose.yaml` does.

### With other tools

| | |
|---|---|
| ListenBrainz, Last.fm | Navidrome sends each user's plays, once they connect their account there. |
| [Lidarr](https://lidarr.audio) | Give Lidarr its own root folder and let Navidrome read both. A song you have in both shows twice. |
| Jellyfin, Plex | They can read the same folder. Jellyfin shows the playlists to everyone, Plex shows none. Neither gets the hearts. |
| Picard, beets, Mp3tag | Use them on your other music. Echolot names, tags and replaces the files in its folder itself, and finds each song by its file name. A file renamed or moved there counts as missing and is downloaded again, and tags edited there don't last. To fix a song, use the Review page or upload a better file. |

## Soulseek

Echolot makes an account at its first start. To use your own, enter it under **Server settings → Soulseek**. An
account is online only once, so no other client may use it. "Logs in with the next search" is normal there.

Soulseek shows your IP address to other users. The bundled client, Sockseek, shares nothing, so some peers turn it
down. Soulseek's server bans a client for 30 minutes when it searches too often. Echolot keeps to 34 searches every
220 seconds, so a long playlist takes a while.

### Through a VPN

In `.env`, uncomment `COMPOSE_FILE` and the VPN lines, fill them in and run `docker compose up -d`.
[gluetun](https://github.com/qdm12/gluetun) (`vpn.yaml`) then carries the Soulseek traffic. YouTube and SoundCloud
stay on your own connection, as they don't like VPNs. With a provider that forwards a port, peers behind a firewall can
send to you too.

The [gluetun wiki](https://github.com/qdm12/gluetun-wiki) has the settings per provider. Some need more than `.env`
offers, such as `OPENVPN_USER` or `WIREGUARD_ADDRESSES`. Set those in `compose.override.yaml` under gluetun's
`environment:`, and [add that file](#your-own-changes) to `COMPOSE_FILE`.

### With slskd

[slskd](https://github.com/slskd/slskd) is a full Soulseek client. It shares, so fewer peers turn you down. Under
**Server settings → Soulseek**, open **Soulseek client**, choose slskd and enter its address, its web login or an API
key, and its downloads folder as Echolot sees it. That folder has to be on Echolot's music volume
(`MUSIC/inbox/slskd` is a good place), and slskd has to run as your `PUID:PGID`, or Echolot can't move the files it
downloads. Share some music in slskd: Echolot's `tracks/`, read-only, does the job. The bundled client is then unused.

## Access from outside

At home, the addresses with their ports are enough. From outside, use a VPN into your home network, or a reverse proxy
with HTTPS. Don't forward the plain http ports, as logins would travel unencrypted.

Echolot needs a name of its own, like `echolot.example.com`. A path like `example.com/echolot` doesn't work. Subsonic
apps talk to Navidrome, so give port 4533 a name too.

Caddy sends the right headers by itself:

```
echolot.example.com {
    reverse_proxy 192.168.1.10:8490
}
```

nginx needs them written out, and room for uploads:

```nginx
location / {
    proxy_pass http://192.168.1.10:8490;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 0;
}
```

Then set `FORWARDED_ALLOW_IPS` in `.env` to the proxy's address and run `docker compose up -d`, so Echolot believes
these headers. It is the address Echolot sees: open a page through the proxy, and `docker compose logs echolot` shows
it at the start of the last lines. A proxy on the same host shows up as a Docker gateway, like `172.18.0.1`. With it
set:

- the Spotify login comes back by itself. Add the https address the Sync page now shows to your app's Redirect URIs.
- the login cookie is sent over HTTPS only.
- failed logins count for the visitor's address, not for the proxy's.

Away from home, Echolot streams Opus at 160 kbps, less on a slow line. At home it plays the files as they are.

## Users

Everyone logs in with their Navidrome account. Create accounts in Navidrome. A user appears on the **Users** page after
their first login and connects their own accounts under **Sync**. Songs are kept once for everyone, playlists belong to
their user.

Navidrome admins are admins here too, and may make others admins. Everyone else sees their own playlists and songs. On
the **Users** page they can get more rights: decide on their downloads, upload files, run jobs. Without a Navidrome admin at
hand, this makes a user who logged in before an admin of Echolot:

```sh
docker compose exec echolot echolot user admin <name>
```

## On your phone

Echolot can sit on your home screen like an app. Open it in the phone's browser and choose **Add to Home Screen** in
Safari's share menu, or **Install app** in Chrome's menu. Chrome offers that over https only, see
[Access from outside](#access-from-outside). For music without a connection, take a Subsonic app: it plays the same
library through Navidrome.

In a playlist, swipe a song to the left to play it next, or to the right to add it to the queue.

## Notifications

Echolot can tell you when something needs you: a job that failed three times in a row, a Soulseek or other login that
has been out for an hour, or less than 20 GB of free space. Each is told once.

Set it under **Server settings → Notifications**. [ntfy](https://ntfy.sh) takes a topic's address, like
`https://ntfy.sh/a-name-nobody-guesses`, and a token if the topic needs one. A webhook gets JSON with `title` and
`message`, and the same words as `content` and `text` for Discord and Slack. Echolot sends a test before it saves.

## Genres and BPM

Optional and off by default. An extra container hears each file with audio models and Echolot stores what it
heard: the genre, the tempo, and how the song feels second by second, which the player's visualizer draws from. It runs
on 64-bit Intel and AMD machines only. The visualizer works without it too, by listening while the song plays.

1. Set `COMPOSE_FILE=compose.yaml:sense.yaml` in `.env`.
2. Run `mkdir -p data/sense`, then `docker compose up -d`. The first start builds the container.
3. Switch it on under **Server settings → Genres and BPM**, and save. Then click
   **Accept and download**.

- **Standard** gives each song the style the model hears most, one of the 400 that Discogs names.
- **Full** runs Echolot's pipeline on top. It needs its model file `genres.npz` in Echolot's data folder.
- **BPM** counts each song's tempo.

The models are [Essentia's](https://essentia.upf.edu/models.html), from the Music Technology Group in Barcelona.
Their weights are CC BY-NC-SA 4.0, so they are not in the image: the container downloads them, about 370 MB,
once you accept that license. A file takes about 20 s of one CPU core and 250 MB of memory while it is heard. The
models' own 350 MB are file cache that all workers share. Each file is heard once, right after it arrives. Without work
the container takes 15 MB.

## Backup and restore

Back up `.env`, `data/`, your `compose.override.yaml` if you have one, and the music folder. `data/` holds the
database, the key for the stored logins (`data/echolot/secret.key`) and Navidrome's accounts. Whoever has it can use
those logins, so keep the copy safe. Stop everything first for a clean copy:

```sh
docker compose stop
tar czf ~/echolot-backup.tar.gz .env data
docker compose up -d
```

Echolot also copies its own database once a day to `data/echolot/backups/daily-<date>.db` and keeps the last seven.
That helps after a mistake, not after a broken disk. To take one back, [see below](#update-and-go-back): it goes in the
same way as a copy from before an update.

**Restore, or move to another machine:** clone the repository there, unpack the archive in `deploy/`, bring the music
folder with the same owner, and run `docker compose up -d`. Don't let two Echolots run on copies of the same data:
SoundCloud's login works for one of them only.

**Export** under **Server settings → Data and backup** writes all playlists and settings to `echolot.yml`, for a
second install. It holds no passwords or logins, so it is no backup.

## Update and go back

Read the [release notes](https://github.com/Zweisteinium/echolot/releases), then:

```sh
git pull && docker compose up -d
```

When an update changes the database, Echolot first copies it to `data/echolot/backups/` and keeps the last ten.

**To go back**, name the old version in `compose.override.yaml` and run `docker compose up -d`:

```yaml
services:
  echolot:
    image: lordlayer/echolot:0.17.1
```

If `docker compose logs echolot` then says `has database schema …; this Echolot needs …`, the old version needs the
database from before the update. The number at the end of a backup's name is its schema:

```sh
docker compose stop echolot
mv data/echolot/echolot.db data/echolot/echolot.db.new
rm -f data/echolot/echolot.db-wal data/echolot/echolot.db-shm
cp data/echolot/backups/echolot-<time>-v<schema>.db data/echolot/echolot.db
docker compose up -d
```

Echolot then no longer knows what it did since the update. The music files stay. SoundCloud may need a new login.

## When something doesn't work

`docker compose ps` shows what runs, `docker compose logs echolot` what Echolot says. In the app, the icons at the
bottom of the sidebar show each service's state, and the **Jobs** page shows a failed job with its reason.

| What you see | What to do |
|---|---|
| `required variable MUSIC is missing a value` | There is no `.env`, or you are not in `echolot/deploy`. |
| `port is already allocated`, or `Pool overlaps with other one on this address space` | Another program has the port or the network. Set `ECHOLOT_PORT`, `NAVIDROME_PORT` or `HEARTS_NET` in `.env`. |
| Echolot restarts, and its log ends with `Permission denied: '/data/…'` | `data/` belongs to someone else. Run `sudo chown -R <PUID>:<PGID> data`, then `docker compose up -d`. |
| No song arrives, and the log says `folders not created: … Permission denied` | Echolot can't write to the music folder. Run `sudo chown <PUID>:<PGID>` on it, and with `-R` on `inbox/` in it, then `docker compose restart echolot`. |
| "Wrong user name or password." at the first login | The account has to exist in Navidrome first. Open port 4533 and create it. |
| "Navidrome is not reachable: try again in a moment." | `docker compose logs navidrome` says why. With your own Navidrome, check `NAVIDROME_URL`. It can't be `localhost`. |
| Spotify refuses the redirect URI, or `HTTP 403` | The address in your Spotify app has to be exactly the one the Sync page shows. For 403, the owner adds the user's email under User Management, and needs Premium. |
| "Soulseek not reachable" | `docker compose logs sockseek` says why. With the VPN, look at `docker compose logs gluetun` first. |
| Navidrome lacks the playlists or hearts, or the admin has them all | **Server settings → Access** has to say **Works** beside the service account. The playlists come with the next Library upkeep, within 5 minutes. With your own Navidrome, see [Hearts and plays](#with-a-navidrome-you-already-run). |
| Library upkeep fails with `not mounted?` | Echolot saw no files, or less than half of the last scan's, and keeps that scan until they are back. If you removed them on purpose: `docker compose exec echolot echolot library rescan --accept-missing`. |

A song that stays on the **Missing** page is not an error. The page shows what was tried. Echolot keeps searching, and
you can upload a file yourself. Something else? [Open an issue](https://github.com/Zweisteinium/echolot/issues) with
the lines from the log.

## Configuration

Every setting has a default, and nearly all are in the web app under **Server settings**. `.env` only has the basics:

| Variable | Default | |
|---|---|---|
| `MUSIC` | required | your music folder |
| `PUID`, `PGID` | `1000` | the user and group the containers run as |
| `TZ` | `UTC` | your time zone, for the job times |
| `ECHOLOT_PORT`, `NAVIDROME_PORT` | `8490`, `4533` | the ports on the host |
| `NAVIDROME_URL` | the bundled one | your own Navidrome |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | the reverse proxy whose `X-Forwarded-*` headers count: addresses or networks, with commas between them |
| `HEARTS_NET` | `10.253.53` | the network of Echolot and the bundled Navidrome (`.0/29`), if that one is taken |
| `COMPOSE_FILE` | `compose.yaml` | the compose files in use, with `:` between them |
| `VPN_*`, `WIREGUARD_PRIVATE_KEY`, `SERVER_COUNTRIES` | | only with `vpn.yaml`, see the [gluetun wiki](https://github.com/qdm12/gluetun-wiki) |
| `SENSE_WORKERS` | `2` | only with `sense.yaml`: how many files it hears at once |

### Your own changes

Put changes to the containers into a `compose.override.yaml` next to `compose.yaml`. Compose reads it by itself, and
`git pull` leaves it alone. Once `COMPOSE_FILE` is set in `.env`, Compose reads only the files named there, so add it:
`COMPOSE_FILE=compose.yaml:vpn.yaml:sense.yaml:compose.override.yaml`.

### What the Echolot container reads

`compose.yaml` sets the first three for you. Set others in `compose.override.yaml`, under the `echolot` service's
`environment:`.

| Variable | Default | |
|---|---|---|
| `ECHOLOT_LIBRARY_DIR` | `/music/tracks` | the library. It must end in `tracks`, with `inbox/` and `playlists/` next to it. |
| `ECHOLOT_DAEMON_DIR` | `/daemon` | where Echolot writes the Soulseek client's login |
| `ECHOLOT_NAVIDROME_URL` | `http://navidrome:4533` | Navidrome's address, unless Server settings has another |
| `ECHOLOT_DATA_DIR` | `/data` | the database and Echolot's own files |
| `ECHOLOT_SECRET_KEY`, `ECHOLOT_SECRET_KEY_FILE` | | the key for stored passwords and tokens. Without one, Echolot creates `secret.key` in its data folder, so a backup of `data/` holds both. Set it before the first start: a new key can't read what the old one stored. |
| `ECHOLOT_WORKER` | `on` | `on`: the web server starts the jobs in a process of their own and starts it again if it stops. `off`: no jobs, for a test copy, or run them apart with `echolot worker`. |
| `ECHOLOT_LOSSPRINT` | `on` | `on`: lossprint and the spectrum check decide together on every FLAC. `off`: the spectrum check alone. |
| `ECHOLOT_HOST`, `ECHOLOT_PORT` | `0.0.0.0`, `8490` | where it listens inside the container. `ECHOLOT_PORT` in `.env` is the host's port. |

## Jobs

Some jobs run on a schedule. **Server settings** has it, and warns when one runs so often that a service may block
Echolot, or so seldom that songs wait. The others start by themselves when there is something for them to do. A service
nobody has a playlist on is not asked. The **Jobs** page starts, stops and pauses them all.

| Job | When | What it does |
|---|---|---|
| Spotify playlists | every 5 min | reads the playlists that changed |
| New SoundCloud songs | every 5 min | reads the playlists that changed and downloads new songs |
| Deezer playlists | every 15 min | reads the playlists that changed |
| YouTube playlists | every 30 min | reads each playlist in full |
| Followed artists | every 3 h | looks for new releases of the artists you follow |
| New songs search | after Spotify, YouTube and Deezer playlists, and followed artists | the library first, then Soulseek |
| YouTube & SoundCloud search | after New songs search and Missing songs | the songs Soulseek lacks |
| Missing songs | 20:00, weekends also 15:00 | Soulseek again for songs found nowhere |
| FLAC upgrade | 14:00 and 20:30 | FLAC-only searches for lossy songs |
| Availability check | 05:30 | whether your songs still play on Spotify and SoundCloud |
| Library upkeep | every 5 min | rescans the files, applies review decisions, writes the Navidrome playlists |
| Your music folder | every hour | reads the music you already have, once its folder is set |
| Bandcamp offers | after New SoundCloud songs | new songs' Bandcamp prices and free downloads |
| Lyrics | after Library upkeep | lyrics from LRCLIB for the files that have none |
| Covers | after Library upkeep | the covers that did not come with their songs |
| File tags | after Library upkeep | gives the files the File tags setting |
| Even volume | after Library upkeep | measures how loud the files are, for the player |
| Genres and BPM | after Library upkeep | hears the files not heard yet, once it is switched on |
| Artist pictures | after Library upkeep | pictures of the artists nobody follows |
| FLAC upgrade for all songs, Covers for all files, Lossy check | by hand | |

A new file gets its lyrics, cover, tags and genre as it arrives. The jobs after Library upkeep do the files that missed
one, and those from before.

## API and metrics

Scripts use an API token from **Your account**: `Authorization: Bearer <token>`. It may do what its user may, and these
need an admin's. `/api/docs` describes the API.

| Endpoint | Returns |
|---|---|
| `GET /metrics` | the library, songs and playlists for Prometheus, with a token or without one if Server settings allows it |
| `GET /api/stats`, `/api/stats/history?metric=…` | the latest hourly numbers, and one of them over time |
| `GET /api/stats/downloads?days=30` | filed and rejected per day, source and format |
| `GET /api/jobs`, `POST /jobs/<name>/run` | the jobs, and starting one |
| `GET /api/config`, `PUT /api/config` | everything as `echolot.yml` |
