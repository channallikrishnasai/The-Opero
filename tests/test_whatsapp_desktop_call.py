"""Desktop call decline: finds a Decline button only on a WhatsApp window that shows an incoming call."""
from core import whatsapp_desktop_call as wdc


class El:
    def __init__(self, text="", kind="Button", children=()):
        self._text, self._kind, self._children = text, kind, list(children)
        self.pressed = False
    def window_text(self): return self._text
    def descendants(self, control_type=None):
        out = []
        def walk(node):
            for c in node._children:
                if control_type is None or c._kind == control_type:
                    out.append(c)
                walk(c)
        walk(self)
        return out
    def invoke(self): self.pressed = True


class Desk:
    def __init__(self, windows): self._w = windows
    def windows(self): return self._w


def test_declines_when_whatsapp_shows_incoming_call():
    decline = El("Decline")
    win = El("WhatsApp", children=[El("Incoming voice call", kind="Text"), El("Answer"), decline])
    hit = wdc.find_incoming_call_decline(Desk([win]))
    assert hit is not None and hit[1] is decline


def test_ignores_a_decline_button_without_a_call():
    win = El("WhatsApp", children=[El("Decline"), El("Hello there", kind="Text")])
    assert wdc.find_incoming_call_decline(Desk([win])) is None


def test_ignores_other_windows_even_with_call_text():
    win = El("Notepad", children=[El("Decline"), El("Incoming call", kind="Text")])
    assert wdc.find_incoming_call_decline(Desk([win])) is None


def test_check_once_presses_decline_only_in_busy_mode():
    decline = El("Decline")
    win = El("WhatsApp", children=[El("Incoming call", kind="Text"), decline])
    watch = wdc.DesktopCallWatch(is_busy=lambda: False)
    assert watch.check_once(Desk([win])) is False and not decline.pressed
    watch = wdc.DesktopCallWatch(is_busy=lambda: True)
    assert watch.check_once(Desk([win])) is True and decline.pressed


def test_regex_matches_only_decline_words():
    assert wdc.DECLINE_RE.match("Decline")
    assert wdc.DECLINE_RE.match("reject")
    assert not wdc.DECLINE_RE.match("Declined calls history")


def test_ignores_whatsapp_web_in_a_browser_tab():
    win = El("(233) WhatsApp - Google Chrome", children=[El("Decline"), El("Incoming call", kind="Text")])
    assert wdc.find_incoming_call_decline(Desk([win])) is None
