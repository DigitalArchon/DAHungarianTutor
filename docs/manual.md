<!-- SPDX-FileCopyrightText: 2026 Digital Archon -->
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DAHungarianTutor manual

DAHungarianTutor sits in your system tray and gives you a short Hungarian lesson
a few times an hour: a word to learn, a word to remember, a sentence to hear, a
grammar question. You type the answer, it's marked at once, and spaced
repetition (FSRS) decides what comes back and when. This manual covers
everything it does. For a quick look, see the [README](../README.md).

- [Installing](#installing)
- [The first start](#the-first-start)
- [Lessons](#lessons)
- [The order new words come in](#the-order-new-words-come-in)
- [The tray menu](#the-tray-menu)
- [When lessons come, and when they wait](#when-lessons-come-and-when-they-wait)
- [Grammar lessons](#grammar-lessons)
- [Grammar exercises](#grammar-exercises)
- [Verb endings](#verb-endings)
- [Alphabet practice](#alphabet-practice)
- [Conversation practice](#conversation-practice)
- [Your words](#your-words)
- [Stats](#stats)
- [Add-ons, your own decks and courses](#add-ons-your-own-decks-and-courses)
- [Flagged items](#flagged-items)
- [Speech](#speech)
- [Settings](#settings)
- [AI keys, models and what they cost](#ai-keys-models-and-what-they-cost)
- [What leaves your computer](#what-leaves-your-computer)
- [Back up, or move to another computer](#back-up-or-move-to-another-computer)
- [Files and folders](#files-and-folders)
- [Command line](#command-line)
- [Known limitations](#known-limitations)
- [Licences and credits](#licences-and-credits)

DAHungarianTutor is a **public beta**: it works and is tested, but its
Hungarian hasn't yet been checked by a native speaker. Corrections are welcome
(see [Reporting problems](#reporting-problems)).

## Installing

### Windows 11 (x64 preview)

The installer isn't signed and won't be: signing needs a certificate bought
every year, which a free project doesn't have. So Windows doesn't know who
published it, and warns you at two or three points. The steps below say what
to choose at each. Check the file's SHA-256 (step 2) to know it is the one
published.

1. Download `DAHungarianTutor-<version>-win-x64-Setup.exe` and its `.sha256`
   file from the [releases](https://github.com/DigitalArchon/DAHungarianTutor/releases).
   It runs on Intel and AMD PCs (x64). If your browser says the file *isn't
   commonly downloaded*, keep it: in Microsoft Edge, open the **…** menu beside
   the download, choose **Keep**, then **Show more** and **Keep anyway**.
2. Check the download. In PowerShell, in your Downloads folder,
   `Get-FileHash .\DAHungarianTutor-<version>-win-x64-Setup.exe` prints a
   SHA-256: it must be the same as the one in the `.sha256` file. Use the
   version you downloaded in place of `<version>`.
3. Unblock the file. Windows marks every file downloaded from the internet,
   and warns before it runs a program with that mark from a publisher it
   doesn't recognise. To take the mark off, right-click the file in File Explorer, choose **Properties**,
   and on the **General** tab, beside *This file came from another computer and
   might be blocked to help protect this computer*, tick **Unblock**. Choose
   **OK**. In PowerShell, the same is
   `Unblock-File .\DAHungarianTutor-<version>-win-x64-Setup.exe`.

   If you skip this step, running the installer shows *Windows protected your
   PC* (Microsoft Defender SmartScreen) with only **Don't run**. Choose
   **More info**: it shows *Unknown publisher* and a **Run anyway** button.
   Choose **Run anyway**.
4. Run the installer and choose **Install**. It installs for your account
   (Windows doesn't ask for an administrator) and adds **DAHungarianTutor** to
   Start. Python, Qt, the dictionary and the lessons come with it. The files it
   installs don't carry the mark, so nothing else needs unblocking.
5. Choose **Open DAHungarianTutor**. Look for its icon beside the clock or under
   the arrow for hidden icons. The first start can take several minutes while
   it adds the lessons and recordings. Right-click the icon for the menu.
   **Ctrl+Alt+H** brings up a lesson.

**If Windows blocks it with no Run anyway** and names Smart App Control, Smart
App Control is on (Windows Security › App & browser control). It blocks
unsigned programs and has no exception for
one, so the preview can't be installed while it is on. It is off on most PCs.
Turning it off changes what runs on your whole PC, so that is your decision:
Windows Security explains what it does. On a computer your work or school
manages, its administrators decide what may run.

**Updating.** Choose **Quit** in the tray menu, run the new installer and open
the new version. **Start at login** follows the version you open. Your lessons
and settings are separate from the program. To move them between computers,
use [Profile backup](#back-up-or-move-to-another-computer).

**Removing the preview.** Turn off **Start at login** in Settings › Lesson
window, then choose **Quit**. In File Explorer, open
`%LOCALAPPDATA%\Programs\DAHungarianTutor` and delete the version folders
you no longer need. After removing the last version, delete the DAHungarianTutor
shortcut from `shell:Programs`. This keeps your progress and settings. See
[Files and folders](#files-and-folders) for where they live.

### Linux

You need:

- a 64-bit PC (x86_64) running Linux with glibc 2.34 or newer (Ubuntu 22.04,
  Debian 12, Fedora 35 or anything newer);
- ideally, a desktop with a system tray. KDE Plasma, Cinnamon, Xfce and most
  others have one; GNOME needs the AppIndicator extension (Ubuntu's GNOME has
  it). Without a tray, a small DAHungarianTutor window carries the same menu
  instead (closing it quits).

Nothing else: Python, Qt and everything the app uses are inside the AppImage.

1. Download `DAHungarianTutor-<version>-x86_64.AppImage` and its `.sha256` file
   from the [releases](https://github.com/DigitalArchon/DAHungarianTutor/releases).
   Keep the AppImage wherever you like, for example in `~/Applications`; it
   runs from there.
2. Check the download (you can skip this, but it tells you the file arrived
   whole and is the one published). In a terminal, in the folder that holds
   both files, `sha256sum -c DAHungarianTutor-<version>-x86_64.AppImage.sha256`
   must say `OK`. The AppImage is built reproducibly, so you can also build the
   same commit yourself and get the same bytes ([docs/building.md](building.md)).
3. Make it executable. Downloaded files usually aren't allowed to run as
   programs until you say so, once. In your file manager, right-click the
   AppImage, choose **Properties**, and turn on running it as a program:

   | Desktop | Where |
   |---|---|
   | GNOME (Files) | *Executable as Program* (on older versions: *Permissions* tab, *Allow executing file as program*) |
   | KDE Plasma (Dolphin) | *Permissions* tab, *Is executable* |
   | Cinnamon (Nemo), MATE (Caja) | *Permissions* tab, *Allow executing file as program* |
   | Xfce (Thunar) | *Permissions* tab, *Allow this file to run as a program* |

   If your desktop already made it executable, there's nothing to do. In a
   terminal, the same is `chmod +x DAHungarianTutor-<version>-x86_64.AppImage`.
4. Start it: double-click it (if your file manager asks whether to run or open
   the file, choose *Run*), or run `./DAHungarianTutor-<version>-x86_64.AppImage`
   in a terminal. On the first start, the welcome page opens while the tutor
   prepares your cards.

An AppImage manager such as Gear Lever or AppImageLauncher can also add it to
your applications menu; it isn't needed.

**If it doesn't start** when you double-click it, run it in a terminal to see
why. An AppImage mounts itself with FUSE: if the message says FUSE is missing,
install your distribution's `fuse3` package (or `fuse`), or run it unpacked
with `--appimage-extract-and-run`.

**To update,** download the new AppImage, make it executable in the same way,
quit the old one (tray menu, **Quit**) and start the new one. Your progress and
settings stay where they are, and **Start at login** follows the AppImage you
started last. Delete the old file when you like.

**Start at login** (Settings › Lesson window) starts it with your desktop, and
follows the AppImage when you replace it with a newer one.

**To remove it,** first untick **Start at login** and clear the shortcut in
Settings (or delete `~/.config/autostart/org.digitalarchon.DATeacher.desktop`,
`~/.local/share/applications/org.digitalarchon.DATeacher.desktop` (they keep
the app's first name, DATeacher) and, on
Cinnamon, the "DAHungarianTutor" custom shortcut). Then delete the AppImage, and
its data and settings if you like ([Files and folders](#files-and-folders)).

To run it from the source instead, see [docs/building.md](building.md).

## The first start

![Welcome page with an AI provider and key field, Voices with Download Piper, Explore add-ons, Finish and Start a lesson](screenshots/welcome.png)

The welcome page opens once for a new learner. While the tutor prepares
its word deck and the FSI course, you can choose any of these options.

- **AI tutor** gives you feedback on answers, explanations, extra exercises
  and conversations. Pick your provider, paste its API key and choose
  **Save key**. The key goes into your desktop's keyring. The provider
  charges for use. You can test or remove the key in **Settings › AI**.
  See [AI keys, models and costs](#ai-keys-models-and-what-they-cost).
- **Voices**: with a NanoGPT key (saved above), NanoGPT's voices read
  Hungarian that has no recording, and nothing needs downloading. Without one,
  **Download Piper** gets [Piper](#speech) and a Hungarian voice, about 90 MB
  in all: free and offline, but harder to understand. You can watch the
  progress or cancel the download.
- **Explore add-ons** shows where to get recordings, stories and dialogues.
  Choose the folder with your files and select **Import from this folder**.
  **Back to welcome** returns to the other choices.

Choose **Start a lesson** once the cards are ready, or **Finish** to let
lessons come automatically. You can also close the page. Downloads and imports
you started continue while the app runs. Find them in **Settings › Audio**
and **Settings › Add-ons**. Words, grammar lessons, alphabet practice and
the scripted café scene are available without a key.

## Lessons

![A new word: the lesson window shows kávé, a picture of a cup of coffee, its meaning and how its accented letters sound, with a box to type it in](screenshots/lesson-new.png)

Lessons pop up in a corner of the screen at random gaps (12 to 60 minutes by
default) during your active hours (09:00 to 01:00 by default). Each takes a few
seconds:

- **A new word** is shown once with its meaning, and you type it. A sound you
  haven't met yet is underlined and explained in English terms (*sz* sounds like
  the *s* in *see*), and one that's easily mixed up with a sound you know plays
  beside it (Ctrl+Space plays *sok*, then *Szia!*).
- **The first steps** open with a first exchange (greet, ask for a coffee, take
  it, say thank you, yes and no, I don't understand). The survival phrases are
  then asked from English, first with a frame (*Egy ___ kérek.*), then whole.
- **After that, words are asked both ways**, Hungarian to English and English to
  Hungarian. Some lessons are **listening**: you hear a word or a sentence and
  type it.
- **Listen and answer**: you hear something said to you (*Köszönöm.*) and choose
  the reply that fits, from two you've met (*Szívesen.*). A reply of your own
  counts too: your own name for *Anna* at once, anything else when the AI grader
  agrees it fits.
- **Grammar** comes from the grammar lessons: a card says when it's time for
  the first one, once you've met ten words or phrases. You'll see *a házban*
  (in the house) in the lesson, then try *a parkban* (in the park), and its
  questions come back among your words afterwards. Early on, situations ask
  which you'd say to whom (*Szia!* or *Jó napot!* to a shopkeeper).

![The same word asked from English: coffee, with kávé typed in and marked Correct, and buttons for Got it, Next, More, Explain, Ask, Seems wrong and Mark Known](screenshots/lesson-answered.png)

How answers are marked:

- A mistake in the accents only (`kor` for `kör`) is never counted as fully
  correct, not even when you first copy a new word.
- In a grammar question, an ending's other form is wrong, even where only an
  accent differs: *hölgyhoz* for *hölgyhöz*, *kertunk* for *kertünk*. The
  tutor says which form you typed and which is needed. With the accents left
  off the whole word (*holgyhoz*), it's still an accent mistake.
- On a word or phrase card, an answer one keystroke from right (a letter
  missed, one too many, or two swapped: *Szisztok!* for *Sziasztok!*) is
  asked again once, without showing the answer. The second try is marked as
  it is. This is for words of five letters or more when no AI grader is set
  up; with one, the grader decides.
- English answers count with or without contractions (*you're* or *you are*).
- A dictation is marked without its punctuation (you can't hear a comma).
- Where two words mean much the same, each card's English says which one it
  wants (*Hi! / Bye! (informal, to several people)* is *Sziasztok!*), and its note
  says when each is used. If you type the other word anyway (*szia* on the card
  for *Helló!*), it isn't counted as a miss: the card says so and asks again.
  A word said to someone else is a miss: the polite *Viszontlátásra!* isn't
  the informal *Sziasztok!*, nor is *Szia!* (to one person).
- Something in brackets is a hint. You never need to type it in an English
  answer.
- A right answer counts as slow only when it's well past the time it takes to
  type it, timed from your first key to Enter. While a word is new, a slow or
  hinted right answer still moves it on.
- After each answer the full sentence plays.
- A lesson that pops up by itself ignores keys for half a second, so whatever
  you were typing elsewhere doesn't land in it.

### Keys

Everything works from the keyboard:

| While answering | After answering |
|---|---|
| **Enter** submit | **Enter / Esc** got it |
| **Tab** hint (then one letter at a time) | **N** next lesson |
| **Esc** snooze (also while the grader is asked) | **M** more (examples, endings, other meanings) |
| **Ctrl+Space** play again (the same speaker) | **E** explain (again: hide or show it) |
| **Ctrl+Shift+Space** the next speaker | **Q** ask a question about the card |
| **Ctrl+D** I don't know | **F** this seems wrong (then type a note, if you like) |
| **Alt+vowel** a Hungarian letter | **K** mark Known (K again undoes it) |

### The buttons

- **á é í ó ö ő ú ü ű**: Alt and the vowel types its accented form, and pressing
  it again gives the next (Alt+O gives ó, then ö, then ő). The buttons under the
  answer box do the same with the mouse (Shift-click for a capital). An English
  keyboard is enough. The letters and the Alt keys work wherever you type
  Hungarian: grammar lesson questions, conversation practice, Ask a question,
  and the Hungarian boxes of the Edit dialogs.
- **More** (M) shows the card's other meanings, its endings and its example
  sentences. An example with a play mark before it has a recording: click the
  mark to hear it (Words shows the same marks). A **red mark** beside Play or
  an example means the recording is a computer voice whose pronunciation no
  person has checked yet: it is used meanwhile, and the mark says so.
- **Speakers** (the button with two people, beside Play) lists every voice for
  the card: its recordings, the computer voices made for it, and those that can
  be made (made when you choose them, and kept). Play then repeats the one you
  chose; Ctrl+Shift+Space moves to the next. When Piper reads the sentences and
  its voices have all been heard, the next speaker can be one of NanoGPT's
  voices, made with your NanoGPT key (about a tenth of a cent): the lesson asks
  first. **Make it** makes this one, **Always** stops the asking, and **No, free
  voices only** keeps to free voices for that card ([Speech](#speech)).
- **🎤** (Ctrl+R) records you saying it and plays you back, to compare with the
  recording. The recording stays in memory on this computer.
- **I don't know** (Ctrl+D, or `?` and Enter) shows the answer and counts the
  card as missed, so it comes back soon. With an AI key it also asks the AI to
  explain it: what it means and when it's used, how the Hungarian is built, a few
  examples, and what it's easily confused with. **Explain** (E) does the same
  after any answer. An explanation is kept until its card is corrected; examples
  the Hungarian dictionary rejects are left out. Each explanation is a paid call.
- **Ask** (Q), after answering: a short chat with the AI about the card, for when
  the answer and the explanation don't help. It's told the card, what you typed
  and what you were shown. Nothing of the chat is kept.
- **Next** (N) gives another lesson straight away. It catches you up first
  (lessons you missed or snoozed, then reviews that are due; the key line says
  how many), then goes on with new words and sentences, within the day's limits
  (Settings › Learning). Once you've met today's new words and only early
  practice is left, a message says so once that day. Among the cards due
  soonest, **Next** favours ones you haven't seen for a while. The next
  lesson still pops up by itself at the usual gap after the last one.
- **New words keep coming.** At least 15% of the cards you answer in a day are
  new words, up to the day's number, even while reviews are waiting: about one
  card in seven. Without that share, reviews took every card after the first
  few days. Settings › Learning changes it; at 0 a new word comes only when
  nothing is due.
- **When you fall behind**, the share gives way: with more than a day's worth
  of reviews waiting (as many cards as you usually answer in a day, 20 at
  least), new words slow down until you've caught up. Once a day a line under
  the lesson says how many are waiting and that **Next** (N), pressed a few
  times, catches you up.
- **Seems wrong** (F) flags the card for you to look at later
  ([Flagged items](#flagged-items)).
- **Mark Known** (K): you'll never forget this word, so it isn't asked again.
- When the grader doesn't answer in time, **Yes / No** (Y / X) let you mark your
  own answer. Without a key for the grader, a miss is simply a miss, with the
  right answer shown. A story question the book gives no answer to shows the
  story's text instead, to check your answer against before you mark it.
- A card whose recording file is missing is asked another way: a word or a
  grammar question in writing, a reply card to read. A story's dictation is
  shown to read, without a score, and waits a day before it comes again.
- The **✕** in the corner always closes the lesson. If it isn't answered yet, it
  comes back later, as with Esc.
- Any text can be selected with the mouse and copied: a card, an explanation, an
  AI's reply. In a list (a conversation, a story), Ctrl+C or Copy in its menu
  copies the rows selected. A long explanation scrolls with the arrow keys, Page
  Up/Down, Home and End.

## The order new words come in

1. **First steps** before anything else: greetings, please and thank you, yes
   and no, "I don't understand", introductions, question words, numbers and a
   few survival phrases, in teaching order.
2. **Then by level**, A1 to C1: how soon a learner needs each word in daily
   life, so *kávé* comes before *köztársaság*, though the news prints the second
   more often.
3. **Within a level, common words first**, counting every form of a word for it
   (*megyek*, *ment* and *menni* all count for *megy*). A phrase comes a little
   after its rarest word, so you've met its words first.
4. **A course whose decks are numbered lessons** ("Lesson 5", "Unit 2") guides
   the order: its words keep their lesson's place. MagyarOK 1's useful
   expressions come in the textbook's chapter order, the first chapter's
   classroom phrases first.

The order is worked out again by itself after an import or when new words
arrive. A **useful phrase** comes in the first lesson after the morning, to try
on someone (the tray menu gives another whenever you like).

## The tray menu

<img src="screenshots/tray-menu.png" alt="The tray menu: Lesson now, Pause, Silence, Learn a useful phrase, Words, Stats, Alphabet practice, Grammar lessons, Verb endings, Conversation practice, Flagged items, Add-ons, Import decks and courses, Profile backup, Settings, About, a status line and Quit" width="375">

Left-click the tray icon for a lesson now. Right-click it for the menu:

| Item | What it does |
|---|---|
| **Lesson now** | a lesson straight away (also on a global shortcut, Ctrl+Alt+H by default) |
| **Pause** | pause reminders for 1 hour, 3 hours, until tomorrow, or **Indefinitely**. An indefinite pause lasts across restarts until you choose **Resume now** |
| **Silence** | for the same times: lessons still fall due, but nothing pops up. They wait in the tray instead, and the tray icon counts them, so you can catch up afterwards. **Resume now** ends the silence early |
| **Learn a useful phrase** | a phrase to try on someone: another each time, none you've marked Known. In the menu while there is a phrase you haven't marked Known |
| **Words…** | the word list ([Your words](#your-words)) |
| **Stats…** | your streak, accuracy, the week ahead, each grammar point ([Stats](#stats)) |
| **Stories and dialogues…** | the courses you imported, to read and listen to. In the menu once you've imported one |
| **Alphabet practice…** | the 44 letters ([Alphabet practice](#alphabet-practice)) |
| **Grammar lessons…** | the grammar course ([Grammar lessons](#grammar-lessons)) |
| **Verb endings…** | [drill verb endings](#verb-endings) by person, verb or stage |
| **Conversation practice…** | a role-play ([Conversation practice](#conversation-practice)) |
| **Flagged items…** | words and exercises flagged as wrong, for you to decide on |
| **Add-ons…** | the decks and courses DAHungarianTutor knows, and importing them |
| **Import decks and courses…** | any other Anki deck, or a course's zip |
| **Profile backup** | export or restore your whole profile |
| **Settings…** | Schedule, Learning, Lesson window, AI, Audio, Add-ons |
| **About DAHungarianTutor…** | the version, the licence, and who made the deck's sentences and recordings |
| **Quit** | |

A line above Quit says what's going on: when the next lesson comes, how many are
due, whether it's paused or waiting for you to come back, and how many lessons
are held back. When something holds grammar back (no AI key, no second model to
check exercises, AI calls that kept failing), another line says what, and opens
Settings › AI. Every item has an Alt key.

## When lessons come, and when they wait

Before a lesson pops up, DAHungarianTutor checks what you're doing:

| You're… | The lesson… |
|---|---|
| away (idle for 5 minutes) or the screen is locked | waits until you're back. A video playing in a window counts as watching, not away, when its player tells the desktop it's playing (browsers and most video players do) |
| watching or playing something fullscreen | waits, and pops up within about a minute after you leave fullscreen. The tray's tooltip says a lesson is waiting |
| in Do Not Disturb | is held back quietly; the tray icon shows how many |
| using a study window (grammar lessons, alphabet, conversation practice, a story, a question about a card) | waits while you use it, and for 10 minutes after you switch to another window. A recording or a story still playing counts too. A study window left open and untouched (minimised, or on another workspace) no longer holds lessons back |
| anything else | pops up in its corner |

**On Linux**, the tutor sees fullscreen windows on X11 and on KDE Plasma.
Other Wayland desktops, GNOME among them, don't tell apps which window is
fullscreen: there the tutor asks the media players that are running, and a
player that says it's fullscreen holds the lesson back. If nothing says so,
the lesson comes. Use **Pause** in the tray menu before a film to be sure.

**On Windows**, the tutor checks for a locked screen, inactivity, fullscreen
windows, presentations and quiet time. It can't tell when a video plays in a
window, so after 5 minutes without the mouse or keyboard a lesson waits until
you touch one. It cannot reliably detect the Windows **Do not disturb** switch.
Use **Silence** in the tray menu to keep lesson windows away and catch up on
them later, or **Pause** to stop them. To snooze, press **Esc** in the lesson.

Snoozed and held-back lessons come first: the next lesson is taken from them,
and the tray icon shows a yellow badge that turns red at 5. None is dropped,
however many there are. The screen lock is detected on KDE, GNOME and Cinnamon.

**Pause** stops the lessons that pop up by themselves; **Lesson now** and the
shortcut still work while paused.

**Silence** is for a meeting or an afternoon of work: lessons keep falling due
on their usual schedule, but none pops up. Each one is held back in the tray,
and the badge on the tray icon counts them; a crossed-out bell in the icon's
corner says the tutor is silenced. Afterwards, click the tray icon (or use
**Lesson now** or the shortcut) and the lessons you missed come first, one
after another. Choosing **Pause** ends a silence, and choosing **Silence** ends
a pause.

**The Lesson now shortcut** is **Ctrl+Alt+H** by default (Settings › Lesson
window). On KDE Plasma it goes through the desktop's shortcuts portal (Plasma
asks you to confirm once); on Cinnamon it's one of Cinnamon's own custom
shortcuts, which runs `DAHungarianTutor.AppImage --lesson-now`. On KDE Plasma a
small KWin script also keeps the lesson window in its corner, out of the
taskbar and Alt+Tab, while DAHungarianTutor runs.

## Grammar lessons

![A grammar lesson's page: the 14 lessons listed on the left, lesson 4 open on its first page, In: -ban / -ben, with its explanation and three example sentences, and buttons Skip the questions and Try a few questions](screenshots/grammar-page.png)

Grammar is taught in lessons of its own: **Grammar lessons…** in the tray menu,
14 lessons of a few points each. The lessons that pop up then practise what
you've met there, a question at a time, among your words:

1. endings, and the vowels they match;
2. verbs: who does it, and "to be";
3. more than one, and the thing you act on;
4. in, into, out of;
5. on a surface, and at someone's;
6. to someone, and with someone;
7. verbs with "the" (*látok* and *látom*);
8. mine, yours, ours, and whose;
9. with me, next to you;
10. the past, and little words on verbs;
11. the polite "you";
12. will, want, must and may;
13. commands, and "would";
14. bigger, best, and describing with verbs.

Each lesson is a few pages in plain words, with examples. When the pages on a
point are done, a couple of questions on it come straight away, while it's
fresh; the remaining questions follow the last page. The lessons work offline.

To read without answering anything, choose **Read it** on a lesson's first
page. Its pages come one after another, and **Next lesson** on the last one
goes on into the next lesson. In a lesson you've started, **Skip the
questions** lets you read on, even at the final set of questions. Your
earlier answers count. You can return to the lesson's first page to practise
the remaining questions.
To look something up, choose a page from the lesson's list of pages. Reading
works for every lesson, whether you've finished it, marked it Known or not
started it, and counts for nothing.

![A question in the grammar lesson: A ___ vagyok., with the instruction to put szoba (room) in the blank for 'in', and a box to type the answer](screenshots/grammar-question.png)

- New grammar starts only here. A lesson you've taken brings its points into
  your usual lessons, which then practise them: each point comes back for
  review like a word, with one of the lesson's own questions, whether or not
  you know the words in it yet (each question gives its word with its English).
  Words keep coming as before, and more often than grammar: grammar's share is
  30% at most unless you change it (Settings › Learning).
- Between reviews, a point is practised ahead of its time only while there's
  something to practise: a question you haven't been asked yet, or a miss (or
  an answer with help) among your last three answers on it. A point that keeps
  going right waits for its review.
- For each point, answer its questions correctly without help or mark that
  point **Known**. You can combine the two ways to finish a lesson. Undoing
  Known brings back any questions on that point you still need to answer
  independently. An answer with a hint, or with the
  endings or a later page shown beside the question, is practice and doesn't
  count. A question you miss, or answer with help, comes back at the end of
  the same round: after a miss first with its endings shown, then once more
  without, so a lesson can be finished at one sitting. One still not right is
  left: choose **Remaining questions** to try again. When a point next
  comes up in your usual lessons, the tutor asks its remaining questions in
  writing first. A right answer on your own there counts too.
- **Grammar lessons** in the tray menu opens the next lesson to take when the
  one you were on is done.
- When it's time for the next lesson, a card among your usual lessons says so,
  with a button that opens it. It comes once a day at most, when you've met
  ten words or phrases for each point begun and the next one (so the first
  lesson's card comes after your first ten cards) and have recalled what the
  lesson builds on. It also comes, whatever the words, once the grammar you've
  begun has gone right for a week: no new point in the last seven days, and at
  least five grammar answers in them, 80% right. The tutor leaves out points
  marked Known or taken out of lessons when checking your accuracy.
  Once you've tried a question, the card can remind you from the next day
  how many are left. Low accuracy holds back new lessons only.
- A lesson's first page has two buttons for the whole lesson, under the line
  that says where it stands, and one for a single point, under the list of
  points:
  - **Mark lesson complete**: you've studied the lesson (here or elsewhere) and
    want to be quizzed on it. The lesson counts as done, and reviews start
    straight away for any points you haven't marked Known. **Undo lesson
    complete** removes the mark. It stops reviews that the mark started only
    for points you haven't answered since. Earlier progress stays in place.
  - **Mark lesson Known**: you know the lesson's grammar already. Every point is
    marked Known, so none is asked again, and the lesson counts as done.
  - **Mark point Known**: only the point chosen in the list. **Undo point
    Known** on a point of a lesson marked complete starts its reviews.
- **K** on a pop-up grammar question marks its point Known and stops its
  reviews. Settings › Learning controls the **learned** label. You can use
  the same memory target as for a word (the default) or require a Known mark.
  Changing that label setting leaves the rules for finishing a lesson alone.
- A lesson you've done can be read and practised again at any time, and a point
  marked Known can be unmarked there.

The lessons were written for the app and checked by a second AI model; they
haven't been checked by a Hungarian speaker yet.

## Grammar exercises

![A grammar question in the lesson window, A ___ vagyok., answered boltban and marked Correct](screenshots/lesson-grammar-answered.png)

The grammar questions in your lessons follow a 30-point syllabus
([syllabus.yaml](../src/dateacher/resources/syllabus.yaml)), drafted by Claude
and reviewed point by point by two other models
([docs/syllabus-review](syllabus-review/README.md)). It hasn't been verified by
a Hungarian speaker yet. To change it, copy it to `~/.config/dateacher/`.

The 14 lessons include 197 exercises you can do offline. Each point starts
with two questions that apply what you've read to fresh examples, and a later
rule is taught just before the questions that need it. For example, you practise
*-ban* and *-ben* (in) before learning to choose between *-hoz*, *-hez* and
*-höz* (up to).

**Just the questions** skips the reading. If you miss a question, its reminder
appears when you retry that question. Answer it correctly once with the
reminder and again on your own. The summary shows automatic reminders and
hints you requested separately. If the grammar is new to you, start the lesson
to read the explanations first.

For a blank, you can type the word or the whole sentence. When the question
offers it, you can type just the letters you add to the word given. **Tab** gives a clue
about the rule. Press it again to reveal the ending one letter at a time.
After you answer, the tutor fills in the blank and explains the choice.

After a miss, the tutor shows a reminder when that same question returns.
A separate drill for a form you've missed repeatedly also starts with help.
Once you get it right the reminder goes away. An answer with a reminder or
a Tab hint counts as practice.

A wrong ending on a noun is told what it means: "*Házba* means 'into'; for
'in', it's *házban*". When the Hungarian dictionary can identify a mistaken
verb or owner's form, you get a note about it too. For example, *számoltak*
means they counted. For they count, use *számolnak*. The same note comes when
you type the sentence from hearing it. A verb's ending is never explained as a
noun's: *számolnak* isn't "for someone". In a sentence about the future, a
wrong form of *fog* is told that *fog* makes the future with the present-tense
endings.

Some endings have more than one meaning. *Budapestről jövök* means
"I'm coming from Budapest". *Budapestről beszélünk* means "We're talking
about Budapest". If the tutor can't tell which meaning fits, it shows both.

Some words can be read two ways: *várnak* is "they wait" and "for the castle",
*nagyon* is "very" and "on the big one". The tutor explains such a word only
when it's the word the exercise practises. If the form has several possible
meanings, or the dictionary can't tell what the word is, the tutor shows the
right answer and leaves the note out.

With an AI key, you get extra exercises on the points you've met in the grammar
lessons, to check that you still have them. A point you're having trouble with
(one missed in one of your last five answers) gets them first, and more of them,
aimed at the mistakes you made. They include translations and changes of tense
or from informal to polite speech. The AI never writes for a point you haven't
met, and a grammar lesson asks only its own questions: grammar is taught by the
lessons, which were written and checked by hand.

Before you ever see an exercise the AI wrote:

1. **The writer** builds it from words you know, in any form, and the tenses and
   endings you've learned so far. A word you know is one marked Known, one
   you've remembered as long as Settings › Learning says (7 days at first), or
   one you're learning and have got right the last three times, past its first
   day. It
   starts once you know 5 nouns and verbs: greetings and set phrases don't
   count, as sentences can't be built on them (the commonest words, like
   *van*, *megy* and *jön*, are always free). Until then your grammar practice
   is the lessons' own questions.
2. **Automatic checks**: the blank filled with the answer must rebuild the
   sentence, and every word must be built on a word you know. Only a gap
   exercise may have a new word, and only the word in brackets, shown with its
   English. The check is made again whenever the words you know change.
3. **Hunspell**, with the Magyar Ispell dictionary, checks every word's spelling,
   and that the exercise really practises the form being taught.
4. **A second model from another maker** (the checker) checks that it's
   grammatical and natural, that its hint and explanation are right, and that
   the answers are complete. With only one maker's key there is no checker:
   exercises go out after the checks above, and Settings › AI and the tray menu
   say they aren't cross-checked.

An exercise the checker finds wrong (or can't check) is thrown away before you
see it, and a new one is written. Flagged items says how many, and **Show
them** lists each with what the checker found.

**The grader** marks answers that match nothing stored, within 5 seconds (if it
doesn't answer in time, you mark yourself). It grades as a Hungarian listener
would:

- **right** (green);
- **understandable** (yellow): a Hungarian would get your meaning in a real
  conversation despite a slip of grammar, spelling or accents. It shows the
  better wording and your sentence put right;
- **wrong** (red): the meaning is different, or would confuse them.

A yellow answer comes back sooner than a right one but much later than a wrong
one. In a gap or a form drill, the form being practised has to be right. An
exercise you get wrong comes back the next time its point is due, to try the
same sentence again (twice at most). A form you miss twice (*ló*, *lovat*)
becomes a drill of its own.

## Verb endings

![Verb endings: tanul (learn) for you (te), answered ok and marked Incorrect, with the note that tanulok goes with I, and the table of tanul's six endings, each with Play](screenshots/verb-endings.png)

Choose **Verb endings…** from the tray menu. Start with **Continue learning**.
Read the short explanation, use **Play** to hear each example, then choose
**Start**. For *tanul___* (I learn), type *ok* or *tanulok*. For *tanul*
(he or she learns), choose **No ending**. When the beginning changes too,
as in *megy* → *mész*, type the whole word. Press Enter to check, then Enter
again to move on. You can use the accented letter buttons or Alt and a vowel.

The 17 stages start with *I*, add the other people, then practise picking
the right vowel, verbs in *-ik*, extra vowels and common verbs that change
shape. You'll compare *látok egy buszt* (I see a bus) and *látom a buszt*
(I see the bus), then try names and things left understood. Later stages cover
*I … you*, the past, *would*, commands, *can* and *must*. The last stage mixes
them all. Choose **Practise an ending** to visit any stage or focus on one
person. **Practise a verb** lets you find a verb by its Hungarian name.

- Choose **10**, **20** or **50** questions, **5 minutes**, or **Until I stop**.
  **End round** shows your results straight away. Timed pop-ups wait while
  you're using the window.
- **Quick drill** mixes troublesome endings with reviews, recent patterns and
  different verbs. **My weak endings** focuses on patterns that need work.
  Try changing the person, completing sentences or identifying who is speaking
  from the written or spoken verb. If a form has just one possible person,
  the tutor can ask for the word instead.
- **Show endings** counts as help, even if you hide the table again. A miss
  comes back with a reminder and later without one. Where possible you'll
  try the same ending on a different verb. Retries are extra and don't change
  your first score. **Test myself** asks for written answers without hints or
  retries.
- **Continue learning** moves on at 80% correct without help over the chosen
  round, or after at least ten questions for a timed or unlimited round.
  Progress shows the last ten first attempts for each pattern. To reach
  **Confident**, practise at least five times, get at least 80% right, clear
  any outstanding misses and type the pattern independently on three different
  verbs (or all the verbs available for that pattern if fewer).
- Your verb practice has its own progress. It doesn't complete grammar lessons
  or change Known marks. **Add missed forms to usual lessons** at the end of a
  round adds reviews only for completed grammar lessons. It skips Known points
  and forms already scheduled.

On upgrade from the fourth beta, saved drills from the trainer get the new
examples. The tutor pauses old *felel* drills and clears outstanding mistakes
on that verb. You keep your scores, completed stages and lesson history.

The built-in questions work offline. For sound, choose a voice in **Settings ›
Audio**. With an AI key, **New sentence with AI** can put a written question
in a fresh context once you've met that topic in Grammar lessons and know five
nouns and verbs to build it from. The tutor checks the new sentence against
the same answer and your familiar words; the verb you're practising counts as
one of them.
You can cancel or answer the original while you wait. After an answer,
**Ask a question** lets you discuss it with the tutor. See
[what goes to the providers](security-and-privacy.md).

## Alphabet practice

![Alphabet practice in a test round: the letter H with its sound shown (breathe out gently, as at the start of hat), the example hal (fish), and the buttons Not yet and I knew it](screenshots/alphabet-test.png)

**Alphabet practice…** has the 44 letters of the Hungarian alphabet, with how
each sounds, its name and an example word, all spoken (offline: no download, no
AI).

- **Browse**: choose a letter on the left and its name is said. **Hear letter
  name** says it again; **Show sound** opens a box with how to say the letter,
  an example word and **Hear example**. Alt+Left and Alt+Right go to the
  previous and next letter.
- **Mute letter names** stops the name being said by itself, when you choose a
  letter and in a test; **Hear letter name** still plays it. The choice is
  remembered.
- **Test yourself**: the letters come one at a time, shuffled. Say the letter,
  then **Show sound** (its name plays, so you can check), then **I knew it** or
  **Not yet**. A letter you didn't know yet comes back three cards later. The
  round ends with how many you knew the first time and which to go over again;
  **Go over these letters again** practises just those.

Letters come up only here, never in the lessons that pop up, and a test round
isn't saved.

## Conversation practice

![Choosing a conversation: Ordering a coffee (scripted, no AI needed), At a restaurant, Booking a hotel room by phone, Ordering at a café, Shopping at the market, Asking the way, and a box to describe your own](screenshots/conversation-choose.png)

**Conversation practice…** lets you talk a situation through in Hungarian:
choose one (a restaurant, booking a hotel by phone, a café, the market, asking
the way, the doctor, a train ticket, meeting someone new) or describe your own.

**The scripted scene** at the top of the list needs no AI and works offline:
ordering one coffee or two from a barista. Choose or type each reply. A slip the
barista would still understand (*Kettő* for *Kettőt*) is corrected; *Még egyszer,
kérem*, *Lassabban, kérem* and *Nem értem* work at any point. At the end it says
what you did and suggests another number next time. With a Piper voice its
lines are spoken; without one, you read them.

![The scripted café scene: the barista greets you, you order a coffee, the barista asks one or two, you answer Kettő, köszönöm, which is corrected to Kettőt with a short note why, and the barista hands over two coffees](screenshots/conversation.png)

The other situations need AI keys:

- **A character** plays the scene with you in Hungarian, at your level: short
  sentences built mostly from your words. Piper speaks the lines; phone scenes
  sound like a phone line. **Repeat** and **Slower** replay the last line.
- **A teacher** steps in, in English: corrects a mistake as you go (or at the end,
  if you prefer), answers questions you ask in English, and with **Help**
  suggests what you could say.
- **You speak** (🎤 Speak Hungarian, Ctrl+R) or type. **🎤 Ask the teacher**
  (Ctrl+T) is for a question in English. Your recording goes to the transcriber
  and no one else; **▶ Me** plays it back. The transcriber hears what you meant,
  so it doesn't judge your pronunciation.
- **At the end**: the corrections, and the new words, which one click adds to
  your lessons (one the Hungarian dictionary doesn't know is offered unticked).

Each turn is one call to the conversation model (a reply takes three to seven
seconds). **Cancel** (or Esc) stops waiting at once. Keys: F1 Help, Ctrl+Space
Repeat, Ctrl+Shift+Space Slower, Ctrl+M ▶ Me, Ctrl+1/2/3 the suggested replies.

## Your words

![The word list, searched for kér: words such as zsebkendő, kerékpár and Mennyibe kerül? with their English, type and status, and on the right zsebkendő's details: its parts, other accepted answers, its endings and two examples](screenshots/words.png)

**Words…** opens every word you have, searchable in Hungarian or English, with or
without accents. A word appears once across all your decks. The **Deck** column
shows which deck supplies its wording. Choose a deck in **All decks** to see
every word it contributes to, including shared cards.

Tick **Show all copies** to see each deck's copy of a word as a row of its own,
to compare what each deck says. The copies of a word sit together, and share its
progress and its Known tick; choosing a deck then shows only that deck's copies.

- **Sort** by clicking a column's heading, and click again for the other way.
  Words sort by their letters, as in a dictionary: *ágy* comes among the a's.
- **Known**: tick it for words you'll never forget, and they're never asked
  again. **Mark selected Known** does many at once.
- **The detail pane** shows a word's meaning, its parts and literal sense, the
  other answers that count, its endings, examples, which deck each part came
  from, and why.
- **Edit…** corrects a word: its Hungarian, the English shown, the answers that
  count, and a note for you. **Undo correction** gives the deck's version back.
  Edits stay with the deck that supplies the wording and survive re-imports.
  If you edited another copy before the cards were combined, you can still
  see that edit in the details.
- A word you flagged is held back until you decide on it in Flagged items; one
  deleted there can be brought back here (**Bring back**).
- **Remove this deck…** tells you how many words only that deck supplies.
  Removing it takes those words and their progress out of the list, along
  with the deck's pictures, recordings and your edits of them. Shared words
  keep their progress and your edits. The app saves a copy in `backups/` first.
  DAHungarianTutor's own deck can't be removed.

**DAHungarianTutor's own deck** has 4,257 cards: the first steps, and over
4,100 words a learner needs first (A1 and A2, the commonest of B1, and the
everyday verbs with a prefix). Each card has
the meaning to show (where two words mean much the same, each says which is
which), the answers that count, the key forms, a note where it helps (*hétfő*,
Monday, is *hét* (week) + *fő* (head)) and two examples, real Tatoeba sentences
where one fits. 1,750 words have a native speaker's recording from Wikimedia
Commons; the other words, and every example sentence, have a natural computer
voice (Microsoft's MAI-Voice 2.1, checked by listening back; one not yet
checked by a person has a red mark). 562 words have a picture from Google's
Noto Emoji where one plainly shows the word. For words in this deck, lessons use the built-in spelling, meanings,
answers and examples, with any corrections you make to the card. A new
version of the deck installs itself and keeps your progress.

**The FSI course**: the words and basic sentences of the FSI *Hungarian Basic
Course* (Volume I), with their recordings, as part of DAHungarianTutor's own
deck. The course is from the 1960s: items that are dated in today's Hungarian
are left out, its translations are corrected, and many items have notes and
examples of their own. The importer skips the original published Anki deck
because these cards are already included. You can add a copy you changed
yourself with **Import decks and courses…**.

## Stats

![Stats: a 13-day streak, 53 reviews today, 83% right in the last 7 days, words learning and known, grammar points started, answers by skill, and a chart of reviews due in the next 7 days](screenshots/stats.png)

**Stats…** shows your streak, today's reviews, accuracy over the last week, how
many words you're learning and know, how many grammar points you've started,
the reviews due in the next 7 days, and each grammar point's reviews and
accuracy. The week is also counted skill by skill (understood what was said: 4
of 5; typed what you heard: 2 of 5), so a small number of answers reads as what
it is. **New words met in exercises** lists the words the AI's exercises
introduced, to add to your words or send to Anki.

## Add-ons, your own decks and courses

![Settings, Add-ons: what add-ons are, the folder to import them from, and the list of add-ons with what each gives, whether it's paid or free, where to get it, and whether it was found](screenshots/addons.png)

**Add-ons** are decks and courses other people publish: recordings by native
speakers, more words, pictures, stories and conversations. The Hungarian
Dictionary is a free download (an Anki deck on AnkiWeb); two are courses to buy
from Catch Budapest, and MagyarOK's useful expressions come with a MagyarOK
subscription. **Add-ons…** (tray menu, or Settings › Add-ons) lists every one
DAHungarianTutor knows, what each gives, where to get it, and whether you have
it.

Put the ones you have in one folder (folders inside it are fine) and import
that folder. DAHungarianTutor recognises each add-on by what's inside the file,
whatever it's called, and leaves any other file alone. Each add-on is a deck of
its own. DAHungarianTutor has fixes for many add-ons' cards (wrong or unclear
meanings, translated surnames, misspelt headwords, examples and notes): before it
imports, it says which add-ons it found and how many fixes it has for each, and
asks. Leave an add-on ticked to use the fixes (recommended), or untick it to
import it exactly as its publisher made it. Importing the folder again imports
only what's new or changed.

Only add-ons that add something are listed: each was measured for what it gives
the words you'll actually study. **The Hungarian Dictionary**, for example,
adds native recordings to matching cards and nothing else: none of its words
become cards. When your words change, importing the folder again gives the new
ones their recordings.

Two are **no longer imported**, because we wrote our own, more detailed cards
for their words, with our own examples and recordings, so they aren't needed:
the **MagyarOK A1+ & A2+** Anki deck (its recordings are computer voices; our
words have a native speaker's recording or our own clearer computer voices) and
the **10+5 Most Essential Hungarian Verbs** PDF (we wrote cards of our own for
its verbs and their prefixed forms). Found in your add-ons folder or chosen in **Import decks and
courses…**, they are left alone, and the import says why. If you imported
them with an earlier version, they are taken out once, after a copy of your
word list is put in `backups/before-retired-add-ons/`: your progress on words
our deck also has carries over, and the app tells you once how many words
only they had, which you had studied, went with them.

**MagyarOK 1's useful expressions** (the English PDF of the textbook's *hasznos
kifejezések*, which comes with one of MagyarOK's subscriptions,
[mnyi.eu](https://mnyi.eu/en)) is read from your copy: about 300 everyday
expressions become phrase cards that come with their chapter's words.
DAHungarianTutor's fixes make a card of each thing to learn, correct the English
where it's wrong, and add notes. They hold none of the book's text.

**Other Anki decks** (**Import decks and courses…**) come from a running Anki
(with the AnkiConnect add-on) or an exported `.colpkg` or `.apkg` file; Anki
doesn't need to be installed for a file. If it is an add-on DAHungarianTutor
knows, it asks about its fixes first, as above.

Imports add missing words and share pictures and recordings with cards you
already have. *Szia!*, *szia* and *SZIA.* share one card and one Known tick.
Capitalisation, extra spaces and final punctuation make no difference.
Accents matter, so *kor* and *kör* stay separate.

If you already had several copies, the app saves a backup before combining
them. It keeps the history of your answers and any Known tick. For each
direction, your latest local practice sets the next due date.

- **Wording** comes from the built-in deck when available. For a word found
  only in imports, the first source kept in your list supplies the wording.
- **Recordings and pictures** from all matching decks are available on the
  shared card. Recognised computer voices come after people's recorded
  voices. Pictures a deck only links to are downloaded after the import, and
  while you study when a card whose picture isn't here yet comes up, over https
  and only from the public internet (never this computer or its network). If
  their server stops answering, it stops asking after a dozen tries; the next
  import fetches what's left. **Allow web pictures during imports and lessons**
  in the import window (or `--no-pictures`) turns this off.
- **Examples and endings** missing from an imported card can come from
  another import.
- **Dictionary-style decks** (Wiktionary definitions): the senses, line by line.
- **Words spelt alike** (*vár*: to wait, and castle; *fél*: to be afraid, and
  half) are one card that gives every meaning a learner will meet, so the word
  never comes back meaning something you weren't told about. On an imported
  card, what each deck says it means is shown and counts as right.
- The importer works out **which side is Hungarian** card by card. Your
  **Anki progress** can start the schedule for a direction you have yet
  to practise here.

Importing a deck again updates its cards; a word you've studied, marked Known or
corrected is never removed by an import. Before each import the word list is
checked and copied aside (the last three copies are kept, in `backups/`).

**Courses you own** (Catch Budapest's *Hungarian Short Stories* and *Smart
Hungarian Audio Course* zips, as downloaded) are read from your files and never
shipped with DAHungarianTutor:

- their Anki decks are imported like any other;
- each text's sentences come with their translation and word-by-word line, and
  the recordings are matched sentence by sentence, so one sentence can be played
  on its own;
- a text opens once you know 75% of its words. Its sentences then come in
  reading order, a few new ones a day: read and listened to first, then "say it
  in English" (the grader judges your wording) or dictation. Conversations are
  played slowly at first, then faster as you get them;
- comprehension questions follow a finished chapter, and gap exercises come from
  the book's own notes (written by people, not AI);
- **Stories and dialogues…** plays a whole text at the speed you choose. Click a
  sentence (or Enter or Space on it) to hear just that one, and 🎤 to record
  yourself. As in the ebook's own reader, the parts of words the book explains
  are coloured: click one for its note in a small box under the word, and the \*
  after a sentence for it word by word and in English. Esc or a second click
  closes the box.

## Flagged items

**Flagged items…** collects anything doubtful, for you to decide on: a word or
exercise you flagged with **Seems wrong** (F), a word the Hungarian dictionary
rejects, and exercises the checker turned down. For each one you can approve,
edit or delete it. Deleting a word asks first.

You can also export the list as Markdown or CSV for a Hungarian speaker to mark,
then import their marks, all in one go.

## Speech

Whatever has no recording (words, sentences, conversations) is read by a
computer voice. **Settings › Audio › Speech** chooses which:

- **Automatic** (the default, and recommended): NanoGPT's voices when you have
  a NanoGPT key, otherwise Piper.
- **NanoGPT's voices**: Microsoft's MAI-Voice Hungarian voices through your
  NanoGPT key, the clearest, about a tenth of a cent a sentence.
- **Piper**: free and offline, but harder to understand.
- **Azure Speech**, with an Azure Speech key, or **Off**.

**Another speaker** says what happens when Piper (or Azure) reads a sentence
and you ask for another speaker after its own voices: **Ask before making one
of NanoGPT's voices** (the default), **Make one of NanoGPT's voices without
asking**, or **Free voices only**. It matters only with a NanoGPT key.

**Piper** reads aloud on your computer, offline. Choose **Download Piper** on
the welcome page or download it from **Settings › Audio**. Piper takes about 25 MB
and each voice about 63 MB. The tutor checks each file against its checksum.
The default voice is Imre, the clearest of the three. You can also choose
Anna and Berta in Settings, though they mispronounce more words.
You can follow the progress and cancel the download. Speech is made ahead
of time for the words due soon, so a lesson never waits for it.
Abbreviations are said in full (*pl.* as *például*).

Sound goes to your system's default output, and follows it when you switch (to
headphones, say), even in the middle of a sound.

Piper and its voices are not part of DAHungarianTutor. They come from their own
publishers, under their own licences:

- **Piper** is rhasspy's [piper](https://github.com/rhasspy/piper), release
  2023.11.14-2, under the MIT License. Its Linux release includes
  [espeak-ng](https://github.com/espeak-ng/espeak-ng) (GNU GPL, version 3 or
  later) and ONNX Runtime (MIT).
- **The voices** (Anna, Berta and Imre) are from rhasspy's
  [piper-voices](https://huggingface.co/rhasspy/piper-voices/tree/v1.0.0/hu/hu_HU),
  version 1.0.0. Their model cards give their Hungarian recordings as CC0
  ([NabuCasa's voice datasets](https://github.com/NabuCasa/voice-datasets)), and
  each was fine-tuned from Piper's English "lessac" voice, whose training data
  (the Blizzard 2013 Lessac recordings) is licensed for non-commercial research
  only. Check that this fits your use.

NanoGPT and Azure send the text to be spoken to their provider: **NanoGPT**
(Microsoft's MAI-Voice Hungarian voices through your NanoGPT key, about a tenth
of a cent a sentence) and **Azure** (Azure's neural voices, with an Azure
Speech key). Every sentence is spoken once and kept, whichever engine says it.

## Settings

![Settings, Schedule: shortest and longest gap between lessons, active hours, snooze length, and how long to wait while you're away](screenshots/settings.png)

**Settings…** has six tabs:

- **Schedule**: the shortest and longest gap between lessons, your active hours
  (an end earlier than the start runs past midnight; the same time twice means
  all day), how long a snooze lasts, and how long to wait while you're away.
- **Learning**: new words a day and the share of each day's cards kept for
  them, the target recall (how sure you want to be of
  remembering, which sets how often reviews come), grammar's share of reviews,
  when to suggest new grammar (accuracy and words met per point), extra
  grammar practice, stories' share and new sentences a day, when a word counts as
  known, when a grammar point counts as learned, the useful phrase in the
  morning, and the Anki deck that **Send to Anki** uses.
- **Lesson window**: its colours (Dark or High contrast), its **Size**, which
  corner it pops up in, whether the Hungarian plays after each answer, the
  **Lesson now** shortcut, and **Start DAHungarianTutor when I log in**.
  **Size** makes everything bigger, from Normal (100%) to Largest (200%) in steps
  of 10%: text, buttons, menus, tick boxes and the windows themselves, which grow
  to fit. It
  helps on a large screen used without the desktop's own scaling (a 32" 4K
  monitor, say), where the accents on á, ő and ű are only a few pixels tall. A
  new size is used once DAHungarianTutor restarts; it offers to do that when you
  save.
- **AI**: your keys and the model for each role
  ([AI keys](#ai-keys-models-and-what-they-cost)).
- **Audio**: the speech engine and its voices, the Piper download, whether
  another speaker may be one of NanoGPT's voices, how many lessons are
  listening lessons, and the Azure region and key.
- **Add-ons**: the add-ons folder and the list
  ([Add-ons](#add-ons-your-own-decks-and-courses)).

## AI keys, models and what they cost

![Settings, AI: a box for each provider's key with Test and Remove, what each role uses and which key it needs, and the model chosen for each role](screenshots/settings-ai.png)

Keys saved from the welcome page or Settings › AI live in your desktop's
keyring, never in a file. A locked keyring is only asked to unlock for
something you did (Save, Test, an answer to
grade, Explain, a conversation), never by work in the background. The providers
are Anthropic, NanoGPT and OpenRouter. Settings › AI lists each role, the key it
needs and whether it's there, with **Test** and **Remove** for each key, and the
calls and tokens used so far, per model.

| Role | Default | Used for |
|---|---|---|
| Writes exercises | Claude Opus 5.5 (Anthropic) | grammar exercises |
| Double-checks them | Gemini 3.1 Pro (NanoGPT) | checking each exercise before you see it |
| Grades free answers | Claude Opus 5.5 (Anthropic) | answers that match nothing stored |
| Explains cards | the grader's | I don't know, Explain, Ask |
| Plays conversations | Claude Sonnet 5.5 (Anthropic) | conversation practice |
| Hears you in them | Whisper (NanoGPT) | your speech in conversation practice, about $0.0005 a minute |

**One key is enough.** A role still on its default, whose provider has no key,
uses the same model through a provider that has one: with only a NanoGPT key,
Claude writes and Gemini checks, both through NanoGPT. The checker must be
another maker's model, so with only an Anthropic key exercises aren't
cross-checked (the tray menu and Settings say so); speech in conversations needs
a NanoGPT key (for Whisper).

Each call costs money on your account with that provider; the buttons that make
one say so. Without a key, free-text answers are matched exactly, and the
vocabulary works fully. **Grader checks** can limit the grader to translations.

## What leaves your computer

Your word list, progress, corrections and recordings stay on your computer.
DAHungarianTutor has no usage statistics, crash reports or other telemetry of
its own, and doesn't check for updates. It reaches the network only for these, over
https (AnkiConnect on your own computer or network aside).
[Security and privacy](security-and-privacy.md) gives the details: every
request, what it carries, the keys, and what is stored where.

- **The AI providers whose keys you add** (Anthropic, NanoGPT, OpenRouter), for
  the features that use them:
  - the writer gets the grammar point, which grammar you have learned, up to
    300 of the words you know (with their English), your last three wrong
    answers on that point, and the sentences already written for it; the
    checker gets each exercise it checks;
  - the grader gets the exercise or card and your answer, when it matches
    nothing stored (dictation answers, where you type what you hear, are never
    sent);
  - Explain and I don't know send the card: the word, its meanings and
    examples; Ask also sends what you typed, what you were shown, and your
    questions;
  - conversation practice sends the situation, your level, the words you know,
    and what you type or say (as text); the transcriber gets your recording
    and, for Hungarian, the Hungarian said so far (it helps with names);
  - `dahungariantutor ai-test` and `dahungariantutor bake-off` call the models
    you name.
- **The speech provider you choose instead of Piper** (NanoGPT or Azure): the
  words and sentences to be spoken, sent ahead of time in the background (the
  words due within a day, the next new words, new exercises), so a lesson never
  waits.
- **Downloads**: Piper and its voices from GitHub and Hugging Face, once you say
  yes; and pictures that a deck you import only links to, from wherever the deck
  points (you can turn these off).
- **Anki**: AnkiConnect, if you import from a running Anki or send words to it,
  on your own computer.

Each provider keeps what it gets under its own terms. A request that carries a
key never follows a redirect to another address, and `ANTHROPIC_BASE_URL`,
`ANTHROPIC_CUSTOM_HEADERS` and the like in your environment are ignored. A
proxy your environment names (`HTTPS_PROXY`) is used.

## Back up, or move to another computer

Choose **Profile backup › Export backup…** in the tray menu and save the
`.dahungariantutor` file somewhere you can reach from the other computer. You can
keep studying while the export runs; finish any import you want included
first.

On the other computer, open DAHungarianTutor and choose **Profile backup ›
Restore backup…**, select your file, and confirm replacing the current profile
(export that one first if you want to keep its progress too). DAHungarianTutor
checks the backup before switching to it, then offers to reopen. Older
`.dateacher` backups open too.

The backup holds your review history and due dates, Known marks, corrections,
imported Anki words and their media, course texts and questions, course
recordings and sentence timings, cached speech and pictures, settings, your own
syllabus, Piper's voices and the AI usage counts. You don't need the original
course files or decks to restore it. The backup is **not encrypted**. API keys
stay in each computer's keyring. On a new computer, install the Piper engine from
Settings › Audio if you use it.

**Cancel** (or closing the window) stops an export or a restore within a few
seconds; nothing half-written is kept, and a restore cancelled before it
finished leaves your profile as it was. A restore's last step is to switch to
the restored profile: cancelled after that, it says so (“Profile restored”),
and the restored profile is the one that opens.

The first restore on a computer leaves the profile it replaced where it was, in
case you want it back: everything directly in `~/.local/share/dateacher/`
except the `profiles/` folder and the `.active-profile` file, and the whole of
`~/.config/dateacher/`. Once you're sure, close DAHungarianTutor and delete
those. **Never delete `~/.local/share/dateacher/` itself, its `profiles/`
folder or its `.active-profile` file**: they hold the restored profile you're
using. Later restores remove the profile they replace themselves.

## Files and folders

On Windows, open `%LOCALAPPDATA%\DAHungarianTutor` in File Explorer. The data
folder is `data\dateacher` and the settings folder is `config\dateacher`.
Stored API keys live in Windows Credential Manager. After a restore, look under
`data\dateacher\profiles` for the active profile and its settings.

On Linux the folders are as follows.

- **Data** lives under `~/.local/share/dateacher/`: your progress and imported
  lessons in an SQLite database, recordings and pictures in `media/`, and the
  copies made before each import in `backups/`.
- **Settings** are in `~/.config/dateacher/config.toml`, with your own
  `syllabus.yaml` if you made one. After a restore, the active profile and its
  settings live together under the data folder's `profiles/`.

(The folders keep the app's first name, `dateacher`, so that an update finds your
progress.)

## Command line

On Windows, open PowerShell in the version folder under
`%LOCALAPPDATA%\Programs\DAHungarianTutor` and use
`.\python.exe -I -X utf8 -m dateacher` in place of `DAHungarianTutor.AppImage`.

| Command | What it does |
|---|---|
| `DAHungarianTutor.AppImage` | starts the tray app, or opens the word list if it's running |
| `DAHungarianTutor.AppImage --lesson-now` | shows a lesson in the running app (or starts it); if the running app doesn't answer within 10 seconds, it says so and exits with status 1 |
| `DAHungarianTutor.AppImage --version` | the version, and the commit it was built from |
| `DAHungarianTutor.AppImage --check-telemetry` | reports what it can see in a running copy that could send telemetry: a switch still set, known telemetry code loaded ([No telemetry](security-and-privacy.md#no-telemetry)); exits with status 1 if it finds something. It can't prove that nothing else on the computer reports |
| `… import-folder FOLDER` | imports an add-ons folder, as Settings › Add-ons does |
| `… export-corrections FILE` | writes all your corrections to a file |
| `… apply-corrections FILE --yes` | brings corrections into another profile, even before its decks are imported: they apply as the words arrive |
| `… export-profile FILE` | a profile backup (add `--replace` to overwrite a file) |
| `… restore-profile FILE` | restores one (close the app first; add `--replace` to replace an existing profile) |
| `… ai-test` | tries every AI role's model with one short request |
| `… bake-off` | compares models as writers and graders, on a sheet with the model names hidden, for a Hungarian speaker to mark |

From the source, the command is `dahungariantutor` (or `uv run dahungariantutor`).

## Known limitations

- **Wayland outside KDE**: the desktop places windows itself, so the lesson
  window may not appear in the corner you chose, and a fullscreen window is
  seen only when its media player says so: a lesson can pop up over a film
  or game. Use **Pause** in the tray menu to avoid that.
- **Idle on KDE Wayland**: Plasma doesn't share idle time with apps on Wayland,
  so there "away" means the screen is locked.
- **Windows: an unsigned installer.** Windows warns before it runs, and Smart
  App Control, where it is on, blocks it: see
  [Installing on Windows](#windows-11-x64-preview).
- **Windows: Do not disturb isn't seen.** Windows doesn't tell apps when its
  **Do not disturb** switch is on, so lesson windows still pop up. Use
  **Silence** (or **Pause**) in the tray menu.
- **Windows: notifications say "Python".** Windows names the notifications
  after the Python that runs the tutor, not after DAHungarianTutor.
- **Windows: the first AI call on a new PC can be slow.** Windows fetches some
  certificates the first time a program needs them, and that once took longer
  than Settings › AI waits for a test ("No answer in 30 s"). Test again: the
  second try answered in under two seconds.
- **AI calls that fail wait, then stop for the day.** A failed call is tried
  again after a wait that grows from 5 minutes to an hour; after six failures in
  a row, grammar pauses until tomorrow (or until you save Settings), and the tray
  menu says so. The checker holds exercises back while it can't be reached (for
  example, when your NanoGPT balance runs out).
- **Two .apkg files with a media file of the same name** (both ship `1.mp3`):
  imported one after the other, words from the second can get the first one's
  recording. A `.colpkg` (the whole collection) or AnkiConnect doesn't have this
  problem.
- **Grammar lessons are paced by your words.** By default, the card
  suggesting a new grammar lesson waits until you've met ten words or phrases
  per point, including the next point: after 10 cards for the first lesson,
  20 for the second, 40 for the third. You can start a lesson any time from
  the tray menu or change the number in Settings › Learning.
- **A home folder on a network share that stops answering stops the windows.**
  The word list is read and written on the same thread that runs the windows. On
  a local disk that takes a few milliseconds, but if your home folder is on a
  network share whose server has gone, the windows and the tray menu stop
  answering. After 10 seconds DAHungarianTutor asks, in a window of its own,
  whether to wait or quit; when the share answers again, the question goes away
  by itself. If the share isn't answering when DAHungarianTutor starts, it says
  so and doesn't start. On some shares (NFS mounted "hard", the usual way) the
  system doesn't let a program end while it waits for the share, even from a
  system monitor: then Quit takes effect, and DAHungarianTutor's windows go,
  once the share answers. Everything else that can wait (downloads, AI calls,
  desktop checks, imports, Piper) runs apart from the windows with a time limit,
  and quitting never waits for it.

## Licences and credits

DAHungarianTutor is free software under the GNU General Public License, version
3 or later ([LICENSE](../LICENSE)). The data it ships from others keeps its own
licence: the deck's meanings (Wiktionary's contributors) and example sentences
(Tatoeba's contributors), the native speakers' recordings (Wikimedia Commons),
the computer voices made for the deck (Microsoft's MAI-Voice 2.1), the pictures (Google's Noto Emoji), the word tables (wordfreq) and the FSI course
(public domain). [docs/credits.md](credits.md) credits them and says which file
is under which licence. The AppImage also carries Qt, FFmpeg, Python and its
libraries, Hunspell and other components, each under its own licence, listed in
`THIRD-PARTY-NOTICES.md` inside it.

## Reporting problems

A wrong answer, a card that's wrong, an import that goes wrong: open an issue at
<https://github.com/DigitalArchon/DAHungarianTutor/issues>. Issues are public, so
leave your keys and anything private out. A security problem goes privately
instead: see [SECURITY.md](../SECURITY.md).
