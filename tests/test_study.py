# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
import random
from datetime import UTC, datetime, timedelta

from conftest import core100, easy, magyarok
from dateacher import db, lessons, selector, srs
from dateacher.anki import importer

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


class NoMedia:
    def media_bytes(self, name):
        return None


def setup(conn, tmp_path):
    notes = [magyarok(1, "kutya", "~k", "dog"), magyarok(2, "macska", "~k", "cat"),
             core100(3, "kutya", "dog"), easy(4, "Ház", "House")]
    importer.import_notes(conn, notes, NoMedia(), tmp_path / "m", now=NOW)


def sched():
    return srs.make_scheduler(fuzz=False)


def answer(conn, choice, text, when):
    lesson = lessons.build(conn, choice.item_id, new=choice.new)
    lesson.shown_at = when
    return lesson, lessons.record(conn, lesson, text, sched(), now=when)


def test_new_words_come_in_intro_order_then_their_other_direction(conn, tmp_path):
    setup(conn, tmp_path)
    c = selector.next_item(conn, NOW, mix=5, rng=random.Random(1))
    assert c.new
    lesson, done = answer(conn, c, "kutya", NOW)
    assert lesson.hu == "kutya" and lesson.mode == "new"
    # Straight after, the EN->HU direction is due.
    c2 = selector.next_item(conn, NOW + timedelta(minutes=15), 5, exclude=c.item_id)
    assert not c2.new
    l2 = lessons.build(conn, c2.item_id)
    assert l2.mode == "en_hu" and l2.prompt == "dog"


def test_daily_new_word_limit(conn, tmp_path):
    setup(conn, tmp_path)
    c = selector.next_item(conn, NOW, mix=1)
    assert c.new
    answer(conn, c, "kutya", NOW)
    soon = NOW + timedelta(minutes=20)
    for _ in range(4):
        c = selector.next_item(conn, soon, mix=1)
        assert not c.new                      # today's one new word is used up
        answer(conn, c, "x", soon)
    assert selector.counts(conn, soon)["new_today"] == 1
    tomorrow = NOW + timedelta(days=1)
    conn.execute("UPDATE items SET due_at=? WHERE fsrs_state IS NOT NULL",
                 ((tomorrow + timedelta(days=5)).isoformat(),))
    assert selector.next_item(conn, tomorrow, mix=1).new


def test_known_words_are_never_chosen(conn, tmp_path):
    setup(conn, tmp_path)
    for vid, in conn.execute("SELECT id FROM vocab").fetchall():
        lessons.set_known(conn, vid, True)
    assert selector.next_item(conn, NOW, mix=10) is None


def test_ratings_from_results(conn, tmp_path):
    setup(conn, tmp_path)
    c = selector.next_item(conn, NOW, 5)
    answer(conn, c, "kutya", NOW)
    item = conn.execute("SELECT id FROM items WHERE direction='en_hu' AND fsrs_state IS NOT NULL"
                        ).fetchone()[0]
    lesson = lessons.build(conn, item)
    lesson.shown_at = NOW
    assert lessons.record(conn, lesson, "kutyá", sched(), NOW).grade.result == "accent"
    assert lessons.record(conn, lesson, "kutya", sched(), NOW).rating == srs.Rating.Good
    lesson.hints = 1
    assert lessons.record(conn, lesson, "kutya", sched(), NOW).rating == srs.Rating.Hard
    assert lessons.record(conn, lesson, "ló", sched(), NOW).rating == srs.Rating.Again
    results = [r[0] for r in conn.execute("SELECT result FROM reviews ORDER BY id")]
    assert results == ["introduced", "accent", "correct", "correct", "wrong"]


def test_a_words_other_direction_doesnt_follow_its_review(conn, tmp_path):
    setup(conn, tmp_path)
    kutya = conn.execute("SELECT id FROM vocab WHERE key='kutya'").fetchone()[0]
    hu_en, en_hu = (conn.execute("SELECT id FROM items WHERE ref_id=? AND direction=?",
                                 (kutya, d)).fetchone()[0] for d in ("hu_en", "en_hu"))
    answer(conn, selector.Choice(hu_en, True, "new"), "kutya", NOW)
    later = NOW + timedelta(days=30)                            # both due
    lesson = lessons.build(conn, hu_en)
    lesson.shown_at = later
    lessons.record(conn, lesson, "dog", sched(), later)           # reviewed HU -> EN
    for seed in range(5):
        c = selector.next_item(conn, later, mix=5, exclude=hu_en, rng=random.Random(seed))
        assert c.item_id != en_hu                   # "dog" would be answered from the screen
    conn.execute("UPDATE vocab SET known=1 WHERE id != ?", (kutya,))
    c = selector.next_item(conn, later, mix=5, exclude=hu_en)
    assert c.item_id == en_hu                       # nothing else: then it comes


