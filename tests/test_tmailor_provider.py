"""tmailor.com provider wiring: provider detection from stored tokens and session snapshot."""
import json

import pool_common
from core.mailbox import MailboxMixin


def test_tmailor_tokens_identify_provider():
    assert pool_common._mail_provider({"tmailor_email": "a@b.com", "tmailor_current": "{}"}) == "tmailor"


def test_mail_chain_keeps_tmailor_as_fallback():
    class R(MailboxMixin):
        mail_provider = "tmailor"
    chain = R()._mail_chain()
    assert chain[0] == "tmailor" and "tmailor" in MailboxMixin._MAIL_FALLBACK_ORDER


def test_snapshot_saves_current_email_record():
    cur = {"email": "x@y.com", "accesstoken": "tok"}

    class Page:
        def is_closed(self):
            return False

    class R(MailboxMixin):
        mail_provider = "tmailor"
        email = "x@y.com"
        mail = Page()
        _mail_session = {}

        def _tmailor_current(self, page=None):
            return cur

    snap = R()._snapshot_mail_session()
    assert snap["tmailor_email"] == "x@y.com"
    assert json.loads(snap["tmailor_current"])["accesstoken"] == "tok"
