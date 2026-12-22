# Engineering notes

What was found while building this, in enough detail not to find it twice. Each
entry says what broke, how it was proved, and what changed. The short rules that
follow from them are in `CLAUDE.md`; the design choices are in `DECISIONS.md`.

- Serving many students from one deployment (2026-08-05)
- Why a long syllabus produced no grading table (2026-08-05)
- Grades come from Canvas, and never leave the browser (2026-08-05)
- Where dates come from now (2026-08-05)
- The attached file is usually the syllabus (corrected 2026-08-06)
- A syllabus page that is one link to a PDF (2026-08-05)
- The all classes page (2026-12-22)
- Two ways the extension says the server is down when it is not (2026-08-05)
- The extension tabs were never actually visible (2026-08-05)
- Testing the extension without loading it into Chrome (2026-08-05)
- The daily budget, and what it really buys (2026-08-05)
- Canvas weights do not add up to 100 (2026-08-22)
- Extension JavaScript is testable now (2026-08-22)
- Why the attached syllabus never actually downloaded (2026-08-22)
- One school, two file hosts (2026-08-22)
- Anything Canvas attaches gets read (2026-08-22)
- The Facts tab used to give advice about something that had already happened
- The day the model was retired (2026-08-21)
- Knowing the deployment is broken without being told by a user (2026-08-21)
- Models write dates with typographic spaces (2026-08-21)
- Chroma must be created with cosine distance
- Retrieval: what was measured and what shipped (Phase 3)
- Evaluation harness (Phase 2)
- Product features (Phase 4)
- Production polish (Phase 5)
- Hosting (Phase 6, deployed 2026-08-04)
- Verification notes
- Provider and streaming notes (Phase 1)

## The all classes page (2026-12-22)

`extension/dashboard.html` shows every class. The reading of Canvas moved from
`content.js` to `lib/canvas.js`, so the panel and the page share one copy, and
`lib/page.js` holds what the page does, with no markup in it.

Measured in Chromium with the unpacked extension, and checked on every run of
`scripts/check_extension.py`:

- **An extension page sends SameSite=Lax cookies** to a host it has permission
  for (`Sec-Fetch-Site: none`), and so does the service worker. No content script
  relay is needed.
- **A redirect cannot be inspected.** `redirect: "manual"` is opaque even with
  host permission. To name the file host that needs permission, the worker asks
  Canvas: `/api/v1/files/<id>/public_url`. Proved on the mock only.
- **`permissions.request` works from a panel click.** The click travels through
  `runtime.sendMessage`, so the worker can ask if it does so before awaiting
  anything. Without a click it throws "must be called during a user gesture".
  Allow was pressed in a real prompt and the redirected download then worked.

Found on real Canvas the same day:

- **A due time is a UTC instant.** 11:59 PM in Arizona is the next day in UTC.
  Assignment rows carry `due_on` and `due_time` in the student's zone, and saved
  courses are versioned so old ones are sent again once.
- **The first breadcrumb is "My Dashboard".** The course name comes from the API.
- **Years of courses stay "active".** Term dates decide what is current.

Self hosted schools switched on from the popup were registered with `content.js`
alone, without the libraries it needs. The list is now
`courses.CONTENT_SCRIPTS`, and an update refreshes existing registrations.

## Serving many students from one deployment (2026-08-05)

Three flags, not one. `DEMO_MODE` means "preload the bundled syllabi and serve the
demo page, read only". `HOSTED_MODE` means "extension users may ingest and chat in
their own namespace, with quotas". Production sets **both**: the demo has to keep
working for visitors while real students use their own courses. Local development
sets neither and behaves exactly as it did before any of this existed.

**The demo id band is narrow, and that matters (fixed 2026-08-05).** `is_demo_course`
originally returned true for anything at or above 800000, and both the read
redirect and a write refusal hung off it. Canvas course ids at a large university
reach six and seven digits, so that quietly meant: any student whose course id
happened to be 800000 or higher was told their own syllabus could not be ingested,
forever. Found by a live 403 after deploying, on course id 881003.

Two changes. The band is now 800000 to 800099, only the ids the bundled syllabi
actually use. And writes are no longer refused by id at all, because they never
needed to be: a write from an install lands in that install's namespace and cannot
reach the shared one. Inside the band, a caller that has their own copy reads
theirs rather than the sample (`reading_tenant` in `src/api.py`).

**Tenancy is an anonymous install id, not an account.** The extension generates a
UUID once into `chrome.storage.local` and sends it as `X-Install-Id`, along with
`X-Canvas-Host`. The server hashes the pair into 16 hex characters and namespaces the
Chroma collection (`t{tenant}_c{course}`) and the summary directory. Course ids
collide across schools, so the host must be in the hash. There is no PII anywhere in
this, which is what makes the privacy policy short.

The default namespace `local` deliberately keeps the **original** collection and file
names (`course_310`, `data/summaries/course_310.json`). That is why no local vector
store, eval workspace, or baked demo summary had to be rebuilt when tenancy landed,
and why the retrieval evals were unchanged: pooled hit@1 0.862, MRR 0.916, identical
to before.