def test_a_dictation_stands_in_for_hu_en_only(conn, tmp_path):
    importer.import_notes(conn, [core100(1, "kutya", "dog")], NoMedia(), tmp_path / "m",
                          now=NOW)
    conn.execute("UPDATE vocab SET audio='[\"kutya.mp3\"]'")
    items = dict(conn.execute("SELECT direction, id FROM items").fetchall())
    assert lessons.build(conn, items["hu_en"], listen=True).mode == "listen"
    assert lessons.build(conn, items["en_hu"], listen=True).mode == "en_hu"


def test_a_new_word_copied_without_its_accents_comes_back_soon(conn, tmp_path):
    importer.import_notes(conn, [magyarok(1, "kör", "~ök", "circle")], NoMedia(),
                          tmp_path / "m", now=NOW)
    lesson, done = answer(conn, selector.next_item(conn, NOW, 5), "kor", NOW)
    assert lesson.mode == "new" and done.grade.result == "accent"     # kor isn't kör
    assert done.rating == srs.Rating.Again and done.result == "introduced"


def test_a_right_answer_rated_hard_still_leaves_the_short_steps():
    # Slow, a hint or an accent slip: FSRS would repeat the step for good.
    state, t = None, NOW
    for _ in range(2):
        out = srs.review(sched(), state, srs.Rating.Hard, t)
        state, t = out.card.to_json(), out.due
    assert out.card.state == srs.State.Review and out.due - NOW > timedelta(days=1)
    missed = srs.review(sched(), state, srs.Rating.Again, t)          # then forgotten
    assert missed.card.state == srs.State.Relearning
    back = srs.review(sched(), missed.card.to_json(), srs.Rating.Hard, missed.due)
    assert back.card.state == srs.State.Review


def test_an_answer_is_timed_from_the_first_key_and_a_longer_one_has_longer(conn, tmp_path):
    setup(conn, tmp_path)
    answer(conn, selector.next_item(conn, NOW, 5), "kutya", NOW)
    item = conn.execute("SELECT id FROM items WHERE direction='en_hu' AND fsrs_state IS NOT NULL"
                        ).fetchone()[0]

    def rating(typing_s, answer="kutya"):
        lesson = lessons.build(conn, item)
        lesson.accepted = [answer]
        lesson.shown_at = NOW - timedelta(minutes=3)         # the pop-up waited unnoticed
        lesson.started_at = NOW
        lesson.submitted_at = NOW + timedelta(seconds=typing_s)
        late = lesson.submitted_at + timedelta(seconds=30)    # the grader's wait, then saved
        return lessons.record(conn, lesson, answer, sched(), late).rating

    assert rating(18) == srs.Rating.Good
    assert rating(25) == srs.Rating.Hard
    sentence = "Megyek a boltba, mert kenyeret akarok venni."
    assert rating(40, sentence) == srs.Rating.Good
    assert rating(70, sentence) == srs.Rating.Hard


def test_hint_reveals_one_letter_at_a_time(conn, tmp_path):
    setup(conn, tmp_path)
    c = selector.next_item(conn, NOW, 5)
    answer(conn, c, "kutya", NOW)
    item = conn.execute("SELECT id FROM items WHERE direction='en_hu'").fetchone()[0]
    lesson = lessons.build(conn, item)
    assert [lesson.hint(), lesson.hint()] == ["k…", "ku…"]


def test_flag(conn, tmp_path):
    setup(conn, tmp_path)
    lessons.flag(conn, 1, "odd definition")
    assert tuple(conn.execute("SELECT reason, note FROM flags").fetchone()) == (
        "user", "odd definition")


