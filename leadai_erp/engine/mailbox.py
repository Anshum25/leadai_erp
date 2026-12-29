"""Read a mailbox over IMAP, without changing anything in it.

The folder is opened read-only and mails are fetched with PEEK, so nothing is marked as read,
moved or deleted. Only the start of each mail is downloaded; attachments are not.
"""
import imaplib
import ipaddress
import re
import socket
import ssl
from datetime import date, timedelta

PORT = 993  # IMAP over TLS; the password is never sent unencrypted
TIMEOUT = 30
MAX_BYTES = 150_000  # per mail: enough for the text, not for attachments
BATCH = 25
FIRST_TIME_LIMIT = 1000  # newest mails read when a mailbox is connected

SERVERS = {
    "Gmail / Google Workspace": "imap.gmail.com",
    "Zoho Mail (India)": "imap.zoho.in",
    "Zoho Mail (India, company domain)": "imappro.zoho.in",
    "Zoho Mail": "imap.zoho.com",
    "Zoho Mail (company domain)": "imappro.zoho.com",
    "Yahoo Mail": "imap.mail.yahoo.com",
    "Hostinger": "imap.hostinger.com",
}


class LoginFailed(Exception):
    pass


class MailError(Exception):
    pass


def public_host(host):
    """Only mail servers on the internet: this must not be a way to reach the server's own network."""
    try:
        found = {i[4][0] for i in socket.getaddrinfo(host, PORT, type=socket.SOCK_STREAM)}
    except (socket.gaierror, UnicodeError):
        return False
    return bool(found) and all(ipaddress.ip_address(a.split("%")[0]).is_global for a in found)


def connect(host, user, password):
    if not public_host(host):
        raise MailError(f"Mail server {host} was not found")
    try:
        box = imaplib.IMAP4_SSL(host, PORT, ssl_context=ssl.create_default_context(), timeout=TIMEOUT)
    except ssl.SSLError as e:
        raise MailError(f"{host} has no valid security certificate") from e
    except (OSError, imaplib.IMAP4.error) as e:
        raise MailError(f"Could not reach {host}") from e
    login(box, user, password)
    return box


def login(box, user, password):
    try:
        if user.isascii() and password.isascii():
            box.login(user, password)
        else:
            box.authenticate("PLAIN", lambda _c: b"\0" + user.encode() + b"\0" + password.encode())
    except imaplib.IMAP4.abort as e:
        raise MailError("The mail server closed the connection") from e
    except imaplib.IMAP4.error as e:
        said = str(e.args[0].decode("utf-8", "replace") if e.args and isinstance(e.args[0], bytes) else e)
        raise LoginFailed(said[:200]) from e


def open_folder(box, folder):
    """Open read-only. Returns the folder's UIDVALIDITY: when it changes, old mail numbers mean nothing."""
    quoted = '"' + (folder or "INBOX").replace("\\", "\\\\").replace('"', '\\"') + '"'
    try:
        ok, data = box.select(quoted, readonly=True)
    except (UnicodeError, imaplib.IMAP4.error) as e:
        raise MailError(f"Folder {folder} was not found") from e
    if ok != "OK":
        raise MailError(f"Folder {folder} was not found")
    _ok, data = box.response("UIDVALIDITY")
    return (data[0] or b"").decode() if data else ""


def close(box):
    try:
        box.logout()
    except (OSError, imaplib.IMAP4.error):
        pass


def new_uids(box, last_uid, days):
    """Mails after last_uid, or of the last `days` days the first time. Oldest first."""
    if last_uid:
        ok, data = box.uid("SEARCH", None, f"UID {int(last_uid) + 1}:*")
    else:
        d = date.today() - timedelta(days=days)
        month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()[d.month - 1]
        ok, data = box.uid("SEARCH", None, f"SINCE {d.day:02d}-{month}-{d.year}")
    if ok != "OK":
        raise MailError("The mail server could not search the folder")
    # "n:*" always returns the last mail, even when it is older than n
    uids = sorted(u for u in map(int, (data[0] or b"").split()) if u > int(last_uid or 0))
    return uids if last_uid else uids[-FIRST_TIME_LIMIT:]


def fetch(box, uids):
    """Yields lists of (uid, raw mail), a batch at a time."""
    for i in range(0, len(uids), BATCH):
        ok, data = box.uid("FETCH", ",".join(map(str, uids[i:i + BATCH])), f"(UID BODY.PEEK[]<0.{MAX_BYTES}>)")
        if ok != "OK":
            raise MailError("The mail server could not send the mails")
        out = []
        for n, part in enumerate(data):
            if not isinstance(part, tuple):
                continue
            after = data[n + 1] if n + 1 < len(data) and isinstance(data[n + 1], bytes) else b""
            m = re.search(rb"UID (\d+)", part[0]) or re.search(rb"UID (\d+)", after)  # either side of the mail
            if m:
                out.append((int(m[1]), part[1]))
        yield out