**The server is stateless on purpose, and Azure Files was rejected.** Chroma persists
through SQLite, and SQLite over SMB is a documented locking and corruption hazard,
slow on 0.5 vCPU besides. The extension already holds the syllabus text, so instead:
a 404 on chat returns `{"code": "no_course_data"}`, and the client re-ingests from its
own cache. `POST /ingest/text` accepts a `summary` field and returns the stored
summary, so a client that cached the facts hands them back and the re-ingest costs
**zero LLM calls** (embedding is local CPU). `tests/test_hosted.py` asserts the
provider is never constructed on that path. Losing the disk on scale to zero is
therefore invisible to users, and `MAX_TENANT_COLLECTIONS` eviction is safe for the
same reason.

**`get_vector_store` is a dict, not `lru_cache`.** Deleting a collection has to evict
exactly one cached wrapper. A wrapper that survives its collection fails on the next
query looking exactly like the hnsw segment reader bug below, which would send a
future session down the wrong path entirely. `delete_course()` does both halves.

**Never reload src modules in a test fixture.** `importlib.reload` rebinds every class
in the module, so `TenantWriteDenied` raised afterwards is a different object than the
one another test module imported, and `pytest.raises` silently stops matching. The
symptom is tests that pass alone and fail in the suite. `tests/test_hosted.py`
monkeypatches module attributes instead.

## Why a long syllabus produced no grading table (2026-08-05)

Extraction used to cut at `EXTRACTION_MAX_CHARS` and send the first 16,000
characters. Grading tables sit in the middle or at the end of a syllabus, so a
long document reliably produced zero grade components. That is what happened on
two of three real courses.

`select_segments()` keeps the head whole (instructor, meeting times, contact)
and spends the rest of the budget on the lines that carry answers, each with two
lines of context so a table row keeps its heading.

**Order the candidates by strength, not by position.** The first version walked
the document in order and it still scored zero: the boilerplate every syllabus
opens with (academic integrity, accommodation, contact the office) matched the
policy vocabulary and consumed the entire budget before the reader ever reached
the grading table. Lines holding a percentage or a real date outrank lines that
merely mention grading, which outrank policy words.

Measured on a 28,346 character syllabus, same model, same cap:

| | grade components | key dates |
|---|---|---|
| naive truncation | 0 | 0 |
| segment selection | 5 (totalling 100 percent) | 5 |

Two edge cases with tests, both of which returned an empty document in earlier
versions: a syllabus pasted as one enormous line with no line breaks (the head is
taken by character, not by line), and a tail where nothing scores at all (falls
back to plain truncation). The final result is sliced to the cap because the
`[...]` markers and joins add characters the budget did not count, and the cap is
a real provider limit rather than a preference.

`evals/extraction_eval.py` scores this properly against hand labelled real
syllabi in `data/eval/real_syllabi/`. It is not wired into CI: it costs a model
call per syllabus, and the labels are a judgement about what a person can find in
the document. **The corpus does not exist yet.** Until Sami adds one, extraction
quality on real syllabi is improved but still unmeasured.

## Grades come from Canvas, and never leave the browser (2026-08-05)

The calculator used to ask a student to type in scores Canvas already had. It now
reads `assignment_groups?include[]=assignments&include[]=submission`, which gives
the real grading categories, the weights the instructor actually set when the
course uses weighted grading, and the student's own scores, in one request. Points
based courses fall back to each group's share of the total points available, and a
course with no Canvas grades at all falls back to the syllabus grading table.

Three rules worth keeping:

- **Ungraded is not zero.** Only submissions with a score count toward a category.
  Treating an ungraded assignment as a zero would tell a student in week three
  that they are failing. Each row shows "graded out of total" so a high score on
  one of eight does not read as settled.
- **Canvas's own `current_score` wins over anything recomputed.** Canvas drops
  lowest scores, excuses assignments, and allows extra credit, none of which this
  models. So while nothing has been edited, "where you stand" is Canvas's number,
  not ours. The moment a score is changed the display becomes a hypothetical and
  the banner relabels to "Canvas says, before your changes". Showing two
  disagreeing current grades would be worse than useless.
- **Scores never reach the server.** They are not in an ingest payload, not sent
  to the model, and not stored: they are re-fetched when the tab opens. That is
  what lets the privacy policy say something short and true, and it was a
  deliberate constraint rather than an accident.

The privacy policy previously said "does not read your grades", which this made
false. Updated in the same change: a policy that lags the code is worse than no
policy.

## Where dates come from now (2026-08-05)

Two sources, and they disagree. Canvas holds a real timestamp on every
assignment; the model reads sentences and guesses. So `src/merge.py` lets the
scraped dates win and extraction fill the gaps: exams described only in prose,
holidays, the withdrawal deadline. Grading weights and policies stay entirely
with extraction, because Canvas has no idea about those.

