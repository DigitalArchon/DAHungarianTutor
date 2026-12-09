# Syllabus review (2026-12-04)

The grammar syllabus (`src/dateacher/resources/syllabus.yaml`) was drafted by
Claude and reviewed by two other AI models, point by point. **None of it is
verified by a Hungarian speaker yet:** every entry has `verified_by: ""`.

## How it was reviewed

`tools/review_syllabus.py` sent each of the 30 entries (rule, examples,
pitfalls) to each reviewer, asking for real errors only. The answers came back
as structured JSON, and every finding was then judged by hand.

| Round | Reviewer (through NanoGPT) | ok / minor / major |
|---|---|---|
| 1 | GPT Astra 6.2 (`openai/gpt-6.2-astra`) | 2 / 25 / 2 (1 not reviewed) |
| 1 | Gemini 3.1 Pro (`google/gemini-3.1-pro-preview-high`) | 13 / 14 / 3 |
| 2 | Gemini 3.1 Pro, on the corrected file | 22 / 7 / 1 |

## What changed

Mostly rules that would lead the exercise generator to wrong forms:

- **Lengthening** of final a/e before endings: *iskolában, táskába, drágább*.
- **j-assimilation** in the definite conjugation: *olvassa, nézzük*.
- **Linking vowels** after *-ít* and *consonant + t/d*: *tanítasz, festetek,
  mondana*. Double consonants don't take one: *állsz*.
- **Past tense:** an outright error (it said *olvas/néz/főz* end in a
  cluster) is gone. The rule now separates the plain *-t-* from
  *-ott-/-ett-/-ött-* throughout.
- **-lak/-lek** is for informal "you" only; formal is *Várom Önt*.
- **The indefinite** after *mit, mindent, semmit, valamit*.
- **Negative imperative** with *ne*; the *-t* imperative patterns (*fuss,
  fess, taníts, érts*).
- **Origin** matches the "in" form: *Angliából* but *Magyarországról*.
- **Examples:**
  - *a postához* → *a portáshoz* (taking a parcel to the post office to send
    it is *a postára*);
  - a plural example that had no plural in it;
  - *Kérem, foglaljon helyet!* instead of *Kérem, üljön le!*;
  - *Anna írt egy levelet* (neutral word order);
  - clearer translations of *Péteréknél*.

## Rejected

- Round 2, Gemini: "front-vowel words *always* take -be." Not so: *cél →
  célba*, *híd → hídba* (round 1, GPT Astra, named *cél* too). The
  exception stays in the rule.

## For the Hungarian speaker: worth a careful look

1. `definite_indefinite`: *minden* + noun as an object. Is it definite or
   indefinite (*Minden szót értek / értem*)? The claim was taken out until
   someone checks it.
2. `lak_lek`: which verbs take a linking vowel before *-lak/-lek* (*tartalak,
   értelek*; is *küldelek* or *küldlek* standard?).
3. `present_indefinite`: whether *lakom/lakok*, *dolgozom/dolgozok* should
   both be accepted as correct answers (the app accepts both).
4. `past_tense` and `imperative`: the consonant rules are simplified. Are
   they right for the common verbs?
5. `surface_cases`: which towns take *-n* and which *-ban*.

When an entry has been checked, put the checker's name in its `verified_by`.
