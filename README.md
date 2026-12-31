<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/banner-dark.svg">
    <img src="docs/banner-light.svg" alt="Echolot: your eternal music archive, in the best quality there is" width="100%">
  </picture>
</p>

<p align="center">
  Echolot gets the songs of your playlists, checks every file<br>
  and plays them from your own server.
</p>

<p align="center">
  <a href="https://zweisteinium.github.io/echolot/demo/index.html?tour=1"><img src="docs/readme/button-live-demo.svg" alt="Live demo" height="40"></a>&nbsp;
  <a href="https://zweisteinium.github.io/echolot/demo/index.html?looks"><img src="docs/readme/button-visualizer.svg" alt="Visualizer" height="40"></a>&nbsp;
  <a href="https://zweisteinium.github.io/echolot/"><img src="docs/readme/button-website.svg" alt="Website" height="40"></a>&nbsp;
  <a href="#get-started"><img src="docs/readme/button-get-started.svg" alt="Get started" height="40"></a>
</p>

<p align="center">
  <a href="https://zweisteinium.github.io/echolot/demo/index.html?tour=1"><picture>
    <source media="(prefers-color-scheme: dark)" srcset="site/img/playing-dark.webp">
    <img src="site/img/playing-light.webp" alt="Echolot's Home with a song playing: your playlists, what came in lately and the player at the bottom" width="100%">
  </picture></a>
</p>

<table>
  <tr>
    <td width="33%" align="center" valign="top"><br><img src="docs/readme/sync.svg" alt="" width="44" height="44"><br><br><b>Playlist sync</b><br>Spotify, SoundCloud, YouTube Music and Deezer, likes included. New songs come in on their own.<br><br></td>
    <td width="33%" align="center" valign="top"><br><img src="docs/readme/checks.svg" alt="" width="44" height="44"><br><br><b>Integrity checks</b><br>Name, version, length and sound have to match. Damaged files and fake FLACs are found.<br><br></td>
    <td width="33%" align="center" valign="top"><br><img src="docs/readme/upgrades.svg" alt="" width="44" height="44"><br><br><b>FLAC upgrades</b><br>Lossy songs are searched again until a genuine FLAC of the same recording turns up.<br><br></td>
  </tr>
  <tr>
    <td align="center" valign="top"><br><img src="docs/readme/free.svg" alt="" width="44" height="44"><br><br><b>Automatic free downloads</b><br>What artists give away on Bandcamp, Hypeddit and Dropbox, fetched for you.<br><br></td>
    <td align="center" valign="top"><br><img src="docs/readme/player.svg" alt="" width="44" height="44"><br><br><b>Player and visualizer</b><br>Your library in the browser, with synced lyrics, an equalizer and a festival on screen.<br><br></td>
    <td align="center" valign="top"><br><img src="docs/readme/navidrome.svg" alt="" width="44" height="44"><br><br><b>Made with Navidrome</b><br>Same accounts, playlists and hearts. Any Subsonic app plays your library.<br><br></td>
  </tr>
</table>

## The visualizer

It hears the beat, the build-up and the drop, and moves with the song. Pick from four looks: Festival, Fountain, Fluid
and Lab. With the microphone on, it follows the room instead: a record player, a band or a party. On a slow device it
draws less by itself.

<p align="center">
  <a href="https://zweisteinium.github.io/echolot/demo/index.html?looks"><img src="site/img/festival.webp" alt="The Festival look: a stage with lasers and a dancing crowd" width="100%"></a><br>
  <sub><b>Festival.</b> Stages, fireworks and a crowd that dances in time. Look around with the mouse. It has flashing lights.</sub>
</p>

<p align="center">
  <a href="https://zweisteinium.github.io/echolot/demo/index.html?looks"><img src="site/img/fountain.webp" alt="The Fountain look: a glowing mandala over rising waves of light" width="100%"></a><br>
  <sub><b>Fountain.</b> A mandala that blooms over rising waves.</sub>
</p>

## Strict by design

A wrong song is worse than a missing one. Most downloaders take the first file that looks right, and that can be a
cover, a remix, a live take or an MP3 dressed up as FLAC. Echolot is picky instead:

- **It listens.** Each download is compared with the release's own preview, not only by its name.
- **It asks.** When Echolot is unsure, the file waits in Review with the reason and a player. You decide with one click.
- **It keeps looking.** A song found nowhere is tried again, and a lossy one is replaced once something better turns up.
- **It remembers.** Songs that disappear from Spotify or SoundCloud stay in your library.

