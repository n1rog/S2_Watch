# S2 Watch

S2 Watch is a cross-platform desktop monitor for messages from JS8Call and
future application adapters.

S2 Watch was created by N1ROG. Use **Help → About S2 Watch** to view the
application version and a short description.

**Help → S2 Watch Help** (or **F1**) opens the built-in help: sixteen searchable topics,
from getting started through exercises, reliability tools and troubleshooting, each with
worked examples. The topics are HTML files in `s2_watch/data/help/`, one per topic, with
links between them written `help:<topic>`.

The primary adapter connects to JS8Call's local TCP API, so the source
application can remain minimized while S2 Watch displays matching messages.
The text-log adapter remains available as a fallback for installations where
the TCP API is not enabled.

## Installing

**To install S2 Watch, see [INSTALL.md](INSTALL.md)**: clone this repository and run
`installer/install.sh` (or `installer\install.cmd`), then update with `git pull`; or run
the installer package from the [latest release](https://github.com/n1rog/S2_Watch/releases/latest).

Installed from a clone, S2 Watch runs the clone's code (an editable install), so `git pull`
updates it. When a pull changes `pyproject.toml`'s dependencies, S2 Watch installs them at
its next start, before Qt loads (`s2_watch/checkout.py`).

S2 Watch checks the repository's version tags 10 seconds after it starts and every 6 hours
(`s2_watch/updates.py`). A newer one turns the button beside the clock orange; on a copy set
up by `install.sh`, clicking it downloads that tag's source, then a detached script waits for
S2 Watch to exit, backs up the database, runs the tag's `installer/install.sh --yes
--no-wizard` and starts S2 Watch again (log: `update.log` beside the database).

Install scripts for Linux, macOS and Windows live in `installer/`. Each one checks
for and downloads what S2 Watch needs (Python 3.11+, Qt's system libraries on Linux,
the Visual C++ runtime on Windows, and PySide6), installs S2 Watch into its own
Python environment, creates menu and desktop shortcuts, and then runs the setup
wizard. The wizard walks through sources, the review window, focus regions, watch
forms, analysis, alerts, map layers and display.

Build the installer package (it carries the program with it, so installing needs no
access to this repository):

```bash
python tools/make_installer_package.py   # -> dist/S2Watch-<version>-installer.zip
```

Unzip it, then run `bash install.sh` (Linux/macOS) or double-click `install.cmd`
(Windows). See `installer/README-INSTALL.txt`. Rerun the setup wizard any time with
`s2-watch --configure`. `--database PATH` selects the data file.

## Your data and backups

Settings, watch forms, reports, labels and history live in one SQLite file
(`s2_watch.db`; its location is shown by the installer). Once a day S2 Watch copies
it to a `backups` folder beside it and keeps the last 14 copies. Use
**Configuration → Back Up Now** for an extra copy and **Open Backups Folder** to
find them. To restore, quit S2 Watch and copy a backup over `s2_watch.db`.
The S2 Watch network's keys are in `network_identity.json` beside it and aren't in the
backups; **Export Keys…** saves a passphrase-protected copy.

At launch the Newsworthiness table and map are rebuilt from the saved reports in
the watch period, so reports, labels and notes don't depend on a feeder still
having the original message.

## Events

The **Events** tab groups reports — radio and official — that describe one real-world
happening: a StatRep, a JS8Call message, an NWS warning and a FEMA declaration about one
flood are one event. Reports join an event when they are the same category and kind of
hazard, within 48 hours of its latest report and about 100 km (150 km for earthquakes),
or in the same state when only the state is known. A named official incident (a NIFC
fire, a USGS quake, an FAA restriction) is one event however long it lasts. Stories
without a physical hazard (crime, politics...) also need distinctive wording in common (an
aircraft or missile type both name, such as F-16, and one more word is enough; "Cold War" and
"opened fire" are no weather or fire hazard, and "shot down" is no shooting),
except crime stories of one incident worded differently by different outlets: the same kind
of crime in one place, telling the same big story within a day (the same or a growing toll,
"multiple people", an active shooter) or naming the same small town (under 100,000 people,
away from big cities) within 48 hours. Old cases (sentencings, anniversaries) and "another
shooting" stay apart. Events split before 0.54.0 are merged this way once.
Stories about one nationwide ground stop are one event ("Nationwide ground stop"), however
worded and wherever placed, within a day of each other, and high urgency; a ground stop at
one airport is that airport's event, and its ground stops more than 12 hours apart are
separate episodes.
Power outages join only other outages (never a gas leak or water main break nearby), within
about 100 km or the same state while reports keep coming, and are named after where most
of their reports are ("Power outages — St. Louis, MO · 125,000 without power"); see
**Power outages** below.
Each event shows its sources, official confirmation and how far ahead radio reported it.

Select an event to see what it is about. The panel beside the list (on the map page and
on the Events tab) shows its category, area, urgency and when it was heard, whether an
official source confirms it and radio's head start, your labels and notes, then every
report, newest first, with the full text, the sender, its own confirmation, where it was
placed (state or country and latitude/longitude) and a link for official and news items. The buttons under it show the event on the map, draft a
follow-up, label it (or edit its note), list its reports, or close it.

**Events that are over.** A radio or official report saying it's over closes its event:
"all clear", "power restored", "warning cancelled", "evacuation order lifted", "bridge
reopened", "100% contained", "suspect in custody", "net secured" (not when negated: "power
not yet restored"). News headlines don't close events. You can close an event yourself
(**Close event…**, with an optional reason) or reopen it; a later report reopens a closed
event. An event with no reports for 12 hours shows as **Quiet** (change the hours under
**Configuration → Display…**). The **Status** column, next to Last activity, shows Active,
Quiet or Closed; only radio and official reports close events, and all-clear reports
saved before events could close are applied once on the first start of 0.28; closed events are greyed, the Events tab can hide them, and
briefings list them under **Resolved in the Period** instead of as current activity.

**Single source.** An event radio reported, but only one station has (copies and relays
count once, the same call sign twice is one station), with no official confirmation after
2 hours, is flagged **Single source** in the event panel and in briefings, whose
intelligence gaps then ask whether another station or an official source can confirm it.
News stories alone aren't flagged; most are one article.

**Where a report is.** The event panel shows where each report was placed, with a **fix
location** link: type where it really is (Town, ST · a county · coordinates · a grid
square). Towns S2 Watch doesn't list can be looked up on OpenStreetMap, only when you
press the button. Tick **Remember** and every message using the same words ("BIXBY")
is placed there from then on; otherwise the correction applies to that report only, every
copy of it (heard through Commstat and MagCommstat alike), so its marker moves too.

**Time in message.** A radio report's own time ("AT 1420Z", "152330Z", "9:15 AM CDT", a
MagCommstat or MAGNET date-time stamp) is shown beside when it was heard, and follow-up
timelines use it. Forecast wording ("until 1800Z", "expected at") and times later than
the message was heard don't count. Radio lead still compares when reports were heard.

**Radio silence.** S2 Watch notes when each grid square's stations are heard. When a
square near an open event (within 150 km, or in its MARS region) has gone quiet (at its
usual rate at least four messages would have arrived, and none has for two hours or
more), the event panel says so ("Radio silence nearby: stations around EM26 usually send
about 6 messages every 3 hours and haven't been heard for 5 hours") and briefings add it
to the event's line. A quiet square on its own is often just a lull, so it's only
reported next to an event.

## Intelligence entries

**Reports → Add Intelligence Entry…** records a summary you're cleared to share, from a
source S2 Watch can't read itself (HSIN, a fusion center, an EOC briefing): source,
handling (TLP:CLEAR, approved for release, public), when, category, urgency, where, and
the summary. Saving requires confirming it's cleared for release to the network. Entries
are always kept, as open-source items with the category and urgency you chose; they join
events, the map and briefings, and appear in MAGNET source lists as "analyst entry,
TLP:CLEAR". Tick **official source** and an entry confirms its event like NWS or USGS
(reliability A). **Reports → Intelligence Entries…** lists them; **Withdraw** takes one
off the news lists and events.

## Keyword noise

**Tools → Keyword Noise** lists the keywords that flagged newsworthy reports you then
marked Ignored, noisiest first, with how many came from radio and how many from feeds.
**Stop using this word** and it no longer makes a report news in that category (other
words in the same message still can), for every source; **Use again** undoes it. The
watch period is then checked again with the new words, as it is after adding a keyword
from Possible Misses.

## Power outages

A report about a power outage is a ⚡ lightning bolt on the map, larger from 10,000 and
100,000 customers out (the number still out when a report gives it and the peak), grey once
a report says power is back; **Map filters → Power outages only** shows just the bolts.
Outage stories that name only the power company are placed by it: 78 utilities that serve
one state or area (PECO → Philadelphia area, JCP&L → New Jersey, Oncor → Texas, Pepco
→ Washington, DC...), in `s2_watch/outages.py`; a town the story names is then looked for in
that state. A state's code on its own counts after "in", "across" or "throughout" ("84,000
without power in MD", AP style "across eastern Pa.") and at a headline's start ("NJ storm
aftermath"), except codes that are usually words or other things. Outage events group
outages only, by distance or state, end after a day without news, and stories naming no
place are one regional event only within a day of the first. Advertisements and blog posts
about outages are routine. On the operator's data for the Thanksgiving 2026 storm, 23% of
outage reports had a place before this and the outage events included a gas leak and a
month-long "Without power" event of 853 stories; the update forms the last 30 days' outage
events again (not ones the operator closed, assessed or reported on).

JS8Call messages read from its network API were saved with a report text cut from the
API record ("U2662 TO UTC 1795737837027 ID 1"); since 0.65.0 their own words are used, and
saved ones are repaired once.

## Sports stories

News stories about sport use violent words for play ("Prolific Shooting Performance
Helps Aggies to 120-82 Win", "Explosive offense powers Chiefs past Raiders"). In a news
story with two signs of sport (a score, "win over", basketball, points, playoffs...) or
from a sports outlet (a university's athletics site, ESPN, CBS Sports), the words
shooting, shot, attack, blast, fire, explosive and the like don't make it news, unless
the story also says real violence or a crime happened (police, a suspect, a victim,
wounded, killed, charged, pleads guilty...). Radio messages are taken as written. Stored
stories are re-checked once: on the operator's data, 55 basketball recaps listed as
Crime became routine, and no real shooting.

## Exercise traffic

Clear exercise markers ("EXERCISE EXERCISE EXERCISE", "THIS IS A DRILL", "exercise
message", "for exercise purposes only", "simulated emergency", STARTEX/ENDEX, a message
that starts "EXERCISE:", a banner such as "*** EXERCISE ***", the word alone on its line or leading
a line such as "EXERCISE PRIORITY ITEMS:"; common misspellings such as EXERCIZE count) mark radio traffic as exercise traffic; "real world" or "no duff"
marks it real. Ordinary words don't count ("Exercise Normal Precautions", "military
drills"), and official and news feeds are never exercise traffic. Test traffic ("THIS IS
A TEST", "test message") is never news.

Outside an exercise, exercise traffic is hidden everywhere except Live Monitor and History:
it is off the map, the Events and Reports lists, Needs Review, notices and briefings, and the
EXERCISE button by the clock is not shown. During an exercise,
turn on **Configuration → Exercise in Progress**: exercise traffic is then handled like real news, marked EXERCISE in the lists, the
event panel, follow-up reports and briefings (subject prefixed, and EXERCISE EXERCISE
EXERCISE at the top and bottom). Possible Misses skips exercise and test traffic.

Every item of a digest marked as an exercise is exercise traffic. Exercise and real
traffic never share a report or an event, so an exercise copy of a real message stays
separate.

During an exercise, exercise traffic is purple wherever it appears: tinted rows with an "EXERCISE ·" title in the
event lists (the Concern column reads "Exercise"), a purple bar in the event panel, a purple
ring and EX tag on map markers, tinted rows in the Reports list and Live Monitor, an
"Exercise traffic" item in Needs Review, and a notice when it arrives. A purple
**EXERCISE · n** button by the clock counts the exercise events the Events tab holds (its
period and filters); click it to list them (the Events tab's **Exercise only** filter). Its
tooltip also gives the number of exercise messages: a digest's items are separate events,
and a test with nothing to report has none. A digest marked as an exercise is one Needs
Review item, however many items it has.

The FLMSG file a report came in is shown in the event panel ("File: …") and in the
Reports list's File column.

## Sender track records

**Tools → Sender Track Records** shows how each radio station's newsworthy reports have
held up: confirmed by an official source, or marked Of interest / Follow-up, counts for the
station; marked Ignored counts against it. With 5 or more judged reports, the share that
held up suggests a reliability grade: B usually reliable (85%+), C fairly reliable (65%+),
D not usually reliable (40%+), E unreliable; fewer is F, cannot be judged. The
operator can set a station's **trust level** (A completely reliable to F) in the same
window, by clicking its Trust level cell or right-clicking selected stations; it replaces
the suggestion until set back to Automatic, and **Add station…** rates a station before it
is heard (`sender_trust` table). MAGNET reports use the grade in each station's source
rating (e.g. [B2]), and the event panel shows it beside each report. Exercise and test
traffic doesn't count.

The **History** tab searches every saved message: each word typed must appear in the
message, its sender's call sign, its watch form or its headline (e.g. `K9DGY yemen`), with
category, urgency and newsworthy filters; results show who each message is from.

**Search** (above the list under the map, and on the Events tab) keeps the events or
reports containing every word typed: for an event, its title, category, area, sources,
labels, status and the full text, senders and notes of its reports. While searching,
every match shows, past the row limit (Display → Newsworthiness rows shown, up to 400).

The map and the list under it share the page: drag the handle between them to resize
either (remembered). Under the map, **Show: Events | Reports** switches the Newsworthiness list between events
(the default) and individual reports. Right-click events to label all their reports,
edit a note, draft a follow-up (from the newest radio report), show them on the map, or
list their reports; the I/F/X-style shortcuts work there too. Clicking a map marker
selects its event; new and updated events are highlighted briefly; the row limit applies,
with events labelled Of interest or Follow-up always shown.

## MAGNET S2 reports and briefings

**Researching a report elsewhere.** S2 Watch can be the start and end of a report researched
in a conversation with Claude (or another assistant). **Copy research packet** (the event
panel, or right-click an event) copies everything S2 Watch knows about the event: its
confirmation, concern level, accepted assessment and every report numbered as in the panel
(sender, time, radio/official/news, place, link), with instructions to cite the reports by
number and use estimative language. Paste it to start the research. The finished report,
Markdown included, goes back in with **Reports → New Report from Text…**: **Save** writes
its text, FLMSG, JS8Call, Word and web-page versions (headings, lists and tables kept) and
lists it on the Reports tab, linked to the packet's event.

Follow-up reports (right-click a report or event → **Draft follow-up report…**) and shift
briefings (**Draft briefing…** on the Map, Events, Needs Review or Reports tab, or **Reports →
New Briefing…**, all the same: each asks the period, since the last briefing by default, and
which events to include; **Configuration → Briefing Schedule…** drafts one at set UTC
times for review, never sent) are drafted as **MAGNET S2 Intelligence
Reports**: the routing table (Subject, Purpose, DTG, Reporting Period, Geographic Focus,
Precedence, MagCon Status, Sources), then Summary (BLUF), Background, Situation with a
timeline, Comments / Assessment with a probability table, Intelligence Gaps, Mitigation
Recommendations, MAGNET Guidance and the Source List with suggested Admiralty ratings.
Precedence is how quickly the analyst must inform others about the event. It starts from
the urgency; the **Precedence** picker in the draft window changes it: FL – FLASH (immediately;
interrupt all traffic, life or mission critical; never chosen automatically), IM – IMMEDIATE
(within 1 hour), PR – PRIORITY (the same day) or RR – ROUTINE (the next day). Ollama is given these definitions when you ask it about an assessment.

S2 Watch fills what its data supports (routing, BLUF, Background, Situation, timeline, gaps, sources,
up to 15 WordPress tags); the BLUF names the place as exactly as known (the reported place with
coordinates; a grid square or coordinate by its nearby town or county; else the state); the analysis sections start as prompts in parentheses. With
Ollama, **Suggest assessment** drafts the analysis for the analyst to check: for a report on
an event, the COMMENTS / ASSESSMENT paragraphs with the trend and a probability table,
INTELLIGENCE GAPS, MITIGATION RECOMMENDATIONS and MAGNET GUIDANCE, citing the SOURCE LIST.

**AI assessment** (the button in an event's details, right-click → AI assessment, or Reports →
AI Assessment of Selected Event, Ctrl+Shift+A) asks a local model what the event's reports add up
to (`s2_watch/event_assessment.py`): BLUF, trend (escalating / stable / winding down /
unclear), agreement between reports, assessment, probability table, gaps, mitigation and
MAGNET guidance, each citing the reports by number. The model reads the first report and the
latest six, the official confirmation and the Background facts, and is told to use only
those. The assessment is saved, marked out of date when new reports arrive, and fills a
draft of that event. It uses the **Event assessment model** (Ollama settings, default
`qwen2.5:7b`; the 3B classification model misread trends and invented impacts in testing),
takes about two minutes on a CPU, and runs only after other models are unloaded and enough
memory is free; the model is unloaded as soon as it answers.

The model's result is a **proposed** assessment. **Review & accept…** opens it as editable
fields; once accepted it is the event's **analyst assessment** (who and when, every earlier
version kept under **history**). **Dismiss** drops a proposal; **write one** starts an
assessment from scratch. Beside the fields, **Ask about this assessment** puts questions to
the same model ("Why is the trend escalating?"): it answers from the event's reports and the
assessment as edited, citing reports by number, and remembers the conversation until the
window closes. Each answer can be used in a field (replace the BLUF, add to the assessment,
gaps, mitigation or guidance) or rejected, which leaves it out of the conversation; nothing
changes until **Accept assessment**. When new reports arrive, a fresh assessment shows as a proposed
update beside the accepted one, with what changed (trend, probability levels, new gaps). The
accepted assessment marks the event's trend in the lists (▲ escalating, ▬ stable, ▼ winding
down, ? unclear), fills MAGNET drafts of the event, and is listed (trend, who, when, BLUF,
probability lines) under COMMENTS / ASSESSMENT in shift briefings. The FLMSG version is a
condensed radio summary of at most 1,500 characters (subject, DTG, precedence, BLUF, then a
share of the situation, assessment, gaps, guidance and mitigation, each shortened; no
background, source list or citation marks), and the JS8Call message is at most 150
characters (DTG, precedence, subject, and the BLUF's first sentence or clause when it fits). The MagCon status used is remembered for the next report.

**Save** keeps the draft inside S2 Watch and writes every format, named
`MAGNET_S2_TOPIC_YYMMDD-HHMMZ`, to the reports folder's subfolder for the UTC day: the full
text, `_FLMSG.txt`, `_JS8Call.txt`, the Word report (the MAGNET .docx format) and the web page
(the MAGNET HTML template). The reports folder is `Documents/S2 Watch Reports` unless set under
**Configuration → Reports Folder…** or in the setup wizard. Files are written under a temporary
name, then renamed. **More** saves a single format elsewhere. Saving again updates the draft and
files, closing with unsaved changes asks first, and marking a briefing sent or a report
followed up saves it too. The **Reports** tab lists every draft with its status (Draft,
Scheduled draft, Sent), event and files, to reopen, open its Word file or web page, show its
folder, copy its FLMSG or JS8Call text, mark it sent, or delete it.

## Concern

Every event has a Concern level (High, Elevated, Guarded, Low) from fixed rules, shown in the
event lists and the event panel with its reasons (`s2_watch/concern.py`): High is high urgency,
confirmed (officially, or by 2+ independent sources including a radio station) and in the focus
regions; Elevated is other high-urgency events from radio, an official source or 2+ outlets, or
medium urgency confirmed and escalating; Guarded is medium urgency, a single news story, or an
unconfirmed single-source radio report; Low is the rest. News alone doesn't confirm. Quiet events step down a level. It is a
level with reasons, not a percentage. Assessment probability levels show their standard
estimative words and ranges (ICD 203): HIGH very likely 80–95%, MODERATE likely 55–80%, LOW
unlikely 20–45%.

The **Reports** menu holds the daily work (New Briefing, AI Assessment of Selected Event,
intelligence entries, Reports Library); **Tools** the occasional ones (Sender Track Records,
Keyword Noise, Metrics). The 🔔 beside the clock keeps the last 20 status-bar notices with
their times (a notice about an event opens it), so none is lost after 10 seconds. Empty event
lists say why and what to do.

## Radio traffic, SitReps and StatReps

The **Radio** tab (second) lists the watch period's radio traffic (every source but OSINT)
as an operator reads it (`s2_watch/radio_traffic.py`, `s2_watch/ui/radio_view.py`): one row
per report with every application a copy came through (**Via**), From and To, the type
(SitRep, StatRep, SpotRep, QST, Alert, RFI, Bulletin, Digest, Form, Message), where the
message says it is, and the sender's own details (a SitRep's precedence, status, category
and trust; a StatRep's conditions). A digest's items sit under it, all of them, those no
watch form kept as well, and an item with control characters or undecodable bytes is
marked garbled in reception. Filters: All, My traffic (by, to, or to one of **My nets**;
empty, the groups the operator sends to), QSTs & alerts, SitReps & StatReps, Stations (each
station's latest StatRep), and a station or group. **Larger text** enlarges the list.

The **message window** (`s2_watch/ui/message_window.py`), from the Radio tab, Live Monitor,
the Reports list or an event's **whole message** link, shows a form as a card with its
conditions in colour, the narrative, every copy (`SQLiteStore.report_copies`), the source in
full (a FLMSG file's header and text, JS8Call's frequency and SNR, the fields), the station
(`SQLiteStore.station_messages`) and a QSL ready to copy for a FLMSG report received, or for a
message asking to confirm one (`SQLiteStore.find_flmsg`).

FLMSG custom forms are read by their labels (`s2_watch/flmsg_forms.py`), each message with
the version of the form it names: stations use old and new versions side by side, and
versions number their fields differently (MAGNET's 1.1.2 StatRep and General dropped
Precedence). S2 Watch carries every version it knows (`s2_watch/data/flmsg_forms.json`,
written by `python3 tools/make_flmsg_forms.py` from `~/.nbems/CUSTOM` and its `Archive`
folder) and adds those installed in that folder. A version it lacks is read with the
nearest one (older first, then newer) whose list fields fit the message; a message with
words in two or more list fields of every candidate is shown by field number. Older
forms' short codes are matched to the choices (`R`, `T`, `TM`, `G`, `06`), and 1.1.2's
"PP – Priority (ahead of routine, same day)" is shown as Priority. Commstat, MagCommstat and JS8SuperSpotter
StatReps bring their 12 conditions (1 Green, 2 Yellow, 3 Red, 4 Unknown); fields a source
adds later reach messages saved before when they are read again.

The sender's judgement takes the place of the analyzer's (`s2_watch/form_reports.py`): a
FLMSG SitRep or SpotRep is always kept and news, with the form's category; Priority,
Immediate or Flash precedence is high urgency; Resolved is low urgency and closes the event;
the source trust sets the confidence (it doesn't confirm an event); a StatRep with a Red
condition is high urgency, Yellow medium, and all Green leaves it to its words. The form's
grid places it. A digest's items keep only the form's sender, recipient, DTG and trust.

On the map a StatRep's marker is ringed by its worst condition. **Radio only** under the
map lists only events and reports with a radio source. **Configuration → Radio operator
layout** hides History, Possible Misses, Reports and Metrics. Live Monitor shows From and To.

**Heard on air or from a server.** Commstat (its `source` column) and MagCommstat (its
`rig_name`: the JS8Call rig, or `BACKBONE`) record how each message reached your station.
The Radio tab's Via column shows it (*Commstat (server), MagCommstat (IC-705) · 2 copies*),
**Heard on air** lists only what your own rig heard, and an event's report says *heard on air*
or *not heard on air (network only)*. JS8Call, JS8SuperSpotter and VarAC are always on the
air, APRS comes from APRS-IS; OSINT feeds are never labelled (`s2_watch/delivery.py`).

## The S2 Watch network and messages

S2 Watch's own network for messages between S2 Watch users (0.67.0). It doesn't depend on
Commstat, MagCommstat or any other program's servers: the administrator runs a small server
on Cloudflare's free plan (`server/`, set up as in `server/README.md`). It is **off** until
turned on under **Configuration → S2 Watch Network…**. While it's off S2 Watch never contacts
it and the **Messages** tab is hidden. A separate switch turns messaging off.

- **Joining.** Each computer makes its own Ed25519 (signing) and X25519 (encryption) keys,
  kept in `network_identity.json` beside the database. **Request to Join…** sends their
  public halves. The administrator approves each member in **Administer Network…** after
  comparing the member's **station code** (four groups of five digits made from the keys)
  by radio or phone. The administrator joined first with the server's setup code. They can
  refuse (one by one or all waiting), revoke, restore, and pause the whole network.
- **Safeguards (0.67.2).** Approving names the keys the administrator compared, and the
  server refuses if the request changed since (someone asking again in the member's name).
  One internet address can leave at most 3 requests waiting (counted by a keyed hash,
  cleared once decided). A member is warned when someone asks to replace their keys. When
  a contact's keys change, S2 Watch holds messages to them until the user confirms the new
  station code. A message whose envelope id differs from the server's is refused (a replay).
- **Messages.** Direct messages, end to end encrypted: a fresh key per message, sealed for
  the recipient (X25519, HKDF-SHA256, ChaCha20-Poly1305) and signed by the sender. The
  server can't read them and deletes each once collected (30 days at most). Messages written
  offline or while the network is paused wait and go later. Each shows *waiting to send*,
  *sent*, *delivered* or *not sent* (with **Try again**).
- **Free of charge.** Only Workers and D1 on the free plan, which stop at their daily limits
  instead of billing. The server samples its own use and tells S2 Watch to check in every
  2, 5 or 10 minutes as the limits come closer. It stops new messages at 95%. A message is
  at most 64 KB, each member can send 200 a day, and the network holds 100 members.
- **Code.** `s2_watch/network/` (keys, envelopes, client, local store, background service),
  `s2_watch/ui/messages_view.py`, `s2_watch/ui/network_dialog.py`, the server in
  `server/src/worker.js`. `tests/test_network.py` runs the real server code under Node with
  SQLite in place of D1 (skipped without Node 22.13+; `S2_NODE` names it).

Groups and sending events and reports come in the next release.

## Needs Review

The first tab lists everything waiting on the operator, newest first, with a count on the
tab: new high-urgency events (and events a desktop alert was raised for), Ollama assessments
waiting to be accepted, scheduled shift briefings, single-source radio reports unconfirmed
after 2 hours, possible misses, drafts not marked sent, and **Source moved**: a source
database unchanged for a day while a newer copy beside it is in use (Commstat 5 in
`~/MyApps/Commstat-5`), with **Use newer database** to switch to it. Each goes when acted on, or can
be hidden; chips show All or one kind only. Beside it: open events by concern level, and the last 20
status-bar notices.

**Background** holds facts, then a prompt for what only the analyst knows. A follow-up
gives the NWS watches and warnings for the event's kind of hazard in effect at its
location, earlier related events in the previous 30 days (same hazard, within 150 km or the
same state) and how they ended, and the state's FEMA declarations in the last 30 days for
that hazard. Only related sources appear: a report not about a weather hazard has no NWS or
FEMA lines. A briefing gives standing
conditions (active NWS alerts by severity and type, marine ones aside), ongoing situations
that began before the period, recent FEMA declarations, space weather, the MagCon status
and the coverage (`s2_watch/background.py`).

## Possible misses (Ollama)

Cyber news is caught by its wording: a breach, intrusion, unauthorized access, ransomware or
cyberattack (medium urgency) and a cyber warning such as a `QST CYBER`, a post-quantum or
cryptography advisory, or CISA/NSA urging (low). The model can't call these routine, and a
message judged routine before such a rule existed is judged again when read.

Watch forms keep only messages with news keywords. In Ollama mode, S2 Watch also reads
the radio traffic they didn't keep, and what they kept but judged routine (a second look) — slowly, in the background, newest first, each message
once — and lists what the model thinks is news in the **Possible Misses** tab. It skips
heartbeats, CQs, signal reports, messages JS8Call marks as fragments and anything outside
the coverage (Configuration → Coverage…; the list hides those too), uses the computer
at most a third of the time and waits while it is busy. Turn it off under Configuration →
Analysis Mode.

Triage (buttons, right-click, several rows at once; double-click for the full message):

- **Add as report…** — correct the headline, category, urgency and place first. Optionally
  add a keyword (the model's matched word is suggested; the form shows how much recent
  radio traffic it would match): it is added to the category's watch form and to the
  keyword rules, so the next message with it is kept and flagged straight away.
- **Dismiss** (not news) hides it; **Show dismissed** to review or **Restore**.
- **Delete** removes it for good (it is not checked again).

Finds older than the watch period leave the list. Your latest decisions are given to the
model as examples, so it repeats fewer of the same mistakes.

## Aircraft (ADS-B)

All U.S. traffic is fetched at every zoom level from the free adsb.lol and
adsb.fi services: the whole country every 3 minutes, focus regions every minute
and a zoomed-in view every 30 seconds. This uses about 3–4 GB of internet data a
day while the aircraft layer is on. Medevac aircraft are recognised by
air-ambulance callsigns and by registration to air-medical operators
(`s2_watch/data/air_ambulance.json`; refresh it with
`python tools/build_air_ambulance.py`).

Each aircraft type (civilian, military, medevac) has a box for **only these
aircraft**: tail numbers, callsigns or ICAO addresses, with `*` as a wildcard
(`REACH*`). An empty box shows the whole type. Emergencies always show, and the
lists change only what the map shows, not the data fetched.

## Continuous integration and releases

`.github/workflows/ci.yml` runs the tests, a Linux install from the installer package,
and a Linux install from a git clone on every push. The clone install checks that S2
Watch runs from the clone and that a pulled change to the required packages is
installed at the next start. Pushing a version tag (`git push origin v1.2.3`) runs all
of it on Linux, Windows and macOS and then publishes a GitHub release with
`S2Watch-<version>-installer.zip` attached. Push one tag at a time: GitHub starts no
workflows when more than three tags are pushed at once. The full run can also be
started from the Actions tab (CI → Run workflow).

## Long-run check

`python tools/soak_monitor.py --hours 12` watches a running S2 Watch (Linux) and
reports whether its memory keeps growing, following it across restarts.

The map runs in its own engine process, which the system stops first when the computer
runs out of memory (whatever program is using it). S2 Watch then reloads the map by
itself, with all its layers, after 2 seconds (longer if it keeps being stopped: 10 s,
1 min, 5 min within an hour), and the status bar says so.

## Development

```bash
python -m venv .venv
. .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -e .
python -m pytest
python -m s2_watch.main
```

## Building a distributable application

PyInstaller builds must be run on the target operating system. Build once on
Linux for Linux, Windows for Windows, and macOS for macOS.

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[build]"
pyinstaller --clean s2_watch.spec
```

The packaged application is written to `dist/s2-watch/`. The application
stores its SQLite database in the current working directory unless a database
path is supplied by the embedding launcher. Do not package a live database
inside the executable; user data should remain writable and separate from the
installation.

For macOS, use the generated executable from the `.app` bundle when a windowed
application bundle is desired. For Windows, distribute the generated
directory or create an installer around it. For Linux, distribute the
generated directory or integrate it with the desktop environment.

**Configuration → Watch Forms** lists the forms in groups: **Topics** (the keyword
forms for each news category, checked in every application's messages), **Whole
applications** (every message from one application), and **Your forms**. Each form says
what it matches in plain words (e.g. "Keywords: shooting, shooter, shots fired…"), with
the full pattern in its tooltip. Check or uncheck a form to turn it on or off;
double-click to edit it. A form keeps every message, messages containing some text,
messages with any of a list of words (whole words: "ice" doesn't match "police"), or
messages matching a regular expression, optionally only of one message type or from
one sender.

The same page has an on/off switch for each **OSINT source** (SPC storm reports, USGS
earthquakes, NIFC wildfires, FEMA declarations, FAA security TFRs, State Department
advisories, GDELT news), with how often each is fetched, when it last updated, and any
error. The same switches are in the **Configuration → Watch Forms** menu, under
**Edit Watch Forms…**. Turning a source off stops fetching it and removes its items from the map and
from official confirmations; reports already saved stay until they leave the watch
period.

S2 Watch creates an unfiltered default watch form for each supported
application: JS8Call, MagCommstat, Commstat, FLMSG, JS8SuperSpotter, and VarAC.
**All MagCommstat messages** and **All VarAC messages** are on from the start (and
switched on once in existing installations): QSTs, StatReps and VarAC broadcasts are
written as news, and one about a subject no category form knows would otherwise be
dropped. The others start off. With **All MagCommstat messages** or **All Commstat
messages** off, their QSTs (a message, StatRep or alert starting `QST`) and alerts are
still kept whatever their words; check-ins and chatter are left to the category forms.
Crime covers hijackings and piracy (not pirate radio); Infrastructure covers GPS/GNSS
jamming, spoofing and outages.

A watch form can also apply to **All applications**. S2 Watch adds one such form
for each news category (Civil Unrest, Climate / Environment, Crime, Economy,
Health / Wellness, Infrastructure, Military Conflict, Politics, Supply Chain,
Terrorism), disabled until you enable it. Their patterns
(`s2_watch/analysis/category_patterns.py`) were built from real feeder traffic
and avoid common false matches such as "who", "Bill", "snap(shot)", or "deploy"
(an antenna). Climate / Environment combines the Weather pattern with
environmental hazards (wildfire, smoke and air quality, earthquakes, evacuations,
chemical spills; radiological and nuclear incidents at high urgency). The offline analyzer uses the same vocabulary, so a message a
category form captures is classified in that category. The forms are added once;
a category form you delete is not recreated. An update brings each category form's
built-in words up to date, keeping words you added around them; a form whose pattern
you rewrote is left alone. Health / Wellness includes animal and crop health
(screwworm, livestock infestations, USDA and APHIS notices, African swine fever,
foot-and-mouth, chronic wasting disease, rabies, crop blight).

A source that dates a message more than 15 minutes in the future (a feed's typo, such
as a State Department advisory dated 02 Dec 2026 in October) has it dated when it was
read instead; records saved that way by earlier versions are repaired at launch.
S2 Watch remembers its settings between launches: which watch forms are enabled,
map filters and overlays, focus regions, theme, analysis and alert options, the window
size and position, the tab you were on, Newsworthiness column widths, and the Metrics
period and scope. An application is only
read while at least one of its watch forms is enabled; until then its status light
is gray and reads "Not monitored — no watch form enabled". Whenever the enabled
watch forms change, S2 Watch re-reads the whole review window in the background
with the current forms, so a form enabled later still sees the backlog; messages
already saved are shown again but not saved twice. Enable the forms you
want to monitor under **Configuration → Watch Forms…**.
The Watch Forms window provides **Import watch forms** and **Export watch forms**
buttons. Forms are exchanged as JSON files containing the application, name,
matching fields, regular-expression setting, and enabled state. Importing
updates forms with the same application and name while preserving unrelated
forms.

Matched messages and their offline newsworthiness analysis are also persisted
in SQLite, preserving the original report and classification for later review.
JS8Call's API host and port can be entered in the window; the default port is
2442, but it can be changed to match the JS8Call configuration.

An optional `OllamaNewsAnalyzer` is available for local AI analysis. It uses
Ollama at `http://127.0.0.1:11434` by default and validates the returned JSON.
`FallbackNewsAnalyzer` can use the rules engine automatically when Ollama is
unavailable or returns invalid data; no radio message is sent to a cloud
service by this integration.

The desktop window provides analysis modes for rules-only operation or local
Ollama with rules fallback, along with editable model and endpoint settings.
JS8Call host/port and analysis settings are persisted in the local SQLite
database and restored on startup.

Newsworthiness categories are standardized across rules analysis, optional
Ollama analysis, history filtering, and the user interface: Civil Unrest,
Climate / Environment, Crime, Economy, Health / Wellness, Infrastructure,
Military Conflict, Politics, Supply Chain, and Terrorism. Non-newsworthy
messages use the separate `routine` result category.

The window also includes a persisted message-history search supporting free
text, analysis category, urgency, and newsworthy-only filtering.

The Live Monitor displays matched messages in a table with time, source
application, watch form, and message columns. Its Newsworthiness table shows
time, source application, watch form, result, category, urgency, confidence,
summary, and message columns.
Displayed timestamps use `MMM-DD-YY HH:MM` format. **Configuration → Display…** provides a
choice between Local time and Zulu (UTC), and the choice applies to Live
Monitor, Newsworthiness, and History displays.
The Map tab includes persisted **Show weather radar** and **Show map filters**
toggles. When enabled, weather radar loops through RainViewer's last 2 hours of
radar (frames 10 minutes apart, pausing on the newest), and a stamp in the map's
lower-left corner shows the date and time of the frame on screen and how old it
is. The frame list refreshes every 10 minutes; RainViewer currently provides no
forecast frames. Radar needs network access and is off by default. Each frame's
images are decoded once and redrawn onto the map, because letting the embedded
browser swap radar image layers grew its memory until the map was killed.
Live Monitor rows can be sorted by clicking a column header. Double-clicking a
message opens a detail popup containing all of its displayed fields.
Double-clicking a Newsworthiness row opens a formatted analysis popup with its
classification, category, urgency, confidence, summary, source, and message.

Desktop-tray alerts are available for newsworthy messages. Alerts can be
disabled or restricted to high-urgency results, and those preferences are
persisted locally. Clicking an alert brings S2 Watch forward on its event (several
alerts at once: the Needs Review tab), even when the Events filters hide it; a single
click on the tray icon brings the window forward.

MagCommstat integration reads its local `traffic.db3` SQLite database without
requiring the MagCommstat window to remain visible. The adapter reads only
new rows from the `messages` table and normalizes sender, recipient, group,
rig, and message ID fields.

It also monitors MagCommstat `alerts` and `statrep` rows, exposing their table
type and structured fields to watch-form matching and analysis.

The Newsworthiness **Summary** is a one-line headline rather than a copy of the
message: the event (the matched phrase, or a named fire or storm such as "Black
Canyon Fire" or "Hurricane Lala"), the most specific location found, and key facts
from the text: casualties, acreage and containment, earthquake magnitude, heat index
and temperatures, snowfall, wind, and "until/through" times. For example, "MO -
EXCESSIVE HEAT WARNING THRU TUES HEAT INDEX 105-110f" becomes "Excessive heat warning
— Missouri · heat index 105–110°F · through Tues". Routine messages get a short gist.
Summaries written by the Ollama analyzer are kept as they are. A state code opening a
status line ("MO -", "AZ:", or "ID ..." in a StatRep) counts as that state's location.

The offline rules analyzer matches its terms at the start of a word ("flood"
matches "flooding", but "riot" does not match "patriot"). Its Climate / Environment
rules cover severe weather including heat and cold: excessive or extreme heat, heat
warnings, and dangerous or bitter cold are high urgency; heat advisories, heat index,
triple digits, record temperatures, freeze and frost products, wind chill, winter
storms, measured snowfall, icy roads, thunderstorms, hail, and similar reports are
medium. A temperature reading on its own is not treated as news.

The offline rules analyzer uses those structured fields when classifying
MagCommstat reports and produces report-specific summaries for alerts and
StatRep records.

The main window accepts the MagCommstat database path and monitors JS8Call
and MagCommstat together. Watch forms can be assigned to either application.

Commstat has a separate legacy SQLite adapter for its `traffic.db3` schema,
including its `messages`, `alerts`, and `statrep` tables.

FLMSG integration reads new `.k2s`, `.b2s`, and `.wrap` files from its
message directory, defaulting to `~/.nbems/ICS/messages`. Each file's header gives the
station that last sent it (`hdr_fm`), the one that last edited it (`hdr_ed`), their times
(YYYYDDMMhhmmss, UTC) and the form; a possible miss's full-message view shows these and
the whole file.

JS8SuperSpotter integration reads its local SQLite database (SpotterX, its
successor, uses the same layout at `~/MyApps/SpotterX/js8spotter.db`), including
activity, brevity, StatRep, store-and-forward message, and map pin tables.

VarAC integration reads VarAC's SQLite database read-only (`VarAC.db` in its program
folder; under Wine `~/.wine/drive_c/VarAC/VarAC.db`): broadcasts, VarAC mail in the
Inbox, and lines received in a QSO's chat. VarAC's automatic frames are skipped (the
`<EC>` EmComm beacon, `«QF:…»` frequency changes, and chat lines that are only protocol
tags such as `<SFRD>` or `de K7RIE <R-08>`). A sender's grid square comes from its
latest CQ frame or its VarAC contact, so the station is placed on the map.

Settings live in the **Configuration** menu: **Analysis Mode** and **Theme**
are submenus you can switch directly, and **Watch Forms…**, **Display…**, and
**Sources…** open settings windows that can stay open while you monitor. The
window's status bar shows a one-line connection summary. **Sources…** also holds **Your
call sign**, which signs reports, briefings, JS8Call messages, research packets and the
assessments you accept (the draft window's "Your callsign" field sets the same one).

All configured source adapters initialize automatically at launch. The
**Configuration → Sources…** window shows a per-application status light: green indicates an
active connection or available local data source; red indicates disconnected,
missing, or unavailable.

The Sources window includes a review window for existing feeder data:
3 hours, 6 hours, 12 hours, 24 hours, 2 days, 5 days, 1 week, 2 weeks, or 1 month (also
on the Map tab as Watch period). The setting applies
to the initial database/file scan; messages arriving after startup continue
to be monitored normally.

The Map tab shows reporting-station locations from Maidenhead grid fields and
news locations from explicit latitude/longitude pairs or geocoded place names.
The **United States** and **World** buttons above it center the map on the lower
48 states or zoom out to the whole world.
The map filters can independently show or hide station locations, news
locations, each source application and each category. Hiding a source or a category
also hides its rows in the Events and Reports lists under the map. Filter choices are
saved locally.
The map works offline. Leaflet and its plugins ship with the application, and a
built-in base map (land, lakes, country/state/province borders, US counties when
zoomed in, and city names; Natural Earth and US Census data) is drawn beneath the
OpenStreetMap tiles, so it shows wherever tiles cannot load. **Use online map
tiles** in the map filters turns the online tiles off entirely. Weather radar and
place-name geocoding still need the network. `tools/build_basemap.py` regenerates
the offline map data.
Each message is placed at the most specific location it names; the first level
that yields a location wins, and every place found at that level is shown:

1. Coordinates (both numbers with decimals) and 6-character grid squares
2. City or town
3. County, parish, or borough
4. 4-character grid squares
5. State (names, "City, ST", or a MARS state subgroup such as `MR06OK`)
6. MARS region (`MR01`–`MR10`)

A state or MARS region named in the message narrows the lookup, so "Springfield"
or "Washington County" resolves to the one in that state or region, and a geocoded
town outside the named region is rejected. For StatReps, which report on the
sender's own area, the sender's grid square counts at its grid level. Matching is
case-insensitive and uses bundled lists of about 3,200 US counties and 700 larger
US cities and towns, so it works offline. News headlines that name a smaller town
without its state ("shooting in East Providence") are placed from the Census
Bureau's places of 2,500 people or more (`s2_watch/data/us_towns.json`, built by
`tools/build_us_towns.py`): only names written as names, with a place word around
them ("in Etna", "Oldsmar Walmart", "Brownsville police"), and a shared name only
in a state the text names or when one town is at least three times the next.
Event titles name the place when it is known ("Shooting — East Providence, RI").
On upgrade, events saved without a place are placed once, offline. Links in
messages are ignored. The sender's station stays a separate marker.
Place-name geocoding is opt-in. When enabled, only extracted place names—not
complete message text—are sent to OpenStreetMap Nominatim, at most one a second,
and results are cached locally in SQLite. In mixed-case text only phrases written
as names are looked up. It is disabled by default and uses a short timeout;
map markers from coordinates and grids do not require geocoding. (Before 0.53.0
a cache bug kept it from ever sending a request.)
Three optional overlays are in the map filters (each remembered, off by default),
with a legend in the map's top-right corner for whichever are on:

- **NWS watches & warnings**: active National Weather Service alerts from
  api.weather.gov, refreshed every 5 minutes (needs internet). Alerts issued for
  whole counties are drawn from the bundled county outlines. Severity uses fixed
  status colours (Minor yellow, Moderate orange, Severe red, Extreme red with a heavy
  outline) and is always named in the legend and popup; click an area for the alert
  text. Marine and offshore alerts have no county outline and are counted but not
  drawn.
- **Station coverage**: each 4-character grid square shaded by when a station there
  was last heard (under 1 hour, 1–6 hours, 6–24 hours, or silent for more than 24
  hours), from every message read, not only those a watch form matches; hover for the
  stations and message count. It shows where the network is reporting and where it
  has gone quiet.
- **Day / night (grey line)**: the night side of the Earth, recalculated every 5
  minutes; HF propagation changes along it.

- **Aircraft (ADS-B)**: free community ADS-B data from adsb.lol (adsb.fi as a
  fallback). Military aircraft and emergency squawks (7500 hijack, 7600 radio failure,
  7700 emergency) show everywhere; all traffic, including general aviation, helicopters
  and air ambulances, shows inside your focus regions and wherever you zoom in to
  regional scale (the free APIs limit each query to 250 nautical miles, so the whole
  U.S. at once is not practical). Helicopters and light aircraft have their own
  symbols. Colours: civilian yellow, military blue, medevac / air ambulance red
  (recognised by callsign: LIFE…, MEDEVAC, AIRLIFE, CAREFLT, REACH …; medical flights
  flying under their tail number show as civilian). An emergency squawk adds a black
  ring and a black label (e.g. "7700 Emergency") around the aircraft, in its usual
  colour. Zoomed out, civilian traffic draws as dots. Aircraft
  are shown on the map only; they raise no alerts. Requests are spaced out and back
  off when the services rate-limit.

Overlay shapes are kept and updated in place rather than rebuilt on each refresh,
which had grown the embedded browser's memory by about 10 MB per refresh.

The Newsworthiness label on the Map tab shows the review window being viewed, for
example "reports from the last 1 month".

The map outlines and labels the MARS regions, which follow FEMA Regions 1–10
(50 states; DC falls inside Region 3's outline). **Show MARS regions** in the map
filters turns the layer on or off, and the choice is saved. Region outlines ship
with the application, so they appear even without network access;
`tools/build_mars_regions.py` regenerates them.
MARS region codes (`MR01`–`MR10`, also written `MR1` or `@MR06`) in a message's
text or fields mark its region; a message with nothing more specific gets a marker
just below that region's label. State subgroups such as `MR06OK` (Region 6,
Oklahoma) count as that state when it belongs to the region; other suffixes (for
example `MR06MC`) count as the region. State- and region-level markers use their
own location type, **General locations (state / MARS region)**, in the map filters,
so they are never mistaken for a precise position. Region codes are not read as
Maidenhead grid squares.
Markers that overlap on screen are grouped into a numbered circle showing how many
markers it holds, coloured by the group's most common newsworthy category (neutral
when all are routine). Clicking a group zooms in to separate its markers, or fans
them out when they share one spot, such as several messages to the same MARS region.
Nearby markers that do not overlap are never grouped. Selecting a message in the
Newsworthiness table flashes its group when its marker is inside one.
Map markers use category-based icons after newsworthiness analysis. The map
includes a category legend and independent category filters; filter choices
are saved locally. The icons head the legend in the map's top-right corner,
above the NWS and aircraft keys. A **Show map icon legend** control hides or shows them
while leaving all map markers visible. Routine locations use a neutral icon; newsworthy locations
use a distinct color and symbol for their assigned category. Climate /
Environment locations use a cloud-and-lightning icon. Watch Forms do not
currently include a category filter because categories are assigned after a
message passes the source-message criteria.

Reading the monitored applications, matching watch forms, newsworthiness analysis
(including Ollama), and working out map locations (including geocoding) all run on
a background thread, so a large review-window backlog or a slow analyzer does not
freeze the window; results appear in batches as they are processed. Live Monitor
keeps the newest 2,000 rows from each source application, the Reports list the newest
1,000 from each, and the map the newest 500 markers from each, so OSINT's hundreds of
stories a day never push a quiet radio source (VarAC, FLMSG, JS8Call) off the screen;
every matched message is still saved and searchable in History. When a backlog produces
more than three newsworthy messages at once, a single summary alert is shown.

S2 Watch's icon (a radar scope with a highlighted contact) is in
`s2_watch/data/icons/`: `s2-watch.svg` for larger sizes and a simplified
`s2-watch-small.svg` used at tray and taskbar sizes (16–32 px). On Linux, a menu
entry such as `~/.local/share/applications/s2-watch.desktop` should set
`Icon=` to the SVG, `Path=` to the folder holding `s2_watch.db`, and
`StartupWMClass=s2-watch`.

Digests such as weekly briefings, bulletins and news roundups ("MAGNET WEEKLY
BRIEFING", "EmComm DocDrop News") are split into their items, each line or section that
starts with a state ("MN — …", "MI/WI - …"), a heading ("CIVIL UNREST: …") or a bullet.
Only a digest is split: one that calls itself one in its heading or file name (snapshot,
bulletin, briefing, roundup, news, "PRIORITY ITEMS", "PERIOD 01-08 NOV", "ALL REGIONS"),
or whose items name different states. One incident written as a list (a SITREP's
numbered points) stays one report.
Each item becomes its own report with its own category, location, summary and Official
check, and shows which digest it came from ("— from “MAGNET WEEKLY BRIEFING …” (item 3
of 22)"). The whole digest is kept in Live Monitor and History with the watch form
"Digest". Section headings are kept apart from the item text, so "DOMESTIC TERRORISM: No
verified plot" is not read as terrorism. When several watch forms match a report, the
one named after its category gets the credit.

One report often arrives several times: MagCommstat and JS8SuperSpotter both store
the same StatRep, JS8SuperSpotter also stores the raw JS8 frame, and other stations
relay it. S2 Watch links these copies to a single report by comparing the report
text with the radio "envelope" removed (sender, relay path, @groups, MSG, *DE*,
CommStat's CSV header, checksums), for copies up to 24 hours apart. Live Monitor
and History keep every copy; Newsworthiness, the map, and alerts show each report
once, and the **Seen** column shows how many copies arrived and through which
applications (for example "3× · MagCommstat, JS8SuperSpotter").

**Focus regions** (Configuration → Focus Regions) let you concentrate on your own MARS
regions, with the rest of the U.S. secondary; with none chosen, the whole U.S. is
treated the same. With focus regions set, Newsworthiness lists reports from them
first (newest first), then the rest of the U.S., and a **Region** column shows each
report's MARS region and state; tray alerts for reports outside the focus regions are
limited to high urgency; the map opens on the focus regions, drawn bold with the other
regions faded; aircraft traffic is shown in full inside them; and Metrics offers a
Scope of "My focus regions" or "All of the U.S.". Reports with no known location count
as secondary. The window title shows the focus, e.g. "S2 Watch 0.3.0 — focus R8".

**Custom area** (Configuration → Focus Regions → Custom Area…) adds an area of
responsibility: a radius (10–1500 km) around a town, county, coordinates or grid square.
Reports and events inside it are in focus as well as those in any chosen regions: they
come first in the lists and briefings, and alert like focus-region reports. The map draws
the area as a dashed circle. Metrics and aircraft still use the regions.

**Fetching missed news.** When S2 Watch wasn't running or saving for a while, **Tools →
Fetch Missed News (GDELT)…** searches GDELT's news index for that stretch (most feeds
only give what is current). It suggests the longest stretch of the last week with under
half the usual news saved; each 6-hour window is searched for unrest and violence,
failing infrastructure, and air travel stopped (ground stops, grounded flights), one
request every 6 seconds, stopping if GDELT is busy. The stories are analysed, grouped and
counted like live news.

**OSINT** is a source alongside the radio applications, with its own status
light and an "All OSINT reports" watch form. It collects free, keyless open and
official sources on a background thread: US news about protests, riots, unrest,
shootings, bombings and terrorism from the GDELT news search (news-derived, not
official; every 30 minutes), with a second GDELT search for failing infrastructure
(power outages, water main breaks, gas leaks, manhole fires, sinkholes, bridge collapses)
(also asked of Google News's search feeds, every 30 minutes, so one failing index
doesn't silence the news; an unplaced Google story is kept only from a U.S. site naming
no other country) whose urgency follows where it is rather than its size: critical sites (hospitals,
airports, government and military sites, 911, water and power plants, transit) and
Washington, DC are high, state capitals and large outages medium, the rest low
(`s2_watch/infrastructure.py`), FAA security flight restrictions (mostly VIP movements
and security events; every 30 minutes), State Department travel advisories whose
level or risks changed in the last 30 days, FEMA disaster and emergency declarations
(hourly), USGS earthquakes (every 10 minutes), SPC tornado, wind and hail reports
(every 15 minutes), and NIFC wildfires (hourly). Only notable earthquakes (US M4.0+,
elsewhere M6+) and wildfires (10,000+ acres, or discovered in the last 3 days, not yet
contained, prescribed burns excluded) become reports; smaller ones are still used to
confirm radio reports. Items flow through watch forms, the analyzer, deduplication,
locations, labels and Metrics like radio reports. DHS NTAS, CISA advisory and U.S.
Embassy alert feeds are not included because their servers refuse automated clients
(S2 Watch identifies itself honestly), and CDC's Health Alert Network has no current
feed (its email alerts are the reliable route).

Added in 0.29 (each can be switched off under Configuration → Watch Forms):
- **NWS storm reports** via Iowa State's archive (every 30 minutes): floods, flash floods,
  heavy snow (6"+), ice, blizzards, wildfires, dust storms, non-thunderstorm wind damage,
  landslides; the kinds SPC already covers are left out. Reports filed by amateur radio
  say so.
- **NWS river gauges** at moderate or major flood stage (hourly).
- **National Hurricane Center** active storms with position, winds and movement.
- **Local public alerts (FEMA IPAWS)**: evacuations, shelter-in-place, law enforcement
  warnings, AMBER and missing-person alerts, road closures, from local authorities (the
  weather service's own are left out). Each is placed at the middle of the area it outlines
  and labelled with the alert's area name and its county (from the SAME code). FEMA's archive runs about a day behind, so these
  alerts only appear with a watch period of 2 days or more (Configuration → Sources).
- **Space weather (NOAA SWPC)**: radio blackouts R2+, radiation storms S2+, geomagnetic
  storms G3+, which affect HF propagation.
- **Internet outages by state (IODA, Georgia Tech)**: critical alerts where at most 80% of
  networks are reachable or at most 90% announced; darknet and Google traffic alone don't
  count. Reports saved earlier that fall short leave the news once, on upgrade.
- **Airport closures and ground stops (FAA)**, except for routine volume, works, and
  scheduled closure notices.
- **USGS volcanoes** at WATCH or WARNING.
- Off by default: **worldwide disasters** (GDACS orange/red), **newly exploited
  vulnerabilities** (CISA), **border crossings not open** (CBP, round-the-clock crossings
  only), and **satellite heat detections** (NASA FIRMS: clusters of 6+ detections in the
  last 24 hours, low urgency, since many are crop burns or industrial heat; needs a free
  map key, entered under Configuration → Sources).

Official ones among them (NWS, NHC, USGS, FAA, FEMA IPAWS, NOAA SWPC, CBP) confirm events
like the original official sources; storm reports, river gauges, hurricanes, public alerts
and satellite fire clusters also confirm radio reports nearby (the Official column).

**Coverage** (Configuration → Coverage…) chooses the parts of the world S2 Watch reports
from: United States (the default), North America (Canada, Mexico, Greenland), Central
America and the Caribbean, South America, Europe, Africa, Asia and the Middle East,
Oceania, Antarctica. Worldwide sources follow it (USGS quakes M4.5+ in covered areas and M6+
anywhere; GDELT news about covered areas, or U.S. news alone while only the U.S. is
covered; GDACS, switched on when an area beyond the U.S. is first added; hurricanes;
internet outages by state and, elsewhere, by country), and U.S. sources pause while the
U.S. isn't covered. Radio traffic is never dropped for being about somewhere else. What's
on screen follows the coverage too: unticking an area hides the map markers, rows under the
map, events and Radio tab rows located there at once, earlier ones included (nothing is
deleted; travel advisories and messages naming no place always show). Since 0.66.6 your net's
own traffic (JS8Call, MagCommstat, Commstat, VarAC, FLMSG) follows the coverage like news: a
QST about Ukraine shows only while Europe is ticked. An event placed only by the country a
story names ("Protest — Iran") counts as that country's, and nationality words before war and
infrastructure words ("Ukrainian energy facilities", "Russian drones") name the country. A
state code that is also a word (OR, IN, ME, OK, HI, OH) counts in mixed-case text only when
written in capitals ("strikes, or a shortage" isn't Oregon).
Messages naming a country or one of about 1,900 major cities abroad are placed there
(`s2_watch/world.py`, data from Natural Earth via `tools/build_world.py`); U.S. places
always come first. A headline's outlet name (after "|", or after a dash when it matches the
sender's site) counts only when the headline names no place itself, and nationality words place national news that names no place
("French protests" → France; not "French Quarter"). A city whose name is also an everyday
word (Hail, Nice, Male, Van, Split, Reading) counts only with its country named, so "HAIL
REPORTED" isn't placed in Saudi Arabia. The offline map adds coarse land and
borders outside North America.

**APRS** bulletins (BLN0–BLN9 and named groups) can be read from APRS-IS: turn it on
under Configuration → Sources. Receive-only (passcode -1, nothing is sent to RF); servers
refuse anonymous logins, so it logs in with your call sign and an SSID (default -13, to
stay clear of your own APRS software). Only bulletins from stations in the coverage are
kept (a station is placed by its position beacon, else a U.S. call sign counts as the U.S.;
a station abroad without a beacon is dropped unless the whole world is covered), and only
what arrives while S2 Watch runs (APRS-IS has no backlog). APRS counts as radio traffic.
Each bulletin carries its station's latitude and longitude (in the text and as lat/lon
fields): stations heard sending bulletins are added to the server filter (b/CALL) so their
position beacons arrive too, and a bulletin waits up to 10 minutes for one. A place the
bulletin names is mapped first; the station's position only when it names none.

NWS alerts relayed one county a line (`Flash Flood Warning:Coffee till 2026-12-06T1830`,
as KM4ACK sends them) are read by that line, not the local AI model: placed in the county,
titled by its hazard there ("Flooding in Coffee County, TN"), and grouped into one event
per county and hazard (a new episode after 12 hours without one). A county named without
its state takes the state the same station's other alerts name. Such an alert never joins
an event of other reports nearby. Alerts saved before 0.66.5 are read and grouped again once.

The **Official** column in Newsworthiness marks a radio report that an official source
confirms: same kind of hazard, same place, around the same time. Sources and rules:
an active NWS alert covering the report's location (inside its outline or one of its
counties, active around the report's time); a USGS earthquake within 150 km and 24
hours; an SPC storm report within 50 km and 12 hours; an NIFC wildfire within 60 km;
a FAA security flight restriction within 50 km and 7 days (for security/VIP reports);
and a FEMA declaration for the same hazard in the report's state within 30 days. The
strongest match is shown with a count of any others, for example "✓ NWS Flood Watch ·
radio 25 min earlier +1" when the radio report came first. Apart from FEMA, reports
need a specific location (coordinates, grid square, city or county). NWS alerts are
fetched every 5 minutes for this even when the NWS map layer is off; OSINT items are
never checked against each other.

Reports in Newsworthiness can be labelled for triage. Select one or more rows
(Ctrl- or Shift-click), then right-click → **Mark as**, or press a key:
**I** ★ Of interest, **F** ↪ Follow-up created (asks for an optional note, such as
your follow-up report number), **X** ⊘ Ignored, **C** clear the label, **N** edit the
note. Each report has one status, shown in the **Status** column, kept across restarts,
and applied to later copies of the same report. Ignored reports stay visible but are
greyed out, their map markers are faded, they raise no alerts, and Metrics leaves
them out (the Newsworthy reports tile says how many were ignored).

The **Metrics** tab counts reports, not copies, for the last 24 hours, 7 days, or
30 days: the share of newsworthy reports in each category (for example "Supply
Chain 8% · 3"), a per-category trend, shares by MARS region and state, which
application reported each report first and how many duplicate copies each added,
and the stations that sent reports first. Hover over a bar for exact numbers.

Each matched message is saved to History once, identified by its source, even
though the review window is re-read at every launch and whenever watch forms
change.

The version is set once, as `__version__` in `s2_watch/__init__.py`, and shown in the
window title and **Help → About**. S2 Watch uses semantic versioning: 0.x.0 adds
features, 0.x.y only fixes things. Each release is tagged in git (`v0.2.0`).

Closing the main window stops monitoring and exits S2 Watch completely. The
system-tray icon carries desktop alerts; its menu can bring the window forward
or quit. Only one copy of S2 Watch runs per user: launching it again while it
is running brings the existing window forward instead of starting another.
