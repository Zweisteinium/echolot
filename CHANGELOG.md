# Changelog

What changed in each release, newest first. CI publishes a version's section as its release notes.

## 1.0.0rc1 (2026-12-23)

Echolot plays your library now. The release candidate for 1.0: everything is in, and a last round of testing decides.

### New

- **A player on every page.** Your playlists, artists, albums and songs play in the browser, and the music goes on
  while you browse. With synced lyrics, a queue you can reorder, hearts, keyboard shortcuts and media keys. Away from
  home it streams smaller copies in Opus.
- **A visualizer.** Four looks that hear the beat, the build-up and the drop: Fountain, Fluid, Festival and Lab. Fluid
  is ink in water, with kicks at the floor, the melody in the middle and hi-hats at the top. The festival takes you to
  nine places, from a sunrise in the mountains to the moon and the deck of a spaceship, by day or by night. It has
  three stages: rings of light, a temple and a great owl. Flames, sparks and fireworks come on the beat. The crowd
  dances in time, holds up signs, carries a unicorn now and then and opens a moshpit for a very hard drop. With
  Bluetooth speakers the picture waits for the sound. Drag it with the mouse to look around the festival and zoom with
  the wheel. Places and stages flow into each other.
- **The visualizer listens to the room.** Press the microphone button in the visualizer and it follows what your
  microphone hears. Without a song in the player, V opens it that way. The sound stays on your device, and the browser
  needs an https address for it.
- **An equalizer.** Ten bands, presets and your own, and corrections for 6,000 headphones measured by the AutoEq
  project. It is kept per device. iPhones and iPads do not have it.
- **Home, Library and Search.** Home shows what is new, Library your playlists and every album and song there is,
  whoever added it. The search opens over
  any page, from the bar at the top or with /. It finds every song in the library, and any song on Deezer, Apple Music or
  SoundCloud.
- **Artists.** Follow one and their songs come in by themselves. Every artist has a page with all their releases.
  Songs of others with the same name stay out by themselves, and what is unclear waits under Held back. An artist is no longer a playlist: their page
  leads to all their songs, and Navidrome playlists of artists are removed.
- **Your look.** Each account chooses light or dark pages and one of nine accent colours.
- **Albums.** Your songs as albums. One click gets the songs an album lacks.
- **Your music folder.** Echolot plays the library you already have and counts its songs as yours. It never changes
  those files.
- **Your own playlists.** Put any song on one from its menu, or combine several playlists into one.
- **Setup guide.** It shows after the first login what works and what is still missing.
- **Notifications.** Through ntfy or a webhook, when a job keeps failing, a login ends or the disk fills up.
- **Even volume.** Loud and quiet songs play equally loud.
- **Right click and keys.** A right click on a song, playlist or album opens its menu. Point at a song and press A to
  add it to the queue, N to play it next or P to put it on a playlist. The keyboard button in the sidebar shows all keys
  and turns the letters, or all of them, off.
- **On your phone.** Echolot installs to the home screen like an app. Swipe a song to the left to play it next, or to
  the right to add it to the queue.
- **Genres and BPM.** Optional. An extra container hears each file's genre and tempo from the sound itself.

### Improved

- Pages use the width of a large screen.
- The container for genres and BPM is twice as fast and takes a sixth of the memory, and almost none without work. It
  hears the same as before.
- The festival asks less of the graphics card, and every visualizer finds a smooth size sooner on a slow one.
- The visualizer has a low performance mode with fewer details, for slow devices. It turns on by itself where drawing
  stays slow, and you can turn it off under Visualization.
- Pages load faster and use far less data. Covers come in the size they are shown at, and long lists load the next songs
  before you reach the end.
- The pages stay quick with 100,000 songs. The jobs run in a process of their own, so they no longer slow the pages.
- Review understands names written another way. A setting decides whether other versions are shown or turned down.
- Fewer jobs to think about. Only those that look for something new have a schedule. The rest start by themselves when
  there is something to do, and a service without playlists is left alone.
- Lyrics can be switched off in the server settings, under Files.
- The lossy check no longer repeats what was checked when a file arrived.
- Search takes the link of a Deezer song too.
- Search forgives typos, shows songs from your playlists first and leads to every song it finds.
- A song from Search simply comes into your library. It needs no playlist and no like any more.
- Echolot backs up its database once a day.
- The quick start uses Sockseek 3.1 for Soulseek.

