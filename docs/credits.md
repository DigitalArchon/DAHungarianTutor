<!-- SPDX-FileCopyrightText: 2026 Digital Archon -->
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Credits, and the licences of the data DAHungarianTutor ships

DAHungarianTutor is free software under the GNU General Public License, version 3
or later: [LICENSE](../LICENSE) is its licence. Some of the data it ships (the
deck's meanings and example sentences, the recordings, the pictures, the word
tables) comes from others, who are credited here, and keeps its own licence. The
table says which file is under which. Paths under `resources/` are in
`src/dateacher/resources/`.

| Files | Licence | Where it comes from |
|---|---|---|
| The code: `src/`, `tools/`, `tests/`, `packaging/` (but `packaging/appimage/licenses/`) | GPL-3.0-or-later | Written for DAHungarianTutor |
| Written for DAHungarianTutor with the code: `resources/syllabus.yaml`, `first_steps.tsv`, `word_levels.tsv`, `addons.json`, `addon_fixes.jsonl`, `phrasebook_fixes.jsonl`, `style.qss`, `dateacher.svg`, `grammar_course.yaml`, `scripted.yaml`; `packaging/dateacher.svg`, `dateacher.desktop`, `tests/data/tone.mp3`, `docs/` and the Markdown files | GPL-3.0-or-later | Written for DAHungarianTutor (some with AI models, as each file's header or the manual says) |
| `docs/screenshots/`, `docs/social-preview.png` | GPL-3.0-or-later, but the deck's pictures in them | Pictures of DAHungarianTutor's own windows. The drawings of the deck's words that show in them (the cup of coffee) are Noto Emoji's, under the Apache License 2.0, as in `resources/deck_pictures/` below |
| `resources/alphabet.tsv`, `resources/alphabet_audio/*.wav` | GPL-3.0-or-later | Original pronunciation guides. Letter names and the examples Aquincum, Wéber and Ady use the Hungarian eSpeak NG voice. The other examples use the credited deck recordings below. |
| `resources/word_ranks.tsv`, `resources/word_forms.tsv` | CC BY-SA 4.0 | wordfreq's Hungarian data by Robyn Speer (CC BY-SA 4.0, with subtitles from OpenSubtitles) and Tatoeba's sentences (CC BY 2.0 FR); credits in each file's header |
| `resources/deck.jsonl`, with `resources/deck_credits.txt` | CC BY-SA 4.0 | Meanings from Wiktionary's contributors (through kaikki.org, CC BY-SA 4.0); examples written for DAHungarianTutor and examples by Tatoeba contributors. The Tatoeba pairs come via ManyThings.org under CC BY 2.0 FR, with sentence IDs, authors and changes in `deck_credits.txt` |
| `resources/deck_audio/*.mp3`, with `resources/deck_audio_credits.txt` | Each its own: CC BY-SA 3.0 (1,247 files), CC BY-SA 4.0 (327), CC0 (136), public domain (25), CC BY-SA 2.5 (7), CC BY 3.0 (7) | Wiktionary's pronunciation recordings on Wikimedia Commons; each file's author, licence and page in `deck_audio_credits.txt`. Re-encoded for DAHungarianTutor (mono MP3, no metadata) |
| `resources/deck_voices/*.mp3`, with `resources/deck_voices_credits.txt` | CC BY-SA 4.0, with the deck | Computer voices made for DAHungarianTutor with Microsoft's MAI-Voice 2.1 (the voices Réka and Levente, through NanoGPT, `tools/build_voices.py`): the deck's words that have no person's recording, and its example sentences. Re-encoded (mono MP3, no metadata) |
| `resources/deck_pictures/*.png`, with its `credits.txt` and `LICENSE` | Apache-2.0 | Drawings from Google's Noto Emoji (release v2.042), unchanged; matched to the deck's words for DAHungarianTutor (`tools/build_pictures.py`) |
| `resources/fsi.jsonl`, `resources/fsi_audio/*.mp3` | Public domain | The FSI *Hungarian Basic Course* (Foreign Service Institute, US government), as cut into items and clips by an AnkiWeb deck; dated items left out, errors in transcriptions and translations corrected, recordings re-encoded |
| `packaging/appimage/licenses/` | Each text its own terms | The licence texts the AppImage carries ([SOURCES](../packaging/appimage/licenses/SOURCES)) |


## The recordings are separate works

The recordings in `resources/deck_audio/` are not part of the program. They ship
beside it as separate files, each under its own licence, which the GPL does not
change: that is an aggregate in the GPL's sense (section 5), and the GPL does not
extend to them, nor do their licences to DAHungarianTutor's code. This matters most for
the 1,247 under CC BY-SA 3.0, which cannot be relicensed under the GPL: keep them as
separate files with their credits, and anything made from one of them is under its
licence.

## In the AppImage

The AppImage carries all of the above, and third-party software (Qt, FFmpeg,
Python and its libraries, Hunspell and the Magyar Ispell dictionary, X11
libraries, the AppImage runtime) under their own licences. Its
`usr/share/licenses/dateacher/` holds DAHungarianTutor's licence, this file (as `CREDITS.md`), and
`THIRD-PARTY-NOTICES.md` with every component's version, licence and source and
the licence texts (from [packaging/appimage/THIRD-PARTY-NOTICES.md](../packaging/appimage/THIRD-PARTY-NOTICES.md)).

## Not shipped

- **Piper and its voices** are downloaded when you say yes, from their own
  publishers, and are not part of DAHungarianTutor (the manual's
  [Speech](manual.md#speech) section has their licences).
- **Add-ons** (decks and courses others publish) are never shipped: you import
  the ones you have. `addons.json` only names them and says where to get them;
  `addon_fixes.jsonl` holds DAHungarianTutor's corrections to their cards, not their
  text.