`parse_due` deliberately refuses anything that is not an unambiguous ISO date.
The assignments API returns those; the syllabus page returns strings like
"Mar 11 by 11:59pm", which are dropped rather than interpreted. A calendar entry
in the wrong year is worse than a missing one, the same rule `KeyDate` already
followed.

Canvas prefixes `/api/v1` JSON with `while(1);` so a stolen response cannot be
read by overriding the array constructor. Strip it before parsing. The mock
server sends it too, so that path is actually exercised.

## The attached file is usually the syllabus (corrected 2026-08-06)

The rule below said to look for a file only when the page was nearly empty. That
was wrong about how instructors write a syllabus page. They put a welcome, a
paragraph on collaboration, maybe the whole meeting schedule, **and** attach the
document that actually answers everything. Measured on a real course: the page
was 917 characters, the threshold was 600, so the file was never looked for and
the extension confidently answered from the part that says nothing.

There is no length rule now. If a course attaches a file, it is read, and the
page text is kept alongside rather than replaced, because the page often carries
a changed date or an announcement the file predates. `/ingest/pdf` takes a list
of files plus `extra_text` for exactly this.

Refreshing asks why, because the two reasons want different work. A syllabus that
changed just needs reading again. A syllabus where the answer is missing needs
every attachment opened, including the one called "Detailed rubric" that nothing
could have guessed was part of the syllabus. The deeper search is not the default
because it costs more time and more of the daily allowance, and most refreshes do
not need it.

## A syllabus page that is one link to a PDF (2026-08-05)

Common enough to matter. Under 200 characters of body text plus a link to
`/files/<id>` or a `.pdf` means the real syllabus is a file, which the page
downloads with the student's own session and hands to the worker as base64
(messages to a service worker are JSON, so bytes cannot travel as bytes).

`/ingest/pdf` now returns the extracted `text`. That is not a nicety: the client
has to cache what came out of the file, because caching the page text instead
would mean a later rebuild silently replaced a real syllabus with the sentence
"See the attached file". Caught in live testing, where the cache held 39
characters instead of 2,181.

## Two ways the extension says the server is down when it is not (2026-08-05)

Both hit on the first real use after deploying, and both reported the same
"SyllabusAI cannot be reached right now".

**A saved backend URL outlives the version that chose it.** Settings read
`stored.backendUrl || DEFAULT_BACKEND_URL`, and version 1 shipped with
`http://localhost:8000` as the default and saved it. So an upgrade kept asking a
server that is not running, forever, and no amount of fixing the default helped.
`onInstalled` with reason `update` now clears a stored URL that points at
localhost, and the popup offers a one click fix when it sees one. The general
lesson: a stored preference and a default are different things, and writing the
default into storage erases the difference.

**A cold start outlives the service worker.** Scale to zero means the first
request waits for a container. Measured on the live deployment: 37.6 seconds. An
extension service worker is torn down after about 30 seconds, taking the pending
fetch with it, so one long request cannot work by construction. The fix is
several shorter attempts (5 attempts, 20 second timeout, 3 seconds apart, so
about 115 seconds of patience) behind a `WAKE` message the panel sends before its
first real request, under a status line that says it is waking up. Verified
against a server rigged to become ready after exactly 37 seconds: attempts one and
two time out, attempt three succeeds at 46 seconds.

## The extension tabs were never actually visible (2026-08-05)

`.syllabusai-hidden` existed only as `#syllabusai-panel.syllabusai-hidden`, the
open and close animation, which fades rather than removes. Nothing ever defined a
generic "hide this pane" rule, so `showTab()` added a class that did nothing and
every tab rendered the chat as well as its own content, stacked. This shipped in
v1.1.0 and went unnoticed because the Course facts tab was never looked at, only
clicked past. Fixed with an id-scoped `display: none` for the panes.

The lesson is about verification, not CSS: the tab code was correct, the class was
applied correctly, and a DOM assertion would have passed. Only a screenshot showed
it. Look at the pixels for anything a user looks at.

## Testing the extension without loading it into Chrome (2026-08-05)

Playwright cannot load an unpacked extension through the MCP tools, and installing
Playwright locally is a heavy download. What works instead: serve `content.js`,
`background.js`, and `content.css` over a static file server, then inject them into
a mock Canvas page as script tags along with a small `chrome` shim (storage,
runtime.sendMessage, runtime.connect port pairs). Both real files run unmodified;
only the browser extension API surface is stubbed.

The shim must support **both** callback and promise forms of
`chrome.storage.local`, because MV3 supports both and this extension uses both.
A callback-only shim fails with "cb is not a function" inside `getInstallId`.

Harness lives in the session scratchpad, not the repo. Rebuild it from this note if
it is needed again.

## The daily budget, and what it really buys (2026-08-05)

