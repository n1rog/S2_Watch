"""Cyber QSTs: a breach or a cyber advisory is news, whatever the model says, and traffic a watch
form kept but judged routine gets the background check's second look (0.66.2)."""

from pathlib import Path

from s2_watch.analysis.base import AnalysisResult, NewsAnalyzer
from s2_watch.analysis.ollama import HybridNewsAnalyzer
from s2_watch.analysis.rules import RuleBasedNewsAnalyzer, cyber_news
from s2_watch.models import Message, WatchForm
from s2_watch.monitoring import Monitor, message_key
from s2_watch.storage import SQLiteStore

FIELDS = {"type": "MESSAGES", "sender": "K9DGY", "recipient": "@GHOSTNET"}
NSA = ("QST CYBER // CRYPTOGRAPHIC READINESS: NSA today urged immediate acceleration of post-quantum cryptography "
       "migration, citing new AI-assisted cryptographic discoveries alongside future quantum threats. NSA/CISA/ONCD "
       "say no immediate widespread threat exists. No demonstrated break of deployed PQC standards.")
JERA = ("QST CYBER // JAPAN: JERA, largest power generator, confirmed unauthorized access Nov 28; 428 items of data "
        "exfiltrated, potentially including personal information.")
QUANTUM = ("QST CYBER // POST-QUANTUM WARNING:  Anthropic reportedly developed an AI-assisted mathematical advance "
           "potentially challenging lattice-based cryptography. Not a demonstrated break of deployed encryption.")


class Routine(NewsAnalyzer):
    """A model that calls everything routine (as llama3.2 did these)."""
    name = "fake-model"

    def __init__(self) -> None:
        self.calls = 0

    def analyze(self, message, hint=None):
        self.calls += 1
        return AnalysisResult(False, "routine", "low", message.raw_content[:80], 0.1)


def test_cyber_qsts_are_news_by_their_words() -> None:
    rules = RuleBasedNewsAnalyzer()
    jera = rules.analyze(Message("Commstat", JERA, fields=FIELDS))
    nsa = rules.analyze(Message("Commstat", NSA, fields=FIELDS))
    quantum = rules.analyze(Message("Commstat", QUANTUM, fields=FIELDS))
    assert (jera.newsworthy, jera.category, jera.urgency) == (True, "Infrastructure", "medium")
    assert (nsa.newsworthy, nsa.category, nsa.urgency) == (True, "Infrastructure", "low")
    assert quantum.newsworthy and quantum.urgency == "low"
    assert not cyber_news("Zero days without rain this month; the cyber cafe reopened")


def test_the_model_cannot_call_a_cyber_qst_routine() -> None:
    model = Routine()
    hybrid = HybridNewsAnalyzer(model, RuleBasedNewsAnalyzer())
    result = hybrid.analyze(Message("Commstat", JERA, fields=FIELDS))
    assert model.calls == 1 and result.newsworthy and result.category == "Infrastructure"
    # Other wording stays the model's call.
    assert not hybrid.analyze(Message("Commstat", "QST storm damage photos wanted for the net", fields=FIELDS)).newsworthy


def test_a_cyber_qst_judged_routine_before_is_judged_again_and_routine_traffic_gets_a_second_look(
        tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "s2.db")
    message = Message("Commstat", JERA, fields=FIELDS)
    chat = Message("Commstat", "K9DGY: @GHOSTNET net check-ins tonight at 0100Z, all welcome", fields=FIELDS)
    second_look: list[Message] = []

    class Adapter:
        def read_messages(self):
            return [message, chat]

    rules = RuleBasedNewsAnalyzer()
    monitor = Monitor([Adapter()], [WatchForm("Commstat", "All Commstat", "")], store, lambda _m: None, rules,
                      on_unmatched=second_look.append)
    # Judged routine by an earlier version, which had no cyber rules.
    message_id = store.save_message(message, message_key(message))
    store.save_analysis(message_id, AnalysisResult(False, "routine", "low", JERA[:80], 0.1), rules.name)
    monitor.poll()
    saved = store.saved_analysis(message_id, rules.name)
    assert saved.newsworthy and saved.category == "Infrastructure"
    assert [m.raw_content for m in second_look] == [chat.raw_content]      # kept, routine: checked again
    store.close()
