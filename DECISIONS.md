# Decisions

Why this is built the way it is, including the things that were tried and thrown
away. Every number here was measured by `evals/run_evals.py` against the golden set
in `data/eval/`, and can be reproduced.

## Retrieval

### Cosine distance, not the default

Chroma defaults to squared L2. LangChain then converts distances to relevance with
`1 - distance / sqrt(2)`, which returns negative numbers once the distance passes
`sqrt(2)`. Users were being shown "relevance: -0.166".

Sentence transformer embeddings are meant to be compared with cosine anyway, so the
collection is created with `hnsw:space: cosine`. Chroma fixes the metric when the
collection is created, so this only takes effect on re-ingestion, which is the kind
of thing that is very confusing to debug later. `tests/test_store.py` locks it in.

### A cross encoder, because the numbers said so

Dense retrieval alone ranked a course description above the chunk that contained the
midterm date. A cross encoder reads the question and the chunk together instead of
comparing two independently produced embeddings, and it fixed that case.

Searching the whole 25 chunk corpus at once:

| | hit@1 | hit@3 | MRR |
|---|---|---|---|
| Dense only | 0.631 | 0.892 | 0.763 |
| Dense plus rerank | 0.862 | 0.985 | 0.916 |

It costs about 12 ms to 660 ms per query on CPU. Large as a multiple, small next to
the seconds an LLM spends generating, so it is on by default with `RERANK_ENABLED`
and `CANDIDATE_K` available to trade accuracy back for time.

### BM25 was built, measured, and deleted

Hybrid search with reciprocal rank fusion worked on its own, lifting pooled hit@1
from 0.631 to 0.769. Then the cross encoder went in on top and the numbers stopped
moving: dense plus rerank and dense plus BM25 plus rerank scored **identically on
every metric, to three decimals**.

That result was suspicious enough to check rather than accept. BM25 was confirmed to
be running and returning scored hits, and the candidate pool was narrowed from 20 to
5 to force a real choice between the two. Still identical.

The explanation holds: the reranker reads 20 candidates out of a 25 chunk corpus, so
it sees nearly everything whatever order it arrives in, and sorts it itself.

So BM25 came out, with its dependency, its cache, and that cache's invalidation
logic. It would plausibly earn a place on a corpus large enough for candidate recall
to be the bottleneck. That is a hypothesis, and shipping complexity on a hypothesis
is how a codebase rots.

### Chunk size is still 1000, and that is not a considered choice

It is the value the project started with. The evals would support tuning it, and the
weakest slice (grading questions, 0.700 pooled hit@1) is plausibly a chunking
problem, since a grading table gets split across chunks. It has not been measured, so
it is not claimed as deliberate.

## Evaluation

### Two conditions, because one of them is saturated

A single syllabus produces four to six chunks, so retrieving five returns nearly the
whole document and hit@5 pins to 1.000 with no room to show whether a change helped.
That number is useless for judging anything.

So every question is also run against a pooled index of all 25 chunks from all five
syllabi. It is harder, it has headroom, and it is the condition worth arguing about.
Both are reported rather than quietly picking the flattering one.

### The golden set validates itself

Every answerable question carries the verbatim sentence that answers it, and the run
aborts if any evidence string is not found in its syllabus. A typo in an evidence
string would otherwise depress every score forever while looking exactly like a
retrieval problem, which is a genuinely nasty class of bug in a measurement harness.

### The corpus is written, not scraped

Five syllabi, deliberately different in shape: dense prose, a week by week table, a
policy heavy online course, a lab course with a hard prerequisite on passing lab, and
a sparse project course. Written rather than collected so they can ship publicly with
the demo without a licensing question, and so ground truth is exact.

The tradeoff is honest: they are not real syllabi, and real ones are messier. Adding
real ones would strengthen the claim, and the harness picks up any `.txt` dropped
into `data/eval/syllabi/`.

### A small custom judge instead of RAGAS

Three things are measured: whether every claim is supported by the retrieved context,
whether the answer matches the expected one, and whether the model declines when the
syllabus genuinely does not say. Each returns a score and a one sentence reason, so a
low score can be read rather than trusted.

RAGAS would have brought a dependency, its own opinions about metric definitions, and
another layer to explain. A hundred lines that can be read start to finish was the
better trade at this size.

## Architecture

### ChromaDB, and what would replace it

Chroma is a file on disk with no server to run, which suits a project where the
point is that a student can run it on their own laptop. At five syllabi and 25
chunks, nothing about the vector store is the bottleneck.

Postgres with pgvector is the answer at the point where there are multiple users
needing isolation, or the index outgrows one machine. Neither is true, so the
simplest thing that works is what is here.

### A provider interface, not a vendor SDK

Generation goes through `chat()` and `stream()` on `src/llm.py`. Ollama is the
default so the project runs with no API key and nothing leaving the machine, and any
OpenAI compatible endpoint is one config change away.

That seam paid for itself immediately: the hosted demo needs a cloud model, the eval
judge needs a different model than the one being judged, and a local model being
broken stopped blocking work.

### Streaming sends sources first

`/chat/stream` emits sources, then tokens, then `[DONE]`. Citations render before a
single word of the answer exists.

The detail worth knowing: retrieval runs before the response body opens, so retrieval
failures are ordinary HTTP errors. Once tokens are flowing the status line is gone,
so a failure after that arrives as an error event instead. Clients handle both.

### Extraction never breaks ingestion