Groq's free tier was 100,000 tokens a day for **everyone put together** when this
was written; it is 200,000 on the gpt-oss models that replaced them. Measured
against it: a chat turn costs roughly 1,700 estimated tokens and an extraction on a
short syllabus a few hundred to 4,500 depending on length. So the honest capacity is
tens of questions a day, not thousands. This caps at tens of active students, and the
README and store listing must not imply otherwise.

`src/budget.py` counts estimated tokens (four characters each, deliberately a little
high) against a global daily ceiling, plus per install daily counts for chats and
extractions. Both are in memory and reset on restart. That is acceptable and is
written down rather than hidden: this app scales to zero, so a restart means nobody
has asked anything recently, which is exactly when an undercount costs least.

Two design points worth keeping:

- The install cap is checked **before** the global one, so a heavy user is told they
  personally ran out rather than that the site is busy.
- Running out of budget never blocks ingestion. Embedding is free, so the syllabus is
  still indexed and only extraction is deferred (`"extraction": "deferred_budget"`).
  The dates arrive tomorrow; the questions work today.

Verified live on 2026-08-05 against a local hosted server with the real Groq key: two
install ids ingested the same course id 12345 from different Canvas hosts and each
got its own answer (March 11 versus April 2), the third chat returned a structured
429 with `retry_at`, facts and the .ics kept working while chat was refused, and the
demo courses still answered with no headers at all.

## Canvas weights do not add up to 100 (2026-08-22)

Found on a real course. CSE 330 spring 2026 reports assignment group weights
totalling **231.8 percent**: the instructor left five categories at 20 percent
each with nothing in them, and set up three separate midterm sittings. Both
`src/grades.py` and the copy in `content.js` assumed a whole grade is 100, so the
panel said "Locked in: most of 100 points, Still to play for: 124.8 percent",
which is not a sentence about anything.

Canvas ignores categories holding no assignments and divides by the weight
actually in play. `normaliseRows` (JS) and `normalize` (Python) now do the same.
Two totals matter and they are different numbers: **listedTotal** is what Canvas
prints in its sidebar, every category included, and is what the note quotes
because it is the number a student can check. **rawTotal** is the in play total
that is actually divided by. Quoting the second at a student looking at the first
is worse than saying nothing.

Also honoured now: `drop_lowest`, `drop_highest` and `never_drop` on a group.
Lowest is by share of the assignment's own points, since work in one category is
worth different amounts. Ignoring drop rules made the panel disagree with Canvas
on exactly the courses a student is checking.

Two display details that only appear once weights are scaled: category weights
stop being round numbers, so they are rounded for display (4.670714619336758
percent is not a thing to show anybody), and "Locked in: X of 100 points" became
"X percent of your final grade", because after scaling the first phrasing is a
claim about a denominator that no longer exists.

`scripts/mock_canvas.py` course **330** reproduces the whole shape with the real
weights, so this cannot regress quietly.

## Extension JavaScript is testable now (2026-08-22)

`extension/lib/grades.js` is a classic script assigned onto `globalThis.SyllabusAI`
that also exports through `module.exports` when one exists, so Chrome loads it as
a content script and `node --test` requires the same file. No bundler, no
TypeScript, no build step. `manifest.json` lists it **before** content.js, and
`scripts/package_extension.py` INCLUDE has to list it or the zip ships a panel
that throws on every course page.

Run it as `node --test extension/tests/*.test.js`. The directory form
(`node --test extension/tests`) resolved oddly on Windows and reported a module
not found.

## Why the attached syllabus never actually downloaded (2026-08-22)

The real reason, found by trying it on canvas.asu.edu rather than on the mock.

**A content script is subject to CORS exactly like the page it runs in, and host
permissions do not change that.** Chrome's own words: "Cross-origin requests are
always treated as such in content scripts, even if the extension has host
permissions." Only the service worker is exempt.

Canvas answers `/courses/<id>/files/<id>/download?download_frd=1` with a **302 to
its file service**, `inst-fs-iad-prod.inscloudgate.net`. So the fetch inside
`content.js` follows a redirect to another origin and throws `TypeError: Failed
to fetch`. Measured on a real course: `redirect: "manual"` returns
`{status: 0, type: "opaqueredirect"}`, and drawing the same file into a canvas
raises a tainted canvas error. Both prove the bytes are cross origin.

This is why "when the syllabus is in a PDF, it can't read it" kept coming back
while every fix looked correct against `scripts/mock_canvas.py`. The mock serves
its files from its own origin, so the one thing that actually breaks is the one
thing the mock cannot reproduce. **A mock that does not redirect cannot test a
redirect.**

The fix is `fetchCourseFile` in `background.js`, behind a `FETCH_FILE` message.
`content.js` still tries directly first, because an instance that serves bytes
without a redirect saves a round trip, and falls back to the worker otherwise.
`host_permissions` gains `https://*.inscloudgate.net/*` and
`https://*.instructuremedia.com/*`, because a redirect target needs permission
of its own. A school on a different file host will fail until its host is added,
which the message now says out loud rather than reporting a broken syllabus.

## One school, two file hosts (2026-08-22)