def test_seed_from_anki_history_is_a_review_card():
    from dateacher.anki.model import Review
    reviews = [Review(1_764_000_000_000, 3, 0, -600), Review(1_764_000_700_000, 3, 0, 1),
               Review(1_764_100_000_000, 3, 1, 4)]
    card = srs.seed_from_anki(sched(), reviews, 4, NOW)
    assert card.stability and card.due > datetime.fromtimestamp(1_764_100_000, UTC)


def test_seed_without_history_uses_interval():
    card = srs.seed_from_anki(sched(), [], 20, NOW)
    assert card.stability == 20 and card.last_review == NOW - timedelta(days=20)
    assert srs.seed_from_anki(sched(), [], 0, NOW) is None


def test_a_word_known_one_way_is_learnt_the_other_way(conn, tmp_path):
    # Anki has a history for the HU→EN card only.
    ms = int(NOW.timestamp() * 1000)
    day = 86_400_000
    known = magyarok(9, "alma", "~k", "apple",
                     reviews=[(ms - 30 * day, 3, 0, 1), (ms - day, 3, 1, 30)])
    importer.import_notes(conn, [known, magyarok(10, "körte", "~k", "pear")], NoMedia(),
                          tmp_path / "m", now=NOW)
    c = selector.next_item(conn, NOW, mix=5, rng=random.Random(1))
    item = conn.execute("SELECT direction, ref_id FROM items WHERE id=?",
                        (c.item_id,)).fetchone()
    word = conn.execute("SELECT hu FROM vocab WHERE id=?", (item["ref_id"],)).fetchone()[0]
    assert c.new and (word, item["direction"]) == ("alma", "en_hu")


def test_a_review_card_without_a_log_is_seeded_from_its_interval(conn, tmp_path):
    importer.import_notes(conn, [magyarok(11, "szilva", "~k", "plum", ivl=40)], NoMedia(),
                          tmp_path / "m", now=NOW)
    row = conn.execute("SELECT fsrs_state, introduced_at FROM items WHERE direction='hu_en'"
                       ).fetchone()
    assert row["fsrs_state"] and row["introduced_at"]


def test_a_word_whose_key_changes_keeps_its_row(conn, tmp_path):
    from dateacher import corrections
    importer.import_notes(conn, [magyarok(12, "kutyá", "~k", "dog")], NoMedia(), tmp_path / "m",
                          now=NOW)
    vid = conn.execute("SELECT id FROM vocab").fetchone()[0]
    lessons.set_known(conn, vid, True)
    corrections.set_fields(conn, vid, {"note": "Man's best friend."}, "user")
    # The deck fixed its typo.
    importer.import_notes(conn, [magyarok(12, "kutya", "~k", "dog")], NoMedia(), tmp_path / "m",
                          now=NOW)
    rows = conn.execute("SELECT id, key, known, note FROM vocab").fetchall()
    assert [tuple(r) for r in rows] == [(vid, "kutya", 1, "Man's best friend.")]


def test_a_word_that_merges_into_another_on_reimport_goes_unless_studied(conn, tmp_path):
    from conftest import fsi
    # One deck: a word joins another only within its own deck.
    first = [fsi(13, "kutya", "dog", deck="Words"), magyarok(14, "kutyá", "~k", "dog",
                                                            deck="Words")]
    importer.import_notes(conn, first, NoMedia(), tmp_path / "m", now=NOW)
    assert conn.execute("SELECT count(*) FROM vocab").fetchone()[0] == 2
    from dateacher import corrections
    typo = conn.execute("SELECT id FROM vocab WHERE key='kutyá'").fetchone()[0]
    corrections.set_fields(conn, typo, {"hu": "kutya"}, "ai-review")   # the review saw it too
    fixed = [fsi(13, "kutya", "dog", deck="Words"), magyarok(14, "kutya", "~k", "dog",
                                                            deck="Words")]
    r = importer.import_notes(conn, fixed, NoMedia(), tmp_path / "m", now=NOW)
    assert r.words_removed == 1
    assert conn.execute("SELECT count(*) FROM vocab_overrides").fetchone()[0] == 0
    assert [x[0] for x in conn.execute("SELECT key FROM vocab")] == ["kutya"]


def test_english_contractions_count_either_way():
    from dateacher.grader import grade
    assert grade("You are very welcome.", ["You're very welcome."], english=True).result == \
        "correct"
    assert grade("I don’t know", ["I do not know"], english=True).result == "correct"
    assert grade("I know", ["I do not know"], english=True).result == "wrong"


