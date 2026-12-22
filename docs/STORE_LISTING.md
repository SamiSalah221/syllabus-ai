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
Every answer is already in the syllabus. Finding it is the hard part.

SyllabusAI reads the syllabi in your Canvas courses and answers questions about them.
Ask when the midterm is, what happens if you hand something in late, or how much the
final is worth. You get an answer and the passage it came from, so you can check it.

One page shows all of your classes together. This week and next week are laid out day
by day, with what is due, what is late, and what you have already turned in. Dates
that appear only in a syllabus sit beside the ones Canvas knows about, and each one
says where it came from.

Install it and it works. There is no account, no API key, and nothing to run on your
own computer.

What it does:
- Answers questions about one class, or across all of your classes at once
- Shows the passage behind every answer
- Says it does not know when the syllabus does not say
- Reads syllabi typed into Canvas and syllabi attached as PDF or Word files
- Shows every deadline and every current grade on one page
- Lets you add a class that is not in Canvas, from a file or pasted text
- Exports the dates in a class as a calendar file
- Works out what you need on the remaining work to reach the grade you want

What to know before you install:
- It runs on a free plan shared by everyone who uses it, so there is a limit on how
  many questions it can answer in a day. When the limit is reached, it tells you.
  Your saved dates and the grade calculator keep working.
- It reads what your instructor wrote. If a date matters, check the passage.

Your privacy:
- Your grades are read from Canvas, shown to you, and never sent anywhere
- Your syllabi are kept in your browser. The server holds a copy only while it is
  answering, and forgets it when it goes to sleep
- There are no ads, no sign up, and no analytics service. The server keeps a count of
  how often it is used, with no questions, names, or course names in it
- Everything the extension reads, and everywhere it goes, is in the privacy policy

SyllabusAI is an independent project. It is not affiliated with Instructure or with
any university. It is open source under the MIT licence:
https://github.com/SamiSalah221/syllabus-ai
```

## Privacy tab

**Single purpose**

```
Help a student understand and keep up with the syllabi of their own classes: answer
questions from the syllabus text, and show the dates and grades of those classes
together in one place.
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
injects the chat panel into that page. When the user opens the page that shows all of
their classes, it also reads the list of their current courses, and the syllabus,
assignments, and their own scores in each, using the Canvas session they are already
signed in to. Most Canvas instances are served from instructure.com subdomains, and
canvas.asu.edu is a large one that is not.
```

`https://*.inscloudgate.net/*`, `https://*.instructuremedia.com/*` and
`https://instructure-uploads.s3.amazonaws.com/*`

```
Canvas keeps attached files on these servers. When a syllabus is a PDF or Word file,
the download link on the course page redirects to one of them, and the extension needs
access to read the file. It requests only files attached to the user's own courses.
```

Optional host permission, `https://*/*`

```
Universities host Canvas at their own addresses, such as canvas.university.edu, and
there is no published list of them to enumerate in advance. This permission is never
requested at install time. It is requested one origin at a time, from a button in the
popup, while the user is looking at the site they want to enable, and the content
script checks that the page is genuinely Canvas before injecting anything. A student
whose school uses a listed address does not see that request. Some schools keep
attached files on a separate address. The same permission is then requested for that
one address, from a button the student presses, so the attached syllabus can be read.
```

The hosted server address

```
The extension sends the syllabus text and the user's questions to the SyllabusAI
server so it can produce an answer. This is the default and requires no configuration.
The user can point it at their own server instead in the advanced settings.
```

The dashboard has one box for every site, limited to 1,000 characters. Paste this there:

```
instructure.com and canvas.asu.edu: read the syllabus, assignments, due dates and the user's own scores in their Canvas courses, with the session they are already signed in to, and show the panel on course pages.

inscloudgate.net, instructuremedia.com and instructure-uploads.s3.amazonaws.com: Canvas keeps attached files here. Needed to read a syllabus attached as a PDF or Word file.

azurecontainerapps.io (one address): the SyllabusAI server. Syllabus text and questions go here to be answered. Scores are never sent.

https://*/* is optional and never requested at install. Universities host Canvas at their own addresses and no list of them exists. One address at a time is requested, from a button the user presses: their school's Canvas, or the server where their school keeps attached files.
```

**Remote code**: No. All code is contained in the package.

**Data usage disclosures**

- Website content: collected. The syllabi of the user's own courses, the assignment
  names and due dates in them, any syllabus the user adds by hand, and the questions
  they type are sent to the SyllabusAI server, and from there to the model
  provider that writes the answer. Used only for that.
- The user's own scores are read from Canvas to show their grades and fill in the
  grade calculator. They are processed entirely on the user's device, are never
  transmitted to the SyllabusAI server or to the model provider, and are not stored.
- Not sold to third parties. Not used for advertising, credit assessment, or lending.
- Not used for any purpose unrelated to the extension's single purpose.

- Authentication information: collected, only because of the optional field for the
  user's own Groq key. The key passes through the server to Groq and is not kept there.

Everything else on the disclosure list (personal information, health, financial,
personal communications, location, activity tracking) is **not collected**.

**Privacy policy URL**

```
https://samisalah221.github.io/syllabus-ai/privacy.html
```

Enable GitHub Pages first: Settings, Pages, deploy from branch `main`, folder
`/docs`. Confirm the page loads before submitting, because a policy URL that 404s is
a rejection.

## Test instructions tab

No credentials. Additional instructions (500 characters max):

```
No account is needed to test the main features.
1. Click the SyllabusAI icon, then "Open all my classes".
2. Press "Add a class", type any name, paste any course syllabus text (or drop a PDF), and save.
3. Its dates appear on the page. Ask a question in the box at the top right. The answer shows the passage it came from.
The panel on course pages and the grades need a student account on a Canvas site. The first answer can take up to a minute while the server wakes up.
```

## Assets needed

| Asset | Size | Status |
|---|---|---|
| Icon | 128x128 | Already in `extension/icons/icon128.png` |
| 1. All classes, one week | 1280x800 | `docs/store/week-1280x800.png` |
| 2. One question, every class | 1280x800 | `docs/store/answer-1280x800.png` |
| 3. Grade calculator | 1280x800 | `docs/store/whatif-1280x800.png` |
| 4. Panel, chat | 1280x800 | `docs/store/panel-chat-1280x800.png` |
| 5. Panel, course facts | 1280x800 | `docs/store/panel-facts-1280x800.png` |
| Small promo tile | 440x280 | Optional, improves placement |

Upload them in this order. They are the real extension running on invented classes, so
nothing in them is a real course or a real person. Make them again after any change to
a screen with `python scripts/store_screenshots.py`.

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