Canvas does not serve course files from one place, and which one depends on when
the course was created. Measured on canvas.asu.edu:

| Course | File host |
|---|---|
| CSE 412, 2026 | `inst-fs-iad-prod.inscloudgate.net` |
| MAT 265, 2023 | `instructure-uploads.s3.amazonaws.com` |

So a worker fetch with permission for one still fails on the other, and the
symptom is identical to having no fix at all. `host_permissions` lists both. A
school on a third host fails until it is added, which is why the worker now names
the host it could not reach instead of reporting a broken syllabus. The general
answer is to request that origin at runtime through the optional `https://*/*`
permission the manifest already declares, which is worth doing before the store
listing goes out rather than widening the required permissions further.

**A page with a little text and a file that will not open used to report success.**
`ingestCurrentCourse` only complained when there was no page text at all, so
MAT 265 (38 characters on the page, the whole syllabus in a PDF) said "Ready. Ask
anything about this course" while the document holding every answer had been
dropped. Verified by asking what the exams are worth: five sources came back, all
of them Canvas assignments, none of them the syllabus. That is the shape of this
bug, and the way to check for it is to ask a question only the attachment can
answer rather than to watch the status line.

## Anything Canvas attaches gets read (2026-08-22)

A real course attaches its syllabus as a **.docx**. `fetchPdfAsBase64` required
`%PDF-` and the endpoint used pypdf, so the file was dropped with a console
warning and the course was answered from the one paragraph on the page.

`src/documents.py` decides type by **magic bytes, never the file name**: an upload
endpoint that trusts an extension is deciding how to parse untrusted input based
on untrusted input. A .docx is a zip, so `sniff` looks inside for
`word/document.xml`, because a .xlsx and a .pptx start with the same four bytes.
Reading it is `zipfile` plus `xml.etree`, no new dependency in an image whose size
is paid on every cold start. **Table rows are kept on one line with tabs between
cells**, because a grading table read column by column is a list of numbers with
nothing to attach them to, and that table is the whole reason for opening the
file.

The endpoint is `/ingest/files`, with `/ingest/pdf` still answering, because an
extension updates when Chrome decides to and a server updates when it is
deployed, so the two are never in step. The worker tries the new route and falls
back for the same reason. **An older server answers 422, not 404**, because
`/ingest/{course_id}` matches "files" and fails to parse it as a number. The
fallback waited for a 404 until 2026-12-22, so it never once fired and every
attached syllabus failed against the live server. `extension/lib/net.js` decides.

Two bugs found only by running it end to end, neither visible in any unit test:
the worker never forwarded `assignments` on the file path, so every PDF or Word
course silently lost its real Canvas due dates; and one assignment row without a
`name` raised `KeyError` inside `_build_documents` and returned a 500 for the whole
ingestion, which is now skipped instead.

Verified live against a local server: a Word syllabus returned
`files_read: 1, extraction: extracted`, a grading table of four components
totalling 100, and four dates including one that came from the forwarded Canvas
assignments rather than the document.

## The Facts tab used to give advice about something that had already happened

"No course facts yet. Open the chat tab so the syllabus gets read first" was
shown in the one case that actually happens: the syllabus **was** read and
extraction is what failed. Both ingest paths now return `extraction` as one of
`extracted`, `reused`, `failed`, `deferred_install_quota` or
`deferred_global_budget`, the client caches it, and the tab says which happened
and offers to try again. `/ingest/text` used to decide this **before** calling the
model, so it reported `extracted` even when nothing was; both paths now check
whether a summary actually landed.

## The day the model was retired (2026-08-21)

Groq retired `llama-3.3-70b-versatile` and `llama-3.1-8b-instant` on 2026-08-16,
announced 2026-06-17. The model name was a default in `src/config.py` and the
Azure container overrode nothing, so from that morning every `/chat`,
`/chat/stream` and every extraction returned "Failed to generate answer". Nobody
found out for five days: `/health` answers from the app, not the provider, and
`scripts/smoke_deployment.py` only runs when a person runs it.

Three things changed because of it, and the third is the one worth keeping.

**The default is now `openai/gpt-oss-120b`, with a fallback list.**
`OPENAI_COMPAT_MODEL_FALLBACKS` (default `openai/gpt-oss-20b`) is tried in order
when a call fails with something matching `model_not_found`,
`model_decommissioned`, `does not exist`, `has been deprecated`, or
`no longer supported`. The match is on the message text because the status is a
plain 404 or 400. `_call()` swaps `self.model` on the instance rather than only
for that call, so a container running the day after a retirement does not pay for
a failed attempt on every question. A stream falls back while it is being opened,
never mid sentence. An error that is not about the model is re-raised at once, so
a bad key does not walk the whole chain.

**The free tier moved and so did the budget.** gpt-oss on Groq free: 30 RPM,
1000 RPD, **8,000 TPM**, **200,000 TPD** (it was 100,000). `GLOBAL_DAILY_TOKEN_BUDGET`
default is 180,000, deliberately under the real ceiling. The per minute limit is
the one that bites in practice, so the provider waits out a `retry-after` under
ten seconds once and retries; anything longer is reported rather than slept
through, because a daily limit does not clear inside a request.

