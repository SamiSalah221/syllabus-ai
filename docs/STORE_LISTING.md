# Chrome Web Store listing

Copy and answers to paste into the developer dashboard. Everything here is written
to be true, because the reviewer checks the claims against what the code does.

## Basics

**Name**

```
SyllabusAI for Canvas
```

**Short description** (132 characters max, currently 108)

```
Ask questions about your Canvas syllabus and get answers with the exact passage they came from.
```

**Category**: Education
**Language**: English

## Detailed description

```
Every answer is already in the syllabus. Finding it is the annoying part.

SyllabusAI adds a chat panel to your Canvas course pages. Ask when the midterm is,
what happens if you hand something in late, or how much the final is worth, and get
an answer back with the passage of the syllabus it came from, so you can check it.

It also pulls out the things worth having as a list rather than a conversation: every
key date, the grading breakdown, and a calendar file you can import so the deadlines
you already had show up alongside everything else.

Your syllabus goes to a server you choose. By default that is SyllabusAI running on
your own computer, which means your coursework never leaves your machine and there is
no account to make. Setup instructions are in the repository.

What it does:
- Answers questions about the syllabus of whatever Canvas course you are on
- Shows the passage behind every answer, so you can verify it
- Says it does not know instead of inventing a date it cannot find
- Lists key dates and grading weights, and exports deadlines as a calendar file
- Streams answers as they are written

What it does not do:
- No analytics, no tracking, no advertising
- No account, no sign up, no password
- No reading of anything except the syllabus page you are looking at

SyllabusAI is open source under the MIT licence, and its retrieval quality is
measured against a published set of test questions rather than asserted. Code, setup
instructions, and the numbers are at:
https://github.com/SamiSalah221/syllabus-ai

Requires a SyllabusAI server. It runs locally with a free local model, or you can
point it at an API. The repository walks through both.
```

## Privacy tab

**Single purpose**

```
Answer a student's questions about the syllabus of the Canvas course page they are
viewing, using the text of that syllabus.
```

**Permission justifications**

`storage`

```
Stores the backend server address the user configures, and a flag per course
recording that its syllabus has already been processed so it is not re-sent on every
visit. Both are local to the user's device.
```

`https://*.instructure.com/*`

```
The extension reads the syllabus text from the Canvas course page the user is viewing
and injects the chat panel into that page. Canvas is served from instructure.com
subdomains, so this access is required for the extension to function at all.
```

`http://localhost:8000/*` and `http://127.0.0.1:8000/*`

```
The extension sends the syllabus text and the user's questions to a SyllabusAI server
that the user runs on their own computer, which is the default configuration and the
one that keeps coursework on the user's machine. Without this the extension has
nothing to answer with.
```

**Remote code**: No. All code is contained in the package.

**Data usage disclosures**

- Website content: collected. Used only to provide the extension's single purpose,
  by sending it to the user's configured server so it can answer questions about it.
- Not sold to third parties. Not used for advertising, credit assessment, or lending.
- Not used for any purpose unrelated to the extension's single purpose.

Everything else on the disclosure list (personal information, health, financial,
authentication, personal communications, location, activity tracking) is **not
collected**.

**Privacy policy URL**

```
https://samisalah221.github.io/syllabus-ai/privacy.html
```

Enable GitHub Pages first: Settings, Pages, deploy from branch `main`, folder
`/docs`. Confirm the page loads before submitting, because a policy URL that 404s is
a rejection.

## Assets needed

| Asset | Size | Status |
|---|---|---|
| Icon | 128x128 | Already in `extension/icons/icon128.png` |
| Screenshot | 1280x800 or 640x400 | Take on a real Canvas course page |
| Small promo tile | 440x280 | Optional, improves placement |

At least one screenshot is required. The most convincing one is the panel open on a
real course page with an answer and its sources visible.

## Before submitting

- [ ] `python scripts/package_extension.py` and confirm the zip contents
- [ ] Load the unpacked folder in Chrome and check for zero manifest warnings
- [ ] Install the zip on a second Chrome profile and confirm it works from scratch
- [ ] Confirm the privacy policy URL loads
- [ ] Register the developer account (one time 5 dollar fee)

Review usually takes a few days. An extension that talks to localhost sometimes draws
a follow up question, which the permission justifications above are written to answer
before it is asked.
