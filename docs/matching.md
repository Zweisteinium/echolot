# When is a file the song?

Echolot would rather leave a song missing than keep a wrong recording. These are the rules a download has to pass. The
[README](../README.md#how-it-works) has the short version.

## The same song

- **Artist:** any of the song's artists, ignoring case, accents and punctuation.
- **Title:** the same once the noise is gone, like "(Original Mix)", "(feat. X)", "[HAK003]", "- 2011 Remaster" or
  "(Official Video)".
- **Length:** within 10 s, or 4 % for songs over about four minutes. A cut from a DJ mix is the song at any length.

Version words (remix, edit, extended, VIP, live, a cappella, Pt. 2) and other featured artists keep songs apart.

## Before a download

A result is skipped when it

- names another version or lacks the one asked for,
- has another song's length,
- was marked wrong before, or
- doesn't name the artist as a name of its own ("HK", not "HK Gruber").

## After a download

- **An exact match** is filed.
- **A likely match** has the same title without its additions, and a length within 3 s, or 6 s from YouTube
  and SoundCloud. It is filed too and listed on the Review page to confirm, unless all it adds is noise.
- **A near miss** waits for review. The rest is rejected.

## The sound

The download's fingerprint is compared with the release's preview:

| In common | Verdict |
|---|---|
| 0.8 or more | It is the recording. |
| Up to 0.7 | It is another recording. Even an exact name goes to review. |

A file tagged with the song's ISRC counts as the recording. The thresholds come from measurements on real recordings.

## The quality

- WAV, AIFF and ALAC become FLAC with the very same samples.
- FLAC above 48 kHz becomes 44.1 or 48 kHz at 24 bit, unless the server settings keep hi-res.
- A spectrum check and [lossprint](https://github.com/maxdjohnson/lossprint) find FLACs made from lossy files. They
  count as lossy, and the search goes on.
- Damaged files are rejected.

## Upgrades

Lossy songs are searched again for FLAC, the longest waiting first. A new copy replaces the old one only if it is the
same recording. A file from the artist's own free download or shop stays, even as an MP3.
