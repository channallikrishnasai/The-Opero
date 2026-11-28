"""Gmail inbox grouping and important-mail alerts, against a fake Gmail service."""
from core import gmail_inbox as gi


class _Call:
    def __init__(self, data): self._d = data
    def execute(self): return self._d


class FakeMessages:
    def __init__(self, msgs): self.msgs = msgs
    def list(self, userId, labelIds=None, maxResults=10):
        ids = [k for k, m in self.msgs.items() if set(labelIds or []) <= set(m["labelIds"])]
        return _Call({"messages": [{"id": i} for i in ids[:maxResults]]})
    def get(self, userId, id, **kw):
        m = self.msgs[id]
        return _Call({"id": id, "labelIds": m["labelIds"], "snippet": m.get("snippet", ""),
                      "payload": {"headers": [{"name": "From", "value": m["from"]},
                                              {"name": "Subject", "value": m["subject"]},
                                              {"name": "Date", "value": m["date"]}]}})


class FakeService:
    def __init__(self, msgs):
        self._messages = FakeMessages(msgs)
    def users(self):
        svc = self
        class U:
            def messages(self): return svc._messages
        return U()


MSGS = {
    "a": {"labelIds": ["INBOX", "IMPORTANT", "UNREAD"], "from": "Boss", "subject": "Q3 report", "date": "d1"},
    "b": {"labelIds": ["INBOX", "STARRED"], "from": "Mom", "subject": "Dinner", "date": "d2"},
    "c": {"labelIds": ["INBOX", "UNREAD"], "from": "Shop", "subject": "Sale", "date": "d3"},
    "d": {"labelIds": ["INBOX"], "from": "News", "subject": "Digest", "date": "d4"},
}


def test_inbox_is_grouped_by_gmail_labels():
    grouped = gi.group(gi.list_inbox(FakeService(MSGS)))
    assert [m["id"] for m in grouped["Important"]] == ["a"]
    assert [m["id"] for m in grouped["Starred"]] == ["b"]
    assert [m["id"] for m in grouped["Unread"]] == ["c"]
    assert [m["id"] for m in grouped["Other"]] == ["d"]


def test_each_message_lands_in_one_group():
    grouped = gi.group(gi.list_inbox(FakeService(MSGS)))
    total = sum(len(v) for v in grouped.values())
    assert total == len(MSGS)


def test_important_unread_only():
    assert [m["id"] for m in gi.important_unread(FakeService(MSGS))] == ["a"]


def test_watch_announces_each_important_message_once(tmp_path, monkeypatch):
    monkeypatch.setattr(gi, "SEEN_FILE", tmp_path / "seen.json")
    said = []
    watch = gi.ImportantWatch(lambda: FakeService({}), said.append)
    watch.check_once()                                  # first run seeds the seen list
    watch = gi.ImportantWatch(lambda: FakeService(MSGS), said.append)
    assert watch.check_once() == 1                      # "Boss" is new since the seed
    assert watch.check_once() == 0                      # and is not announced twice
    assert said == ["Important email from Boss: Q3 report"]


def test_format_says_empty_inbox():
    assert gi.format_groups(gi.group([])) == "Your inbox is empty."


def test_first_run_is_silent_and_only_new_mail_is_announced(tmp_path, monkeypatch):
    monkeypatch.setattr(gi, "SEEN_FILE", tmp_path / "seen.json")
    said = []
    watch = gi.ImportantWatch(lambda: FakeService(MSGS), said.append)
    assert watch.check_once() == 0          # existing mail is remembered, not announced
    assert said == []
    MSGS["e"] = {"labelIds": ["INBOX", "IMPORTANT", "UNREAD"], "from": "Bank", "subject": "Alert", "date": "d5"}
    try:
        assert watch.check_once() == 1
        assert said == ["Important email from Bank: Alert"]
    finally:
        del MSGS["e"]
