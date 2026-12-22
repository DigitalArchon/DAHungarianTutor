<!-- SPDX-FileCopyrightText: 2026 Digital Archon -->
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Changelog

What each version of DAHungarianTutor brought, newest first.

## 1.0.0b10 (tenth public beta)

- **Safeguards so the libraries' reporting can't be switched on.** The
  tutor has no usage statistics, analytics or crash reporting, and has never
  sent any, but some of the libraries it uses could have been switched from
  outside to send telemetry: by a setting in your
  environment (OpenTelemetry's `OTEL_…`, Sentry's `SENTRY_…` and the like) or
  by code that something on your computer adds to every Python program. As it
  starts, the tutor now turns off the settings it knows of, for itself and
  the programs it runs, and refuses to start, saying why, if known telemetry
  code was loaded into it first. Its build checks that no known reporting
  package ships. `DAHungarianTutor.AppImage --check-telemetry` reports what it
  can see in a running copy; it can't prove that nothing else on your
  computer reports ([No telemetry](docs/security-and-privacy.md#no-telemetry)).
- **Requests no longer describe your computer.** Anthropic's library added
  headers to every request naming your operating system, your processor and
  the versions of Python and of itself, and requests to AnkiConnect named
  the version of Python. Every request now carries the tutor's name and
  nothing more, and Anthropic's library no longer traces its calls.
- **Links open with your own settings.** The links in Settings › Add-ons
  start your browser with your own environment rather than the tutor's, and
  from the AppImage without its private libraries.
- **Security fixes in the libraries the tutor uses:** httpx2 and httpcore2
  2.18.1, which carry the requests to Anthropic (three advisories, none of
  which the tutor's requests could reach), and setuptools 84.1.0 for
  building the AppImage.

## 1.0.0b9 (ninth public beta)

- **Clearer voices by default with a NanoGPT key.** Speech has a new setting,
  **Automatic**, and it is now the default: with a NanoGPT key, sentences that
  have no recording are read by NanoGPT's voices (Microsoft MAI-Voice), which
  are much easier to understand than Piper's, for about a tenth of a cent a
  sentence. Without a key, Piper reads them as before. Settings that had Piper
  (every earlier install saved it, chosen or not) move to Automatic once, and
  the app says so; choose Piper in Settings › Audio › Speech to keep it.
- **Another speaker when Piper has no other voice.** With only Imre ticked,
  **Next speaker** (Ctrl+Shift+Space) had nothing else to offer, however hard
  the sentence was to make out. With a NanoGPT key it now offers one of
  NanoGPT's voices, asking first: **Make it**, **Always**, or **No, free voices
  only**. The Speakers list shows them too, saying they're paid for with your
  key. **Settings › Audio › Another speaker** chooses between asking, making
  one without asking, and free voices only.
- **Tooltips stay open at sizes other than 100%** (Settings › Lesson window ›
  Size) on Wayland desktops such as KDE Plasma. Qt placed them, and drop-down
  lists, at the wrong spot: at 120% a tooltip opened right on the pointer and
  closed at the smallest movement; at 200% a list opened far above its box.
  Both now open where they do at 100%.
- **Clearer buttons on a grammar lesson's first page.** **Mark lesson
  complete** and **Mark lesson Known** (it was **Mark all Known**) now sit
  together under the lesson's status line, and **Mark point Known** (it was
  **Mark Known**) under the list of points it marks. Side by side in one row,
  it wasn't clear which marked the lesson and which only the chosen point.

## 1.0.0b8 (eighth public beta)

- **Grammar lessons: Mark complete.** On a lesson's first page, beside Mark
  all Known. Use it when you've studied a lesson and want to be quizzed on
  it: the lesson counts as done and its points start coming up for review
  in your usual lessons straight away. **Known** still means a point is
  never asked again. **Undo complete** takes the mark back.
- **New grammar could stop for good.** New grammar waits while fewer than
  80% of your recent grammar answers are right. Answers on a point you then
  marked Known still counted, and since that point is never asked again,
  they could never be made up. Points marked Known or taken out of lessons
  no longer count.
- **Next says when only extra practice is left.** Once you've met the day's
  new words and nothing is due, Next brings back cards you've already met,
  ahead of their time. A line under the lesson now says so, once a day, with
  when the next review is due and where to get more new words
  (Settings › Learning › New words).
- **Fewer repeats in extra practice.** It picks among the cards you haven't
  seen for longest, so the same few no longer come back every few cards.

## 1.0.0b7 (seventh public beta)

- **Silence, beside Pause in the tray menu.** For 1 hour, 3 hours, until
  tomorrow or until you resume: lessons keep falling due, but none pops up.
  They wait in the tray, the icon's badge counts them, and the next lessons
  you open catch you up on them. A crossed-out bell in the corner of the
  tray icon shows that the tutor is silenced.
- **Snoozed and held-back lessons are all kept.** There used to be a limit
  (10 by default), past which the oldest was dropped; it is gone, and so is
  its setting under Settings › Schedule. The badge turns red at 5 as before.
- A lesson held back or snoozed while an import was running could be lost;
  it now waits in the tray like any other. Catching up from the tray only
  counts a held-back lesson once there is something to show.

## 1.0.0b6 (sixth public beta)

- **Lessons come while you watch something in a window.** A video playing
  used to turn a lesson into a notification that was easy to miss, and five
  minutes without touching the mouse counted as being away. Now only
  fullscreen holds a lesson back, and it pops up within about a minute of
  leaving fullscreen. The tray icon's tooltip says when one is waiting. A
  video counts as watching when its player says it's playing; something
  that only keeps the screen awake no longer does.
- **Fullscreen on other Wayland desktops.** GNOME and other Wayland
  desktops besides Plasma don't tell apps what is fullscreen, so the tutor
  asks the media players that are running: one that says it's fullscreen
  holds the lesson back. Otherwise the lesson comes.
- **No more lesson notifications**, and so no setting **Notification
  becomes the window after**. Do Not Disturb still holds lessons back
  quietly, and a locked screen or being away still makes them wait. On
  Windows, Settings explains how to open a lesson from the tray icon.
- **Grammar lessons can be read straight through.** **Read it** on a
  lesson's first page goes through its pages without questions and on into
  the next lesson. In a lesson you've started, **Skip the questions** at a
  stop, the last one too, carries on reading; answers you've given count,
  and the rest wait on the lesson's first page. A finished lesson's button
  now says **Take it again**, since it asks the questions.
- A lesson waiting for you stays on schedule when the clock is set back.

## 1.0.0b5 (fifth public beta)

- **Welcome** brings the AI key, offline voice and add-ons together on the
  first start. Try a lesson as soon as the cards are ready or finish setup
  later in Settings.
- **Verb endings** has four new everyday examples. Compare *Nem találok taxit*
  (I can't find a taxi) with *Nem találom a taxit* (I can't find the taxi).
  Try *Holnap Londonba repülök* (I'm flying to London tomorrow) and *Nem
  mondok semmit* (I'm not saying anything). The taxi and travel examples
  ask questions when you practise addressing someone.
- **Saved practice** keeps your progress and uses the revised examples.
  The trainer drops one verb, *felel* (answer). Its old drills are paused
  and mistakes on it no longer keep an ending in **My weak endings**.
- **New sentence with AI** asks for everyday sentences and leaves out
  pronouns unless needed for contrast. The checker sees the same person
  and time as you. Both models’ suggested answers are checked against the
  trainer’s forms. A hidden explanation, or *mégy* offered beside *mész*,
  no longer costs you a usable sentence.

## 1.0.0b4 (fourth public beta)

- **Verb endings** (tray menu › Verb endings…) is a new trainer for the
  endings of verbs. Its 17 stages go from *I* (*tanulok*) through the other
  people, verbs in *-ik*, *látok egy buszt* (I see a bus) against *látom a
  buszt* (I see the bus), *I … you* (*látlak*), the past, *would*, commands,
  *can* and *must*. Type the ending or the whole word, choose it, change who
  does it, say who a form is about, or listen for it. A miss comes back with
  its table of endings, then without. Choose 10, 20 or 50 questions, five
  minutes, or until you stop; a quick drill, your weak endings, one verb, or
  a test without help. It works offline, speaks each form with the voice
  you've chosen, and keeps its own progress: your grammar lessons and Known
  marks don't change. Forms you missed can be added to your usual lessons.
  With an AI key, **New sentence with AI** puts the same form in a fresh
  sentence, and **Ask a question** asks the tutor about an answer.
- New grammar now starts only in the grammar lessons (tray menu › Grammar
  lessons). The lessons that pop up practise what you've met there; they no
  longer open a new grammar point by themselves with the lesson's pages
  squeezed into one card. The greeting and reply cards still open on their own.
- A card in your usual lessons opens the next grammar lesson when you're
  ready. Once you've tried a question, the card can remind you from the
  next day how many are left, even after a low score. It appears at most
  once a day.
- To finish a grammar lesson, answer each point's questions correctly on
  your own or mark that point **Known**. You can combine the two. Undoing
  a Known mark keeps your independent answers. Lessons you had already
  finished stay done.
- Choose **Remaining questions** to finish now. When a point comes up in
  your usual lessons, its remaining questions come first, in writing.
  Answering them on your own there counts too.
- The card for your first grammar lesson now comes after your first ten
  cards. It waited for ten nouns, verbs and adjectives, and the tenth of those
  is the 136th card: someone following the pop-ups wasn't sent to a lesson in
  their first six weeks. Later lessons' cards are paced by all the words and
  phrases you've met, ten per point.
- A grammar lesson's questions now come back in your usual lessons whether or
  not you know their words yet. They used to wait for each word to be Known or
  remembered for a week, so a beginner who had taken eight lessons was asked
  almost none of their grammar again. Each question gives its word with its
  English. Exercises the AI writes still use only words you know.
- A grammar point that keeps going right is no longer practised ahead of its
  time. Before any lesson was taken, the two-choice greeting questions were
  asked about six times a day, ahead of words due and new words. Now a point
  is practised early only while it has a question you haven't been asked, or
  you've missed one of your last three answers on it.
- In a grammar question, the other form of an ending is now wrong:
  *hölgyhoz* for *hölgyhöz*, *kertunk* for *kertünk*, *liftból* for
  *liftből*. These were shown as accent mistakes and scheduled as remembered,
  while *hölgyhez* was wrong. The tutor says which form you typed.
- A typing slip on a word or phrase card (*Szisztok!*, *thnak you*) is asked
  again once without showing the answer, when no AI grader is set up. Every
  such slip used to be a miss.
- A word said to someone else is no longer taken for "another word that means
  that too": *Viszontlátásra!* (polite) typed for the informal *Sziasztok!*
  is a miss.
- The two-choice questions no longer end in "??", and a reply card's
  explanation no longer mentions a choice that wasn't offered.
- In a grammar lesson, a question you miss or answer with help comes back at
  the end of the same round: after a miss with its endings shown, then once
  more without. A lesson used to end "You answered 3 of 3 right. You have 3
  of 15 questions left" and needed two more rounds.
- After you've read a lesson, its summary no longer tells you to start the
  lesson.
- **Grammar lessons** in the tray menu opens the next lesson when the one
  you were on is done, not the finished one.
- Cards no longer use grammar-book words: 144 said "infinitive",
  "accusative", "imperative" and the like, in 225 places. They now say what
  the grammar lessons say: "to eat (the -ni form)", "őt (object)", "command
  form". Words from the FSI course that showed a label as part of the
  Hungarian (*azt (accusative)*, *adjon (imperative)*) show the word alone.
  Your progress on them is kept.
- *három hete* (three weeks ago) no longer comes between seven and eight. A
  phrase follows its words, and it was placed there for *hét*; among the
  first steps, only a phrase that uses its words as their cards have them
  goes in.
- The very first start adds the cards and recordings in about 10 seconds
  instead of about 55 (on the machine they were timed on): the app's own
  recordings are no longer flushed to the disk one by one but together, and
  the step that matches words to their notes looks each one up directly.
- Any page of any grammar lesson can be read at any time: a lesson's first
  page lists its pages, and choosing one opens it without questions. The
  pages could only be reached through the lesson's questions, even in a
  lesson marked Known.
- Alphabet practice says a letter's name when you choose the letter, not
  only when you press **Hear letter name**. **Mute letter names** stops that,
  and is remembered. **Show sound** now opens one box under itself with how
  the letter sounds and its example; the name's button used to sit in the
  middle of what it opened.
- The card for the next grammar lesson also comes once the grammar you've
  begun has gone right for a week, whatever the number of words met. Paced by
  words alone, a learner whose new words had slowed waited 17 days for the
  next lesson with every grammar answer right.
- The AI builds its exercises on words you're learning as well: one whose
  last three answers were right, past its first day, counts like a word
  marked Known or remembered for a week.
- New words now keep a share of each day's cards: at least 15%, up to the
  day's number, even while reviews are waiting (Settings › Learning). Reviews
  used to come first without limit, and after the first few days every card
  was a review. With more than a day's worth of reviews waiting, the share
  gives way until you've caught up, and once a day a line under the lesson
  says how many are waiting and that **Next** catches you up.
- In a grammar lesson, a question that comes back is counted apart ("trying
  again: question 1 of 2"), so the lesson's own count stays the same.
- The AI writes extra grammar exercises once you know 5 nouns and verbs.
  It used to start at any 5 known words: with only greetings known, nearly
  every sentence it wrote opened with *Igen*, *Nem*, *Bocsánat* or *Szia*.
- An exercise the AI writes as a translation no longer shows "Translate into
  Hungarian:" as part of the sentence, above the lesson's own "Say it in
  Hungarian".
- When the AI grader explains a wrong answer, the app's own note on the
  ending typed is no longer shown above it saying the same thing.
- A grader's explanation in which the model corrects itself halfway is not
  shown; the verdict and the right answer are.
- **Mark all Known** on a grammar lesson's first page marks every point of the
  lesson.
- With an AI key, the AI now writes extra exercises only for grammar you've met
  in its lesson, to check you still have it: first, and more, for a point
  missed in one of your last five answers. It no longer writes ahead for points
  you haven't met, and a lesson asks only its own checked questions.
- Grammar's default share of reviews has changed from 70% to 30%. The tutor
  updates profiles still at 70% once and tells you where to change it in
  Settings › Learning. A choice you save during startup takes priority.
  If the update can't be saved, the tutor tells you and retries next time.
- The 14 grammar lessons now include 197 offline exercises. Each point opens
  with questions on fresh examples. The first lesson uses short sentences
  and practises all three endings for going up to someone or something.
  Present-tense practice covers all six persons, and the I form with each
  of its endings (*beszélek*, *ülök*, *lakom*). The 'the' verb forms are
  asked for he or she, we, you (several) and they too, and there are
  questions on *-ot*, *-ök*, "their", a command to several people, the past
  for they and you (several), and "would" beyond I and you.
- Two hints no longer point to a wrong form (*Bejöhetek?*, *tőlem*), and no
  sentence is asked in two lessons.
- The "would" page lists the forms for all six persons, and the past page
  the endings for verbs like *tanul*, so no question asks for an ending its
  lesson hasn't shown.
- A blank's instruction now says "the whole word, or all the letters you add
  to the word given". For *olvassa* that's *-sa*, though the ending taught
  is *-ja*.
- A word typed correctly is never corrected. *Házról házra járunk ma*, with
  one word too many, was told *házról* should be *házra*.
- A wrong ending on *Budapest* or another town that takes the "on" endings
  is explained as the lesson teaches it: *Budapestre* means "to Budapest",
  *Budapesten* "in Budapest". *Budapestről* can mean "from Budapest"
  or "about Budapest". When the sentence doesn't make the meaning clear,
  the tutor shows both.
- **Just the questions** skips the reading. After a miss, the reminder
  appears on that question when it returns. The summary shows automatic
  reminders separately from hints you asked for.
- Each built-in grammar exercise has a hint and an explanation. When you
  can type just the ending, further hints reveal that ending letter by letter.
- Form drills also start with a reminder. Assisted answers count as practice.
- The tutor checks a mistaken verb or owner's ending against the Hungarian
  dictionary before naming the form. If you type a whole sentence, it checks
  the word you put in the blank.
- A verb's ending is no longer explained as a noun's. *Számolnál* typed for
  *számolnak* was told it "means 'at (someone's)'", in dictation and for verbs
  such as the future's *fognak*; earlier versions said it of every verb. A
  dictation now gets the same note as the written exercise, for a verb and
  for an owner's ending (*kávéd* for *kávém*).
- An ending is explained only when the dictionary reads the word that way.
  *Nagyra* typed for *nagyon* (very) is no longer told it "means 'onto'". A
  word that can be read two ways, such as *várnak* (they wait, or for the
  castle), is explained only where it's the word the exercise practises.
  When the dictionary can't tell what a word is, the note is left out.
- A wrong form of *fog* in a sentence about the future is told that *fog*
  makes the future with the present-tense endings.
- The dictionary stays loaded while a question is on the screen, and is let
  go five minutes after the last one, giving back about 16 MB. The next lesson loads
  it again in a tenth of a second.

## 1.0.0b3 (third public beta, with a Windows preview)

- Windows 11 users on x64 PCs can run lessons from the system tray, ask for a
  lesson with Ctrl+Alt+H, and start the tutor at login.
- Move progress between Linux and Windows with Profile backup. Speech engines
  and stored AI keys stay on their original computer.
- A new grammar point's first lesson shows how the point works (its endings and
  forms) before you answer, in pop-up lessons and when you go straight to a
  grammar lesson's questions: the present tense asked for 'they' with the
  -nak/-nek endings out of sight under More.
- Marking a grammar point Known opens the points that build on it, and stops
  its own exercises and drills.
- Grammar lessons ask each point's own examples in the order the lesson
  teaches them. An answer is saved before you switch to another lesson, and if
  finishing a lesson can't be saved, it says so and offers to try again.
- A hint in Grammar lessons counted twice against your answer; it counts once.
  Time spent reading the rule before you start typing no longer counts as
  slow.
- Questions say what they need: who does it, which words to use. After you
  answer, the blank is shown filled in with the whole word, and another right
  form typed in the whole sentence counts too (utazom or utazok).
- Clearer course pages and rules: the words for the six people, -nak/-nek
  turning a final a or e into á or é, könyvet like könyvek, and more.
- A grammar point is asked as a dictation only once you've recalled it in
  writing. A card whose recording file is missing is asked another way; a
  story's dictation is shown to read, without a score, and waits a day.
- A story question the book gives no answer to shows the story's text, to check
  your answer against and mark it yourself when there is no grader.
- "I don't know" explains even when its miss could only be saved on the second
  try, and a sentence read and closed with Next when nothing else was due is
  counted once, not twice.
- The lesson window stays on the screen when an explanation or More opens below
  it: on a laptop-sized screen its buttons used to end up below the taskbar.
- In conversation practice, the reply box has the cursor when a scene starts
  and after each turn, so what you type answers the character.
- The word list's search hint stays visible on laptops and at larger font
  sizes.
- The Windows installer isn't signed: README and the manual say how to unblock
  it, or get past Windows' warning.

## 1.0.0b2 (second public beta)

- **Hungarian letters everywhere you type Hungarian**: the á é í ó ö ő ú ü ű
  buttons are now under grammar lesson questions, Ask a question, and the
  Hungarian boxes of the word list's and the exercise review's Edit dialogs, as
  they were in the pop-up lessons and conversation practice. In an Edit dialog,
  Alt and a vowel in a Hungarian box now types the letter rather than jumping to
  another field.
- **The useful expressions in the textbook's order**: MagyarOK 1's useful
  expressions come chapter by chapter, the first chapter's classroom phrases
  ("Nem beszélek magyarul.") first, instead of waiting for their rarer words.
- **Words: one row a word, or every copy**: a word that is in several decks is
  one card, and one row in Words. **Show all copies** lists each deck's copy, to
  compare what each says.
- **167 new cards**: the essential verbs with their prefixes (rábeszél,
  utánajár, beszól…) and everyday words and patterns a beginner meets early
  (olyan…, mint; részt vesz; apuka…), written for the app like the rest of the
  deck.
- **Every word and example sentence can be heard**: the deck's words without a
  native speaker's recording have two natural computer voices (Réka and
  Levente, Microsoft's MAI-Voice 2.1), and every example sentence has one, each
  checked by listening back. A play mark before an example (in More, and in
  Words) plays it.
- **Every meaning on one card**: a word spelt like another (*fél*: to be afraid,
  and half; *fog*: to hold, and tooth; *vár*: to wait, and castle) is one card
  that gives every meaning a learner will meet, with a note on telling them
  apart, instead of a meaning missing or a second card turning up later. 44 of
  the deck's cards gained a meaning.
- **Unchecked recordings are marked**: a computer voice a transcriber couldn't
  hear back as written has a red mark until a person has checked it.
- **Everyday words sooner**: words for people, work, the town and the day
  (főnök, fodrász, pályaudvar, tegnapelőtt, esernyő…) now come among the first
  words instead of after the 2,500th.
- **MagyarOK A1+ & A2+ and the Essential Verbs PDF are no longer imported**: we
  wrote our own, more detailed cards for their words (the new cards above), with
  our own examples and recordings, so they aren't needed. Found in the add-ons
  folder, they are left alone, and the import says why. If you imported them
  before, they are taken out once the app's own cards for their words are in:
  your progress on words both have carries over, a copy of your word list from
  before is kept in `backups/before-retired-add-ons/`, and the app tells you
  once what went.
- **The Hungarian Dictionary only gives recordings**: it adds native speakers'
  recordings to the words you have, and none of its words become cards.
- **Your corrections stay with shared words**: a word in several decks keeps
  the meaning you gave it (Edit) and the answers the grader accepted, also
  when it joins one of DAHungarianTutor's own cards or the deck you corrected
  it in is removed. A word you took out of lessons stays out, and once you
  bring it back it stays back.
- **A quick upgrade**: an upgrade that combines words found in several decks
  takes under a second, even with every add-on imported (it took half a
  minute, long enough for the app to give up at startup). Without a system
  tray, its notes are shown one under another instead of replacing each
  other.
- **More answers count**: other English answers in the first steps (and
  the price question has its blank again), coffee orders from the first steps
  at both of the café's prompts, a word's secondary meanings from its notes, and
  English requests with or without a comma. An ending is graded with the
  spelling the finished Hungarian word uses.
- **Smaller fixes**: Hungarian sounds such as *ssz* are underlined as one;
  Ctrl+Space compares two recordings whenever both are there; the first
  grammar explanations are clearer, and wrapped examples stay in their lists;
  the Short Stories deck's *jég* means ice; four example sentences' English now
  says what their Hungarian does; the red mark on an unchecked recording says
  why when clicked, and "Remove this deck" counts every word that would go.
  About credits the computer voices.

## 1.0.0b1 (first public beta)

The first public version. It works and is well tested, but its Hungarian hasn't
yet been checked by a native speaker: corrections are welcome in the
[issues](https://github.com/DigitalArchon/DAHungarianTutor/issues).

- **Lessons that come to you**: a short lesson pops up from the tray a few times
  an hour. Typed answers are marked at once, and spaced repetition (FSRS) decides
  what comes back. There are listening lessons, **Next** for a few in a row,
  **I don't know**, **Explain** and **Ask a question**, and a recording of
  yourself to compare.
- **Its own deck**: the first steps and 4,000 words in the order a learner needs
  them, each with its meaning, endings, notes and example sentences. 1,750 have a
  native speaker's recording, and 562 have a picture. The **FSI course's** words
  and basic sentences come built in, with their recordings.
- **Grammar**: 14 grammar lessons in plain words, with questions as you go, and
  grammar questions in your lessons from a 32-point syllabus, built from words
  you already know.
- **Alphabet practice**: all 44 letters with their sounds and examples, to browse
  or to test yourself.
- **Conversation practice**: a scripted café scene that works offline, and, with
  an AI key, situations played by an AI character while a teacher corrects you.
- **AI if you want it** (Anthropic, NanoGPT or OpenRouter): more grammar
  exercises, each checked by a dictionary and, when your keys reach one, by a
  second model; grading of free answers; explanations. Everything else works
  without a key, offline.
- **Speech**: native recordings first, then Piper offline (downloaded only if
  you say yes), or voices through NanoGPT or Azure.
- **Add-ons and Anki decks**: free decks and courses you own, imported from a
  folder, each a deck of its own, keeping your Anki progress. For the add-ons it
  knows, DAHungarianTutor says how many fixes it has for their cards and asks
  whether to use them. A deck you imported can be removed again.
- **Not getting in the way**: no lessons while you're away, during a film or a
  game, or in Do Not Disturb; a pause; a global shortcut for a lesson on demand;
  a size setting up to 200%.
- **Backups**: export your profile, and restore it here or on another computer.
- **The AppImage** builds reproducibly, carries the licences and notices of
  everything in it, and says its version and commit (`--version`).
