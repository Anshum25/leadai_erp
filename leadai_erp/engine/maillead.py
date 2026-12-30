"""Decide whether a mail is a sales enquiry, and read who it is from.

Plain rules on this server: no AI service, so no mail text leaves it. Every point has a reason
that is shown to the user. What cannot be read from the mail stays empty; nothing is guessed.
"""
import email
import email.policy
import hashlib
import html
import re
from datetime import timezone
from email.utils import getaddresses, parseaddr, parsedate_to_datetime

import phonenumbers

STRONG, POSSIBLE = 5, 3
MAX_TEXT = 6000

FREEMAIL = {"gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "yahoo.in", "ymail.com", "hotmail.com", "outlook.com",
            "live.com", "msn.com", "rediffmail.com", "icloud.com", "me.com", "aol.com", "protonmail.com", "proton.me", "zoho.com",
            "zohomail.in", "zohomail.com"}

# Sites that forward buyers' enquiries by mail. The buyer is in the text, not in "From".
PORTALS = {"indiamart.com": "IndiaMART", "tradeindia.com": "TradeIndia", "exportersindia.com": "ExportersIndia",
           "justdial.com": "Justdial", "sulekha.com": "Sulekha", "alibaba.com": "Alibaba", "aajjo.com": "Aajjo"}

NO_REPLY = re.compile(r"^(no-?_?reply|do-?not-?reply|mailer-daemon|postmaster|bounces?|notifications?|alerts?|newsletters?|"
                      r"wordpress|system|robot|auto(mated)?)\b", re.I)

ASKS = [  # (points, reason, pattern)
    (4, "Asks for a quotation", r"\b(send|share|provide|give|need|require|want|request(ing)?|submit)\b[^.\n]{0,60}\b(quotation|quote|estimate|rates?|pricing|prices?|price ?list|catalogu?e|brochure)\b"
                                r"|\bquotation (required|needed|request)|\brequest for (a )?(quotation|quote|proposal)\b|\brfq\b"),
    (4, "Says it is an enquiry", r"\b(enquiry|enquiries|inquiry|inquire|enquire|buy ?leads?)\b"),
    (3, "Has a requirement", r"\b(we|i|our (company|client|customer|factory|unit)) ?('m |'re |are |am |is )?(would |also |urgently |currently |be |actively )*(require|requires|need|needs|want to (buy|purchase|order)|looking (for|to (buy|purchase))|interested in|in need of|like to (buy|purchase|order|know (more )?about your))\b"
                             r"|\b(our|my|following|below|urgent) requirements?\b|\brequirement (of|for|is)\b"),
    (3, "Asks the price", r"\bwhat (is|are|will be|would be) (the |your )?(price|cost|rate|charges)\b|\bhow much\b|\b(price|rate|cost) (for|of) \w+|\bbest (price|rate)\b"),
    (3, "Asks for a demo or meeting about your product", r"\b(need|want|book|schedule|arrange|give|request) (us |me )?(a |the |free )*(demo|trial|sample)s?\b"),
    (3, "Wants to be a dealer", r"\b(become|want|interested|apply)\b[^.\n]{0,40}\b(dealer|distributor|dealership|distributorship|franchise)\b"),
    (3, "Asks for price or product (Hindi / Gujarati)", r"\b(bhav|bhaav|kitne ka|ketla nu|kimat|keemat|chahiye|chaiye|joiye|joie chhe|joiye chhe)\b|चाहिए|कीमत|भाव|જોઈએ|ભાવ|કિંમત"),
    (2, "Gives a quantity", r"\b\d[\d,.]*\s?(kgs?|kilograms?|tons?|tonnes?|mt|pcs|pieces|nos|units|boxes|litres?|liters?|metres?|meters?|sq\.? ?(ft|m)|rolls|sets|users)\b"),
    (1, "Asks for a call", r"\b(call|contact|whatsapp) me\b|\b(please|kindly|pls) (call|contact|revert)\b"),
]