def test_what_is_due_comes_before_anything_new_and_is_counted(conn, tmp_path):
    setup(conn, tmp_path)
    assert selector.due_now(conn, NOW) == 0                  # all new: nothing owed
    c = selector.next_item(conn, NOW, mix=5, rng=random.Random(1))
    answer(conn, c, "kutya", NOW)                    # introduced: its other way is due now
    soon = NOW + timedelta(minutes=1)
    assert selector.due_now(conn, soon) == 1
    for seed in range(5):                            # new words wait: catching up comes first
        owed = selector.next_item(conn, soon, mix=5, exclude=c.item_id,
                                  rng=random.Random(seed))
        assert owed.reason == "due"
    answer(conn, owed, "kutya", soon)
    later = soon + timedelta(minutes=1)
    assert selector.due_now(conn, later) == 0
    assert selector.next_item(conn, later, mix=5, exclude=owed.item_id).new   # then new ones


def test_a_dictation_takes_the_sentence_without_its_commas():
    said = "Igen, beszélek angolul."
    lesson = lessons.Lesson(item_id=1, vocab_id=None, mode="listen", prompt="Listen",
                            instruction="", tag="", accepted=[said], english_answer=False,
                            hu=said, en="Yes, I speak English.", explanation="")
    for typed in ("igen beszélek angolul", "Igen – beszélek angolul!"):
        g = lessons.grade_answer(lesson, typed)
        assert (g.result, g.expected) == ("correct", "Igen, beszélek angolul.")
    assert lessons.grade_answer(lesson, "igen beszelek angolul").result == "accent"
    assert lessons.grade_answer(lesson, "igen beszélek").result == "wrong"
    lesson.mode = "grammar"                    # read, not heard: written as it should be
    assert lessons.grade_answer(lesson, "igen beszélek angolul").result == "wrong"


def test_dictations_dont_count_toward_the_grammar_gate(conn, tmp_path):
    from dateacher.grammar import syllabus
    syllabus.sync(conn, syllabus.load())
    item = conn.execute("SELECT id FROM items WHERE kind='grammar' LIMIT 1").fetchone()[0]
    for _ in range(6):
        conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, result, mode) "
                     "VALUES(?, 'x', 'x', 'wrong', 'listen')", (item,))
    assert selector.grammar_accuracy(conn) is None
    for _ in range(5):
        conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, result, mode) "
                     "VALUES(?, 'x', 'x', 'correct', 'grammar')", (item,))
    assert selector.grammar_accuracy(conn) == 1.0


def _know(conn, n):
    for i in range(n):
        conn.execute("INSERT INTO vocab(key, hu, en, known, created_at, updated_at) "
                     "VALUES(?, ?, 'x', 1, 'x', 'x')", (f"szó{i}", f"szó{i}"))


def test_a_grammar_point_opens_once_there_are_words_to_carry_it(conn, tmp_path):
    from test_grammar import add_ready, seed
    seed(conn, tmp_path)                                 # six words, none met yet
    vh, plural = add_ready(conn, "vowel_harmony"), add_ready(conn, "plural_k")
    mix = selector.Mix(new_words_per_day=0, grammar_ratio=1.0)
    assert selector.next_item(conn, NOW, mix) is None
    _know(conn, 10)
    c = selector.next_item(conn, NOW, mix)
    assert (c.item_id, c.new) == (vh, True)
    lesson = lessons.build(conn, vh, exercise_id=c.exercise_id)
    lesson.shown_at = NOW
    lessons.record(conn, lesson, "kórházban", sched(), NOW)
    add_ready(conn, "vowel_harmony")
    conn.execute("UPDATE items SET due_at='2099-01-01' WHERE id=?", (vh,))
    later = NOW + timedelta(days=1)
    # A new point would come before practising one ahead of its time: but not yet.
    assert selector.next_item(conn, later, mix).item_id == vh
    conn.execute("UPDATE vocab SET known=1")                   # 16 words: still under 20
    assert selector.next_item(conn, later, mix).reason == "early"
    conn.execute("INSERT INTO vocab(key, hu, en, known, created_at, updated_at) SELECT "
                 "'más ' || key, hu, en, 1, 'x', 'x' FROM vocab WHERE key LIKE 'szó%'")
    # Words enough, but vowel harmony was only introduced: not answered right since.
    assert selector.next_item(conn, later, mix).item_id == vh
    conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, result) "
                 "VALUES(?, ?, ?, 'correct')", (vh, db.iso(later), db.iso(later)))
    c = selector.next_item(conn, later, mix)
    assert (c.item_id, c.new) == (plural, True)


