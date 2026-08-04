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

## What production would need

Named here so it is clear these are known, not overlooked.

- **Authentication and per user isolation.** Course ids are a flat namespace with no
  notion of who owns what. Fine for one person on one machine, not for a service.
- **Postgres with pgvector**, once there are users to isolate or an index too big for
  one machine.
- **Prometheus instead of `/metrics`.** The current endpoint is in process and resets
  on restart. The shape maps onto Prometheus when it is worth exporting.
- **A persistent conversation store.** History is an in memory dict capped at 200
  entries and lost on restart.
- **Query condensing for follow up questions.** Retrieval currently uses the raw
  question, so "and what about the final?" retrieves poorly. It needs multi turn
  cases in the golden set first, because adding it unmeasured is exactly the habit
  this project is built to avoid.