Pulling out dates and grading weights is a second LLM call that can fail. It is
wrapped so it logs and moves on, because a student who cannot ask questions has lost
the actual product, while one without a calendar export has lost a convenience.

Dates are validated with `date.fromisoformat` and a bad one is rejected outright. A
garbled date is worse than no date: it silently produces a calendar entry in the
wrong year.

### Grade math is not clamped

If a target needs 112 percent on the final, the calculator says 112. Clamping to 100
would tell a comforting lie at exactly the moment the honest number matters.

## Serving many students at once

The project began as something one person ran on one machine. Making it a thing
students install changed four decisions, and these are the ones worth defending.

### Separating users without accounts

The extension generates a random UUID once and sends it with the Canvas hostname.
The server hashes the pair into sixteen hex characters and namespaces the vector
collection and the stored summary by it.

An account would have been the conventional answer and it is the wrong one here.
Signing up is the single biggest thing standing between a student and a tool they
tried once, and an account would mean holding an email address, a password hash,
and a legal relationship, in exchange for the ability to separate one person's
syllabus from another's. A random number does that and nothing else.

The hostname is in the hash because course ids repeat across schools: course 12345
at one university has nothing to do with course 12345 at another.

Being honest about the limit: an install id is self issued, so it is not a security
boundary. Someone who wants a thousand of them can have them. It separates honest
users from each other, and the daily budget is what caps the damage from the rest.

### The server keeps nothing it cannot lose

The container scales to zero, so its disk goes away regularly. The obvious fix is a
mounted volume, and it was rejected: Chroma persists through SQLite, SQLite over SMB
is a documented locking and corruption hazard, and network storage on half a core is
slow. It also adds a paid resource to a project whose entire pitch is that it is free.

So the browser holds the syllabus and the server is a calculator. A missing course
returns a code the client understands, and the extension re-uploads from its own copy
without telling anyone. Because ingestion also accepts the summary it was given
earlier, rebuilding a course costs no model call at all: embedding runs on local CPU.

Two things fall out of this that were not the goal but are worth having. Evicting an
old collection is safe, since clients rebuild transparently. And the privacy policy
gets to say something short and true: your syllabus lives in your browser.

### A daily budget, and saying what it really buys

One free tier key allows 100,000 tokens a day for everyone put together. A chat turn
costs roughly 1,700 estimated tokens, so the honest capacity is forty to fifty
questions a day. That is tens of students, not thousands, and it is written that way
in the README and the store listing rather than discovered by a user at noon.

Per install counts stop one browser taking the day; a global ceiling stops the sum
crossing the line the provider enforces. Two details that matter more than they look:
the install cap is checked first, so a heavy user is told they personally ran out
rather than that the site is busy; and running out never blocks ingestion, because
embedding is free, so the syllabus still indexes and only the dates wait for tomorrow.

Counters are in memory and reset on restart. That is a real weakness and an acceptable
one: this app scales to zero, so a restart means nobody has asked anything recently,
which is when an undercount costs least. The alternative is a database, which is the
one thing the stateless design is avoiding.

### Dates come from Canvas, not from the model

Canvas holds a real timestamp for every assignment. The model reads sentences and
guesses. So scraped dates win and extraction fills what Canvas does not know about:
exams described only in prose, holidays, the withdrawal deadline. Anything that is not
an unambiguous ISO date is dropped rather than interpreted, on the same principle the
calendar already followed: a date in the wrong year is worse than a missing one.

## The second interface was retired (2026-08-21)

There were two ways in: the Chrome extension on a Canvas page, and a Streamlit
app on localhost. The extension is the product. The Streamlit app was how the
project was demonstrated before the extension existed, and it kept the name of a
first class interface long after it had stopped being one.

It was also broken, and had been since the file upload endpoint learned to take
several files: it posted `file=` where the API had moved to `files=`, so every
upload came back a 422. Nothing caught it. `ui/` was outside both gates, so ruff
never linted it, mypy never checked it, and no test imported it. The production
image had been uninstalling Streamlit and excluding the directory for months,
which is a fair summary of how much it was needed.

Two interfaces also meant two grade calculators, two ways to be wrong about a
weighted average, and a README describing a setup step that led somewhere worse
than the extension. It is moved to `.trash/` rather than deleted, along with the
`ui` service in docker compose, the dependency, the mypy override, and the
pointer the API handed out at its root.

`src/grades.py` stays. It has no runtime caller now, and it is the reference the
extension's arithmetic is checked against: the same cases, in a language with a
test runner that already runs in CI.

## What production would need

Named here so it is clear these are known, not overlooked.

- **A real identity boundary.** The install id separates users but does not
  authenticate them, which is the right trade for a free tool and the wrong one for
  anything holding data that matters.
- **Postgres with pgvector**, once an index is too big for one machine, or once the
  stateless trick stops being enough because clients cannot hold their own data.
- **Prometheus instead of `/metrics`.** The current endpoint is in process and resets
  on restart. The shape maps onto Prometheus when it is worth exporting.
- **A persistent conversation store.** History is an in memory dict capped at 200
  entries and lost on restart. The same is true of the daily budget counters.
- **Extraction quality measured on real syllabi.** `evals/extraction_eval.py` exists
  and is tested; the labelled corpus does not. Until it does, the improvement to
  segment selection is demonstrated on one padded document rather than measured on a
  set, and the README says so.
- **Query condensing for follow up questions.** Retrieval currently uses the raw
  question, so "and what about the final?" retrieves poorly. It needs multi turn
  cases in the golden set first, because adding it unmeasured is exactly the habit
  this project is built to avoid.