NOT_LEAD = [
    (-6, "Offers you something", r"\b(we (are|offer|provide|deliver|specialize|specialise) (a |an |the )?(leading |best |top )?[^.\n]{0,40}(services?|agency|solutions?|development)|our (services|packages)|we can (help|improve|increase|boost) (you|your))\b"),
    (-6, "Offers web or marketing services", r"\b(guest post|backlinks?|seo|search engine|first page of google|web ?design|digital marketing|lead generation services|email list|database of)\b"),
    (-3, "Introduces what they sell", r"\bwe (are|manufacture|supply|export) [^.\n]{0,40}\b(manufacturers?|suppliers?|exporters?|traders?|wholesalers?)\b"),
    (-6, "A quotation or bill sent to you", r"\b(please find|find|pls find|attached|enclosed|here is|sharing|as discussed)\b[^.\n]{0,40}\b(our|my|the|your) (\w+ )?(quotation|quote|offer|invoice|bill|proforma|statement|price ?list)\b"),
    (-6, "A bill or payment notice", r"\b(tax invoice|payment (received|successful|due|reminder)|amount (due|debited|credited)|invoice (no|number|#))\b"),
    (-8, "A code, bank or account alert", r"\b(otp|one[- ]time password|verification code|security alert|password reset|reset your password|debited|credited|account statement|net ?banking|sign-?in attempt)\b"),
    (-6, "A job application", r"\b(resume|curriculum vitae|\bcv\b|job application|applying for|application for the (post|position)|years of experience in|notice period|interview)\b"),
    (-4, "An order or delivery update", r"\b(your order|order (confirmed|shipped|delivered)|out for delivery|tracking (id|number)|has been shipped|your booking|ticket (confirmed|booked))\b"),
    (-4, "A newsletter or offer", r"\b(unsubscribe|view (this email )?in (your )?browser|webinar|limited time|flat \d+% off|\d+% (off|discount))\b"),
]
ASKS = [(p, why, re.compile(rx, re.I)) for p, why, rx in ASKS]
NOT_LEAD = [(p, why, re.compile(rx, re.I)) for p, why, rx in NOT_LEAD]

# The sender says what they need. Then words like "invoice", "tracking number" or "SEO" describe the need
# (say, billing software) and no longer count against the mail.
OWN_NEED = re.compile(r"\b(i|we) ?('m |'re |am |are )?(also |urgently |currently |actively )*(need|require|looking for|looking to buy|want to buy|in need of)\b"
                      r"(?! (a |an |new |more |some |good |suitable )*(job|position|vacancy|opportunit|internship|clients?|customers?|partners?|buyers?|leads?)\b)", re.I)
ABOUT_TOPIC = {"Offers web or marketing services", "A bill or payment notice", "A code, bank or account alert",
               "An order or delivery update", "A newsletter or offer"}

# "Name: Ravi Patel" lines, as sent by website contact forms and enquiry sites
FIELDS = {
    "name": r"(?:your |full |contact |customer |buyer(?:'s)? |sender )?name|contact person|from",
    "company": r"(?:your )?(?:company|organi[sz]ation|firm|business)(?: name)?",
    "phone": r"(?:your |contact |buyer(?:'s)? )?(?:phone|mobile|contact|whatsapp|telephone|tel|cell|mob)(?: ?(?:no\.?|number|#))?",
    "email": r"(?:your |buyer(?:'s)? )?e-?mail(?: ?(?:id|address))?",
    "city": r"city|location|town",
    "need": r"(?:your )?(?:message|requirements?|enquiry|inquiry|comments?|query|product(?: name)?|products? interested in|looking for|subject|details)",
}
FIELD_LINE = re.compile(r"^[ \t>*•-]*(?:" + "|".join(f"(?P<{k}>{rx})" for k, rx in FIELDS.items()) + r")[ \t*]*[:：=][ \t*]*(?P<value>.*)$", re.I | re.M)

EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}", re.I)
COMPANY = re.compile(r"\b(pvt\.? ?ltd\.?|private limited|limited|ltd\.?|llp|industries|enterprises?|traders|trading co\.?|corporation|"
                     r"polymers|plastics?|engineering (works|co\.?)|manufacturing co\.?|exports|& co\.?|& sons)\s*[.,]?\s*$", re.I)