### Fixed

- A song no longer links to the file of another version.
- An answer in Review about one song no longer touches the file of another.
- A song with an unusual sign or a very long name in its title is found again after its download.
- Artists who share a name are told apart by their recordings.
- A damaged download without any sound is no longer filed. The next result is tried.
- A new FLAC with stray bytes after its audio gets them cut off, without touching the sound.
- A job goes on after a restart instead of starting over, and says so when a service failed.
- Error pages look like the rest of Echolot, and a closed player stays closed.
- YouTube logins that would end within hours are refused with the reason.
- A double click plays a song on every page.
- No shortcut fires while the search is open.

### Updating

- Download the new `compose.yaml` with `git pull`. It brings the newer Soulseek client.
- The first start changes the database, after a backup of it. To go back to 0.17.1 you need that backup, as the
  setup guide shows.

## 0.17.1 (2026-12-10)

Lists as a zip, likes that keep to songs, a File tags setting, and a job page that shows what runs.

### New

- **Lists as a zip.** Download on a list's page makes a zip of its songs: Opus 256k by default, or MP3, AAC,
  Vorbis, FLAC, ALAC, WAV or AIFF. Each file keeps its tags, lyrics and cover, and a playlist file keeps the
  list's order. A link shares it without login for the days you set.
- **Likes keep to songs.** YouTube Likes and SoundCloud Likes take the songs and ask about the rest, like memes
  and DJ sets. The rest waits on the list's page to keep or leave out. Any YouTube or SoundCloud list can also
  take songs only, or everything up to a length.
- **File tags.** A setting in Files chooses what players show besides Echolot's names, cover and lyrics: Keep
  all, Clean or Reset. Each file's original tags are kept, so every choice can be undone. A library from
  before stays on Keep all.
- **Record everyone's lists.** In the Everyone view, Record from Spotify offers an admin every user's lists.

### Improved

- A job's state fills the room beside its name. While it runs, the logo's rings echo under a calm sweep.
  Otherwise a line fills toward the next run.
- Pages fit phones, tablets and everything between. Tables follow their panel, and long names wrap instead of
  widening them.
- Settings read in a wider column. Short texts break where a sentence ends, never before a lone word.
- Remixer credits stay only when the song names the remixer. DJ tools' notes in them are cleaned away.
- Connecting another SoundCloud login moves your likes to it, with their hearts and choices.
- Files without lyrics on LRCLIB are asked about again after a month, not on every retag.
- Review states a doubt once.

### Fixed

- Spotify can give an edit and the album version one ISRC. A song could then play another song's file. Such
  links now need the same length, and the songs they hid are searched again.
- The same audio ending early no longer counts as an upgrade of your copy.
- A YouTube instrumental, karaoke or part 2 is no longer filed as the original song.
- Mitschnitt no longer refuses a recording of a list someone else follows as no longer in your lists.
- An upload that is already a library song links to its file, whatever its names. Each file of a batch upload
  keeps its own close match.
- Instrumentals get no lyrics. A song not from Spotify gets its own artist's picture, never a collaborator's.
- A file filed without its cover gets it from the Covers job. Filing no longer writes a file while the Lyrics,
  Covers or File tags job does.
- Unliking a song on Spotify right after a quick read is noticed.

## 0.17.0 (2026-12-03)

YouTube Music and Deezer as sources, every likes list named alike, and a quicker Review.

### New

- **YouTube Music account.** Connect it on the Playlists page with the cookie of a browser login. Your library
  shows as cards, private playlists included, and your Liked Music syncs as YouTube Likes, with hearts in
  Navidrome like your other likes.
- **Deezer.** Connect your public profile by its link and sync its public playlists. Any public Deezer playlist
  also syncs by its link, on Playlists or Search. Deezer takes no new apps, so private playlists stay out.
- **Confirm all.** One button on Review answers every song in Please confirm as a Perfect match. Revert takes
  one back for a few minutes.
- **Hear your copy.** On Review, a FLAC that would replace your copy plays beside it.
- **Close match from the upload dialog.** A file you upload for a missing song can be filed as a close match,
  under the name you give it.

### Improved

- Every likes list is called after its service: Spotify Likes, SoundCloud Likes, YouTube Likes and Deezer
  Likes, each with its service's heart cover.