**A failed generation now refunds the budget.** Charging on entry is still right
(a request that fails halfway did spend tokens, and charging on the way out lets
a client abandon streams to answer free), but five days of 500s spent the day's
budget on answers nobody received. `budget.refund()` gives back the estimate when
the provider was never reached: the `except` path in `chat`, the same in
`chat_stream`, and a mid-stream failure that produced zero tokens. The daily
question count is **not** refunded, because it is a loop stopper rather than a
bill.

**Do not check liveness with `/health`.** It proves the container is up, which is
exactly what stayed true for five days. Model liveness needs a real generation,
which is what `/ready` and the scheduled smoke check exist for.

Two candidates were measured before choosing. `openai/gpt-oss-120b` and
`openai/gpt-oss-20b` both answer, stream, and pass the strict JSON extraction
unchanged (5 grade components totalling 100, 5 key dates on `cse310`).
**`qwen/qwen3.6-27b` leaks its `<think>` block into `content`** and is unusable
here without a stripper.

## Knowing the deployment is broken without being told by a user (2026-08-21)

`/health` is the app answering about itself and stayed 200 through five days of
every question failing. `/ready` runs a real two token generation instead and
returns 503 with the provider's own error when it fails. Verified by pointing a
local server at the retired model: `/health` 200, `/ready` 503 naming
`model_not_found`, and the startup log carrying
`Configured model ... is not served by ...`. With the fallback list left at its
default the same server returns `{"status": "ready", "model": "openai/gpt-oss-20b"}`,
which is the whole point: a retirement degrades instead of stopping.

The probe is cached for `READY_TTL_SECONDS` (default 600). Without a cache a
public readiness endpoint is a way for anyone to spend the daily budget two
tokens at a time. `/health` deliberately stays free of the provider, because the
extension wakes the server with it on every first open.

`.github/workflows/smoke.yml` runs `scripts/smoke_deployment.py --quick` every
six hours and on demand. A failure emails the last committer. The scheduled form
is the quick one because five demo questions every six hours is real budget:
what it proves is that the model answers at all.

## Models write dates with typographic spaces (2026-08-21)

gpt-oss writes "March 11, 2026" with U+202F, a narrow no-break space, between the
month and the day. Two consequences, both ours rather than the model's:
`"March 11" in answer` is False on a correct answer, and printing it to a Windows
console raises `UnicodeEncodeError: 'charmap' codec can't encode character
'\u202f'`. `scripts/smoke_deployment.py` now flattens every space class through
`plain()` before matching, and prints through an encode/decode with `replace` so
displaying the evidence can never be what fails the run. Python's `\s` does match
U+202F, so anything already normalising with a regex is fine; plain `in` and
`str.split(" ")` are not.

## Chroma must be created with cosine distance

`src/store.py` passes `collection_metadata={"hnsw:space": "cosine"}` on purpose.

Chroma defaults to squared L2. LangChain then picks `_euclidean_relevance_score_fn`,
which computes `1 - distance / sqrt(2)` and returns **negative** relevance scores once
the distance exceeds sqrt(2). The extension displays these
scores, so users saw "relevance: -0.166". It also emits a `UserWarning` on every query.

Sentence-transformer embeddings are meant to be compared with cosine anyway.

Chroma fixes the metric **at collection creation time**. Changing this setting does
nothing to collections that already exist: they must be re-ingested. `tests/test_store.py`
locks the setting in so it cannot regress silently.

## Retrieval: what was measured and what shipped (Phase 3)

Dense search alone ranked the course description above the chunk holding the actual
midterm date. A cross encoder fixed it. Pooled hit@1 went 0.631 to 0.862, MRR 0.763
to 0.916.

**BM25 was implemented, measured, and deleted.** On its own it lifted pooled hit@1 to
0.769, but combined with the reranker it changed nothing at all: dense plus rerank and
dense plus BM25 plus rerank were identical on every metric to three decimals, at
`CANDIDATE_K` of both 20 and 5. The reranker reads 20 candidates from a 25 chunk
corpus, so it sees nearly everything regardless of how the candidates were ordered.
Do not reintroduce hybrid search without a corpus large enough for candidate recall to
be the bottleneck, and numbers showing it helps.

Reranking costs roughly 12 ms to 660 ms per query on CPU. Acceptable against LLM
generation time, but it is why `RERANK_ENABLED` exists.

Still untried from the original plan: query condensing for follow up questions, and
`bge-small-en-v1.5` embeddings. Both need multi turn cases in the golden set before
they can be judged.

## Evaluation harness (Phase 2)

- `python -m evals.run_evals --mode retrieval` needs no LLM and no key. It is what CI
  gates on, via floors in `evals/thresholds.json`.