def test_grammars_draw_practises_a_point_before_overdue_words_a_few_times_a_day(conn,
                                                                                 tmp_path):
    from test_grammar import add_ready, seed
    seed(conn, tmp_path)
    _know(conn, 10)
    vh = add_ready(conn, "vowel_harmony")
    for _ in range(5):
        add_ready(conn, "vowel_harmony")
    conn.execute("UPDATE items SET fsrs_state=?, due_at=?, introduced_at=? WHERE id=?",
                 (srs.introduce(NOW).to_json(), "2099-01-01", NOW.isoformat(), vh))
    # A word overdue: on vocabulary's draw it comes first; on grammar's, the point
    # (ahead of its time) does, three times a day at most.
    word = conn.execute("SELECT id FROM items WHERE kind='vocab' LIMIT 1").fetchone()[0]
    conn.execute("UPDATE items SET fsrs_state=?, due_at=? WHERE id=?",
                 (srs.introduce(NOW).to_json(), NOW.isoformat(), word))
    words_first = selector.Mix(new_words_per_day=0, grammar_ratio=0.0)
    grammar_first = selector.Mix(new_words_per_day=0, grammar_ratio=1.0)
    assert selector.next_item(conn, NOW, words_first).item_id == word
    picked = []
    for _ in range(5):
        c = selector.next_item(conn, NOW, grammar_first)
        picked.append(c.item_id)
        conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, result) "
                     "VALUES(?, ?, ?, 'correct')", (c.item_id, NOW.isoformat(),
                                                   NOW.isoformat()))
    assert picked == [vh] * 3 + [word] * 2


def test_also_shows_only_meanings_the_card_doesnt_say_already(conn, tmp_path):
    """"Good morning." and "Good morning! (short form)" are the card's own "Good morning!"
    again: not shown under Also, but still right answers."""
    import json
    importer.import_notes(conn, [easy(5, "Jó reggelt!", "Good morning!")], NoMedia(),
                          tmp_path / "m", now=NOW)
    conn.execute("UPDATE vocab SET meanings=? WHERE key='jó reggelt'", (json.dumps(
        ["Good morning!", "Good morning.", "Good morning! (short form)", "Morning!"]),))
    item = conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                        "(SELECT id FROM vocab WHERE key='jó reggelt')").fetchone()[0]
    new = lessons.build(conn, item, new=True)
    assert new.explanation.startswith("Also: Morning!")
    recall = lessons.build(conn, item)
    assert "Also: Morning!" in recall.more
    assert lessons.grade_answer(recall, "good morning").result == "correct"


def test_only_real_words_count_toward_grammar(conn):
    """Greetings and set phrases met don't make a learner ready for grammar: nouns,
    verbs and adjectives do (and a word with no part of speech, unless a first step)."""
    rows = [("szia", "Szia!", ""), ("kutya", "kutya", "noun"), ("na", "na", "particle"),
            ("valami", "valami", ""), ("megy", "megy", "verb"), ("kettő", "kettő", "")]
    for key, hu, pos in rows:
        conn.execute("INSERT INTO vocab(key, hu, en, pos, known, created_at, updated_at) "
                     "VALUES(?, ?, 'x', ?, 1, 'x', 'x')", (key, hu, pos))
    assert selector.words_met(conn) == 3                 # kutya, megy, valami