The website shows [how Echolot compares](https://zweisteinium.github.io/echolot/#compare) with Aurral, SoulSync, Lidarr
and others.

## Get started

You need Docker with Compose and room for your music: 10,000 songs in FLAC take about 300 GB. For Spotify playlists, one
person needs Premium.

```sh
git clone --depth 1 https://github.com/Zweisteinium/echolot.git
cd echolot/deploy
cp .env.example .env
nano .env    # MUSIC: your music folder, it has to exist. PUID, PGID: its owner (id -u, id -g)
mkdir -p data/echolot data/sockseek data/navidrome
docker compose up -d
```

1. Open Navidrome at `http://<host>:4533` and create the first account.
2. Log in to Echolot at `http://<host>:8490` with it. The setup guide there takes you through the rest.
3. On the **Sync** page, connect your accounts or paste a public playlist's link. Then lean back.

> [!NOTE]
> Soulseek shows your IP address to other users. To hide it, set up
> [a VPN for Soulseek](docs/setup.md#through-a-vpn) before the first start.

The **[setup guide](docs/setup.md)** has the details, from [your own Navidrome](docs/setup.md#with-a-navidrome-you-already-run)
and [access from outside](docs/setup.md#access-from-outside) to [backups](docs/setup.md#backup-and-restore) and
[when something doesn't work](docs/setup.md#when-something-doesnt-work).

## More features

**Getting music**

- **Sources:** Soulseek first, in FLAC where possible, then YouTube and SoundCloud. You can also upload files, or record
  songs from Spotify with [Mitschnitt](https://github.com/Zweisteinium/mitschnitt).
- **Likes:** Echolot takes the songs from your YouTube and SoundCloud likes, and asks about memes and long sets.
- **Artists:** follow one and their songs come in by themselves. Their page lists every release.
- **Albums:** one click gets the songs an album lacks.
- **Search:** find any song on Deezer, Apple Music or SoundCloud and download it.
- **Buy:** the Bandcamp price of songs you only have lossy, next to the artists' free downloads.

**Your library**

- **Your music folder:** the library you already have plays beside Echolot's, and its files are never changed.
- **Playlists:** make your own, or combine several into one. Leave out any song you don't want.
- **Tags:** clean names, covers and lyrics from [LRCLIB](https://lrclib.net). A file's original tags stay saved.
- **Unreleased music:** a friend's songs or an edit deleted everywhere else, with the audio untouched.
- **Genre and tempo:** optional, heard from the sound itself.
- **History and Quality:** every file that came in or was turned down, with the reason, and how your library grows.

**Listening and sharing**

- **Sound:** even volume, a ten-band equalizer and corrections for 6,000 headphones from
  [AutoEq](https://github.com/jaakkopasanen/AutoEq).
- **On the go:** Echolot installs to your phone's home screen and streams smaller Opus copies away from home.
- **Downloads:** a playlist as a zip in the format you pick, shared by a link that works without a login.
- **Users:** everyone has their own playlists, hearts and look.
- **Notifications:** through ntfy or a webhook, when a login ends, a job keeps failing or the disk fills up.

## How it works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/how-it-works-dark.svg">
    <img src="docs/how-it-works-light.svg" alt="Echolot reads your playlists on Spotify, SoundCloud, YouTube and Deezer, gets the songs from Soulseek (through Sockseek or slskd) or from YouTube and SoundCloud, files them into your music folder, plays them in the browser, and Navidrome streams them to Feishin, Symfonium or any Subsonic app" width="100%">
  </picture>
</p>

1. **Read.** Echolot notices new songs within minutes on Spotify and SoundCloud, and within half an hour on YouTube
   and Deezer. It keeps each song once: one you already have under another name is linked, not downloaded again.
2. **Search.** Results on Soulseek are judged by name and length before anything is downloaded. What Soulseek lacks is
   searched on YouTube, the official audio first, and then on SoundCloud. SoundCloud songs come straight from there.
3. **Check.** Each download is identified by name and by sound: its fingerprint is held against the release's preview.
   A spectrum check and
   [lossprint](https://github.com/maxdjohnson/lossprint) find FLACs made from lossy files. Those count as lossy.
4. **File.** The song goes into `tracks/<Artist>/`, with clean tags, its cover and lyrics.
5. **Upgrade.** Lossy songs are searched again, often at first and less with time. A new copy replaces the old one only
   if it is the same recording.
6. **Play.** Echolot plays the files in the browser. Each playlist also becomes an `.m3u` that Navidrome imports for
   its user.

[When is a file the song?](docs/matching.md) has the exact rules, and [Development](docs/development.md) shows how to
run and change Echolot.

## Good to know

- **It only reads your accounts.** Playlists and likes on Spotify, SoundCloud, YouTube and Deezer are never changed.
- **It doesn't recommend music.** Your streaming service finds new songs, Echolot keeps them.
- **It needs its own folder.** Echolot names and tags the files in there itself. A file you rename or move counts as
  missing. How it fits with Lidarr, Jellyfin, Picard and others is in the
  [setup guide](docs/setup.md#with-other-tools).
- **It is in daily use** on a library of over 15,000 songs. Echolot backs up its database before an update changes it.

## Roadmap

- **Now:** the last tests before 1.0, and quick upkeep jobs for libraries of 100,000 songs.
- **Next:** Tidal, public Apple Music playlists, and recording more SoundCloud songs with Mitschnitt.
- **Later:** faster YouTube searches, Plex and Jellyfin, and a Subsonic server of its own that recommends music.

Later comes sooner if someone [asks nicely](https://github.com/Zweisteinium/echolot/issues).

## Thanks

**[Navidrome](https://www.navidrome.org)** comes first. Echolot is built around it: it uses Navidrome's accounts, hands
it every playlist and heart, and leaves it to bring your music to every Subsonic app. It does that really well.

**[Sockseek](https://github.com/fiso64/sockseek)** by fiso64 searches and downloads on Soulseek.
**[lossprint](https://github.com/maxdjohnson/lossprint)** is the best tool I have found to tell a real FLAC from one
made of an MP3. The demo plays [ten songs](https://zweisteinium.github.io/echolot/demo/credits.html) whose artists let
everyone use them.

Claude writes much of Echolot's code. Its author designs it, reviews every change and tests the checks against real
recordings.

## Fair use

Echolot doesn't break copy protection. What you get through the sources you connect is your responsibility. Use it for
music you are entitled to, and stick to the terms of those services and the law where you live.

Licensed under the [GNU AGPL v3 or later](LICENSE).
