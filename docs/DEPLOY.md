# Deploying the demo

The hosted demo runs the same code as a local install, with `DEMO_MODE=1`. In that
mode the Canvas endpoints and all ingestion are closed, the only courses that exist
are the five syllabi in `data/eval/syllabi/`, and rate limits are on because the API
key belongs to whoever deployed it.

Target is a Hugging Face Space on the free CPU tier. Nothing here is specific to
Hugging Face except the port and the README frontmatter.

## What you need

- A Hugging Face account (free)
- A Groq API key (free tier at https://console.groq.com)

## Steps

**1. Create the Space**

New Space, SDK **Docker**, hardware **CPU basic (free)**. Name it something like
`syllabus-ai`.

**2. Add the API key as a secret**

Settings, then Variables and secrets, then New secret:

```
OPENAI_COMPAT_API_KEY = <your Groq key>
```

A secret, not a variable. Variables are visible to anyone who can see the Space.

**3. Point the Space at this repository**

Either push this repo to the Space remote, or connect the GitHub repo. The Space
builds from `Dockerfile`, so rename or copy `Dockerfile.demo` to `Dockerfile` in
whatever you push.

**4. Give the Space a README with frontmatter**

Hugging Face reads configuration out of the README's YAML header. The project's own
README has no frontmatter, so add one to the copy the Space builds from:

```yaml
---
title: SyllabusAI
emoji: 📚
colorFrom: blue
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
---
```

**5. Build**

The first build takes a while, mostly downloading torch and baking the embedding and
reranking models into the image. That is deliberate: models are cached at build time
so the first visitor is not waiting on a download.

## Checking it worked

```bash
curl https://<your-space>.hf.space/health
curl https://<your-space>.hf.space/courses
```

`/courses` should list five courses. If it returns an empty list, the syllabi did not
make it into the image: confirm `data/eval/syllabi/` was copied.

Then open the Space and ask "When is the midterm?" about CSE 310.

## Things worth knowing

- **Free Spaces sleep.** After a quiet spell the first request wakes the container
  and can take around 30 seconds. The demo page says so rather than looking broken.
- **Reranking costs about 660 ms per query on CPU.** Worth it locally. If the free
  tier feels slow, `RERANK_ENABLED=false` trades roughly 0.23 of pooled hit@1 for the
  time back, and `CANDIDATE_K=5` is the middle ground at about a quarter of the
  reranking work for 0.031 hit@1.
- **The vector store lives inside the container** and is rebuilt on every cold start.
  For five syllabi that is a few seconds. Space storage is ephemeral anyway.
- **One worker on purpose.** Metrics and conversation state are in process, and the
  free tier has a single core.
- **Groq's free tier is 100,000 tokens a day**, shared across everyone using the
  demo. The 10 requests a minute limit is what keeps one visitor from spending it in
  a burst.
