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

Install it and it works. There is no account, no API key, and nothing to run on your
own computer.

It also pulls out the things worth having as a list rather than a conversation: every
key date, taken from Canvas itself where Canvas knows them, the grading breakdown, and
a calendar file you can import so your deadlines show up alongside everything else.
There is a grade calculator too, for the week fourteen question of what you need on the
final.

SyllabusAI is free and runs on a free plan, which means there is a limit on how many
questions it can answer in a day across everyone using it. If you reach it, it tells
you when it resets, and your dates and your grade calculator keep working in the
meantime.

What it does:
- Answers questions about the syllabus of whatever Canvas course you are on
- Shows the passage behind every answer, so you can verify it
- Says it does not know instead of inventing a date it cannot find
- Reads syllabi that are uploaded as a PDF, not just typed into the page
- Lists key dates and grading weights, and exports deadlines as a calendar file
- Fills in the grade calculator from your actual Canvas scores, and works out what
  you need on what is left to hit the grade you want. Your scores stay in your
  browser and are never sent anywhere.
- Streams answers as they are written

What it does not do:
- No analytics, no tracking, no advertising
- No account, no sign up, no password
- No reading of anything except the syllabus of the course you are looking at

Your syllabus is kept in your browser. The server holds it only while it is answering
and forgets it when it goes to sleep. You are identified by a random number your
browser made up, and nothing else: not your name, your email, or your Canvas account.
The privacy policy says exactly where the text goes and who sees it.

SyllabusAI is open source under the MIT licence, and its retrieval quality is measured
against a published set of test questions rather than asserted. Code, the numbers, and
the privacy policy are at:
https://github.com/SamiSalah221/syllabus-ai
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
Stores the syllabus text of courses the user has opened, together with the dates and
grading table extracted from it, so the panel keeps working when the server has
discarded its copy. Also stores the user's settings and a randomly generated
identifier that separates one installation's courses from another's. All of it is
local to the user's device.
```

`activeTab`

```
When the user opens the popup, the extension checks the address of the current tab so
it can offer to enable SyllabusAI for that site if it is a Canvas instance the
extension does not already cover. It reads only the address, only while the popup is
open, and only because the user opened it.
```

`scripting`

```
After the user explicitly grants access to their university's own Canvas address, the
extension registers its content script for that origin. Without this the permission
the user just granted would have no effect until the browser restarted.
```

`https://*.instructure.com/*` and `https://canvas.asu.edu/*`

```
The extension reads the syllabus from the Canvas course page the user is viewing and
injects the chat panel into that page. Most Canvas instances are served from
instructure.com subdomains, and canvas.asu.edu is a large one that is not.
```

Optional host permission, `https://*/*`

```
Universities host Canvas at their own addresses, such as canvas.university.edu, and
there is no published list of them to enumerate in advance. This permission is never
requested at install time. It is requested one origin at a time, from a button in the
popup, while the user is looking at the site they want to enable, and the content
script checks that the page is genuinely Canvas before injecting anything. A student
whose school uses a listed address never sees the request at all.
```

The hosted server address

```
The extension sends the syllabus text and the user's questions to the SyllabusAI
server so it can produce an answer. This is the default and requires no configuration.
The user can point it at their own server instead in the advanced settings.
```

**Remote code**: No. All code is contained in the package.

**Data usage disclosures**

- Website content: collected. The syllabus of the course the user is viewing and the
  questions they type are sent to the SyllabusAI server, and from there to the model
  provider that writes the answer. Used only for that.
- The user's own scores in that course are read from Canvas to fill in the grade
  calculator. They are processed entirely on the user's device, are never
  transmitted to the SyllabusAI server or to the model provider, and are not stored.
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
| Screenshot, chat | 1280x800 | `docs/store/screenshot-chat-1280x800.png` |
| Screenshot, course facts | 1280x800 | `docs/store/screenshot-facts-1280x800.png` |
| Small promo tile | 440x280 | Optional, improves placement |

Both screenshots are ready to upload as they are. They were taken against
`scripts/mock_canvas.py`, which is shaped like Canvas but is not Canvas, so nothing
in them is a real course or a real person.

Retaking them on a real ASU course would be better, because the page behind the panel
would be genuine. The flow is: start the extension unpacked, open a course, ask
"When is the midterm and what is it worth?", expand the sources, then the Course facts
tab. A 1280x800 window frames it the way these do.

## Before submitting

- [ ] `python scripts/package_extension.py` and confirm the zip contents
- [ ] Load the unpacked folder in Chrome and check for zero manifest warnings
- [ ] Install the zip on a second Chrome profile and confirm it works from scratch
- [ ] Confirm the privacy policy URL loads
- [ ] Register the developer account (one time 5 dollar fee)

Review usually takes a few days. The broad optional host permission is the thing most
likely to draw a follow up question, which the justification above is written to
answer before it is asked. Note that packaging strips the localhost entries out of the
manifest automatically, so the submitted build never mentions a local server.