- Songs from your YouTube lists come from YouTube in half the time, with half the requests to YouTube.
- Each download on Review gets one verdict, from its strongest evidence: the same audio as your copy, then the
  release's preview, then the names. The preview plays beside the downloads, and Details shows every check.
- A genuine FLAC with your lossy copy's audio is filed as the upgrade, whatever its name.
- A recording that sounds like your copy is the song, even when the release's preview differs. A recording of
  a missing song that Spotify plays under its title and length now waits in Review instead of being dropped.
- Fewer repeat downloads of fake FLACs: the same file under another name is recognised by its size.
- Confirmations open in Echolot's own dialog. The Discogs check looks at new or all releases.
- Back links lead to the page you came from. Corners and boxes are calmer, and the sidebar no longer flickers
  between pages. When nothing runs, it says only Jobs idle.
- Buy shows each offer on its own line, with what its download came to.

### Fixed

- YouTube had stopped giving most formats since about 24 November. yt-dlp 2026.11.23 solves its challenges
  again.
- Songs of a YouTube list read while Spotify asked Echolot to wait never got Spotify's names. They are looked
  up again.
- A list unfollowed while a job read it no longer makes the job fail. A Review decision being applied can no
  longer be taken back halfway.
- Reviewers who are not admins can play the release's preview.
- A job waiting for its turn shows when it was due, not tomorrow.
- The playlist files of unfollowed YouTube and Deezer lists are now removed.
- Far fewer log lines while Spotify asks Echolot to wait.

## 0.16.3 (2026-12-01)

Songs from YouTube can be recorded, every song has one panel, and Echolot is faster.

### New

- **Mitschnitt for songs from YouTube.** A YouTube song on your lists is recorded as the track that plays it
  on Spotify, so every list with such songs can be recorded. A recording nothing confirms waits in Review.
- **One panel per song.** The ··· beside a title tells all about a song: how it plays on Spotify, why
  Mitschnitt leaves it out, and what was tried on Soulseek, YouTube and SoundCloud. You can offer it to
  Mitschnitt again or search again from there.
- **Rights for new users.** The Users page sets the rights someone gets at their first login.

### Improved

- The Library page shows its key figures in one band. Beside the graphs, a ring shows the quality of your
  files, your songs, or how close they are to the best there is, with each label on its own line.
- Jobs come in three groups: getting music, Files and Upkeep. The lossy check is part of FLAC upgrade now,
  as Check FLACs.
- Each row on the Missing page has one line of badges. The rest show on hover and in the song panel.
- The Spotify likes playlist is called Spotify Likes, like SoundCloud Likes.
- SoundCloud likes get an orange heart cover instead of your profile picture.
- On the Users page a change saves at once. Each user shows their lists, songs and share of the library.
- An official YouTube video up to a minute shorter than the release counts as the song. Sped-up, slowed and
  nightcore videos count as other versions.
- The upkeep, matching and the first page after a pause are much faster.
- Calmer panels with one padding and slightly rounder corners.

### Fixed

- Why Mitschnitt left a song out showed only on hover. The song panel now says it, for example when Spotify
  plays another release that sounded different.

## 0.16.2 (2026-11-29)

Lyrics as soon as a song arrives, and a calmer layout.

### New

- **Lyrics on arrival.** A new song gets its lyrics as soon as it is in the library. The Lyrics job now runs
  every hour and does the rest.

### Improved

- A playlist deleted or made private on Spotify now says so under Jobs. Echolot keeps its songs and asks
  Spotify again every hour, not every few minutes.
- List pages are a little wider. The file column gives way first, so artists and titles stay on one line
  where they fit.
- How it works stays in place when it opens.
- The link back above a page title is a thin chevron, and easier to tap.
- The Lyrics job looks at 500 files a run instead of 400.

### Fixed

- A stopped run of Covers after the switch no longer counts as done. The next run does the rest.
- The info marks beside songs have one size and one cursor.
- The ··· beside a title no longer wraps onto a line of its own.
- The Missing and Review tables fit narrow screens.

## 0.16.1 (2026-11-27)

Covers as your lists show them, and lyrics for the whole library.

### New

- **Covers as on your lists.** A file gets the cover and album name of the release on your lists, as Spotify
  shows it there. A switch in Server settings brings back the song's original release. A compilation always
  gets the original. Only the files whose cover changes get a new one, by themselves after the update.