def test_the_same_word_from_another_deck_is_never_introduced_again(conn, tmp_path):
    from conftest import easy
    importer.import_notes(conn, [easy(1, "ház", "house", deck="A"),
                                 easy(2, "ház", "house", deck="B")], NoMedia(),
                          tmp_path / "m", now=NOW)
    first, second = (conn.execute("SELECT id FROM vocab WHERE deck=?", (d,)).fetchone()[0]
                     for d in ("A", "B"))
    # Deck A's ház is being learned: started, remembered a day so far.
    conn.execute("UPDATE items SET fsrs_state='{\"stability\": 1.0}', due_at=? "
                 "WHERE kind='vocab' AND ref_id=?", ("2027-01-01T00:00:00+00:00", first))
    mix = selector.Mix(new_words_per_day=10)

    def new_words():
        picked = set()
        for _ in range(5):
            c = selector.next_item(conn, NOW, mix, rng=random.Random(3))
            if c and c.new:
                picked.add(conn.execute("SELECT ref_id FROM items WHERE id=?",
                                        (c.item_id,)).fetchone()[0])
        return picked

    assert second not in new_words()
    conn.execute("UPDATE vocab SET known=1 WHERE id=?", (first,))
    assert not new_words()
    conn.execute("UPDATE vocab SET known=0 WHERE id=?", (first,))
    conn.execute("UPDATE items SET fsrs_state='{\"stability\": 30.0}' "
                 "WHERE kind='vocab' AND ref_id=?", (first,))
    assert not new_words()


def test_a_lesson_already_open_when_the_built_in_deck_arrives(conn, tmp_path):
    importer.import_notes(conn, [easy(1, "ház", "house")], NoMedia(), tmp_path)
    lesson = lessons.build(conn, selector.next_item(conn, NOW, 10).item_id, new=True)
    importer.import_notes(conn, [easy(2, "ház", "house", deck="DATeacher")], NoMedia(),
                          tmp_path, builtin=True)
    lessons.record(conn, lesson, "ház", sched(), NOW)
    card, = conn.execute("SELECT * FROM study_vocab")
    assert lesson.vocab_id == card["id"]
    assert conn.execute("SELECT count(*) FROM reviews r JOIN items i ON i.id=r.item_id "
                        "WHERE i.ref_id=?", (card["id"],)).fetchone()[0] == 1


def _reviewed(conn, item, n, when):
    for _ in range(n):
        conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, result) "
                     "VALUES(?, ?, ?, 'correct')", (item, db.iso(when), db.iso(when)))


def test_new_words_keep_a_share_of_the_days_cards(conn, tmp_path):
    """Reviews came first without limit: a learner doing 35 cards a day met 10, 9, 6, 0,
    3, 0 and 2 new words in their first week, every card after day three a review. Now at
    least a share of the day's cards are new words, while the day's allowance lasts."""
    words = [easy(n, f"szó{n}", f"word {n}") for n in range(1, 9)]
    importer.import_notes(conn, words, NoMedia(), tmp_path / "m", now=NOW)
    first = selector.next_item(conn, NOW, selector.Mix(new_word_share=0))
    answer(conn, first, "szó1", NOW)
    met = first.item_id
    conn.execute("UPDATE items SET due_at=? WHERE fsrs_state IS NOT NULL", (db.iso(NOW),))
    later = NOW + timedelta(days=1)

    def pick(share, a_day=10):
        mix = selector.Mix(new_words_per_day=a_day, grammar_ratio=0, new_word_share=share)
        return selector.next_item(conn, later, mix, rng=random.Random(3))

    assert not pick(0.25).new                       # nothing answered today: what's due
    _reviewed(conn, met, 2, later)
    assert not pick(0.25).new and not selector.new_word_owed(
        conn, later, selector.Mix(new_word_share=0.25))          # 2 cards: not yet one in four
    _reviewed(conn, met, 1, later)
    assert selector.new_word_owed(conn, later, selector.Mix(new_word_share=0.25))
    assert pick(0.25).new                           # the fourth card: a new word, due or not
    assert not pick(0).new                          # no share kept: reviews first, as before
    assert not pick(0.25, a_day=0).new              # and never past the day's allowance
    new = pick(0.25)
    answer(conn, new, "szó2", later)                # met: the share is kept for now
    conn.execute("UPDATE items SET due_at=? WHERE fsrs_state IS NOT NULL", (db.iso(NOW),))
    assert selector.introduced_today(conn, later) == 1 and not pick(0.25).new
    _reviewed(conn, met, 3, later)                  # 8 cards today, 1 new: the next is new
    assert pick(0.25).new


