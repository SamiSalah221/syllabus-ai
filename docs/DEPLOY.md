# Deploying the demo

The hosted demo is the same code as a local install with `DEMO_MODE=1`. In that mode
the Canvas endpoints and every ingestion path are closed, the only courses that exist
are the five syllabi in `data/eval/syllabi/`, and rate limits are on because the API
key belongs to whoever deployed it.

## What is deployed now

<https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io/>

Azure Container Apps, resource group `syllabusai`, region eastus, 0.5 vCPU and
1 GiB, scaling between zero and one replica. The image is built by GitHub Actions
and published to `ghcr.io/samisalah221/syllabus-ai:latest`.

To ship a change: push to `main`. The image rebuilds itself, then:

```bash
az containerapp update \
  --name syllabusai --resource-group syllabusai \
  --image ghcr.io/samisalah221/syllabus-ai:latest
```

## Why the image is not built inside Azure

`az containerapp up --source .` fails on this subscription with
`TasksOperationsNotAllowed`. Azure for Students cannot use ACR Tasks, which is
the service that builds a Dockerfile in the cloud.

So the build lives in `.github/workflows/publish-image.yml` and publishes to
GitHub's container registry instead. That turned out better anyway: no Docker
install is needed to deploy, every image traces to a commit, and layer caching
means torch and the two models are not rebuilt when only application code
changes.

The package has to be **public** for Container Apps to pull it without
credentials. It contains only this project's own MIT licensed code.

## Image size, and the trap in it

The image is about 913 MB. It was 3376 MB, with a single 3013 MB layer, until the
cause turned up: **on Linux, a plain `pip install torch` resolves to the CUDA build**
and pulls in gigabytes of NVIDIA GPU runtime that a CPU only container never runs.
Nothing asks for it, it is simply the default.

Size is not free here. The platform pulls the whole image before it can start a
container, so a scale to zero service pays for it on every cold start, which is the
one delay a visitor actually notices. Installing torch from the PyTorch CPU index
first, so the later resolve sees it satisfied, removed 2463 MB.

The test and lint tooling is uninstalled in the same layer, since a running demo has
no use for pytest, mypy, ruff, or streamlit.

## Cold starts

`--min-replicas 0` means no charge while idle, and a wait while the platform pulls
the image and starts a container. The demo page says so, so it reads as waking up
rather than broken.

Keeping a replica always warm is the obvious fix and is not worth it here: 0.5 vCPU
running continuously is roughly 1.3 million vCPU seconds a month against a free grant
of 180,000, so it would leave the free tier and start spending the credit. For
something clicked occasionally, a cold start is the right price for zero cost.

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
az provider register --namespace Microsoft.ContainerRegistry
az provider register --namespace Microsoft.App
az provider register --namespace Microsoft.OperationalInsights
az group create --name syllabusai --location eastus
```

### Publish the image

Push to `main`, or run the workflow by hand:

```bash
gh workflow run publish-image.yml
```

Then, once only, make the package public so Container Apps can pull it without
credentials: GitHub, Your packages, syllabus-ai, Package settings, Change visibility.

### Create the app

The API key goes in as a secret and is referenced through the environment variable.
Never paste it as a plain value, which anyone with portal access can read.

```bash
az containerapp create \
  --name syllabusai \
  --resource-group syllabusai \
  --environment syllabusai-env \
  --image ghcr.io/samisalah221/syllabus-ai:latest \
  --target-port 7860 \
  --ingress external \
  --cpu 0.5 --memory 1.0Gi \
  --min-replicas 0 --max-replicas 1 \
  --secrets "groq-key=<your Groq key>" \
  --env-vars DEMO_MODE=1 LLM_PROVIDER=openai_compat RATE_LIMIT_ENABLED=true \
             OPENAI_COMPAT_API_KEY=secretref:groq-key
```

Container Apps only accepts certain CPU and memory pairs. 0.5 vCPU with 1 GiB is the
smallest that fits the 554 MB footprint, and it stretches the free grant furthest.
`--min-replicas 0` is what makes it scale to zero and cost nothing while idle.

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
