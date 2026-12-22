# Deploying

The deployment runs **two modes at once**, which the Dockerfile sets and which is
worth understanding before changing anything.

`DEMO_MODE=1` preloads the five syllabi in `data/eval/syllabi/` and serves the demo
page at `/`. Those courses are read only: ids from 800000 up cannot be overwritten by
anyone, whatever headers they send.

`HOSTED_MODE=1` opens ingestion and chat to extension users, each in a namespace
derived from the anonymous install id their browser generates. It also turns on the
daily token budget, because the API key belongs to whoever deployed it.

Both are needed. The demo has to keep working for anyone who lands on the URL while
real students use their own courses on the same server.

Rate limits are on in either mode, for the same reason.

## What the container does and does not keep

Nothing survives a scale to zero, and that is deliberate rather than a limitation to
work around. Do not add a volume: Chroma persists through SQLite, SQLite over network
storage is a locking and corruption hazard, and clients rebuild their own courses
from the copy they hold. `DECISIONS.md` has the full argument.

One consequence to remember when debugging: `preload()` calls `reopen_chroma()` after
indexing. Without it, Chroma cannot reliably read collections the same process just
wrote, and roughly a third of cold starts leave one demo course answering with a 500
for the life of the container.

## What is deployed now

<https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io/>

Azure Container Apps, resource group `syllabusai`, region eastus, 0.5 vCPU and
1 GiB, scaling between zero and one replica. The image is built by GitHub Actions
and published to `ghcr.io/samisalah221/syllabus-ai:latest`.

After any deploy, check it from the outside:

```bash
python scripts/smoke_deployment.py
```

It asks every demo course a question, ingests a course as two different installs
and confirms neither sees the other's, checks the guards, and prints what the day's
budget has been spent on. It exists because the failure that mattered most was a
single demo course quietly returning a 500 while everything else looked healthy.

To ship a change: push to `main`. The image rebuilds itself, then:

Pass a `--revision-suffix` that changes every time, or the deploy does nothing and
says it succeeded. Container Apps makes a new revision only when the template
changes, and `...:latest` is the same string on every deploy, so without a suffix
the old container keeps serving. A git short sha works and doubles as a record of
what is running.

```bash
az containerapp update \
  --name syllabusai --resource-group syllabusai \
  --revision-suffix $(git rev-parse --short HEAD) \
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
no use for pytest, mypy, or ruff.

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
  --env-vars DEMO_MODE=1 HOSTED_MODE=1 LLM_PROVIDER=openai_compat \
             RATE_LIMIT_ENABLED=true \
             OPENAI_COMPAT_API_KEY=secretref:groq-key
```

The Dockerfile already sets both mode flags, so a plain `containerapp update` picks
them up. They are repeated here because an app created without them would come up
read only and the extension would not work against it.

The budget knobs are all environment variables with sensible defaults, so they can be
tuned on a running app without a rebuild:

```bash
az containerapp update --name syllabusai --resource-group syllabusai \
  --set-env-vars GLOBAL_DAILY_TOKEN_BUDGET=180000 INSTALL_DAILY_CHATS=15 \
                 INSTALL_DAILY_INGESTS=25 MAX_TENANT_COLLECTIONS=300
```

`GET /metrics` reports what has been spent today, how many installs are active, and
how many requests were refused, which is what these should be tuned against.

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

## Who is using it

The counters on `/metrics` reset every time the app scales to zero. The numbers that
survive are in the log: each chat, ingest and calendar export writes one line,
`usage event=<chat|chat_all|ingest|calendar> tenant=<8 characters of a hash, or demo>`,
with no question, course name, host or install id in it.

```bash
az login
python scripts/usage_report.py
```

It finds the Log Analytics workspace behind the app and prints a row per day for the
last 30 days: distinct installs, chats, ingests and calendar exports. Days with
nothing logged have no row. The first run may ask to add the `log-analytics`
extension to the Azure CLI.

Read the installs column with two things in mind. The hash covers the install id and
the Canvas host, so one student with courses on two hosts counts twice. And the
scheduled smoke check ingests as new installs on every run, so it is in these
numbers too.

## Knowing when it breaks

The deployment answered nothing from 2026-08-16 to 2026-08-21 and nobody knew.
The provider had retired the model, `/health` kept returning 200 because it is
the app talking about itself, and the smoke check only runs when a person runs
it. Two things exist now so that cannot repeat quietly.

**`GET /ready` runs a real generation.** It asks the model for two characters
and returns 503 when that fails, with the provider's own error in the body:

```bash
curl -s https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io/ready
{"status":"ready","model":"openai/gpt-oss-120b","took_ms":1265,"answer":"OK"}
```

The answer is cached for `READY_TTL_SECONDS` (default 600), so calling it often
is free and nobody outside can spend the daily budget two tokens at a time.
`/health` stays cheap and untouched, because the extension wakes the server with
it on every first open.

**`.github/workflows/smoke.yml` runs every six hours.** It runs
`scripts/smoke_deployment.py --quick`, which asks whether the site is up,
whether the model answers, and whether one real ingestion and question work end
to end. A failure fails the workflow, and GitHub emails the last committer.
Run the whole set by hand from the Actions tab with the `full` input, or:

```bash
python scripts/smoke_deployment.py            # everything
python scripts/smoke_deployment.py --quick    # what the schedule runs
```

When the email arrives, in order:

1. `curl <url>/ready`. A `degraded` status names the provider's error.
2. If it says the model does not exist, the provider retired it. Check
   <https://console.groq.com/docs/deprecations>, pick the replacement, and set
   it without a rebuild:

   ```bash
   az containerapp update --name syllabusai --resource-group syllabusai \
     --set-env-vars OPENAI_COMPAT_MODEL=<new model> --revision-suffix model-<date>
   ```

   The container also carries `OPENAI_COMPAT_MODEL_FALLBACKS`, so a retirement
   degrades to a smaller model on its own rather than failing. The email is then
   telling you to choose deliberately, not that questions have stopped.
3. If it says the key is invalid, rotate it in the Groq console, then
   `az containerapp secret set --name syllabusai --resource-group syllabusai
   --secrets groq-key=<new>` followed by an `az containerapp update` with a new
   `--revision-suffix`, because a secret only takes effect in a new revision.
4. If `/health` itself times out, the container is cold. That is normal and
   takes about 40 seconds; the smoke script waits.

## Alternatives

| Host | Free? | Notes |
|---|---|---|
| Azure Container Apps | Yes, plus student credit | No credit card with a student email |
| Google Cloud Run | Yes, same size grant | Needs a card on file even to stay at zero |
| Hugging Face Spaces | No, needs Pro at 9 dollars a month | Docker Spaces became paid. |
| Render free tier | No | 512 MB, which this does not fit in |

If the Hugging Face subscription is worth it to you, the same `Dockerfile` works: create a Docker Space, add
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
