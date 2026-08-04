# Deploying the demo

The hosted demo is the same code as a local install with `DEMO_MODE=1`. In that mode
the Canvas endpoints and every ingestion path are closed, the only courses that exist
are the five syllabi in `data/eval/syllabi/`, and rate limits are on because the API
key belongs to whoever deployed it.

## The constraint that rules out most free tiers

**It needs about 700 MB of memory.** Measured 554 MB with the embedding model, the
cross encoder, and the app all loaded, and torch is roughly 470 MB of that.

Anything advertising a 512 MB free tier will not run this, which quietly eliminates
Render's free web services and several others. Check the memory number before
believing a "free tier" claim.

If the footprint ever needs to come down, replacing torch with ONNX Runtime for both
models is the move: same models, a fraction of the memory, and a much smaller image.
Not done, because nothing has needed it yet.

## Recommended: Azure Container Apps

Azure for Students gives a 100 dollar credit with **no credit card**, just a student
email, and Container Apps includes 180,000 vCPU seconds, 360,000 GiB seconds, and 2
million requests free every month, scaling to zero when nobody is using it. At 0.5
vCPU and 1 GiB that free grant is around 100 hours of actual request handling a
month. A demo that gets clicked occasionally uses minutes of it.

### One time setup

1. Claim the student credit at <https://azure.microsoft.com/free/students>.
2. Install the Azure CLI, then:

```bash
az login
az extension add --name containerapp --upgrade
az provider register --namespace Microsoft.App
az provider register --namespace Microsoft.OperationalInsights
az group create --name syllabusai --location eastus
```

### Deploy

From the repository root. This builds the root `Dockerfile` in the cloud, so no local
Docker install is needed.

```bash
az containerapp up \
  --name syllabusai \
  --resource-group syllabusai \
  --location eastus \
  --source . \
  --target-port 7860 \
  --ingress external \
  --env-vars DEMO_MODE=1 LLM_PROVIDER=openai_compat
```

The first build takes a while, mostly torch and baking the models into the image.

### Add the API key as a secret

Never as a plain environment variable, which is readable by anyone with portal
access.

```bash
az containerapp secret set \
  --name syllabusai --resource-group syllabusai \
  --secrets groq-key=<your Groq key>

az containerapp update \
  --name syllabusai --resource-group syllabusai \
  --set-env-vars OPENAI_COMPAT_API_KEY=secretref:groq-key
```

### Give it enough memory

The default allocation is smaller than this needs.

```bash
az containerapp update \
  --name syllabusai --resource-group syllabusai \
  --cpu 0.5 --memory 1.0Gi
```

Container Apps only accepts certain CPU and memory pairs. 0.5 vCPU with 1 GiB is the
smallest that fits, and it stretches the free grant furthest.

### Check it

```bash
az containerapp show --name syllabusai --resource-group syllabusai \
  --query properties.configuration.ingress.fqdn -o tsv
```

That prints the public hostname. Then:

```bash
curl https://<hostname>/health
curl https://<hostname>/courses
```

`/courses` should list five courses. An empty list means the syllabi did not make it
into the image: confirm `data/eval/syllabi/` was copied.

## Alternatives

| Host | Free? | Notes |
|---|---|---|
| Azure Container Apps | Yes, plus student credit | No credit card with a student email |
| Google Cloud Run | Yes, same size grant | Needs a card on file even to stay at zero |
| Hugging Face Spaces | No, needs Pro at 9 dollars a month | Docker Spaces became paid. Recognisable domain for AI roles |
| Render free tier | No | 512 MB, which this does not fit in |

Hugging Face is still the option a recruiter recognises fastest. If the subscription
is worth that to you, the same `Dockerfile` works: create a Docker Space, add
`OPENAI_COMPAT_API_KEY` as a secret, and put this at the top of the README the Space
builds from:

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

## Things worth knowing

- **It sleeps.** Scaling to zero means the first request after a quiet spell waits for
  a cold start, which for this image is tens of seconds. The demo page says so, so it
  reads as waking up rather than broken.
- **Reranking costs about 660 ms per query on a normal CPU**, and more on half a vCPU.
  If it feels slow, `RERANK_ENABLED=false` gives the time back and costs about 0.23 of
  pooled hit@1. `CANDIDATE_K=5` is the middle ground.
- **The vector store lives inside the container** and is rebuilt on every cold start.
  For five syllabi that takes seconds.
- **One worker on purpose.** Metrics and conversation state are in process.
- **Groq's free tier is 100,000 tokens a day**, shared by everyone using the demo. The
  10 requests a minute limit is what stops one visitor spending it in a burst.