- The golden set validates itself. Every answerable question carries the verbatim
  sentence that answers it, and the run aborts if any evidence string is not found in
  its syllabus. A typo there would otherwise depress every score forever and look
  like a retrieval problem.
- **hit@5 within a single course is saturated at 1.000 and is not a useful signal.**
  A syllabus produces only four to six chunks at `CHUNK_SIZE = 1000`, so retrieving
  five returns nearly the whole document. That is why a pooled condition exists, where
  every question searches all 25 chunks from all five syllabi at once. Quote the
  pooled numbers when a change needs to prove itself, and treat within course hit@1
  and MRR as the secondary signal.
- Evals write to `data/eval/workspace`, redirected through `SYLLABUSAI_DATA_DIR`,
  which is set before any `src` import in `run_evals.py`. Never let an eval touch
  `data/chroma`.
- `.gitignore` uses `data/*` rather than `data/`, because git cannot re-include a
  path beneath an excluded directory. The corpus and golden set are committed, both
  vector stores are not.
- **Reading a Chroma collection in the same process that just wrote it fails
  intermittently** with `Error creating hnsw segment reader: Nothing found on disk`,
  in roughly a third of runs. Things that do NOT fix it, all tested: retrying the
  query (the failure persists for the life of the process), sharing one cached client
  between writer and reader, and writing each run into a fresh directory. A brand new
  process always reads the same data correctly.

  The fix is `reopen_chroma()`, which now lives in `src/store.py` (the eval harness
  re-exports it). Chroma caches a system per persist path in `SharedSystemClient`, so
  dropping that cache plus our own handles makes the reader behave like a new process.
  Verified over eight consecutive runs with identical results.

  **This was also hitting the hosted demo, and nobody noticed (found 2026-08-05).**
  The eval harness was fixed; `src/demo.py` was not. Preload writes five collections
  at startup and the same process then answers questions about them, which is exactly
  the broken case. Measured with a negative control over six fresh processes each
  way: without the call, two of six cold starts left one course returning a 500 for
  the life of the container, so a visitor who picked that course saw a broken demo
  roughly a third of the time. With it, six of six were clean. `preload()` now calls
  it whenever it ingested anything, and `tests/test_demo_mode.py` asserts that.

  Anything that writes a batch of collections and then reads them in the same process
  has to call `reopen_chroma()`. That is the rule, not "the eval harness needs it".

  The drive was checked while diagnosing this and was clean (`fsutil dirty query E:`
  returned `NOT Dirty`), so it is a Chroma issue, not the USB enclosure. CI on Ubuntu
  has never hit it.

- The Groq free tier allows 100,000 tokens per day. A full 71 question e2e run needs
  roughly double that, since every question costs a generation plus a judging call.
  Use `--limit` to judge a stratified sample, and prefer `openai/gpt-oss-20b` for
  routine runs. e2e stops cleanly and keeps partial results when the quota runs out.

## Product features (Phase 4)

- **Route order matters in FastAPI.** `/ingest/pdf` must be declared before
  `/ingest/{course_id}`, or the parameterized route swallows it and tries to parse
  "pdf" as an int. A test caught this; it would have been a 422 in production.
- Extraction runs at the end of ingestion and is deliberately best effort. It never
  raises into the ingest path. `ingest_from_text(..., summarize=False)` is what the
  retrieval evals use so they do not spend an LLM call per syllabus.
- Summaries live in `data/summaries/course_<id>.json`. Re-ingesting a course
  overwrites its summary, so ingesting placeholder text destroys real extracted data.
- `KeyDate.date` is validated with `date.fromisoformat`. That rejection is the whole
  point: a date the model garbled is worse than no date, because it silently produces
  a calendar entry in the wrong year.
- Grade math lives in `src/grades.py` as pure functions and is not clamped.
  A needed score above 100 or below 0 is the honest answer, and the UI phrases it.
- (Retired with the Streamlit UI, kept because the technique generalises.)
  Streamlit number inputs need focus, the native setter, input and change events,
  Enter, and blur before Python sees the value. Fewer events than that silently do
  nothing. Verified live: the UI matched the unit tests exactly (85.6 current,
  47.1 locked in, 95.3 needed).

## Production polish (Phase 5)

- `/metrics` is in process only: counters plus a 500 sample latency window. It
  resets when the server restarts, which is fine for its purpose and is the honest
  thing to say about it. Prometheus is the upgrade path, not a rewrite.
- Rate limiting is **off by default** so local work is never throttled, and on for
  the hosted demo where the API key belongs to the operator. slowapi keys on the
  client address and needs `request: Request` in the endpoint signature, which is
  why the pydantic body parameter is named `body` rather than `request`.
- mypy runs over `src` only. Third party modules are listed with
  `follow_imports = "skip"` rather than merely `ignore_missing_imports`, because
  mypy will otherwise read their source.
- Coverage floor is 85 percent, enforced through `pyproject.toml` so a local
  `pytest` fails the same way CI does.

## Hosting (Phase 6, deployed 2026-08-04)

