"""The Messages tab and Configuration → S2 Watch Network… (0.67.0)."""

from datetime import datetime, timezone

from s2_watch.network.identity import Identity


def test_the_network_is_off_until_turned_on(main_window) -> None:
    window = main_window()
    tabs = window.tabs
    assert not tabs.isTabVisible(tabs.indexOf(window.messages_view))
    window.network.start()
    assert window.network.state.phase == "off"          # nothing contacted
    window.open_network_dialog()
    dialog = window._network_dialog
    assert not dialog.enabled.isChecked() and not dialog.admin_button.isVisible()
    dialog.enabled.setChecked(True)
    assert tabs.isTabVisible(tabs.indexOf(window.messages_view))
    assert window.network.state.phase == "no_call"       # it needs a call sign before anything else
    dialog.messaging.setChecked(False)
    assert not tabs.isTabVisible(tabs.indexOf(window.messages_view))
    dialog.close()


def test_conversations_unread_counts_and_a_queued_message(main_window, tmp_path) -> None:
    window = main_window()
    store = window.store
    store.set_setting("operator.callsign", "N1ROG")
    store.set_setting("network.enabled", "1")
    store.set_setting("network.url", "http://127.0.0.1:9")      # nothing there: messages wait
    Identity.create("N1ROG").save(window.network.identity_path)
    peer = Identity.create("K7ABC")
    window.network.store.save_contacts([{"call": "K7ABC", "name": "Al", "sign_key": peer.sign_key,
                                         "box_key": peer.box_key, "admin": False}])
    window.network.store.add_incoming("m-0001", "K7ABC", ["N1ROG"], {"kind": "text", "text": "Net at 2100Z"},
                                      datetime(2026, 12, 1, 20, tzinfo=timezone.utc))
    window.update_messages_tab()
    view = window.messages_view
    view.refresh()
    assert window.tabs.tabText(window.tabs.indexOf(view)) == "Messages (1)"
    assert "K7ABC (Al)" in view.conversations.item(0).text()
    window.tabs.setCurrentWidget(view)
    view.open_conversation("K7ABC")
    assert window.tabs.tabText(window.tabs.indexOf(view)) == "Messages"      # read
    assert "Net at 2100Z" in view.thread.toPlainText()
    assert "Station code" in view.header.text()
    view.compose.setPlainText("Roger, QRV")
    view.send()
    sent = window.network.store.thread("K7ABC")[-1]
    assert sent.direction == "out" and sent.text == "Roger, QRV" and sent.state == "queued"
    assert "waiting to send" in view.thread.toPlainText()
    window.network.shutdown()


def test_a_contact_s_changed_keys_are_confirmed_by_their_station_code(main_window, monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    window = main_window()
    window.store.set_setting("operator.callsign", "N1ROG")
    store = window.network.store
    old, new = Identity.create("K7ABC"), Identity.create("K7ABC")
    store.save_contacts([{"call": "K7ABC", "sign_key": old.sign_key, "box_key": old.box_key}])
    store.save_contacts([{"call": "K7ABC", "sign_key": new.sign_key, "box_key": new.box_key}])
    store.add_outgoing("h-0001", "N1ROG", "K7ABC", {"kind": "text", "text": "held"})
    store.hold("h-0001", "K7ABC's keys changed: compare their new station code with them, then confirm it.")
    view = window.messages_view
    view.open_conversation("K7ABC")
    assert "Confirm the new code" in view.header.text() and "held" in view.thread.toPlainText()
    asked = []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *args, **kwargs: asked.append(args[2]) or QMessageBox.StandardButton.Yes)
    view._link_clicked("confirm:K7ABC")
    assert new.code in asked[0]                               # the new code, to compare aloud
    assert not store.contact("K7ABC").held and store.message("h-0001").state == "queued"
    view.show_thread()
    assert "you confirmed" in view.header.text()
    window.network.shutdown()
