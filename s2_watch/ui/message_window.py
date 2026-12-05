"""One window for any radio message, from any tab: the message as its sender wrote it (a SitRep
or StatRep as a labelled card, its conditions in colour), every copy that arrived and through
what, the source in full (a FLMSG file's header and text, a Commstat global id, JS8Call's
frequency and SNR...), the sending station, and a QSL ready to send when receipt is asked for.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QPushButton, QTextBrowser, QVBoxLayout

from s2_watch.form_reports import conditions
from s2_watch.models import Message
from s2_watch.radio_traffic import KINDS, enrich, kind_of, recipient_of, sender_of, text_of, where_of

COLOURS = {"Green": ("#2e7d32", "white"), "Yellow": ("#f9a825", "black"), "Red": ("#c62828", "white"),
           "Unknown": ("#757575", "white")}
CARD_ROLES = (("precedence", "Precedence"), ("incident_status", "Status"), ("form_category", "Category"),
              ("news_source", "Source"), ("trust", "Trust"), ("region", "Region"), ("state", "State"),
              ("country", "Country"), ("report_grid", "Grid"), ("area_size", "Area"), ("dtg", "DTG"),
              ("expires", "Expires"), ("subject", "Subject"))
_CONFIRM = re.compile(r"\b(?:PSE|PLS|PLEASE)\s+(?:CONFIRM|QSL|ACK)|\bCONFIRM\s+(?:RECEIPT|RECEIVED|RCVD)",
                      re.IGNORECASE)
_REFERENCE = re.compile(r"\b([A-Z0-9]{3,}(?:[-_][A-Z0-9]+){2,})\b", re.IGNORECASE)


def condition_cell(label: str, value: str, colour: str) -> str:
    background, ink = COLOURS.get(colour, COLOURS["Unknown"])
    shown = escape(value if value and value.casefold() != colour.casefold() else colour)
    return (f"<td style='padding:3px 8px;background:{background};color:{ink}'>"
            f"<b>{escape(label)}</b><br>{shown}</td>")


def qsl_text(reference: str, received: datetime, my_call: str) -> str:
    """A receipt to send back: "QSL SITREP KT5DC-20261115-002234Z RCVD 0024Z DE N1ROG"."""
    stamp = received.astimezone(timezone.utc).strftime("%d%H%MZ")
    return f"QSL {reference} RCVD {stamp}" + (f" DE {my_call}" if my_call else "")


def reference_of(message: Message) -> str:
    """What a QSL names: the FLMSG file (without its extension) or the message id."""
    fields = message.fields
    name = fields.get("filename", "")
    if name:
        stem = re.sub(r"(\.sig)?\.(k2s|b2s|p2s|m2s|wrap|213)$", "", name, flags=re.IGNORECASE)
        kind = kind_of(message)
        return f"{kind} {stem}" if kind in ("SITREP", "STATREP", "SPOTREP") and kind not in stem.upper() else stem
    return fields.get("message_id") or fields.get("alert_id") or ""


class MessageWindow(QDialog):
    open_event = Signal(int)

    def __init__(self, store, format_time, parent=None, *, report_id: int | None = None,
                 message: Message | None = None, message_id: int | None = None,
                 event_id: int | None = None, flmsg_folder: str = "", my_call: str = "",
                 judgement: list[tuple[str, str]] | None = None) -> None:
        super().__init__(parent)
        self.store, self.format_time = store, format_time
        self.flmsg_folder, self.my_call = flmsg_folder, my_call.strip().upper()
        copies = store.report_copies(report_id) if report_id is not None else []
        if not copies and message is not None:
            copies = [(message_id or 0, message)]
        self.copies = [(copy_id, enrich(copy)) for copy_id, copy in copies]
        self.message = self.copies[0][1] if self.copies else enrich(message or Message("", ""))
        self.event_id = event_id
        self.judgement = judgement or []
        self.qsl = ""
        kind = KINDS.get(kind_of(self.message), "Message")
        sender = sender_of(self.message)
        self.setWindowTitle(f"{kind} from {sender}" if sender else kind)
        self.resize(820, 680)
        self.browser = QTextBrowser()
        self.browser.setOpenLinks(False)
        self.browser.anchorClicked.connect(self._link)
        self.browser.setHtml(self.render())
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        copy = QPushButton("Copy text")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(text_of(self.message)))
        buttons.addButton(copy, QDialogButtonBox.ButtonRole.ActionRole)
        if self.qsl:
            self.qsl_button = QPushButton("Copy QSL")
            self.qsl_button.setToolTip(self.qsl)
            self.qsl_button.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.qsl))
            buttons.addButton(self.qsl_button, QDialogButtonBox.ButtonRole.ActionRole)
        if event_id is not None:
            event_button = QPushButton("Open event")
            event_button.clicked.connect(lambda: (self.open_event.emit(event_id), self.accept()))
            buttons.addButton(event_button, QDialogButtonBox.ButtonRole.ActionRole)
        layout = QVBoxLayout(self)
        layout.addWidget(self.browser)
        layout.addWidget(buttons)

    # -- the page ------------------------------------------------------------------------

    def render(self) -> str:
        message = self.message
        fields = message.fields
        e = escape
        kind = kind_of(message)
        sender, recipient = sender_of(message), recipient_of(message)
        title = fields.get("form_title") or KINDS.get(kind, "Message")
        when = min((copy.received_at for _id, copy in self.copies), default=message.received_at)
        station = (f"<a href='s2watch:station/{e(sender)}'>{e(sender)}</a>" if sender else "unknown station")
        out = [f"<h2 style='margin-bottom:2px'>{e(title)}</h2>",
               f"<p style='margin-top:0'><b>From</b> {station}"
               + (f" &nbsp;→&nbsp; <b>To</b> {e(recipient)}" if recipient else "")
               + f" &nbsp;·&nbsp; heard <b>{e(self.format_time(when))}</b>"
               + (f" &nbsp;·&nbsp; {e(where_of(message))}" if where_of(message) else "") + "</p>"]
        chips = [(label, fields[key]) for key, label in CARD_ROLES if fields.get(key)]
        if chips:
            rows = [chips[start:start + 6] for start in range(0, len(chips), 6)]
            out.append("<table cellspacing='0' cellpadding='0'>" + "".join(
                "<tr>" + "".join(f"<td style='padding:2px 16px 4px 0'><span style='color:gray'>{e(label)}</span><br>"
                                 f"<b>{e(value)}</b></td>" for label, value in row) + "</tr>" for row in rows)
                + "</table>")
        found = conditions(message)
        if found:
            out.append("<p style='margin-bottom:2px'><b>Conditions</b></p><table cellspacing='2'><tr>"
                       + "".join(condition_cell(label, value, colour) for label, value, colour in found)
                       + "</tr></table>")
        if fields.get("exercise") or "EXERCI" in message.raw_content.upper()[:400]:
            out.append("<p><b style='color:#7b1fa2'>EXERCISE</b></p>")
        text = text_of(message)
        out.append(f"<div style='font-size:large;white-space:pre-wrap;margin:10px 0'>{e(text)}</div>")
        if fields.get("digest"):
            out.append(f"<p style='color:gray'>Item {e(fields.get('digest_item', '?'))} of “{e(fields['digest'])}”</p>")
        out.append(self._digest_items())
        if self.judgement:
            out.append("<h3>S2 Watch's judgement</h3><table>" + "".join(
                f"<tr><td style='padding:1px 12px 1px 0;color:gray'>{e(label)}</td><td>{e(value)}</td></tr>"
                for label, value in self.judgement if value) + "</table>")
        out.append(self._receipt(text, when))
        out.append(self._copies())
        out.append(self._source())
        return "\n".join(part for part in out if part)

    def _digest_items(self) -> str:
        """A digest's items, each marked when reception garbled it (ask for a repeat)."""
        if not self.message.fields.get("digest_parent"):
            return ""
        from dataclasses import replace

        from s2_watch.digest import split_digest
        from s2_watch.radio_traffic import garbled

        e = escape
        whole = split_digest(replace(self.message, fields={
            key: value for key, value in self.message.fields.items() if key != "digest_parent"})) or []
        if not whole:
            return ""
        rows = []
        for part in whole:
            damaged = garbled(text_of(part))
            mark = "<b style='color:#b26a00'>⚠ garbled in reception: ask for a repeat</b><br>" if damaged else ""
            rows.append(f"<tr><td style='padding:2px 10px 2px 0;vertical-align:top'>"
                        f"<b>{e(part.fields.get('digest_item', ''))}</b></td><td>{mark}{e(text_of(part))}</td></tr>")
        return f"<h3>{len(whole)} items</h3><table>{''.join(rows)}</table>"

    def _receipt(self, text: str, when: datetime) -> str:
        """A QSL ready to send: for a SitRep or StatRep received here, or for a message asking
        to confirm one ("SITREP KT5DC-20261115-002234Z SENT VIA FLMSG. PSE CONFIRM RECEIVED")."""
        e = escape
        kind = kind_of(self.message)
        if self.message.source_application == "FLMSG" and kind in ("SITREP", "STATREP", "SPOTREP", "FORM", "DIGEST") \
                and sender_of(self.message) != self.my_call:
            reference = reference_of(self.message)
            if reference:
                self.qsl = qsl_text(reference, when, self.my_call)
                return (f"<p><b>Receipt:</b> <code>{e(self.qsl)}</code> <span style='color:gray'>(Copy QSL puts it on "
                        f"the clipboard)</span></p>")
        if not _CONFIRM.search(text):
            return ""
        for reference in _REFERENCE.findall(text):
            found = self.store.find_flmsg(reference)
            if found is not None:
                _id, received = found
                self.qsl = qsl_text(" ".join(word for word in (
                    "SITREP" if "SITREP" in text.upper() else "", reference.upper()) if word), received.received_at,
                    self.my_call)
                return (f"<p><b>Receipt asked for.</b> You have it: <b>{e(received.fields.get('filename', reference))}"
                        f"</b>, received {e(self.format_time(received.received_at))}.<br>"
                        f"QSL: <code>{e(self.qsl)}</code></p>")
        return ("<p><b>Receipt asked for</b>, but S2 Watch has no FLMSG message named in it: check FLMSG's "
                "folder before confirming.</p>")

    def _copies(self) -> str:
        e = escape
        if not self.copies:
            return ""
        rows = []
        for _id, copy in self.copies:
            fields = copy.fields
            ident = ", ".join(f"{name} {fields[key]}" for key, name in (
                ("message_id", "id"), ("alert_id", "alert"), ("global_id", "GID"), ("filename", "file"))
                if fields.get(key))
            from s2_watch.delivery import describe, label

            via = ", ".join(part for part in (fields.get("type", ""), describe(copy), fields.get("band", ""))
                            if part)
            rows.append(f"<tr><td style='padding:1px 10px 1px 0'>{e(self.format_time(copy.received_at))}</td>"
                        f"<td style='padding:1px 10px 1px 0'><b>{e(label(copy))}</b></td>"
                        f"<td style='padding:1px 10px 1px 0'>{e(via)}</td><td>{e(ident)}</td></tr>")
        heading = "Copy received" if len(rows) == 1 else f"{len(rows)} copies received (one report)"
        return f"<h3>{heading}</h3><table>{''.join(rows)}</table>"

    def _source(self) -> str:
        """Each copy as it arrived: a FLMSG file's header and text, JS8Call's record, the fields."""
        e = escape
        out = ["<h3>Source</h3>"]
        for _id, copy in self.copies:
            out.append(f"<p style='margin-bottom:2px'><b>{e(copy.source_application)}</b></p>")
            if copy.source_application == "FLMSG":
                from s2_watch.adapters.flmsg_files import source_lines

                out.append(f"<pre>{e(chr(10).join(source_lines(copy.fields, self.flmsg_folder, self.format_time)))}</pre>")
                continue
            if copy.raw_content.lstrip().startswith("{"):
                try:
                    record = json.loads(copy.raw_content)
                    shown = {key: record.get(key) for key in ("FROM", "TO", "GRID", "FREQ", "DIAL", "OFFSET", "SNR",
                                                              "SPEED", "TEXT") if key in record}
                    out.append(f"<pre>{e(json.dumps(shown, indent=1, ensure_ascii=False))}</pre>")
                    continue
                except ValueError:
                    pass
            visible = {key: value for key, value in copy.fields.items()
                       if key not in ("form_fields", "conditions", "params") and value}
            out.append(f"<pre>{e(copy.raw_content)}\n\n{e(json.dumps(visible, indent=1, ensure_ascii=False))}</pre>")
        return "".join(out)

    # -- the station ---------------------------------------------------------------------

    def station_html(self, call: str) -> str:
        """What S2 Watch has heard from a station in 30 days: when, where, through what, its
        latest StatRep and messages."""
        e = escape
        now = datetime.now(timezone.utc)
        heard = self.store.station_messages(call, now - timedelta(days=30))
        if not heard:
            return f"<h3>Station {e(call)}</h3><p>Nothing from {e(call)} in the last 30 days.</p>"
        week = sum(1 for _id, message in heard if now - message.received_at <= timedelta(days=7))
        sources = ", ".join(dict.fromkeys(message.source_application for _id, message in heard))
        grid = next((where_of(message) for _id, message in heard if where_of(message)), "")
        out = [f"<h3>Station {e(call)}</h3>",
               f"<p>Last heard <b>{e(self.format_time(heard[0][1].received_at))}</b> · {len(heard)} message"
               f"{'s' if len(heard) != 1 else ''} in 30 days ({week} this week) · via {e(sources)}"
               + (f" · {e(grid)}" if grid else "") + "</p>"]
        statrep = next((message for _id, message in heard if kind_of(message) == "STATREP"), None)
        if statrep is not None:
            found = conditions(statrep)
            out.append(f"<p style='margin-bottom:2px'>Latest StatRep {e(self.format_time(statrep.received_at))}: "
                       f"{e(text_of(statrep)[:120])}</p>")
            if found:
                out.append("<table cellspacing='2'><tr>" + "".join(
                    condition_cell(label, value, colour) for label, value, colour in found) + "</tr></table>")
        out.append("<p style='margin-bottom:2px'>Latest messages:</p><ul style='margin-top:0'>")
        for _id, message in heard[:8]:
            out.append(f"<li>{e(self.format_time(message.received_at))} · {e(KINDS.get(kind_of(message), ''))} → "
                       f"{e(recipient_of(message))}: {e(text_of(message)[:110])}</li>")
        out.append("</ul>")
        return "".join(out)

    def _link(self, url: QUrl) -> None:
        if url.scheme() == "s2watch":
            action, _, value = url.path().partition("/")
            if action == "station" and value:
                self.browser.setHtml(self.render() + "<hr>" + self.station_html(value))
                self.browser.scrollToAnchor("")
                bar = self.browser.verticalScrollBar()
                bar.setValue(bar.maximum())
            return
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(url)


def flmsg_folder(store) -> str:
    return store.get_setting("flmsg.directory", str(Path.home() / ".nbems/ICS/messages"))