- **A list of your songs with lyrics,** opened from the lyrics figure on the Library page.

### Improved

- The Playlists page has no folding cards anymore. One field finds a list or follows one by its link, filters
  show what you follow, and jump marks lead to each service. Accounts open in dialogs.
- The Record dialog opens at once, and a recording starts without loading the page again.
- A song Spotify plays as another release is recorded under that release's names. Another recording is left
  out, and a recording nothing can check waits in Review.
- The Discogs dialog is wider, with one row per field.

### Fixed

- The lyrics job stopped at DJ sets over an hour. It now goes through the whole library.
- A file several songs share no longer takes its names and cover from a song no list has anymore.
- Smaller fixes in dialogs, sidebar links and labels for screen readers.

## 0.16.0 (2026-11-26)

A new look, lyrics in your files, and a setup that is just one compose file.

### New

- **Lyrics.** A new job embeds lyrics from LRCLIB into your files, synced where available. It only takes
  lyrics whose artist, title, version and length match the song.
- **A new interface.** A sidebar instead of tabs, a panel with everything about a song, a Search that finds
  your own songs first, Review by keyboard and Availability as its own page. All texts are shorter and
  plainer.
- **Easier setup.** The quick start is one compose file with a prebuilt Sockseek image. A new install gets a
  Soulseek account of its own, and the first Navidrome admin who logs in can lend Echolot their account with
  one click.

### Improved

- Variants of the same length, like a cappella, stripped or re-recorded versions, are no longer filed as the
  song.
- An upgrade that sounds unlike your copy waits in Review.
- A failed YouTube or SoundCloud search is tried again the next day instead of counting as not found.
- When Spotify asks Echolot to wait, the pages show a wait, not a login error.
- Pages load faster. Long lists and search details load when you open them.

### Fixed

- A scan that sees less than half the library changes nothing, so a disk that isn't mounted can't empty it.
- Lyrics are written so that a crash can't damage the file.
- The database is backed up before every schema change.
- Missing counts match the Missing page.

### Updating

- The Sockseek daemon now comes as an image instead of being built. Download the new `compose.yaml` as the
  README's Updates section shows.

## 0.15.3 (2026-11-25)

### Improved

- Review asks less. A download whose name misses the title is filed when its audio is the release's, and
  deleted when it sounds different. A probable match by the core title is filed without review.
- Spotify's own playlists, like This Is and editorial ones, are read through their public page.
- Spotify is asked once per run, and for liked songs only when you follow them.
- Free downloads behind a gate are judged by their audio, not their names.
- Covers are embedded as uploaded, and larger ones are kept.
- History names the list each song came from.
- Echolot asks Navidrome to scan when a playlist is missing there.

### Fixed

- An unreachable Soulseek daemon is logged in one line instead of a traceback.

## 0.15.2 (2026-11-12)

### New

- **Hypeddit free downloads** from the Buy page. Each gate is tried on its own, so one failure doesn't stop
  the rest.

### Improved

- Files are tagged and get covers as their own release. The song's own cover comes first, and Replace all
  gives every file its cover again.
- New songs are checked for relinked tracks right away.

## 0.15.1 (2026-11-12)

### Improved

- Re-releases under other names are found.
- Songs that played as another song lately can be recorded again.

### Fixed

- A list's own track counts over a wrong preview.
- New-song counts include only what a list sync brought in.

## 0.15.0 (2026-11-10)

### New

- **Unreleased music.** Lists of songs that exist nowhere else, uploaded by hand and checked against the
  library. Songs can be edited, reordered and removed.
- Messages show as toasts.

### Improved

- New songs join a search that is already running.
- The growth graph shows library files beside listed songs.
- The playlist setting is a switch, the quality tiers have clearer names, and a song counts as wiped off the
  internet only on firmer evidence.

## 0.14.2 (2026-11-08)

### New

- **Quality rings** on the Library page, with lossy tiers by format.

### Improved

- WAV, AIFF and ALAC originals become FLAC, verified to hold the very same samples.
- Uploads are matched by title and length, and remember where they came from: a free download, a purchase or
  elsewhere.
- Many small fixes from a code review.

## 0.14.1 (2026-11-08)

### Improved

- Flatter job cards that name the list each step works on.
- The Buy page shows free downloads.
- Pages are compressed, and graph axes are trimmed.