QUOTED = re.compile(r"^(On .{5,200}(wrote|writes):|-{2,} ?Original Message ?-{2,}|_{10,}|From: [^\n]{1,300}\n(Sent|Date): )", re.I | re.M | re.S)
FORWARDED = re.compile(r"^-{2,} ?Forwarded message ?-{2,}\s*$", re.I | re.M)


def to_text(markup):
    s = re.sub(r"(?is)<(script|style|head|title)\b.*?(</\1>|$)", " ", markup)
    s = re.sub(r"(?is)<blockquote\b.*?(</blockquote>|$)", " ", s)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"(?i)</t[dh]>\s*<t[dh][^>]*>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d|table)>", "\n", s)
    return tidy(html.unescape(re.sub(r"<[^>]*>?", " ", s)))


def tidy(s):
    s = re.sub(r"[ \t\xa0\u200b\u200c\ufeff]+", " ", s.replace("\r", ""))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r" ?\n ?", "\n", s)).strip()


def body_text(msg):
    plain, rich = "", ""
    for part in msg.walk():
        kind = part.get_content_type()
        if part.is_multipart() or part.get_content_disposition() == "attachment" or kind not in ("text/plain", "text/html"):
            continue
        raw = part.get_payload(decode=True) or b""
        try:
            s = raw.decode(part.get_content_charset() or "utf-8", "replace")
        except LookupError:
            s = raw.decode("utf-8", "replace")
        if kind == "text/plain":
            plain = plain or tidy(s)
        else:
            rich = rich or to_text(s)
    return plain if len(plain) > 20 else (rich or plain)


def own_words(text):
    """The text the sender wrote now, without the older mails quoted below it. Forwarded mails are kept."""
    if not FORWARDED.search(text):
        m = QUOTED.search(text)
        if m:
            text = text[:m.start()]
    return "\n".join(x for x in text.split("\n") if not x.startswith(">")).strip()


def header(msg, name):
    try:
        return " ".join(str(msg.get(name) or "").split())
    except Exception:  # broken headers in junk mail
        return ""


def parse(raw):
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    name, sender = parseaddr(header(msg, "From"))
    _n, reply = parseaddr(header(msg, "Reply-To"))
    try:
        when = parsedate_to_datetime(header(msg, "Date"))
        when = when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when.astimezone(timezone.utc)
    except (ValueError, TypeError, IndexError, OverflowError):
        when = None
    return {
        "id": hashlib.sha1(header(msg, "Message-ID").encode("utf-8", "replace") or raw).hexdigest(),
        "name": name.strip("\"' "), "sender": sender.lower(), "reply_to": reply.lower(), "subject": header(msg, "Subject")[:300],
        "to": [a.lower() for _x, a in getaddresses([header(msg, "To"), header(msg, "Cc")])],
        "date": when, "text": own_words(body_text(msg))[:MAX_TEXT],
        "bulk": bool(header(msg, "List-Unsubscribe") or header(msg, "List-Id")
                     or header(msg, "Precedence").lower() in ("bulk", "list", "junk")),
        "auto": header(msg, "Auto-Submitted").lower() not in ("", "no") or bool(header(msg, "X-Autoreply")),
    }


def host(address):
    return address.rpartition("@")[2].lower()


def portal_of(domain):
    return next((n for d, n in PORTALS.items() if domain == d or domain.endswith("." + d)), None)


def read_fields(text):
    """{"name": ..., "phone": ...} from "Label: value" lines. A value may be on the next line."""
    out = {}
    for m in FIELD_LINE.finditer(text):
        kind = m.lastgroup if m.lastgroup != "value" else next(k for k in FIELDS if m[k])
        value = m["value"].strip(" *")
        if not value:
            after = text[m.end():].lstrip("\n").split("\n", 1)[0].strip(" *")
            value = "" if FIELD_LINE.match(after) else after
        if value and kind not in out:
            out[kind] = value[:300]
    return out


