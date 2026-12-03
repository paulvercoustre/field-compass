# Design: Version history of transcripts and translations

Status: phase 1 implemented · Related: [audio-transcription.md](audio-transcription.md),
[translation.md](translation.md)

## 1. Summary

Field Compass keeps **every version** of each audio answer's transcript and
each answer's translation, not only the latest. A version is added whenever
the text changes: made here by AI, typed or corrected in Kobo, or removed.
Kobo's own history of a submission (every transcript and translation saved
there, by people or by Kobo) can be **imported** on demand.

This does three things:

- **Data cleaning report** (issue #37): what each answer said before and
  after cleaning, and who or what changed it, is on record in Field Compass,
  not only in Kobo.
- **Out-of-date translations**: a translation made from a transcript that was
  later corrected is detected and translated again. Before this, a
  translation Field Compass had sent to Kobo blocked that: the pull saw the
  same text in Kobo and kept it, though its transcript had changed.
- **Trust in collaboration**: when several people correct the same answers
  (field team in Kobo, reviewers in Field Compass), nothing is lost silently.

## 2. The scenario that prompted it

1. Audio answers were transcribed and translated by Field Compass and sent to
   Kobo.
2. Native speakers corrected the transcripts in Kobo's processing screen.
3. The translations were not updated: they still translate the old
   transcripts. In Kobo, each translation version records the transcript
   version it was made from (`_dependency`), so Kobo itself knows they are
   stale.
4. The project was then recreated in Field Compass. The new survey pulls the
   corrected transcripts (origin Kobo) and the old translations (origin
   Kobo, since nothing says they came from here) and had no way to know they
   no longer match.

What the owner needs: translate those answers again, **only** the
translations, without transcribing anything again, and keep both the old and
new texts.

## 3. Decisions

| Question | Decision |
|---|---|
| What is versioned | Transcripts of audio answers and translations of answers (typed or transcripts). Typed answers already have `submission_history`. |
| When a version is added | Each time the stored text changes: made here (AI), read from Kobo on a pull (typed, corrected or made there), removed, or imported from Kobo's history. A version with the same text as the latest is not added. |
| Where | One append-only table, `answer_text_versions`. Rows are never changed, except an import attaching Kobo's version id (and the transcript a translation was made from) to a version already recorded. |
| Existing data | The migration records each current transcript and translation as its first version. |
| Who made it | Made here: the model, and the user who started the work. From Kobo: Kobo does not say who; recorded as "Kobo" with the kind of action (typed, or Kobo's automatic transcription/translation) when imported. |
| Out of date | A translation of a transcript is out of date when it was made from another text than the transcript's current one (`input_hash` ≠ hash of the current transcript). |
| Ours out of date | Translated again on the next pull or "Translate now", automatically, as any changed answer. "Translate all again" now also redoes ours already sent to Kobo. |
| Kobo's out of date | Not replaced silently: someone may have typed it. Counted in the Translation tab, and the owner can **translate the out-of-date answers again** in one go. The new translation is sent to Kobo when the survey sends translations; Kobo keeps the old one in its history, and so does Field Compass. |
| A translation Kobo still shows after we replaced it | Kobo showing a translation known to be of an earlier transcript does not replace ours on the next pull, and does not stop ours being sent. |
| Kobo's history | Imported on demand (Translation tab), one request per submission with something processed in Kobo, as a background run. Not on every pull: a pull would then make one more request per submission. |
| Telling which transcript a Kobo translation was made from | The import reads Kobo's `_dependency` (the transcript version id) and stores which text it translated. The pull alone cannot: the data listing's `_supplementalDetails` shows only the selected texts. |

## 4. Data

`answer_text_versions`: one row per version of one answer's transcript or
translation.

| Column | |
|---|---|
| `version_id` | |
| `survey_id`, `submission_id`, `question_path` | The answer. Deleted with the survey. |
| `kind` | `transcript` or `translation` |
| `language` | The transcript's language (as detected or as Kobo filed it), or the translation's target language (ISO 639-3). |
| `text` | The text. Empty (NULL) for a removal. |
| `origin` | `field_compass` (made here by AI) or `kobo` (typed, corrected or made in Kobo). |
| `model` | The AI model, when made here. |
| `kobo_action` | When imported: `manual_transcription`, `automatic_google_transcription`, `manual_translation`, `automatic_google_translation`. |
| `kobo_version_uuid` | Kobo's id for this version, when known (sent by us, or imported). An import never adds a version twice. |
| `input_hash` | Translations: what was translated (`translation_input_hash` of the source text and language). Compared with the current transcript to tell an out-of-date translation. |
| `user_id` | Who started the work, when made here. |
| `made_at` | When the text was made: when the AI finished, when the pull first saw it, or Kobo's date for an imported version. |
| `created_at` | When Field Compass recorded it. |

History is listed by `made_at`. A version's text is never edited.

## 5. Flow

### Recording

- **Transcribed here**: the worker records the new text when the transcript
  succeeds (`transcription_runtime`).
- **Transcript from Kobo**: the pull records Kobo's text when it takes it
  (typed there, Kobo's own, or ours corrected there), and a removal when
  Kobo's transcript is removed (`transcription_queue._take_from_kobo`). The
  translation of a removed transcript goes with it; a removal is recorded
  for it too.
- **Translated here**: the worker records the new text when the translation
  succeeds (`translation_runtime`).
- **Translation from Kobo**: the pull records it when it takes it, and a
  removal when it is removed in Kobo or the typed answer is cleared
  (`translation_queue`). A translation taken from Kobo is assumed to be of
  the current transcript, unless its text is already known as a translation
  of another one.

### Out-of-date translations

On each pull, for a transcript's translation that Kobo shows:

| Field Compass has | Kobo shows | Then |
|---|---|---|
| Ours, sent, of the current transcript | the same | Nothing to do. |
| Ours, sent, of an **earlier** transcript | the same | **Translated again** (the bug fixed here), and the new one is sent. |
| Ours, translating or not sent yet | a translation known to be of an earlier transcript | Ours stands. |
| Kobo's, of the current transcript | the same | Kobo's stands. |
| Kobo's, of an **earlier** transcript | the same | Kobo's stands, **counted as out of date**, until the owner translates out-of-date answers again. |
| anything | a new translation | Kobo's stands (typed or corrected there). |

The Kobo send job checks what Kobo shows first, as before: it does not
overwrite a translation someone made in Kobo, except one known to be of an
earlier transcript, or one the owner chose to replace that Kobo still shows
unchanged.

### Importing Kobo's history

`POST /surveys/{id}/kobo-history/import` (owner) starts a background run
(`kobo_history`). For each submission whose `_supplementalDetails` has
something for an audio question, it reads the submission's supplement
(`GET .../data/{root_uuid}/supplement/`) and:

1. Records every transcript and translation version Kobo has, with Kobo's
   date, action and version id, unless already recorded (by version id, or
   the same text recorded here without one, which gets the id).
2. For each translation version, finds the transcript version it was made
   from (`_dependency._uuid`) and stores that text's hash as its
   `input_hash`.
3. Sets the stored translation's `input_hash` the same way when it is
   Kobo's, so an out-of-date one is counted as such.

It writes nothing to Kobo and translates nothing. It stops when asked, and
leaves what it read so far.

## 6. What people see

**Submission review, audio answers**: under a transcript and a translation,
"History (n versions)" lists each version, newest first: the text, when, and
who made it ("Transcribed by Field Compass", "From Kobo", "Typed in Kobo",
"Kobo's automatic transcription", "Removed in Kobo"). A translation made from
an earlier transcript says so: "Made from an earlier transcript".

**Survey Settings › Translation**:

- "N translations are of an earlier transcript", with **Translate them
  again** (owner). Only those answers are translated; nothing is
  transcribed.
- **Import history from Kobo** (owner), with what it does, when the survey
  has audio questions; then the run's progress, like any run.
- "Translate all again" says what it does: ours, even sent to Kobo, are
  translated again; Kobo's are kept unless the owner ticks "Also translate
  again the N translations from Kobo" (each one's text stays in the answer's
  history). It names the out-of-date button ("Translate N again") when there
  are some.

## 7. Phases

1. **This change**: the table and backfill; recording on every change; the
   out-of-date fix; the Kobo history import; the history in submission
   review; the counts and actions in the Translation tab.
2. **Corrections in Field Compass**: editing a transcript or translation in
   the review screen, recorded with the person who made it, and sent to
   Kobo when the survey sends transcripts.
3. **Review history**: keep each review decision and note (today
   `qa_status` and `reviewer_notes` are overwritten), and Kobo's validation
   status changes, which Kobo records with who and when.
4. **Cleaning report**: export the versions with the changes to typed
   answers (`submission_history`) and review decisions, per survey (#37).

## 8. Not done (yet)

- Who corrected a text in Kobo: Kobo records no author for supplement
  versions.
- Importing on every pull. A survey whose transcripts change in Kobo after
  the import is kept in step by the pull (current texts only); importing
  again adds Kobo's intermediate versions.
- History of answers inside repeat groups, which are not transcribed or
  translated yet.