## 0.14.0 (2026-11-05)

### New

- **Discogs.** An optional page lists the releases of your songs that Discogs lacks, with what to submit, the
  way Discogs wants it.
- **Graphs** you can zoom, with the history of the library's quality.
- **Library tabs** and a phone layout.
- **SoundCloud login** renewed every day, with its expiry shown.

### Improved

- Redesigned job cards.
- Soulseek skips peers that keep failing and gives up downloads too slow to finish in time.
- Lists remember when each song came in, and hearts follow the order you liked them in.
- Renamed lists keep their new name, in Navidrome too, and playlist comments are cleaner.
- SoundCloud pages are kept in the source tags.

## 0.13.3 (2026-10-20)

### New

- **Hearts.** Your liked songs get their heart in Navidrome.

### Improved

- Best, the list marks and the Record dialog agree, and recorded fake FLACs are judged like uploads.

### Updating

- Hearts need the new `compose.yaml`. It puts Echolot and Navidrome on a network of their own, with fixed
  addresses.

## 0.13.2 (2026-10-19)

### Improved

- The upload check compares every file with your copy too and shows both results.
- Recording uses the names Spotify plays a relinked song as, and checks another recording against the library
  copy.

## 0.13.1 (2026-10-19)

### Improved

- Songs with other names but the same audio share one file.
- SoundCloud names are kept as written, and premiere prefixes are removed.
- History keeps a removed fake marked as fake and shows a same-audio merge as one entry.

## 0.13.0 (2026-10-18)

### New

- **Bandcamp.** Lossy SoundCloud songs that link to Bandcamp show their price on a new Buy page, and free FLACs
  are fetched by themselves.

### Improved

- slskd rescans its shares even when a scan is pending.

## 0.12.1 (2026-10-18)

### Improved

- Shorter job texts, and no recording banner.
- The Review badge follows the Review page, and Lists has a Best column.

## 0.12.0 (2026-10-16)

### New

- **lossprint** joins the spectrum check as a second test for FLACs made from lossy files. The Lossy check
  job runs it over the whole library.
- Skip on a recording device drops a song from its session.

## 0.11.6 (2026-10-14)

### Improved

- Echolot's own artist check decides on Soulseek results, not Sockseek's exact artist filter.
- Soulseek downloads are checked on Echolot's own copy, and a bad file is skipped for every song.
- "Sounds different" shows its scores, and a recording that sounds different blocks the song.
- A reworked recording panel. Record works on every list a page shows.

### Fixed

- Damaged FLAC downloads are rejected, and the next result is tried.
- A fake FLAC that replaces its copy keeps its mark.

## 0.11.5 (2026-10-13)

### Improved

- Co-artists count in the artist check of downloads.
- Previews with a lead-in the file lacks are found, and a file that sounds different can be imported anyway.
- The upload button sits next to Record.

## 0.11.4 (2026-10-12)

### Fixed

- Recording: a restart or a stop releases the song, a new request replaces the session, and a failed start
  goes last.

## 0.11.3 (2026-10-12)

### Improved

- Your account is one page again, with recorders and API tokens.
- Songs Spotify has nothing better for are no longer offered for recording, and are marked in the lists.

## 0.11.2 (2026-10-12)

### Improved

- A simpler menu. Missing opens from the Library page.

## 0.11.1 (2026-10-12)

### Improved

- A new menu: Library with Missing, Review on its own, Server settings.
- The recording's song time runs by the second, and History names Mitschnitt as the source.

## 0.11.0 (2026-10-12)

### New