def phones_in(text):
    out = []
    for m in phonenumbers.PhoneNumberMatcher(text, "IN"):
        n = m.number
        toll_free = phonenumbers.number_type(n) == phonenumbers.PhoneNumberType.TOLL_FREE
        p = phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.INTERNATIONAL)
        if not toll_free and p not in out:
            out.append(p)
    return out


def company_in(text):
    """A signature line that ends like a company name."""
    for line in reversed(text.split("\n")[-15:]):
        line = line.strip(" *,|-")
        if 4 < len(line) <= 80 and len(line.split()) <= 8 and COMPANY.search(line) and not re.search(r"[@?:]|\b(we|your|from)\b", line, re.I):
            return line
    return ""


def is_person(name):
    return bool(name) and "@" not in name and len(name) <= 60 and not re.search(r"\d|https?:", name)


def find_lead(mail, own_address):
    """The lead in this mail as a dict, or None. own_address: the connected mailbox."""
    sender, own = mail["sender"], own_address.lower()
    if not sender or mail["auto"]:
        return None
    text, subject = mail["text"], mail["subject"]
    fields = read_fields(text)
    portal = portal_of(host(sender))
    company_domain = host(own) not in FREEMAIL and host(own)
    from_us = sender == own or (company_domain and host(sender) == company_domain)

    def theirs(address):
        d = host(address)
        return bool(d) and address != own and d != company_domain and not portal_of(d) and not NO_REPLY.match(address)

    field_mail = next((e.lower() for e in EMAIL.findall(fields.get("email", "")) if theirs(e.lower())), "")
    field_phones = phones_in(fields.get("phone", ""))
    # a filled-in contact form: at least two labelled lines, one of them a way to reach the person
    form = bool((field_mail or field_phones) and len(fields) >= 2 and (from_us or NO_REPLY.match(sender) or portal or fields.get("need")))

    if not form and not portal and (from_us or NO_REPLY.match(sender) or mail["bulk"]):
        return None

    words = (subject + "\n" + text).replace("\u2019", "'")
    need = not mail["bulk"] and OWN_NEED.search(words)
    score, reasons = 0, []
    for points, why, rx in ASKS:
        if rx.search(words):
            score += points
            reasons.append(why)
    for points, why, rx in NOT_LEAD:
        if form and why in ("A newsletter or offer", "An order or delivery update"):
            continue  # footers of form and portal mails
        if need and why in ABOUT_TOPIC:
            continue
        if rx.search(words):
            score += points
            reasons.append(why)
    if form:
        score += STRONG
        reasons.insert(0, f"Enquiry from {portal}" if portal else "Contact form filled in")
    if portal and not form:
        inside = [e.lower() for e in EMAIL.findall(text) if theirs(e.lower())]
        numbers = [p for p in phones_in(text) if not p.endswith("96969 69696")]  # IndiaMART's own helpline
        # the site's own notices and adverts also say "enquiry", so ask for a buyer's contact and something more
        if not (inside or numbers) or not {"Has a requirement", "Gives a quantity"} & set(reasons):
            return None
        field_mail, field_phones = (inside or [""])[0], numbers[:1]
        reasons.insert(0, f"Enquiry from {portal}")
    if score < POSSIBLE:
        return None

    if form or portal:
        reply = mail["reply_to"] if theirs(mail["reply_to"]) else ""
        address = field_mail or reply
        name = fields.get("name", "")
        phones = field_phones
        company = fields.get("company", "")
    else:
        address = mail["reply_to"] if theirs(mail["reply_to"]) else sender
        name = mail["name"]
        phones = field_phones or phones_in(text)[:3]
        company = fields.get("company", "") or company_in(text)
    if len(address) > 140 or not (address or phones):
        return None
    domain = host(address)
    return {
        "email": address, "name": name if is_person(name) else "", "company": company[:140], "phones": phones,
        "city": fields.get("city", "")[:100] if form or portal else "",
        "website": domain if domain and domain not in FREEMAIL else "",
        "id": mail["id"], "subject": subject, "text": text, "date": mail["date"],
        "source": portal or ("Website form" if form else "Direct mail"),
        "strength": "Strong" if score >= STRONG else "Possible", "reasons": reasons,
    }