def test_the_share_gives_way_to_more_than_a_days_worth_of_reviews(conn, tmp_path):
    """Kept regardless, the share left 59 reviews waiting after two weeks at 35 cards a
    day, and fewer words were remembered. With more than a day's worth waiting, new words
    wait for the learner to catch up."""
    words = [easy(n, f"szó{n}", f"word {n}") for n in range(1, 41)]
    importer.import_notes(conn, words, NoMedia(), tmp_path / "m", now=NOW)
    mix = selector.Mix(new_words_per_day=10, grammar_ratio=0, new_word_share=0.25)
    today = NOW + timedelta(days=3)
    items = [r[0] for r in conn.execute("SELECT id FROM items WHERE direction='hu_en' ORDER BY id")]
    state = srs.introduce(NOW).to_json()

    def due(n):
        conn.execute("UPDATE items SET fsrs_state=NULL, due_at=NULL")
        conn.executemany("UPDATE items SET fsrs_state=?, due_at=? WHERE id=?",
                         [(state, db.iso(NOW), i) for i in items[:n]])

    # Nobody's history yet: a day's worth is taken for 20 cards.
    assert selector.a_days_cards(conn, today) == 20
    _reviewed(conn, items[0], 3, today)                 # three cards today: a new word is owed
    due(20)
    assert selector.reviews_waiting(conn, today) == 0 and selector.new_word_owed(conn, today, mix)
    assert selector.next_item(conn, today, mix, rng=random.Random(1)).new
    due(21)
    assert selector.reviews_waiting(conn, today) == 21
    assert not selector.new_word_owed(conn, today, mix)
    assert not selector.next_item(conn, today, mix, rng=random.Random(1)).new
    # Someone who answers 30 a day (on the days they study) is behind only past 30.
    for back in (1, 2):
        _reviewed(conn, items[0], 30, today - timedelta(days=back))
    assert selector.a_days_cards(conn, today) == 30
    due(30)
    assert selector.reviews_waiting(conn, today) == 0 and selector.new_word_owed(conn, today, mix)
    due(31)
    assert selector.reviews_waiting(conn, today) == 31


def test_practice_ahead_of_time_takes_the_cards_seen_longest_ago(conn, tmp_path):
    """With a dozen cards met, a random one of them came back two cards later: an
    evening of Next showed each six times. Now one of the few seen longest ago comes."""
    words = [core100(i, hu, en) for i, (hu, en) in enumerate(
        [("kutya", "dog"), ("macska", "cat"), ("ház", "house"), ("kert", "garden"),
         ("orvos", "doctor"), ("alma", "apple"), ("víz", "water"), ("kenyér", "bread")], 1)]
    importer.import_notes(conn, words, NoMedia(), tmp_path / "m", now=NOW)
    state = srs.introduce(NOW).to_json()
    later = db.iso(NOW + timedelta(days=3))
    conn.execute("UPDATE items SET fsrs_state=?, due_at=? WHERE kind='vocab'", (state, later))
    hu_en = dict(conn.execute("SELECT v.hu, i.id FROM items i JOIN vocab v ON v.id=i.ref_id "
                              "WHERE i.kind='vocab' AND i.direction='hu_en'"))
    en_hu = dict(conn.execute("SELECT v.hu, i.id FROM items i JOIN vocab v ON v.id=i.ref_id "
                              "WHERE i.kind='vocab' AND i.direction='en_hu'"))
    conn.execute("UPDATE items SET suspended=1 WHERE direction='en_hu'")  # one way, for now
    order = ["kutya", "macska", "ház", "kert", "orvos", "alma", "víz", "kenyér"]
    for minutes, hu in enumerate(reversed(order)):      # kutya seen longest ago
        when = db.iso(NOW - timedelta(minutes=minutes))
        conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, result) "
                     "VALUES(?, ?, ?, 'correct')", (hu_en[hu], when, when))
    mix = selector.Mix(new_words_per_day=0, grammar_ratio=0.0)

    def chosen():
        picks = set()
        for seed in range(40):
            c = selector.next_item(conn, NOW, mix, rng=random.Random(seed))
            assert c.reason == "early"
            picks.add(c.item_id)
        return picks

    assert chosen() == {hu_en["kutya"], hu_en["macska"], hu_en["ház"]}
    # The other way round, seen just now, counts as seeing the word.
    conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, result) "
                 "VALUES(?, ?, ?, 'correct')", (en_hu["macska"], db.iso(NOW), db.iso(NOW)))
    assert chosen() == {hu_en["kutya"], hu_en["ház"], hu_en["kert"]}
    assert selector.least_recent(conn, []) == []
