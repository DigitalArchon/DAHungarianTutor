<!-- SPDX-FileCopyrightText: 2026 Digital Archon -->
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DAHungarianTutor

**Learn Hungarian a few seconds at a time, all day.** DAHungarianTutor sits in
your system tray and gives you a short lesson a few times an hour: a new word, a
word to remember, a sentence to hear, a grammar question. You type the answer,
it's marked at once, and spaced repetition decides what comes back and when. Ten
lessons a day add up to thousands of answers a year, with no sitting down to
study.

![A grammar lesson about the ending -ban/-ben open on the desktop, with a pop-up lesson in front of it: coffee, answered kávé and marked Correct, with a picture of a cup of coffee](docs/screenshots/hero.png)

## What it does

- **Lessons that come to you.** A small window pops up in a corner of your
  screen at random gaps through the day. It waits while you're away or something
  is fullscreen (a film, a game) and comes once you're back, and stays out of the
  way while you study in another of its windows.
- **Its own deck, ready to go.** Over 4,100 words in the order a learner needs
  them, after the first steps (greetings, please and thank you, ordering a
  coffee), each with a clear meaning, its endings, notes and real example
  sentences; 1,750 of them recorded by native speakers, the rest and every
  example sentence spoken by natural computer voices, and 562 with a picture.
  The FSI course's words and sentences come with their recordings too.
- **Grammar in plain words.** 14 short grammar lessons explain the endings,
  verbs and word order with examples, with questions as you go. Grammar
  questions then come in your lessons, built from words you already know, and
  a wrong ending is told what it means.
- **[Verb endings](docs/manual.md#verb-endings).** Work through 17 stages, pick a
  verb or spend five minutes on endings you find difficult. Try *látok egy buszt*
  (I see a bus) alongside *látom a buszt* (I see the bus).
- **Hear it, say it, type it.** Listening lessons, native recordings, clear
  computer voices for the rest (NanoGPT's, with a NanoGPT key; or Piper, free
  and offline, downloaded if you say yes), a microphone to compare yourself, every accented letter on Alt, and an alphabet
  trainer for all 44 letters.
- **Conversation practice.** A scripted café scene works offline. With an AI
  key, a character plays a situation with you at your level (a restaurant, a
  hotel, the doctor) while a teacher corrects you in English.
- **AI if you want it.** With a key for Anthropic, NanoGPT or OpenRouter, AI
  writes extra grammar exercises on the points you've met in the lessons (each
  checked by a dictionary, and by a second model from another maker when your
  keys reach one: with only an Anthropic key there is no second check), grades
  free answers, and explains any card.
  Without a key, everything else works, offline.
- **Your Anki decks and courses.** Import Anki decks (with your progress) and
  the courses you own. Imports add missing words, recordings and pictures.
  A word you already have keeps one card and its progress. The built-in
  wording takes priority. You can apply optional fixes to supported add-ons
  and remove imported decks at any time.
- **Private.** Your words and progress stay on your computer. No account, no
  usage statistics, no update checks; keys stay in your desktop's keyring. If
  you add an AI key, each AI feature sends that provider what it needs: to
  write exercises, your level and the words you know; to grade, the exercise and
  your answer. [Security and privacy](docs/security-and-privacy.md)
  lists every request and what it carries.

## Get it

On the [first start](docs/manual.md#the-first-start), the welcome page
lets you add an AI key, download the offline Hungarian voice and import
add-ons. You can start a lesson there or leave any of the setup for later.

**Windows 11 (x64 preview)** — Download
`DAHungarianTutor-<version>-win-x64-Setup.exe`. The installer isn't signed, so
Windows doesn't know who published it and warns you before it runs: right-click
the file, choose **Properties**, tick **Unblock** and choose **OK**, or, when
Windows says *Windows protected your PC*, choose **More info** and then
**Run anyway**. Run the installer and choose **Install**. It includes Python,
Qt, the dictionary and the lessons. Open **DAHungarianTutor** from Start and
look beside the clock, including under the arrow for hidden icons. See the
[Windows instructions](docs/manual.md#windows-11-x64-preview) for checking the
file, updating and moving your progress.

### Linux

DAHungarianTutor runs on 64-bit Linux (Ubuntu 22.04, Debian 12, Fedora 35 or
newer), best on a desktop with a system tray. It comes as one AppImage file
that holds everything it needs: there's nothing else to install.

1. Download `DAHungarianTutor-<version>-x86_64.AppImage` (and, to check it, its
   `.sha256`) from the
   [releases](https://github.com/DigitalArchon/DAHungarianTutor/releases).
2. Make it executable, if your desktop hasn't already. In your file manager,
   right-click the file, choose **Properties**, and turn on running it as a
   program:
   - **GNOME** (Files): *Executable as Program*;
   - **KDE Plasma** (Dolphin): *Permissions* tab, *Is executable*;
   - **Cinnamon** (Nemo), **MATE** (Caja): *Permissions* tab, *Allow executing
     file as program*;
   - **Xfce** (Thunar): *Permissions* tab, *Allow this file to run as a program*.
3. Double-click it (if your file manager asks, choose *Run*). After the
   welcome page, the tutor stays in the tray and lessons come automatically.

In a terminal, the same is:

```sh
sha256sum -c DAHungarianTutor-<version>-x86_64.AppImage.sha256   # must say OK
chmod +x DAHungarianTutor-<version>-x86_64.AppImage
./DAHungarianTutor-<version>-x86_64.AppImage
```

**Settings › Lesson window › Start at login** starts it with your desktop. The
[manual](docs/manual.md#installing) says more: checking the download, updating,
removing it, and what to do if it doesn't start.

## Build it yourself

The AppImage is built reproducibly: the same commit gives the same bytes, so you
can check a release by building its tag. You need x86_64 Linux with git, bash,
curl, sha256sum, file and objdump; every download is pinned to a checksum.

```sh
git clone https://github.com/DigitalArchon/DAHungarianTutor.git
cd DAHungarianTutor
git checkout v<version>
packaging/appimage/build.sh        # writes dist/DAHungarianTutor-<version>-x86_64.AppImage and its .sha256
```

Compare your `.sha256` with the release's. To run it from the source with
[uv](https://docs.astral.sh/uv/) and Python 3.12 instead (`uv sync`, then
`uv run dahungariantutor`), and for the tests, see
[docs/building.md](docs/building.md).

## Learn more

The **[manual](docs/manual.md)** is the full guide: the lessons and their keys,
the grammar lessons, the alphabet, conversation practice, your word list,
add-ons and imports, speech, settings, AI keys and costs, what leaves your
computer, and backing up.

*Status: public beta.* It works and is well tested, but its Hungarian hasn't
yet been checked by a native speaker: corrections are welcome. What changed in
each version is in the [changelog](CHANGELOG.md).

## Licence

DAHungarianTutor is free software under the GNU General Public License, version
3 or later ([LICENSE](LICENSE)). The deck's meanings, sentences, recordings and
pictures come from Wiktionary's and Tatoeba's contributors, Wikimedia Commons and
Google's Noto Emoji, under their own licences, and its computer voices were made
with Microsoft's MAI-Voice 2.1:
[docs/credits.md](docs/credits.md) credits them.

Bugs and wrong answers go to the
[issues](https://github.com/DigitalArchon/DAHungarianTutor/issues); security
problems, privately, as [SECURITY.md](SECURITY.md) says.