- **Recording with [Mitschnitt](https://github.com/Zweisteinium/mitschnitt).** Record songs from Spotify on
  your PC, bit-exact. Pause and Stop act after the current song.

### Improved

- An uploaded file goes to the song its Spotify track or ISRC tag names.
- The growth chart shows gaps as a dotted line.

## 0.10.1 (2026-10-12)

### Improved

- Relinked Spotify songs open as the release that plays, and other releases are found by ISRC.
- The phone header fits in two rows.

## 0.10.0 (2026-10-08)

### New

- **Discover.** Search Deezer, Apple Music and SoundCloud at once, listen, and get a song. In Subsonic
  players, hearts on search results fetch the songs into Echolot · Wished.
- Public playlists no connected user follows are read with Echolot's own Spotify app.
- A SoundCloud song the library already has is linked by its page instead of downloaded again.
- Uploads compare loudness with your copy, and Replace all lets them replace your copies even where they are
  not better.

### Improved

- Spotify: a rate limit is waited out in full, and Echolot asks less.
- Search finds YouTube's artist channels without " - Topic".
- slskd rescans its share when the library changed.
- Songs hearted in a player get covers.

## 0.9.8 (2026-10-07)

### New

- A setting to keep hi-res FLAC as downloaded.
- An upload permission. Admin rights come only from Navidrome admins.

### Improved

- Artists are found by their English name too, and Chinese and Japanese names with or without spaces.
- A recording listed twice is searched and shown once.
- slskd searches one at a time, skips failing peers and gives up stale downloads.
- Real names for artists Spotify leaves blank.

## 0.9.7 (2026-10-06)

### New

- **slskd** as the Soulseek client, if you prefer it to the bundled daemon.
- Images for amd64 and arm64 on Docker Hub, pushed by CI for every release.

### Improved

- A fresh install works without making folders by hand.
- Navidrome's address can be set in `.env`.
- A Spotify 403 is explained where you connect Spotify.

### Fixed

- Taking back a No match in Review.

## 0.9.6 (2026-10-06)

### New

- The library's growth on the Overview.

### Improved

- A manual upgrade is one History entry, and each upload shows its result as soon as it is checked.
- Video titles with other dashes and labels match.

## 0.9.5 (2026-10-06)

### Improved

- Uploads are checked the moment they are added, with one progress bar.
- Close matches are handled in uploads.
- Playlist comments name their source and creator.

## 0.9.4 (2026-10-05)

### New

- **Uploads.** Upload files for missing songs, or better copies of songs you have. They are checked like
  downloads, by their real quality and their waveform.
- A volume control on the Review page.

### Improved

- Shared files are tagged with the earliest release, and relinked songs get their release info.
- Soulseek outages are handled without errors piling up.
- Follow-up jobs wait while the jobs are paused.

## 0.9.3 (2026-10-03)

### Improved

- Runs resume after a restart.

## 0.9.2 (2026-10-03)

### Improved

- Interrupted runs resume where they stopped.

## 0.9.1 (2026-10-03)

### Improved

- A refreshed design.

## 0.9.0 (2026-10-03)

### New

- **YouTube playlists** as a source.

## 0.8.8 (2026-10-03)

### New

- **Availability.** Echolot tracks whether your songs still play on Spotify and SoundCloud.

## 0.8.7 (2026-10-03)

### New

- Each user gets their own playlists in Navidrome.

## 0.8.6 (2026-10-03)

### New

- Views and permissions per user.

## 0.8.5 (2026-10-02)

### New

- Accounts and lists per user.

## 0.8.4 (2026-10-02)

### New

- **Log in with Navidrome.** Navidrome's accounts are Echolot's users.

### Improved

- Better fake FLAC detection.

## 0.8.3 (2026-10-02)

### Improved

- Urgent jobs start right away, and the Jobs page updates more smoothly.

## 0.8.2 (2026-10-02)

### Improved

- Jobs are grouped into tasks with live progress.
- Spotify lists are checked faster, in a queue of their own, with song covers.
- Lossy SoundCloud copies are replaced by matching FLACs.
- Review shows how a download differs.
- Removed playlists are off by default.

## 0.8.0 (2026-10-01)

### Improved

- New songs come first. Upgrades give way to list syncs, and SoundCloud songs get upgraded too.
- The library is checked before a search, which avoids duplicates.
- Tags merge the artists of songs that share a file and recognise YouTube Music links.

### Fixed

- Reversed "Song - Artist" titles from SoundCloud.

## 0.7.1 (2026-10-01)

### Improved

- Review shows one redesigned card per song and retags confirmed files.
- A perfect match replaces the lossy copy.
- Tags are written from the songs.
- The quality chart shows missing songs.

### Fixed

- Close matches for shortened titles, and the detection of a download's source.

## 0.7.0 (2026-09-30)

The first tagged release, built and tested by CI.

### Improved

- The image ships an audio-only ffmpeg and runs YouTube's JavaScript with QuickJS.
- Review names downloads by their tags, shows all artists of a song and knows perfect, close and no match.
- SoundCloud downloads stay linked after renames.
- Spotify links open in the desktop app.
- Pages are faster with caching and lazy loading.