Live at <https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io/>, on Azure
Container Apps, resource group `syllabusai`, eastus, 0.5 vCPU and 1 GiB, min replicas
zero. The Groq key is a Container Apps secret.

- **Azure for Students cannot use ACR Tasks**, so `az containerapp up --source .`
  fails with `TasksOperationsNotAllowed`. The image is built by
  `.github/workflows/publish-image.yml` and published to
  `ghcr.io/samisalah221/syllabus-ai:latest`, which must stay a **public** package or
  Container Apps cannot pull it.
- To ship a change: push to main, wait for the image workflow, then
  `az containerapp update --name syllabusai --resource-group syllabusai --image
  ghcr.io/samisalah221/syllabus-ai:latest --revision-suffix <git short sha>`.

  **The `--revision-suffix` is not optional, and leaving it off fails silently.**
  Container Apps creates a new revision only when the template changes, and the
  image string `...:latest` is identical every time, so the command reports
  "Succeeded" and changes nothing. Seen on 2026-08-05: the deploy returned success,
  `revision list` still showed one revision from two days earlier, and the live
  `/metrics` was still missing a field the new code adds. A unique suffix forces a
  new revision, which pulls the tag again.

  Confirm the new build is actually serving before believing the deploy:
  `curl -s <url>/metrics` and check for something only the new code emits, then run
  `python scripts/smoke_deployment.py`.
- The Azure CLI is not on PATH in this shell. Use
  `& "C:\Program Files\Microsoft SDKs\Azure\CLI2\wbin\az.cmd"`, and do not pipe its
  output through `2>&1 | ConvertFrom-Json` in PowerShell 5.1, because a WARNING line
  gets merged into the JSON and breaks the parse.
- **`pip install torch` on Linux installs the CUDA build.** That was 3013 MB of a
  3376 MB image, for GPU runtime a CPU container never executes. Installing from the
  PyTorch CPU index first cut the image to 913 MB. Anything that increases image size
  is paid on every cold start.
- Demo summaries in `data/demo_summaries/` are baked into the image so a cold start
  costs no LLM calls. Regenerate them if the eval syllabi change.

## Verification notes

- (Retired with the Streamlit UI, kept because the technique generalises.)
  Streamlit renders its radios and buttons as hidden inputs behind styled labels.
  Playwright clicks time out waiting for stability. Click through
  `browser_evaluate` instead, finding the element by text and calling `.click()`.
- Playwright's `fill()` does **not** work on Streamlit inputs. It sets the DOM value,
  but React never sees a change event, so the Python side keeps the old value: the
  form looks filled in the browser and submits empty. Set values through the native
  setter and dispatch the events yourself:

  ```js
  const proto = el instanceof HTMLTextAreaElement
    ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  ```

  Textareas commit on Ctrl+Enter or blur, so dispatch that too before clicking submit.
- Expander bodies (`View sources`) do not appear in `document.body.innerText` even when
  open. Assert on the API response for values like relevance scores, not the DOM.
- API errors deliberately return generic messages. When debugging a 500, read the
  server log for the traceback; the response body will not tell you anything.

## Provider and streaming notes (Phase 1)

- Generation never imports a vendor SDK directly. It goes through `get_provider()`
  in `src/llm.py`. Tests patch `src.generation.get_provider`, not `ollama`.
- `get_provider()` is `lru_cache`d, so `LLM_PROVIDER` is read once per process.
  Switching providers means restarting the server, which is why the eval harness
  and the demo set it through the environment rather than at runtime.
- `generate_answer_stream()` returns `(sources, generator)`. History is appended
  only when the generator is exhausted, so an abandoned stream does not poison the
  next turn.
- In SSE, retrieval runs before the response body starts so its failures are real
  HTTP errors. Once tokens flow the status is already sent, so later failures are
  delivered as `{"type": "error"}` events. Clients must handle both.
- Groq served `llama-3.3-70b-versatile` and `llama-3.1-8b-instant` until
  2026-08-16. Check `GET /openai/v1/models` before assuming a model id still
  exists: that assumption is exactly what took the deployment down.

## Limits and faults seen in production (December 2026)

- Groq's free tier allows 8,000 tokens a minute for each model, shared by everyone.
  A handful of questions in the same minute hit it, and it used to surface as a 500.
  `_call` in `src/llm.py` now borrows the fallback model for that request only, and
  when no model is free the client gets a 503 with `code: busy` and `retry_after`.
  The SDK's own retries are off, so that function is the only place that retries.
- A daily limit is a different answer from a busy minute: it is reported as the
  global budget running out, because waiting a minute will not help.
- Chroma 1.5.0 sometimes answers "Error creating hnsw segment reader" after many
  collections have been written. Waiting never clears it and reopening the client
  does, so that one error reopens and reads once more. The cause is upstream.
- `due_at` from Canvas is a UTC instant. 11:59 PM in Arizona is the next day in UTC,
  which put every deadline a day late. The browser sends `due_on`, the local day,
  and that wins wherever a date is shown or indexed.
