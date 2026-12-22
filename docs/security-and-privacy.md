<!-- SPDX-FileCopyrightText: 2026 Digital Archon -->
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Security and privacy in DAHungarianTutor

This is how DAHungarianTutor treats your data: what leaves your computer and where it goes,
what stays, how your API keys are kept, what other programs can make it do, and what it
can't protect you from. It describes DAHungarianTutor as of version 1.0.0b10 (December
2026). For how to use each feature, see the [manual](manual.md); the sections named below
are the manual's.

## In short

- **Your word list, progress, answers, corrections and the recordings you make in
  lessons stay on your computer.** What leaves it is only what a feature you set up needs,
  listed below. There
  is no account, no usage statistics, no crash reports and no update check, and the app
  keeps the reporting built into the libraries it uses off (see [No telemetry](#no-telemetry)).
- **With a key, each AI feature sends its provider what that feature needs**: to write an
  exercise, the grammar point and the words you know; to grade, the exercise and your
  answer; to explain, the card. The full list is below.
- **Downloads happen only after a yes, or as part of something you started**: Piper and its
  voices once you agree, each file checked against a checksum written into the app; the
  pictures an imported deck only links to.
- **https, or nothing**, except for addresses on your own computer or network and Tor onion
  services. Certificates are always checked. A request that carries a key never follows a
  redirect.
- **API keys live in your desktop's keyring**, never in a file or a log, and go only to
  the provider they are for.
- **Decks, courses and backups you import are treated as untrusted**: they are read with
  limits, in a separate process, and can't make the app run code or write outside its
  own folders.

## Every service DAHungarianTutor contacts

Each service you reach sees your computer's internet address and when you use it. Beyond
what each section below lists, a request carries nothing about you or your computer: the
app names itself (`DAHungarianTutor`), and that's all. No request names your operating
system, your processor, or the version of Python or of a library the app uses.

### The AI providers whose keys you add

The providers are **Anthropic** (`https://api.anthropic.com`), **NanoGPT**
(`https://nano-gpt.com/api/v1`) and **OpenRouter** (`https://openrouter.ai/api/v1`). Their
addresses are written into the app: there is no setting to change them, and
`ANTHROPIC_BASE_URL`, `ANTHROPIC_CUSTOM_HEADERS` and the like in your environment are
ignored. A provider is never contacted until you add its key on the welcome
page or in Settings › AI, and then only
for the roles that use it (see the manual's
[AI keys, models and what they cost](manual.md#ai-keys-models-and-what-they-cost)).

A role still on its default model, whose provider has no key, uses the same model through a
provider that has one: with only a NanoGPT key, Claude writes the exercises through
NanoGPT. What that role sends then goes to NanoGPT.

What each role sends, with your key:

| Role | When | What it sends |
|---|---|---|
| Writes exercises | in the background, while exercises are wanted | the grammar point (its rule, examples and pitfalls) and the kind of exercise; up to 300 of the words you know, with their English; which grammar you have learned and which not yet; your last three wrong answers on that point, if any (never a dictation); up to 12 sentences already written for that point, so it writes something new |
| Double-checks them | in the background, for each new exercise | the grammar point and the exercise: its Hungarian and English, the answers it accepts, its hint and explanation |
| Grades free answers | when you submit a free-text answer that matches nothing stored | the task (which carries the card's Hungarian or English), the answers stored for it, and what you typed. Answers you typed in a dictation (type what you hear) are never sent. **Grader checks** in Settings can limit this to translations |
| Explains cards | when you choose **Explain** or **I don't know**, the first time for that card (its explanation is kept) | the card: what it asked, its answers, its Hungarian and English, the word's dictionary form, and the notes already shown to you. Not your answer |
| Explains cards (**Ask**) | when you send a question | the card as above, what you typed and how it was marked, the explanation on screen, and the questions and replies so far (20 messages at most) |
| Plays conversations | each turn of a conversation that isn't the scripted one | the situation (or the one you described), up to 250 of your words (known and being learned), which grammar you have learned and which not yet, the last 40 lines of the conversation, and what you typed or said |
| Hears you in them | when you speak in a conversation | your recording, and for Hungarian speech up to the last 800 characters of the Hungarian said so far (it helps with names); a question to the teacher in English is sent without them |

In **Verb endings**, **New sentence with AI** calls the exercise writer with
the grammar and familiar words described above, the target verb and form, one
sentence to avoid repeating and up to three verbs with the kinds of mistakes
you made on that pattern. When available, the second model checks the sentence
and answers with the person, time and verb meaning shown on screen.
The tutor marks the answer locally. **Ask a question** sends the exercise, your answer
and question, the feedback and your recent accuracy on that pattern to the
explainer. The trainer keeps progress in your profile and discards generated
sentences and chats when you leave them.

A few more requests go out only when you ask:

- **Test** beside a key in Settings asks its model for `{"ok": true}`; for Azure, it asks
  for Azure's list of voices.
- `dahungariantutor ai-test` asks each role's model "Hungarian for 'house'?", and sends the
  transcriber half a second of silence.
- `dahungariantutor bake-off` asks the models you name to write and grade exercises, as the
  roles above do.

Nothing else of yours goes to a provider: not your name, your files, or your progress
beyond what the table says. The tray menu and Settings say when grammar is waiting for a
key, and the buttons that make a paid call say so.

Anthropic's library would add headers of its own to each request, naming its version,
the version of Python, the operating system and the type of processor. The app takes them
off before a request goes, and names itself in place of the library. The library would
also record each call for a tracing setup (OpenTelemetry) and pass the trace on with the
request: the app turns both off, whatever your environment says, so nothing is recorded or
passed on.

### Speech from a provider, if you choose it

Piper runs on your computer and sends nothing. The default, Automatic, uses Piper without
a NanoGPT key and NanoGPT's voices with one. When Piper reads the sentences, another
speaker can be one of NanoGPT's voices, but only after you agree in the lesson (or choose
**Make one of NanoGPT's voices without asking** in Settings › Audio › Another speaker).
Settings › Audio › Speech chooses the engine:

- **NanoGPT** (`https://nano-gpt.com/api/v1/audio/speech`), with your NanoGPT key: the text
  to be spoken and the voice's name.
- **Azure** (`https://<region>.tts.speech.microsoft.com`), with your Azure Speech key: the
  text to be spoken and the voice's name.

The text is Hungarian from your lessons: words, sentences, exercise sentences and a
conversation's lines. Speech is made ahead of time for the words due within a day, the
next new words and new exercises, so with one of these engines that text goes to the
provider in the background, before you see the lesson. Each sentence is sent once: what
comes back is kept on your computer and played from there.

**Verb endings** requests speech when you use **Play** or practise listening.
A provider voice receives the verb form and the voice name. The trainer keeps up
to 64 recent pronunciations in memory. It may request a form again after that or
when you restart the app.

### Downloads

- **Piper and its voices** download only when you choose **Download Piper**
  on the welcome page or **Download Piper and the voices** in Settings › Audio.
  Piper comes from its GitHub release
  (`https://github.com/rhasspy/piper/releases/download/2023.11.14-2/…`), each voice from
  Hugging Face (`https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/hu/hu_HU/…`).
  Both sites hand the file over from their own storage servers. Every file has its SHA-256
  checksum written into the app: one that doesn't match is thrown away, never used. A
  download is written beside its place and moved there only once it checks out, so a
  cancelled or broken one leaves nothing behind. A file larger than 256 MB is refused.
  Windows uses the pinned ZIP and Linux uses the pinned tar archive. Each is
  unpacked in a temporary folder before the engine is moved into place.
- **Pictures that an imported deck only links to.** A deck may give a picture as a web
  address instead of a file. These are fetched after the import, and while you study, when
  a card whose picture hasn't been fetched yet comes up. **Allow web pictures during
  imports and lessons** in the import window (or `--no-pictures` on the command line)
  turns this off. Because the address comes from the deck, and so from anyone:
  - only `https://` addresses are fetched;
  - only from the public internet: an address on this computer or its network (your
    router, a printer) is refused. A name is looked up first, and the app connects only
    to the public address it found, so a name can't lead there either. Every redirect is
    checked the same way;
  - nothing is sent but the request for the picture: no key, no cookie;
  - only a picture (JPEG, PNG, GIF or WebP, told by its first bytes, up to 5 MB, within 10
    seconds) is kept. Anything else is thrown away;
  - a server that doesn't answer a dozen times in a row is left alone until the next
    import.

### Anki, through AnkiConnect

Only when you import from a running Anki, test the connection, or use **Send to Anki**. The
address is AnkiConnect's, `http://127.0.0.1:8765` on your own computer, unless you change
it in the import window. An import reads your notes, cards, review history and media from
Anki. **Send to Anki** sends the words you chose (Hungarian and English) to the deck named
in Settings › Learning. No key is involved.

### Links you click

The add-ons list (Settings › Add-ons) links to where each add-on can be had (Catch
Budapest, AnkiWeb, MagyarOK's publisher). A link opens in your browser only when you click
it, and your browser starts with your own environment, not the one the app sets for itself
(see [No telemetry](#no-telemetry)).

### What DAHungarianTutor never contacts

No analytics, telemetry or crash reporting of the app's own, no update checks, accounts
or advertising. The Hungarian dictionary, the deck, the FSI course and its recordings come
inside the AppImage or Windows installer and need no network. Without an AI key, a speech
provider or an import, the app reaches the network only for the Piper download you agreed
to.

## No telemetry

DAHungarianTutor contains no telemetry, analytics or crash reporting of its own, and it
doesn't check for updates; it has never sent any telemetry. Some of the libraries it uses
have reporting built in, which stays off unless something outside the app switches it on,
and the app never does. It closes the known ways to, removes identifying headers from its requests, refuses to start when known telemetry
code was loaded into it first, and its build checks that no known reporting package ships:

- **The switches it knows are turned off first.** As it starts, before anything else, the
  app takes out of its environment the settings known to switch telemetry on in a library it
  uses or a program it runs: OpenTelemetry's `OTEL_…`, Sentry's `SENTRY_…`, Logfire's,
  Datadog's and New Relic's, and the tracing switches of Anthropic's library. It also takes
  out `SSLKEYLOGFILE`, which would write the keys of its encrypted connections to a file.
  It then sets the off switches those libraries and programs honour (`OTEL_SDK_DISABLED=true`,
  `DO_NOT_TRACK=1` and others). Piper, the processes that import and back up, and its other
  helpers start with that environment.
- **Tracing is switched off.** OpenTelemetry, which Anthropic's library brings along, has
  its tracing, metrics and logs set to its do-nothing versions, and Anthropic's library is
  told not to trace its calls.
- **It refuses to start with known telemetry code in it.** Something on a computer can add
  code to every Python program: a `sitecustomize` module, a `.pth` file or `PYTHONPATH`. If
  telemetry code the app knows of (OpenTelemetry's SDK and exporters, Sentry once set up,
  Datadog's, New Relic's, Logfire and the like) was loaded before the app's own code ran, the
  app doesn't start, and it says what it found. A crash reporter that a Linux distribution
  installs into Python (Ubuntu's apport) is replaced by Python's own.
- **No known reporting package ships.** The AppImage's build stops if one is installed in
  it, and a test holds every locked dependency to the same list.
- **Requests carry no identifying headers:** the app's name and nothing more, as described
  above.
- **What it opens for you is yours.** A link opened from the app starts your browser with
  your own environment, not the app's: settings you made for your own tools stay as they
  are.

**To check it yourself**, run `DAHungarianTutor.AppImage --check-telemetry` (from the
source, `dahungariantutor --check-telemetry`; on Windows, see the manual's
[Command line](manual.md#command-line)). It reports what it can see in a running copy of the
app: any switch for telemetry still set, any known telemetry code loaded, and whether
OpenTelemetry is set to do nothing. It exits with status 1 if it finds something. It can't
prove that nothing else on your computer reports.

## Network rules

- **https, or nothing.** Every address must be `https://`, except on your own computer or
  network, and Tor onion services: `localhost` and names ending `.localhost` or `.local`;
  `127.x` and `::1`; `10.x`, `172.16`–`31.x` and `192.168.x`; link-local addresses
  (`169.254.x`, `fe80::…`); IPv6 unique local addresses (`fc00::/7`); and names ending
  `.onion`. A plain `http://` address anywhere else is refused with a message saying so,
  before anything is sent. It is never used, and never rewritten to https for you.
- **An address is judged as written**, whole, and never looked up to see where it points:
  `http://127.0.0.1%2e.example.com/` is a name under example.com, not this computer, and
  `http://192.168.1.50./` (with a dot after it) is a name your resolver asks for, not that
  address. An address with a space, a backslash or a control character in it is refused.
- **Certificates are always checked.** On Windows, the app uses the system trust
  store to verify downloads such as Piper and its voices.
- **Redirects.** A request that carries a key (the AI providers, NanoGPT's and Azure's
  speech) follows no redirect at all: it would send the key along to wherever it points.
  The error names the server that answered with one. Any other request (Piper's download,
  AnkiConnect) follows a redirect only to an address the rule above allows. A picture
  follows one only to https on the public internet.
- **Proxies.** DAHungarianTutor has no proxy setting of its own. Requests beyond your own
  network go through the proxy your environment names (`HTTPS_PROXY`), if any, except for
  the hosts `NO_PROXY` names. AnkiConnect on your own computer or network is reached
  directly.
- **Every request has a time limit**, and every answer a size limit: an AI reply 32 MB, an
  error's text 64 KB, a transcription 1 MB, a spoken sentence 20 MB, a Piper file 256 MB,
  a picture 5 MB, an answer from AnkiConnect 96 MB. An answer that is cut off, isn't JSON,
  or is larger is an error, never taken for an empty reply.

## API keys

- **They live in your desktop's keyring** (Windows Credential Manager on Windows,
  GNOME Keyring, KWallet or another Secret Service backend on Linux). Each provider has
  its own entry under the service `DATeacher`.
  `provider:anthropic`, `provider:nanogpt`, `provider:openrouter` and `provider:azure`.
  They are never written to `config.toml`, the word list, a backup or a log. The key fields
  in Settings show dots, not the key.
- **A key goes only to its own provider**, in that provider's own header, over https. The
  NanoGPT key goes to NanoGPT (for the AI, the transcriber and NanoGPT's speech), the Azure
  key to Azure's speech service in the region you set. An error from a provider is shown
  with the key blanked out, should it be quoted.
- **A key is read when it is first needed**, and kept in memory until the app quits, so the
  keyring isn't asked at every step. Every keyring call has a three-second limit: a
  keyring that doesn't answer counts as having no key for now, and nothing is sent.
- **A locked keyring is asked to unlock only for something you did**: saving or testing a
  key, an answer to grade, **Explain**, **Ask**, a conversation. Exercises written in the
  background and speech made ahead of time never raise the keyring's password prompt; they
  wait until the keyring is open.
- **Without a keyring**, a key can't be saved: Settings says why, and nothing is written
  anywhere else. Everything that needs no AI still works.
- **From the environment.** A key in `DATEACHER_ANTHROPIC_API_KEY`,
  `DATEACHER_NANOGPT_API_KEY`, `DATEACHER_OPENROUTER_API_KEY` or `DATEACHER_AZURE_API_KEY`
  is used instead of the keyring's. It is as private as the environment you start the app
  from.
- **A key with a space, a line break or another character no key has** (picked up when it
  was copied) is refused, with a message that doesn't quote it.

## What is stored on this computer

**Windows 11.** The app uses `%LOCALAPPDATA%\DAHungarianTutor\data\dateacher`
for your profile and `%LOCALAPPDATA%\DAHungarianTutor\config\dateacher` for
settings. Restored profiles include their own settings under the data folder's
`profiles` directory. The installer writes to
`%LOCALAPPDATA%\Programs\DAHungarianTutor` and adds a Start menu shortcut.
**Start at login** adds an entry under your account's
`Software\Microsoft\Windows\CurrentVersion\Run` registry key.
The global shortcut lasts only while the app runs.

**Linux.** The table shows the default Linux locations.

| What | Where |
|---|---|
| Settings (no keys), and your own syllabus if you made one | `~/.config/dateacher/config.toml`, `syllabus.yaml` |
| Your word list: words, progress, review history with the answers you typed, Known marks, corrections, flags, the AI's exercises and explanations, imported decks' text, course texts | `~/.local/share/dateacher/dateacher.db` (with its `-wal` and `-shm` files) |
| Recordings and pictures from your decks and courses, and every sentence spoken by a computer voice | `~/.local/share/dateacher/media/` |
| Copies of the word list from before each import or deck removal (the last three) | `~/.local/share/dateacher/backups/` |
| A word list from before version 1.0.0b1, put aside when that version started afresh (kept until you delete it) | `~/.local/share/dateacher/backups/before-separate-decks/` |
| Your word list from before the retired add-ons (MagyarOK's A1+ & A2+ deck, the verbs PDF) were taken out (kept until you delete it) | `~/.local/share/dateacher/backups/before-retired-add-ons/` |
| The calls and tokens used per AI model (no text) | `~/.local/share/dateacher/ai-usage.json` |
| Piper's voices | `~/.local/share/dateacher/piper/voices/` |
| Piper itself | `~/.local/share/dateacher/piper/piper/` |
| On KDE, the small KWin script that places the lesson window | `~/.local/share/dateacher/kwin/` |
| Small drawings the windows use (icons and marks) | `~/.local/share/dateacher/marks/` |
| API keys | your desktop's keyring, service `DATeacher` |
| The app's desktop entry and icon, so the desktop knows it | `~/.local/share/applications/org.digitalarchon.DATeacher.desktop`, `~/.local/share/icons/hicolor/scalable/apps/dateacher.svg` |
| **Start at login**, when ticked | `~/.config/autostart/org.digitalarchon.DATeacher.desktop` |
| The **Lesson now** shortcut on Cinnamon | Cinnamon's own keyboard settings |
| The single-instance socket and its lock | `$XDG_RUNTIME_DIR` (else the data folder, else `/tmp/dateacher-runtime-<your user id>`) |
| A home folder of its own for the window that asks whether to wait or quit (see [Limits](#limits)) | `$XDG_RUNTIME_DIR/dahungariantutor-ask` (without a runtime folder, a temporary folder removed when the app ends) |

After a backup is restored, the word list, media, voices and settings of the profile in use
live together under `~/.local/share/dateacher/profiles/` (see the manual's
[Back up, or move to another computer](manual.md#back-up-or-move-to-another-computer)).
The folders use `XDG_CONFIG_HOME` and `XDG_DATA_HOME` when you set them.

**Kept in memory only**, and gone when the app quits: the keys read from the keyring, your
recordings in a conversation (**▶ Me** plays them from memory), the conversation itself
(only the new words you choose to add are kept), and an **Ask** chat.

**Who can read them.** On Windows, files inherit access permissions from the
folder where you save them. Choose a private folder for exports and backups,
especially on shared drives. Windows manages its own crash reporting settings.

On Linux, every folder the app makes is readable by you alone, and so are the
word list and its companion files, the copies in `backups/`, spoken sentences, media,
settings, a profile backup and a corrections export, and what you export to share (the
flagged items for a Hungarian speaker to mark, a bake-off's sheets): you decide who else
gets those. Files are
written whole or not at all: to a temporary file beside them, flushed to the
disk, then moved into place, so a crash leaves the old file or the new one, never half of
one. A crash writes no core file, and isn't handed to the system's crash collector
(systemd-coredump, Apport) either: the app turns both off as it starts.

**Logs.** DAHungarianTutor writes no log file of its own. Its messages go to standard
error, which your desktop may keep in its session log. They never hold a key; they may name
a word, a picture's address or a file.

**A profile backup is not encrypted.** It holds everything in the word list and media
above, your settings and the AI usage counts, but no keys. Keep it as you would keep the
folders themselves.

## The app's own protections

### Other programs

Another program can't make DAHungarianTutor do more than show a lesson or show your words:

- **The single-instance socket on Linux** (how a second start, the **Lesson now** shortcut or
  `--lesson-now` reaches the running app) is open to your own user only, in a folder that
  is yours and no one else can write to. It takes one message: "lesson-now" shows a lesson;
  anything else opens the word list (or the app's window, on a desktop without a tray).
- **On Windows**, a second start contacts the app through a local named pipe with
  access limited to your user. The pipe accepts the same two requests. The instance
  lock lives in your profile folder.
- **The Linux D-Bus service** (`org.digitalarchon.DATeacher`, on your session bus) answers two
  calls: a ping, and KWin's report of whether the active window is fullscreen, which is
  taken only from KWin itself. Every other call is refused. Replies to the shortcut portal
  are taken only from the desktop's own portal.

When deciding whether to show a lesson on Linux, the tutor can ask running
media players on your session bus whether they're playing and whether
they're fullscreen. It requests no titles or media addresses and sends no
playback commands.

Programs running as you can still read your files and an unlocked keyring, as with any
app (see [Limits](#limits)).

### Decks, courses and backups you import

Everything imported is read as data from someone you may not know:

- **Nothing in it runs.** Anki packages are opened read-only, with SQLite's trust in the
  file's own schema turned off. A course's EPUB and PDF are read for their text only. Card
  text is shown as text everywhere: HTML in a card can't load anything, size the window or
  add a control.
- **Nothing is written outside the app's folders.** A deck's media are stored under a name
  made from their contents (and only sounds and pictures are kept), never under a name
  taken from the file. Files found in a folder are opened without following links, and a
  file that changes during the scan is left for the next one.
- **Limits.** One media file may be 64 MB, and may not grow more than a hundredfold when
  unpacked; a collection may unpack to 4 GB; notes, cards and reviews have fixed maxima; a
  course's archive may list 20,000 files, nest three deep and unpack to 8 GB in all, each
  member counted as it streams rather than by what its header claims; a PDF may have 2,000
  pages; an add-ons folder is searched three levels deep, 500 files at most, and links in
  it aren't followed.
- **A separate process.** Every import, and every backup and restore, runs in a process of
  its own, never in the windows'. **Cancel** stops it within a few seconds. A deck is saved
  in one transaction, so a deck whose import was cancelled leaves nothing of itself behind.
  Before each import, and before a deck you imported is removed, the word list is checked
  and copied aside.
- **Backups.** A backup is restored only if every file in it is on the list a backup may
  hold, every file's checksum matches its manifest, its word list has exactly the app's own
  layout, and every media reference stays inside the media folder. Piper voices in a backup
  must match the same checksums as a download. It is unpacked to a staging folder and put
  in place only once all of it has passed.

### What the AI sends back

A model's reply is data, never instructions to the app:

- It must be JSON of the expected shape, or it is refused.
- An exercise is checked before you see it: by the Hungarian dictionary, for words you
  don't know yet, for its form, and by a second model from another maker when your keys
  reach one.
- What a reply says is shown as text, never as markup.
- An answer the grader says should count next time is kept only if it was right, and, for
  Hungarian, only if the dictionary knows it. New words from a conversation that the
  dictionary doesn't know are offered unticked.
- In the grader's request, your answer is quoted as a string and the model is told that
  everything in it is your answer, even if it reads like an instruction.

### Never waiting for good

Downloads, AI calls, the keyring, the desktop's D-Bus services, imports and Piper all run
apart from the windows, each with a time limit. **Cancel** gives control back within a few
seconds, and quitting never waits for any of them.

### The AppImage

The AppImage is built reproducibly: the same commit gives the same bytes, whoever builds it.
Every build tool and every dependency is pinned to an exact version and checked against its
SHA-256 checksum, and Python packages are installed by hash or not at all. You can check a
release yourself by building its tag and comparing the checksum with the one published
beside the AppImage ([building.md](building.md)).

## Limits

DAHungarianTutor can't protect against:

- **The providers you choose.** An AI provider, and NanoGPT's or Azure's speech service,
  reads everything it is sent, in the clear, and keeps it under its own terms. NanoGPT and
  OpenRouter pass requests on to the company that runs each model, whose terms apply too.
  Don't type anything into an answer, a question or a conversation that you wouldn't want
  them to read.
- **The keyring.** Keys are as safe as your keyring. Once it is unlocked, other programs
  running as you can usually read it; on a desktop with no keyring, keys can't be saved.
- **Your own computer.** Someone with your account can read your word list, your backups
  and an unlocked keyring.
- **Your own network.** AnkiConnect is plain http. On your computer that stays on your
  computer; at an address elsewhere on your network, what it carries crosses the network
  unencrypted, and a `.local` name is only as trustworthy as your network's name lookups.
- **A proxy in your environment.** Requests beyond your own network go through it when one
  is set: its operator sees which services you reach and when (the content is https).
- **Pictures from a deck.** Fetching a deck's picture tells that picture's server your
  address, and when the card came up. Turn web pictures off if that matters to you.
- **What a download is.** Piper's checksums prove the files are the ones pinned when this
  version was made, not what Piper or its voices do. Piper runs as a separate program with
  your rights.
- **A profile on a network share that stops answering.** The word list is read and written
  on the thread that runs the windows. On a local disk that takes milliseconds; if your
  home folder is on a share whose server has gone, the windows and the tray menu stop
  answering. After 10 seconds a window of its own asks whether to wait or quit, and goes
  away by itself if the share answers again. If the share isn't answering when the app
  starts, it says so and doesn't start. On some shares (NFS mounted "hard") the system
  doesn't let a program end until the share answers, even when killed: Quit then takes
  effect once it does. The manual's [Known limitations](manual.md#known-limitations) say
  more.

## Reporting a vulnerability

Please report it privately as described in [SECURITY.md](../SECURITY.md), not in a public
issue. SECURITY.md also lists what counts as one.
