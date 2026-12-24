# BillCheck: reads PDF documents (invoices, certificates, identity documents, application
# forms), rewrites them neatly, checks them, and saves the result.
#
# Run it with:  python app.py      then open  http://127.0.0.1:5000
#
#   PART 1  Settings, and the kinds of documents
#   PART 2  READ      get the details out of the PDF
#   PART 3  REWRITE   put every detail in one standard style
#   PART 4  CHECK     look for problems
#   PART 5  SAVE      local files on your laptop, AWS (Boto3) on EC2
#   PART 6  PROCESS   run parts 2 to 5 for one bill
#   PART 7  ACCURACY  precision and recall
#   PART 8  WEB PAGES
#   PART 9  EXTRA PAGES  review desk, live track, shop reports, rule tuner

import csv
import hashlib
import io
import json
import os
import re
import secrets
import string
import sys
import threading
import time
import uuid
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

import pdfplumber
from flask import (Flask, abort, has_request_context, jsonify, redirect, render_template, request, send_file,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

# ---------------------------------------------------------------- PART 1: SETTINGS

BASE = Path(__file__).resolve().parent
DATA_FOLDER = Path(os.environ.get("BILL_DATA_FOLDER", BASE / "data"))
SAMPLE_FOLDER = BASE / "sample_bills"

# Where to save. On your laptop: the "data" folder. On EC2 we start the website with STORE=aws.
STORE = os.environ.get("STORE", "local").lower()
AWS_REGION = os.environ.get("AWS_REGION", "ap-south-1")              # Mumbai
S3_BUCKET = os.environ.get("S3_BUCKET", "doccheck-documents-48213")
SNS_TOPIC_NAME = "doccheck-alerts"
SNS_TOPIC_ARN = os.environ.get("SNS_TOPIC_ARN")                     # worked out by itself if not given
VALID_TABLE, REVIEW_TABLE, HISTORY_TABLE = "ValidDocuments", "ReviewDocuments", "AuditHistory"

UNUSUAL_TOTAL = Decimal("100000")   # totals above this are put aside
ROUNDING_ALLOWED = Decimal("1.00")  # shops often round the total to the nearest rupee
MAX_PAGES = 5
INDIA_TIME = timezone(timedelta(hours=5, minutes=30))

# The standard structure of a bill: name, label on screen, kind of value, must it be there?
SCHEMA = [
    ("bill_no", "Invoice number", "code", True),
    ("shop", "Shop name", "name", True),
    ("bill_date", "Invoice date", "date", True),
    ("due_date", "Due date", "date", False),
    ("subtotal", "Subtotal", "amount", False),
    ("tax", "Tax", "amount", False),
    ("total", "Total", "amount", True),
]
FIELD_LABELS = {name: label for name, label, kind, required in SCHEMA}
FIELD_KINDS = {name: kind for name, label, kind, required in SCHEMA}

# Every check the program does: code, name, type, explanation.
RULES = [
    ("READABLE", "PDF can be read", "Format", "The PDF must contain real text, not only a photo."),
    ("MISSING_BILL_NO", "Invoice number is present", "Mandatory", "Every invoice needs a number."),
    ("MISSING_SHOP", "Shop name is present", "Mandatory", "Every invoice needs a shop name."),
    ("MISSING_BILL_DATE", "Invoice date is present", "Mandatory", "Every invoice needs a date."),
    ("MISSING_TOTAL", "Total is present", "Mandatory", "Every invoice needs a total."),
    ("INVALID_BILL_NO", "Invoice number is well formed", "Format",
     "Letters, numbers, - and / only, with at least one number."),
    ("INVALID_DATE", "Dates are real", "Format", "A date like 45 March is not accepted. Day comes before month."),
    ("INVALID_AMOUNT", "Amounts are numbers", "Format", "Subtotal, tax and total must be numbers in rupees."),
    ("TOTAL_NOT_POSITIVE", "Total is more than zero", "Business", "An invoice for zero or less is a mistake."),
    ("TOTAL_MISMATCH", "Subtotal + tax = total", "Business", "A difference of up to 1 rupee is allowed for rounding."),
    ("DUE_BEFORE_BILL", "Due date is after invoice date", "Business", "Payment cannot be due before the invoice was made."),
    ("FUTURE_DATE", "Invoice date is not in the future", "Business", "An invoice cannot be dated after today."),
    ("DUPLICATE_BILL", "Invoice was not sent before", "Anomaly", "Same invoice number from the same shop, or the same file."),
    ("UNUSUAL_AMOUNT", "Total is not unusually high", "Anomaly", f"Totals above Rs. {UNUSUAL_TOTAL:,} are put aside."),
]
RULE_NAMES = {code: name for code, name, kind, explanation in RULES}

STATUS_LABELS = {
    "VALID": "Good",
    "NEEDS_REVIEW": "Needs review",
    "APPROVED": "Approved",
    "REJECTED": "Rejected",
}

# --- Kinds of documents ---
# Invoices use SCHEMA and RULES above. Every other kind is described the same way:
#   title      words in the title that show which kind it is
#   schema     its details: name, label on screen, kind of value, must it be there?
#   labels     the words written next to each detail (None: words to ignore)
#   checks     the checks to run, besides "PDF can be read" and "... is present" (see PART 4)
#   show       the details the lists show as its number, who it is from, and its date
#   no_future  dates that cannot be after today
#   same       details that, together, mean two documents are really the same one
#   group      what the "Shop reports" page makes one report for

DOC_TYPES = {
    "invoice": {
        "label": "Invoice", "plural": "Invoices", "group": "shop", "title": ["invoice", "bill", "receipt"],
        "schema": SCHEMA, "rules": RULES,  # its labels are added in PART 2
        "show": {"number": "bill_no", "party": "shop", "date": "bill_date", "amount": "total"},
    },
    "certificate": {
        "label": "Certificate", "plural": "Certificates", "group": "organisation that issued it",
        "title": ["certificate"],
        "schema": [
            ("certificate_no", "Certificate number", "code", True),
            ("holder", "Awarded to", "name", True),
            ("title", "Certificate for", "text", True),
            ("issued_by", "Issued by", "name", True),
            ("issue_date", "Issue date", "date", True),
            ("valid_until", "Valid until", "date", False),
        ],
        "labels": {
            "certificate_no": ["certificate number", "certificate no", "certificate id", "cert no", "serial no"],
            "holder": ["awarded to", "presented to", "name of holder", "holder name", "name"],
            "title": ["certificate for", "course name", "course", "programme", "program"],
            "issued_by": ["issued by", "awarded by", "institution", "organisation", "organization", "university"],
            "issue_date": ["date of issue", "issue date", "issued on", "date"],
            "valid_until": ["valid until", "valid till", "valid up to", "expiry date", "expires on"],
            None: ["grade", "duration", "marks", "signature", "place"],
        },
        "checks": ["INVALID_CODE", "INVALID_DATE", "DATE_ORDER", "FUTURE_DATE", "EXPIRED", "DUPLICATE"],
        "show": {"number": "certificate_no", "party": "issued_by", "date": "issue_date"},
        "no_future": ["issue_date"], "same": ["certificate_no", "issued_by"],
    },
    "identity": {
        "label": "Identity document", "plural": "Identity documents", "group": "kind of ID",
        "title": ["identity", "id card", "aadhaar", "pan card", "passport", "voter", "driving licence",
                  "driving license"],
        "schema": [
            ("id_type", "Kind of ID", "name", True),
            ("id_number", "ID number", "code", True),
            ("full_name", "Full name", "name", True),
            ("date_of_birth", "Date of birth", "date", True),
            ("issued_by", "Issued by", "name", False),
            ("issue_date", "Issue date", "date", False),
            ("valid_until", "Valid until", "date", False),
        ],
        "labels": {
            "id_type": ["kind of id", "id type", "type of id", "document type", "card type"],
            "id_number": ["id number", "id no", "card number", "document number", "aadhaar number", "aadhaar no",
                          "pan number", "passport number", "passport no", "epic no", "licence number",
                          "license number"],
            "full_name": ["full name", "name of holder", "name"],
            "date_of_birth": ["date of birth", "birth date", "dob"],
            "issued_by": ["issued by", "issuing authority", "issuing office"],
            "issue_date": ["date of issue", "issue date", "issued on"],
            "valid_until": ["valid until", "valid till", "valid up to", "date of expiry", "expiry date", "expires on"],
            None: ["father's name", "father name", "gender", "sex", "address", "nationality", "blood group",
                   "place of birth"],
        },
        "checks": ["INVALID_DATE", "ID_FORMAT", "ID_CHECK", "DATE_ORDER", "FUTURE_DATE", "AGE", "EXPIRED",
                   "DUPLICATE"],
        "show": {"number": "id_number", "party": "id_type", "date": "issue_date"},
        "no_future": ["date_of_birth", "issue_date"], "same": ["id_number"], "age": (0, 120),
    },
    "application": {
        "label": "Application form", "plural": "Application forms", "group": "post or course applied for",
        "title": ["application"],
        "schema": [
            ("application_no", "Application number", "code", True),
            ("applicant", "Applicant name", "name", True),
            ("applied_for", "Applied for", "text", True),
            ("email", "Email", "email", True),
            ("phone", "Mobile number", "phone", True),
            ("applied_on", "Date of application", "date", True),
            ("date_of_birth", "Date of birth", "date", False),
        ],
        "labels": {
            "application_no": ["application number", "application no", "application id", "form number", "form no"],
            "applicant": ["applicant name", "name of applicant", "full name", "name"],
            "applied_for": ["applied for", "applying for", "position", "post", "course"],
            "email": ["email address", "email id", "e-mail", "email"],
            "phone": ["mobile number", "mobile no", "phone number", "contact number", "mobile", "phone"],
            "applied_on": ["date of application", "application date", "applied on", "submitted on", "date"],
            "date_of_birth": ["date of birth", "birth date", "dob"],
            None: ["address", "gender", "qualification", "signature", "place"],
        },
        "checks": ["INVALID_CODE", "INVALID_DATE", "INVALID_EMAIL", "INVALID_PHONE", "FUTURE_DATE", "AGE",
                   "DUPLICATE"],
        "show": {"number": "application_no", "party": "applied_for", "date": "applied_on"},
        "no_future": ["applied_on", "date_of_birth"], "same": ["application_no"], "age": (18, 100),
    },
    "other": {
        "label": "Other", "plural": "Other documents", "group": "sender", "title": [],
        "schema": [
            ("reference_no", "Reference number", "code", False),
            ("sender", "From", "name", False),
            ("doc_date", "Date", "date", False),
        ],
        "labels": {"reference_no": ["reference number", "reference no", "ref no"],
                   "sender": ["from", "sender", "issued by"], "doc_date": ["date"]},
        "checks": ["INVALID_DATE", "KNOWN_TYPE"],
        "show": {"number": "reference_no", "party": "sender", "date": "doc_date"},
        "no_future": [], "same": [],
    },
}

# ---------------------------------------------------------------- PART 2: READ

# Different shops use different words for the same thing.
LABELS = {
    "bill_no": ["invoice number", "invoice no", "inv no", "bill number", "bill no", "receipt no"],
    "shop": ["shop name", "shop", "vendor name", "vendor", "supplier", "seller", "sold by"],
    "bill_date": ["invoice date", "bill date", "date of issue", "date"],
    "due_date": ["due date", "payment due", "pay by"],
    "subtotal": ["sub total", "sub-total", "subtotal", "amount before tax", "taxable amount"],
    "tax": ["tax amount", "tax", "gst"],
    "total": ["grand total", "total amount", "amount payable", "total"],
    # Labels we recognise only so that they are not mistaken for the ones above.
    None: ["order date", "delivery date", "ship date", "gst no", "gst number", "tax id",
           "customer", "phone", "email", "address"],
}
EXTRA = r"\.?\s*(?:\([^)]*\)|@?\s*\d+(?:\.\d+)?\s*%)?"  # things like "(18%)" after a label


def make_finder(labels, kinds):
    """Get the words of one kind of document ready, so that find_fields can look for them."""
    label_to_field = {label: field for field, words in labels.items() for label in words}
    any_label = "|".join(re.escape(label) for label in sorted(label_to_field, key=len, reverse=True))
    return {"fields": label_to_field, "kinds": kinds,
            "with_colon": re.compile(rf"(?<!\w)({any_label}){EXTRA}\s*:", re.IGNORECASE),
            "without_colon": re.compile(rf"^({any_label})\b{EXTRA}\s+(.+)$", re.IGNORECASE)}


DOC_TYPES["invoice"]["labels"] = LABELS
FINDERS = {name: make_finder(kind["labels"], {field: k for field, label, k, required in kind["schema"]})
           for name, kind in DOC_TYPES.items()}
ALL_FIELDS = {field for kind in DOC_TYPES.values() for field, label, k, required in kind["schema"]}


def read_pdf_text(pdf_bytes):
    """Return the text inside the PDF, or "" if there is none."""
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            return "\n".join(page.extract_text() or "" for page in pdf.pages[:MAX_PAGES]).strip()
    except Exception:  # a damaged PDF can fail in many ways; all of them mean "cannot read it"
        return ""


def looks_right(field, value, kinds=FIELD_KINDS):
    """Without a colon we are less sure a word is a label, so look at the value too."""
    kind = kinds.get(field)
    if kind == "amount":
        return re.match(r"(rs|inr|₹|-|\d)", value, re.IGNORECASE) is not None
    if kind in ("code", "date", "phone"):
        return any(character.isdigit() for character in value)
    if kind == "email":
        return "@" in value
    return True


def find_fields(text, finder=None):
    """Find the document's details in the text, exactly as they are written.
    finder has the words of one kind of document; without it, the words of an invoice."""
    finder = finder or FINDERS["invoice"]
    found = {}
    for line in text.splitlines():
        line = line.strip()
        matches = list(finder["with_colon"].finditer(line))
        pairs = []
        for i, match in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(line)
            pairs.append((finder["fields"][match[1].lower()], line[match.end():end].strip()))
        if not matches:
            match = finder["without_colon"].match(line)
            if match:
                field = finder["fields"][match[1].lower()]
                if looks_right(field, match[2], finder["kinds"]):
                    pairs.append((field, match[2].strip()))
        for field, value in pairs:
            if field and value and field not in found:
                found[field] = value
    return found


def find_type(text):
    """Guess the kind of document: from its title, and from how many of its details we find."""
    title = " ".join(text.splitlines()[:3]).casefold()
    scores = {}
    for name, kind in DOC_TYPES.items():
        if name == "other":
            continue
        found = find_fields(text, FINDERS[name])
        scores[name] = sum(field in found for field, label, k, required in kind["schema"] if required)
        if any(re.search(rf"\b{re.escape(word)}\b", title) for word in kind["title"]):
            scores[name] += 2
    best = max(scores, key=scores.get)
    return best if scores[best] >= 3 else "other"


# ---------------------------------------------------------------- PART 3: REWRITE

DATE_STYLES = ["%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y", "%d/%m/%Y", "%d-%m-%Y",
               "%d.%m.%Y", "%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d"]


def rewrite_date(value):
    """'5 March 2026' or '05/03/2026' becomes '2026-03-05'. None if it is not a real date."""
    value = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", value, flags=re.IGNORECASE)
    value = " ".join(value.replace(",", " ").split())
    for style in DATE_STYLES:
        try:
            return datetime.strptime(value, style).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def rewrite_amount(value):
    """'Rs. 1,200/-' becomes '1200.00'. None if it is not a number."""
    value = re.sub(r"^(rs\.?|inr|₹)|/-$|[,\s]", "", value.strip(), flags=re.IGNORECASE)
    if not re.fullmatch(r"-?\d{1,12}(\.\d{1,2})?", value):
        return None
    return f"{Decimal(value):.2f}"


def rewrite_code(value):
    """'inv-0042' becomes 'INV-0042'. None if it has characters a bill number should not have."""
    value = re.sub(r"\s+", "", value).upper()
    return value if re.fullmatch(r"(?=.*\d)[A-Z0-9][A-Z0-9/-]{0,29}", value) else None


def rewrite_name(value):
    """'RAVI   STORES' becomes 'Ravi Stores'."""
    value = " ".join(value.split())
    return string.capwords(value) if value.isupper() or value.islower() else value


def rewrite_text(value):
    """'Python    Programming' becomes 'Python Programming'."""
    return " ".join(value.split())


def rewrite_email(value):
    """'Ravi.Kumar@Example.com' becomes 'ravi.kumar@example.com'. None if it is not an email address."""
    value = value.strip().lower()
    return value if re.fullmatch(r"[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}", value) else None


def rewrite_phone(value):
    """'098480 22338' or '+91 98480 22338' becomes '+91 9848022338'. None if it is not a mobile number."""
    digits = re.sub(r"[\s().-]", "", value)
    digits = re.sub(r"^(\+91|91(?=\d{10}$)|0(?=\d{10}$))", "", digits)
    return f"+91 {digits}" if re.fullmatch(r"[6-9]\d{9}", digits) else None


REWRITERS = {"date": rewrite_date, "amount": rewrite_amount, "code": rewrite_code, "name": rewrite_name,
             "text": rewrite_text, "email": rewrite_email, "phone": rewrite_phone}


def rewrite_fields(raw, schema=SCHEMA):
    """Rewrite every detail. The result always has all the fields; empty ones are None."""
    return {name: REWRITERS[kind](raw[name]) if raw.get(name) else None
            for name, label, kind, required in schema}


# ---------------------------------------------------------------- PART 4: CHECK

def check_bill(raw, clean, file_hash, earlier_bills):
    """Run every rule. Each answer is "pass", "fail" or "skip" (not enough details to check)."""
    answers = {}

    def answer(code, ok, problem=""):
        result = "skip" if ok is None else "pass" if ok else "fail"
        answers[code] = {"code": code, "name": RULE_NAMES[code], "result": result,
                         "problem": problem if result == "fail" else ""}

    answer("READABLE", bool(raw), "No details could be read from this PDF")

    # Mandatory details
    for name, label, kind, required in SCHEMA:
        if required:
            answer(f"MISSING_{name.upper()}", bool(raw.get(name)), f"{label} is missing")

    # Format: the shop wrote something, but it could not be rewritten
    def format_check(code, kind, problem):
        written = [name for name in raw if FIELD_KINDS[name] == kind]
        wrong = [f"{FIELD_LABELS[name]}: {raw[name]}" for name in written if clean[name] is None]
        answer(code, not wrong if written else None, f"{problem} ({', '.join(wrong)})")

    format_check("INVALID_BILL_NO", "code", "Invoice number is not well formed")
    format_check("INVALID_DATE", "date", "Not a real date")
    format_check("INVALID_AMOUNT", "amount", "Not a number")

    # Business rules
    amounts = {name: Decimal(clean[name]) if clean[name] else None for name in ("subtotal", "tax", "total")}
    subtotal, tax, total = amounts["subtotal"], amounts["tax"], amounts["total"]
    answer("TOTAL_NOT_POSITIVE", None if total is None else total > 0, "Total must be more than zero")
    if None in (subtotal, tax, total):
        answer("TOTAL_MISMATCH", None)
    else:
        answer("TOTAL_MISMATCH", abs(subtotal + tax - total) <= ROUNDING_ALLOWED,
               f"Subtotal + tax is {subtotal + tax:,.2f} but the total says {total:,.2f}")
    # Dates are written year-month-day, so comparing the text also compares the dates.
    bill_date, due_date = clean["bill_date"], clean["due_date"]
    answer("DUE_BEFORE_BILL", due_date >= bill_date if bill_date and due_date else None,
           "Due date is before the invoice date")
    today = datetime.now(INDIA_TIME).date().isoformat()
    answer("FUTURE_DATE", bill_date <= today if bill_date else None, "Invoice date is in the future")

    # Anomalies
    original = find_duplicate(clean, file_hash, earlier_bills)
    answer("DUPLICATE_BILL", original is None,
           f"Already sent as {original['file_name']} ({original['document_id']})" if original else "")
    answer("UNUSUAL_AMOUNT", None if total is None else total <= UNUSUAL_TOTAL,
           f"Total is above the usual limit of {UNUSUAL_TOTAL:,}")

    return [answers[code] for code, name, kind, explanation in RULES]


def find_duplicate(clean, file_hash, earlier_bills):
    """Look for the same file, or the same bill number from the same shop."""
    for bill in earlier_bills:
        if bill["status"] == "REJECTED":
            continue  # a rejected bill may be sent again
        if bill["file_hash"] == file_hash:
            return bill
        if type_of(bill) != "invoice":
            continue  # invoices are only compared with invoices
        other = bill["clean"]
        if (clean["bill_no"] and clean["shop"] and clean["bill_no"] == other["bill_no"]
                and clean["shop"].casefold() == (other["shop"] or "").casefold()):
            return bill
    return None


# --- Checks for the other kinds of documents ---

CHECKS = {  # code: name, type, explanation
    "INVALID_CODE": ("Number is well formed", "Format", "Letters, numbers, - and / only, with at least one number."),
    "INVALID_DATE": ("Dates are real", "Format", "A date like 45 March is not accepted. Day comes before month."),
    "INVALID_EMAIL": ("Email address is well formed", "Format", "It must look like name@example.com."),
    "INVALID_PHONE": ("Mobile number is well formed", "Format",
                      "10 digits, starting with 6, 7, 8 or 9. +91 or 0 in front is allowed."),
    "ID_FORMAT": ("ID number fits its kind of ID", "Format",
                  "Aadhaar: 12 digits. PAN: 5 letters, 4 digits, 1 letter. Passport: 1 letter, 7 digits. "
                  "Voter ID: 3 letters, 7 digits. Driving licence: 2 letters, 13 digits."),
    "ID_CHECK": ("Aadhaar check digit is right", "Format",
                 "The last digit of an Aadhaar number is worked out from the other 11 (the Verhoeff method), "
                 "so most typing mistakes are caught."),
    "DATE_ORDER": ("Valid until is after the issue date", "Business",
                   "A document cannot stop being valid before it was issued."),
    "FUTURE_DATE": ("Dates are not in the future", "Business",
                    "A document cannot be issued or sent, or a person born, after today."),
    "EXPIRED": ("Has not expired", "Business", "The valid until date must be today or later."),
    "AGE": ("Age is believable", "Business", ""),  # explained for each kind below
    "DUPLICATE": ("Was not sent before", "Anomaly", "The same number was not sent before, and not the same file."),
    "KNOWN_TYPE": ("Kind of document is supported", "Anomaly",
                   "Anything that is not an invoice, certificate, identity document or application form "
                   "always goes to a person."),
}
# What went wrong, in a few words, for the Shop reports page.
CHECK_MISTAKES = {
    "READABLE": "PDF cannot be read", "INVALID_CODE": "Number written wrongly", "INVALID_DATE": "Date is not real",
    "INVALID_EMAIL": "Email address is wrong", "INVALID_PHONE": "Mobile number is wrong",
    "ID_FORMAT": "ID number has the wrong form", "ID_CHECK": "Aadhaar number mistyped",
    "DATE_ORDER": "Valid until before issue date", "FUTURE_DATE": "Date is in the future",
    "EXPIRED": "Has expired", "AGE": "Age is not believable", "DUPLICATE": "Same document sent again",
    "KNOWN_TYPE": "Kind of document not supported",
}

for name, kind in DOC_TYPES.items():  # the full list of checks for each kind
    if name == "invoice":
        continue
    rules = [RULES[0]]  # "PDF can be read"
    rules += [(f"MISSING_{field.upper()}", f"{label} is present", "Mandatory",
               f"Every {kind['label'].lower()} needs this.")
              for field, label, k, required in kind["schema"] if required]
    for code in kind["checks"]:
        check_name, group, explanation = CHECKS[code]
        if code == "AGE":
            explanation = "From the date of birth, the age must be {} to {} years.".format(*kind["age"])
        rules.append((code, check_name, group, explanation))
    kind["rules"] = rules

ID_FORMATS = {"aadhaar": r"[2-9]\d{11}", "pan": r"[A-Z]{5}\d{4}[A-Z]", "passport": r"[A-Z]\d{7}",
              "voter": r"[A-Z]{3}\d{7}", "driving": r"[A-Z]{2}\d{13}"}
ID_WORDS = {"aadhaar": ["aadhaar", "aadhar"], "pan": ["pan"], "passport": ["passport"],
            "voter": ["voter", "epic"], "driving": ["driving", "licence", "license"]}
# Tables for the Verhoeff check digit, which Aadhaar numbers use.
VERHOEFF_D = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
              [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
              [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
              [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
VERHOEFF_P = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
              [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
              [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]


def verhoeff_ok(number):
    """True if the last digit of the number is the right check digit."""
    check = 0
    for position, digit in enumerate(reversed(number)):
        check = VERHOEFF_D[check][VERHOEFF_P[position % 8][int(digit)]]
    return check == 0


def id_kind(id_type):
    """'Aadhaar Card' becomes 'aadhaar'. None for a kind of ID we have no rule for."""
    words = (id_type or "").casefold()
    for kind, spellings in ID_WORDS.items():
        if any(re.search(rf"\b{spelling}", words) for spelling in spellings):
            return kind
    return None


def type_of(bill):
    """The kind of document. Bills saved before other kinds existed are invoices."""
    return bill.get("doc_type", "invoice")


def check_document(doc_type, raw, clean, file_hash, earlier_bills):
    """Run the checks of one kind of document (not invoices: they use check_bill)."""
    kind = DOC_TYPES[doc_type]
    kinds = {field: k for field, label, k, required in kind["schema"]}
    labels = {field: label for field, label, k, required in kind["schema"]}
    names = {code: check_name for code, check_name, group, explanation in kind["rules"]}
    today = datetime.now(INDIA_TIME).date().isoformat()
    answers = {}

    def answer(code, ok, problem=""):
        if code in names:  # only the checks of this kind
            result = "skip" if ok is None else "pass" if ok else "fail"
            answers[code] = {"code": code, "name": names[code], "result": result,
                             "problem": problem if result == "fail" else ""}

    answer("READABLE", bool(raw), "No details could be read from this PDF")
    for field, label, k, required in kind["schema"]:
        if required:
            answer(f"MISSING_{field.upper()}", bool(raw.get(field)), f"{label} is missing")

    def format_check(code, value_kind, problem):
        written = [field for field in raw if kinds[field] == value_kind]
        wrong = [f"{labels[field]}: {raw[field]}" for field in written if clean[field] is None]
        answer(code, not wrong if written else None, f"{problem} ({', '.join(wrong)})")

    format_check("INVALID_CODE", "code", "Number is not well formed")
    format_check("INVALID_DATE", "date", "Not a real date")
    format_check("INVALID_EMAIL", "email", "Not a real email address")
    format_check("INVALID_PHONE", "phone", "Not a 10-digit mobile number")

    # Dates are written year-month-day, so comparing the text also compares the dates.
    issued, until = clean.get("issue_date"), clean.get("valid_until")
    answer("DATE_ORDER", until >= issued if issued and until else None, "Valid until is before the issue date")
    answer("EXPIRED", until >= today if until else None, f"It expired on {until}")
    future = [labels[field] for field in kind["no_future"] if clean.get(field) and clean[field] > today]
    answer("FUTURE_DATE", not future if any(clean.get(field) for field in kind["no_future"]) else None,
           f"{' and '.join(future)} {'is' if len(future) == 1 else 'are'} in the future")
    born = clean.get("date_of_birth")
    if born and "age" in kind:
        low, high = kind["age"]
        birthday, now = date.fromisoformat(born), date.fromisoformat(today)
        age = now.year - birthday.year - ((now.month, now.day) < (birthday.month, birthday.day))
        answer("AGE", low <= age <= high, f"The date of birth gives an age of {age}, not {low} to {high}")
    else:
        answer("AGE", None)

    number = re.sub(r"[\s-]", "", raw.get("id_number", "")).upper()
    which = id_kind(clean.get("id_type"))
    if not number:
        answer("ID_FORMAT", None)
    elif which:
        answer("ID_FORMAT", re.fullmatch(ID_FORMATS[which], number) is not None,
               f"The ID number is not in the right form for {clean['id_type']}")
    else:
        answer("ID_FORMAT", clean.get("id_number") is not None, "The ID number is not well formed")
    if which == "aadhaar" and re.fullmatch(r"\d{12}", number):
        answer("ID_CHECK", verhoeff_ok(number), "The last digit does not match, so the number is mistyped")
    else:
        answer("ID_CHECK", None)

    answer("KNOWN_TYPE", False, "This kind of document is not supported, so a person must check it")
    original = find_same_document(doc_type, clean, file_hash, earlier_bills)
    answer("DUPLICATE", original is None,
           f"Already sent as {original['file_name']} ({original['document_id']})" if original else "")
    return [answers[code] for code in names]


def find_same_document(doc_type, clean, file_hash, earlier_bills):
    """Look for the same file, or a document of the same kind with the same number."""
    keys = DOC_TYPES[doc_type]["same"]
    mine = [(clean.get(key) or "").casefold() for key in keys]
    for bill in earlier_bills:
        if bill["status"] == "REJECTED":
            continue  # a rejected document may be sent again
        if bill["file_hash"] == file_hash:
            return bill
        theirs = [(bill["clean"].get(key) or "").casefold() for key in keys]
        if type_of(bill) == doc_type and keys and all(mine) and mine == theirs:
            return bill
    return None


def run_checks(doc_type, raw, clean, file_hash, earlier_bills):
    """The right checks for the kind of document."""
    if doc_type == "invoice":
        return check_bill(raw, clean, file_hash, earlier_bills)
    return check_document(doc_type, raw, clean, file_hash, earlier_bills)


# ---------------------------------------------------------------- PART 5: SAVE

class LocalStore:
    """Keeps everything in the "data" folder on this computer. AwsStore below does the same jobs in AWS."""

    def __init__(self, folder):
        self.folder = folder
        self.uploads = folder / "uploads"
        self.uploads.mkdir(parents=True, exist_ok=True)

    # --- bills ("valid" or "review") ---
    def _path(self, table):
        return self.folder / f"{table}_bills.json"

    def _load(self, table):
        path = self._path(table)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def _write(self, table, bills):
        # Write a new file, then swap it in, so a crash can never leave half a file.
        path = self._path(table)
        new = path.with_suffix(".new")
        new.write_text(json.dumps(bills, indent=2, ensure_ascii=False), encoding="utf-8")
        for attempt in range(20):
            try:
                os.replace(new, path)
                return
            except PermissionError:  # OneDrive is reading the file; wait a moment
                if attempt == 19:
                    raise
                time.sleep(0.1)

    def save_bill(self, bill):
        table = "valid" if bill["status"] in ("VALID", "APPROVED") else "review"
        other = "review" if table == "valid" else "valid"
        bills = self._load(table)
        bills[bill["document_id"]] = bill
        self._write(table, bills)
        # An approved bill moves from one table to the other.
        others = self._load(other)
        if others.pop(bill["document_id"], None):
            self._write(other, others)

    def get_bill(self, document_id):
        return self._load("valid").get(document_id) or self._load("review").get(document_id)

    def all_bills(self):
        bills = {**self._load("review"), **self._load("valid")}
        return sorted(bills.values(), key=lambda bill: bill["uploaded_at"], reverse=True)

    # --- audit history: we can add and read, but there is no way to change or delete ---
    def add_history(self, document_id, action, detail):
        now = utc_now()
        event = {"document_id": document_id, "event_id": f"{now}#{uuid.uuid4().hex[:6]}",
                 "time": now, "action": action, "detail": detail}
        if current_user():
            event["user"] = current_user()  # who did it, when login is on
        with open(self.folder / "audit_history.jsonl", "a", encoding="utf-8") as file:
            file.write(json.dumps(event, ensure_ascii=False) + "\n")

    def history(self, document_id=None):
        path = self.folder / "audit_history.jsonl"
        if not path.exists():
            return []
        with open(path, encoding="utf-8") as file:
            events = [json.loads(line) for line in file]
        return [event for event in events if document_id in (None, event["document_id"])]

    # --- original PDF files ---
    def save_file(self, document_id, pdf_bytes):
        (self.uploads / f"{document_id}.pdf").write_bytes(pdf_bytes)

    def read_file(self, document_id):
        return (self.uploads / f"{document_id}.pdf").read_bytes()

    # --- the last accuracy result ---
    def save_accuracy(self, result):
        # Also add the result to a list, so the overview page can draw it over time.
        path = self.folder / "accuracy_history.jsonl"
        tests = [result] if path.exists() else [*self.accuracy_history(), result]
        with open(path, "a", encoding="utf-8") as file:
            for test in tests:
                file.write(json.dumps({key: value for key, value in test.items() if key != "rows"}) + "\n")
        (self.folder / "accuracy.json").write_text(json.dumps(result, indent=2), encoding="utf-8")

    def last_accuracy(self):
        path = self.folder / "accuracy.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def accuracy_history(self):
        """Every accuracy test so far, oldest first."""
        path = self.folder / "accuracy_history.jsonl"
        if path.exists():
            return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        last = self.last_accuracy()  # tested before this list existed
        return [last] if last else []

    def notify(self, message):
        app.logger.warning("ALERT: %s", message)  # shown in the terminal


class AwsStore:
    """The same jobs as LocalStore, but in AWS. Used on EC2 (STORE=aws). Boto3 is the Python library for AWS.
        original PDF files       -> S3 bucket, folder uploads/
        accuracy results         -> S3 bucket, folder accuracy/
        good and approved        -> DynamoDB table ValidDocuments   (key: document_id)
        to review, and rejected  -> DynamoDB table ReviewDocuments  (key: document_id)
        every step               -> DynamoDB table AuditHistory     (keys: document_id, event_id)
        alerts                   -> SNS topic doccheck-alerts, which emails you
    No password or access key is written here. On EC2, Boto3 uses the IAM role doccheck-ec2-role."""

    def __init__(self, region, bucket, topic_arn=None):
        import boto3  # only needed on AWS, so the laptop version works without it
        from boto3.dynamodb.conditions import Key
        from botocore.config import Config

        config = Config(region_name=region, retries={"mode": "adaptive", "max_attempts": 10})
        dynamodb = boto3.resource("dynamodb", config=config)
        self.tables = {"valid": dynamodb.Table(VALID_TABLE), "review": dynamodb.Table(REVIEW_TABLE)}
        self.history_table = dynamodb.Table(HISTORY_TABLE)
        self.key = Key
        self.s3 = boto3.client("s3", config=config)
        self.bucket = bucket
        self.sns = boto3.client("sns", config=config)
        if not topic_arn:  # work it out from the account number, so nobody has to type it in
            account = boto3.client("sts", config=config).get_caller_identity()["Account"]
            topic_arn = f"arn:aws:sns:{region}:{account}:{SNS_TOPIC_NAME}"
        self.topic_arn = topic_arn

    # --- DynamoDB does not accept Python floats, so numbers go in as Decimal and come back as int or float ---
    @staticmethod
    def _to_aws(value):
        return json.loads(json.dumps(value), parse_float=Decimal)

    @staticmethod
    def _from_aws(value):
        if isinstance(value, list):
            return [AwsStore._from_aws(item) for item in value]
        if isinstance(value, dict):
            return {key: AwsStore._from_aws(item) for key, item in value.items()}
        if isinstance(value, Decimal):
            return int(value) if value == value.to_integral_value() else float(value)
        return value

    def _every(self, ask, **arguments):
        """Scan and Query give at most 1 MB at a time, so keep asking until everything is read."""
        items = []
        while True:
            page = ask(**arguments)
            items += page["Items"]
            if "LastEvaluatedKey" not in page:
                return [self._from_aws(item) for item in items]
            arguments["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    # --- documents ("valid" or "review" table) ---
    def save_bill(self, bill):
        table = "valid" if bill["status"] in ("VALID", "APPROVED") else "review"
        other = "review" if table == "valid" else "valid"
        self.tables[table].put_item(Item=self._to_aws(bill))
        # An approved document moves from one table to the other.
        self.tables[other].delete_item(Key={"document_id": bill["document_id"]})

    def get_bill(self, document_id):
        for name in ("valid", "review"):
            item = self.tables[name].get_item(Key={"document_id": document_id}, ConsistentRead=True).get("Item")
            if item:
                return self._from_aws(item)
        return None

    def all_bills(self):
        bills = {}
        for name in ("review", "valid"):
            for bill in self._every(self.tables[name].scan, ConsistentRead=True):
                bills[bill["document_id"]] = bill
        return sorted(bills.values(), key=lambda bill: bill["uploaded_at"], reverse=True)

    # --- audit history: add and read only. The IAM role also forbids changing or deleting. ---
    def add_history(self, document_id, action, detail):
        now = utc_now()
        event = {"document_id": document_id, "event_id": f"{now}#{uuid.uuid4().hex[:6]}",
                 "time": now, "action": action, "detail": detail}
        if current_user():
            event["user"] = current_user()  # who did it, when login is on
        # Never write over a line that is already there: the history can only grow.
        self.history_table.put_item(Item=event, ConditionExpression="attribute_not_exists(event_id)")

    def history(self, document_id=None):
        if document_id:
            events = self._every(self.history_table.query, ConsistentRead=True,
                                 KeyConditionExpression=self.key("document_id").eq(document_id))
        else:
            events = self._every(self.history_table.scan, ConsistentRead=True)
        return sorted(events, key=lambda event: event["event_id"])  # event_id starts with the time

    # --- original PDF files ---
    def save_file(self, document_id, pdf_bytes):
        self.s3.put_object(Bucket=self.bucket, Key=f"uploads/{document_id}.pdf", Body=pdf_bytes,
                           ContentType="application/pdf")

    def read_file(self, document_id):
        return self.s3.get_object(Bucket=self.bucket, Key=f"uploads/{document_id}.pdf")["Body"].read()

    # --- accuracy results, kept as small JSON files in S3 ---
    def _read_json(self, key, empty):
        try:
            return json.loads(self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read())
        except self.s3.exceptions.NoSuchKey:
            return empty

    def _write_json(self, key, value):
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=json.dumps(value).encode("utf-8"),
                           ContentType="application/json")

    def save_accuracy(self, result):
        tests = self.accuracy_history() + [{key: value for key, value in result.items() if key != "rows"}]
        self._write_json("accuracy/history.json", tests)
        self._write_json("accuracy/last.json", result)

    def last_accuracy(self):
        return self._read_json("accuracy/last.json", None)

    def accuracy_history(self):
        """Every accuracy test so far, oldest first."""
        return self._read_json("accuracy/history.json", [])

    # --- email alert through SNS ---
    def notify(self, message):
        app.logger.warning("ALERT: %s", message)
        try:
            self.sns.publish(TopicArn=self.topic_arn, Subject="DocCheck: a document needs review",
                             Message=f"{message}\n\nOpen the Review desk on the DocCheck website to look at it.")
        except Exception as error:  # a problem with the email must never stop an upload
            app.logger.error("Could not send the email alert: %s", error)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


store = AwsStore(AWS_REGION, S3_BUCKET, SNS_TOPIC_ARN) if STORE == "aws" else LocalStore(DATA_FOLDER)
one_at_a_time = threading.Lock()  # so two uploads cannot overwrite each other's results


# ---------------------------------------------------------------- PART 6: PROCESS

def examine(pdf_bytes, earlier_bills, doc_type=None):
    """READ, REWRITE and CHECK one document. Nothing is saved here.
    doc_type is the kind of document. If it is not given, the program finds it out."""
    file_hash = hashlib.sha256(pdf_bytes).hexdigest()
    text = read_pdf_text(pdf_bytes)
    doc_type = doc_type or find_type(text)
    raw = find_fields(text, FINDERS[doc_type])
    clean = rewrite_fields(raw, DOC_TYPES[doc_type]["schema"])
    checks = run_checks(doc_type, raw, clean, file_hash, earlier_bills)
    failed = any(check["result"] == "fail" for check in checks)
    return {"doc_type": doc_type, "file_hash": file_hash, "raw": raw, "clean": clean, "checks": checks,
            "status": "NEEDS_REVIEW" if failed else "VALID"}


def problems_of(bill):
    return [check for check in bill["checks"] if check["result"] == "fail"]


def summary(bill):
    """What the lists show for any kind of document: number, who it is from, date and amount."""
    kind = DOC_TYPES[type_of(bill)]
    values = {role: bill["clean"].get(field) for role, field in kind["show"].items()}
    needed = {field for field, label, k, required in kind["schema"] if required}
    if type_of(bill) == "identity" and values["number"]:
        values["number"] = "X" * (len(values["number"]) - 4) + values["number"][-4:]  # hide most of an ID
    return {"type": type_of(bill), "has_amount": "amount" in values, "amount": None,
            "date_needed": kind["show"]["date"] in needed, **values}


def process_bill(file_name, pdf_bytes, doc_type=None):
    """Do everything for one uploaded bill, writing each step in the history."""
    now = utc_now()
    document_id = f"DOC-{now[:10].replace('-', '')}-{uuid.uuid4().hex[:8].upper()}"
    with one_at_a_time:
        store.save_file(document_id, pdf_bytes)
        store.add_history(document_id, "RECEIVED", f"{file_name}, {len(pdf_bytes):,} bytes")

        bill = {"document_id": document_id, "file_name": file_name, "uploaded_at": now,
                "decision": None, **examine(pdf_bytes, store.all_bills(), doc_type)}
        done = sum(value is not None for value in bill["clean"].values())
        kind = DOC_TYPES[bill["doc_type"]]
        store.add_history(document_id, "READ",
                          f"{kind['label']}: found {len(bill['raw'])} of {len(kind['schema'])} details")
        store.add_history(document_id, "REWRITTEN", f"{done} details put in the standard style")
        problems = problems_of(bill)
        store.add_history(document_id, "CHECKED",
                          "; ".join(check["problem"] for check in problems) or "No problems found")

        store.save_bill(bill)
        store.add_history(document_id, "SAVED", f"Saved as: {STATUS_LABELS[bill['status']]}")
    if problems:
        store.notify(f"{file_name} needs review: {problems[0]['problem']}")
    return bill


# ---------------------------------------------------------------- PART 7: ACCURACY

def measure_accuracy():
    """Check every sample bill and compare with answers.csv. Does not touch the saved bills."""
    with open(SAMPLE_FOLDER / "answers.csv", newline="", encoding="utf-8") as file:
        answers = list(csv.DictReader(file))
    earlier, rows, counts = [], [], Counter()
    for answer in answers:
        name = answer["file_name"]
        result = examine((SAMPLE_FOLDER / name).read_bytes(), earlier)
        earlier.append({"document_id": "sample", "file_name": name, **result})
        is_bad = answer["is_bad"] == "yes"
        flagged = result["status"] == "NEEDS_REVIEW"
        outcome = {(True, True): "TP", (False, True): "FP", (True, False): "FN", (False, False): "TN"}[is_bad, flagged]
        counts[outcome] += 1
        rows.append({"file_name": name, "outcome": outcome, "reason": answer["reason"],
                     "doc_type": result["doc_type"], "expected_type": answer.get("doc_type") or "invoice",
                     "found": "; ".join(check["problem"] for check in problems_of(result))})
    kinds = {}  # the same counts for each kind of document, and how often the kind was found right
    for row in rows:
        count = kinds.setdefault(row["expected_type"], {"TP": 0, "FP": 0, "FN": 0, "TN": 0, "type_right": 0})
        count[row["outcome"]] += 1
        count["type_right"] += row["doc_type"] == row["expected_type"]
    tp, fp, fn, tn = (counts[key] for key in ("TP", "FP", "FN", "TN"))
    return {"measured_at": utc_now(), "tp": tp, "fp": fp, "fn": fn, "tn": tn, "rows": rows, "kinds": kinds,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None}


# ---------------------------------------------------------------- PART 8: WEB PAGES

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB for one bill
app.config["TEMPLATES_AUTO_RELOAD"] = True


@app.before_request
def only_from_our_own_pages():
    """Stop other websites from sending forms to this one."""
    if request.method == "POST":
        sender = request.headers.get("Origin")
        if sender and urlsplit(sender).netloc != request.host:
            abort(403)


# --- Login. It is on when at least one user exists (on EC2). The laptop has none, so there it is off. ---
# Users are made on the server with:  python app.py add-user NAME   (the password is stored scrambled)
USERS_FILE = Path(os.environ.get("USERS_FILE", BASE / "users.json"))
OPEN_PAGES = {"login_page", "login_submit", "logout"}
failed_logins = {}  # internet address -> (wrong tries, time of the first one)


def load_users():
    try:
        return json.loads(USERS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def login_is_on():
    return bool(load_users())


def current_user():
    """The name of the person logged in, or None (no login, or not inside a web request)."""
    return session.get("user") if has_request_context() else None


def secret_key():
    """Signs the login cookie. Made once and kept in a file next to app.py (never on GitHub)."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    path = Path(os.environ.get("SECRET_KEY_FILE", BASE / ".secret_key"))
    if not path.exists():
        path.write_text(secrets.token_hex(32), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip()


app.secret_key = secret_key()
app.config.update(PERMANENT_SESSION_LIFETIME=timedelta(hours=12), SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_HTTPONLY=True)


def safe_next(target):
    """Go back to the page the person wanted, but only to a page of this website."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("dashboard")


@app.before_request
def ask_for_login():
    if request.endpoint in OPEN_PAGES or not login_is_on() or current_user() in load_users():
        return None
    if request.path.startswith("/api/"):
        return jsonify(error="Please log in again, then try once more."), 401
    wanted = request.full_path if request.query_string else request.path
    return redirect(url_for("login_page", next=wanted))


@app.get("/login")
def login_page():
    if not login_is_on():
        return redirect(url_for("dashboard"))
    return render_template("login.html", next=safe_next(request.args.get("next")), username="", message="")


@app.post("/login")
def login_submit():
    address = request.remote_addr or "?"
    tries, since = failed_logins.get(address, (0, 0.0))
    if time.time() - since > 300:  # wrong tries are forgotten after 5 minutes
        tries, since = 0, time.time()
    name = request.form.get("username", "").strip().lower()[:30]
    wanted = safe_next(request.form.get("next"))
    if tries >= 5:
        return render_template("login.html", next=wanted, username=name,
                               message="Too many wrong tries. Wait 5 minutes, then try again."), 429
    users = load_users()
    if name in users and check_password_hash(users[name], request.form.get("password", "")):
        failed_logins.pop(address, None)
        session.clear()
        session["user"] = name
        session.permanent = True
        return redirect(wanted)
    failed_logins[address] = (tries + 1, since)
    time.sleep(1)  # makes guessing many passwords slow
    return render_template("login.html", next=wanted, username=name, message="Wrong username or password."), 401


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login_page") if login_is_on() else url_for("dashboard"))


def manage_users(arguments):
    """python app.py add-user NAME  |  python app.py remove-user NAME  |  python app.py users"""
    import getpass
    users = load_users()
    command = arguments[0]
    name = arguments[1].strip().lower() if len(arguments) > 1 else ""
    if command == "users":
        print("\n".join(sorted(users)) or "No users yet, so the login page is off.")
        return
    if command not in ("add-user", "remove-user"):
        sys.exit("Use one of:  python app.py add-user NAME   python app.py remove-user NAME   python app.py users")
    if not re.fullmatch(r"[a-z0-9_.-]{3,30}", name):
        sys.exit(f"Give a name of 3 to 30 small letters or numbers, for example:  python app.py {command} vasantha")
    if command == "add-user":
        password = getpass.getpass(f"New password for {name} (at least 8 characters; nothing shows while you type): ")
        if len(password) < 8:
            sys.exit("That password is too short. Nothing was saved.")
        if getpass.getpass("Type the same password again: ") != password:
            sys.exit("The two passwords are not the same. Nothing was saved.")
        users[name] = generate_password_hash(password)
        done = f"{name} can log in now."
    else:
        if users.pop(name, None) is None:
            sys.exit(f"There is no user called {name}.")
        done = f"{name} was removed." + ("" if users else " No users are left, so the login page is off.")
    USERS_FILE.write_text(json.dumps(users, indent=2), encoding="utf-8")
    try:
        os.chmod(USERS_FILE, 0o600)  # only the owner of the file may read it
    except OSError:
        pass
    print(done)


@app.template_filter("when")
def show_time(value):
    return datetime.fromisoformat(value).astimezone(INDIA_TIME).strftime("%d %b %Y, %I:%M %p")


@app.template_filter("day")
def show_day(value):
    return date.fromisoformat(value).strftime("%d %b %Y") if value else "Not found"


@app.template_filter("rupees")
def show_rupees(value):
    return f"Rs. {Decimal(value):,.2f}" if value else "Not found"


@app.template_filter("percent")
def show_percent(value):
    return "n/a" if value is None else f"{value * 100:.1f}%"


@app.context_processor
def shared_values():
    return {"status_labels": STATUS_LABELS, "problems_of": problems_of, "summary": summary,
            "doc_types": DOC_TYPES, "type_of": type_of}


@app.get("/")
def dashboard():
    bills = store.all_bills()
    statuses = Counter(bill["status"] for bill in bills)
    # Count what went wrong ("Total missing"), not the name of the check ("Total is present").
    problems = Counter(mistake_name(type_of(bill), check["code"]) for bill in bills for check in problems_of(bill))
    return render_template(
        "dashboard.html", total=len(bills), recent=bills[:6], problems=problems.most_common(7),
        accuracy_points=accuracy_points(),
        types=Counter(type_of(bill) for bill in bills),
        good=statuses["VALID"] + statuses["APPROVED"], review=statuses["NEEDS_REVIEW"],
        rejected=statuses["REJECTED"], accuracy=store.last_accuracy())


@app.get("/upload")
def upload_page():
    return render_template("upload.html")


@app.post("/api/upload")
def upload_one():
    """The upload page sends bills here, one at a time."""
    file = request.files.get("bill")
    if not file or not file.filename:
        return jsonify(error="No file was sent"), 400
    pdf_bytes = file.read()
    if not pdf_bytes.startswith(b"%PDF"):
        return jsonify(error="This is not a PDF file"), 400
    doc_type = request.form.get("doc_type") or None  # empty: the program finds out the kind
    if doc_type and doc_type not in DOC_TYPES:
        return jsonify(error="Unknown kind of document"), 400
    bill = process_bill(file.filename, pdf_bytes, doc_type)
    return jsonify(status=bill["status"], label=STATUS_LABELS[bill["status"]],
                   kind=DOC_TYPES[bill["doc_type"]]["label"],
                   problems=[check["problem"] for check in problems_of(bill)],
                   link=url_for("bill_page", document_id=bill["document_id"]))


@app.get("/bills")
def bills_page():
    status, search = request.args.get("status", ""), request.args.get("search", "").strip()
    doc_type = request.args.get("type", "")
    everything = store.all_bills()
    bills = [bill for bill in everything if status in ("", bill["status"]) and doc_type in ("", type_of(bill))]
    if search:
        bills = [bill for bill in bills if search.casefold() in
                 " ".join(filter(None, [*bill["clean"].values(), bill["file_name"], bill["document_id"]])).casefold()]
    return render_template("bills.html", bills=bills, status=status, search=search, doc_type=doc_type,
                           any_bills=bool(everything))


@app.get("/bills/<document_id>")
def bill_page(document_id):
    bill = store.get_bill(document_id) or abort(404)
    return render_template("bill.html", bill=bill, schema=DOC_TYPES[type_of(bill)]["schema"],
                           events=store.history(document_id))


@app.get("/bills/<document_id>/file")
def bill_file(document_id):
    bill = store.get_bill(document_id) or abort(404)
    return send_file(io.BytesIO(store.read_file(document_id)), mimetype="application/pdf",
                     download_name=bill["file_name"])


@app.post("/bills/<document_id>/decision")
def decide(document_id):
    """A person approves or rejects a bill that was put aside."""
    choice, note = request.form.get("choice"), request.form.get("note", "").strip()[:500]
    if choice not in ("APPROVED", "REJECTED") or not note:
        abort(400, "Choose approve or reject, and write a reason.")
    with one_at_a_time:
        bill = store.get_bill(document_id) or abort(404)
        if bill["status"] != "NEEDS_REVIEW":
            abort(409, "This document already has a decision.")
        bill["status"] = choice
        bill["decision"] = {"note": note, "time": utc_now(), "by": current_user()}
        store.save_bill(bill)
        store.add_history(document_id, choice, note)
    return redirect(url_for("bill_page", document_id=document_id))


@app.get("/history")
def history_page():
    events = store.history()
    return render_template("history.html", events=events[::-1][:300], total=len(events),
                           names={bill["document_id"]: bill["file_name"] for bill in store.all_bills()})


@app.get("/rules")
def rules_page():
    doc_type = request.args.get("type", "invoice")
    kind = DOC_TYPES.get(doc_type) or abort(404)
    return render_template("rules.html", schema=kind["schema"], rules=kind["rules"], labels=kind["labels"],
                           doc_type=doc_type)


@app.get("/accuracy")
def accuracy_page():
    return render_template("accuracy.html", result=store.last_accuracy(),
                           has_samples=(SAMPLE_FOLDER / "answers.csv").exists())


@app.post("/accuracy")
def run_accuracy():
    if (SAMPLE_FOLDER / "answers.csv").exists():
        store.save_accuracy(measure_accuracy())
    return redirect(url_for("accuracy_page"))


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(409)
@app.errorhandler(413)
def show_error(error):
    message = {404: "This page or document does not exist.",
               413: "This file is too big. The limit is 10 MB."}.get(error.code, error.description)
    if request.path.startswith("/api/"):
        return jsonify(error=message), error.code
    return render_template("error.html", message=message), error.code


# ---------------------------------------------------------------- PART 9: EXTRA PAGES
# Four extra pages. They use the parts above and do not change how those work.
#   Review desk   fix a bad bill next to its picture, then check it again
#   Live track    watch one bill go through every step
#   Shop reports  which shops send good bills, and their usual mistake
#   Rule tuner    try another limit and see what happens to precision and recall

# --- Review desk ---

# Which details to look at when a rule fails.
RULE_FIELDS = {
    "MISSING_BILL_NO": ["bill_no"], "MISSING_SHOP": ["shop"], "MISSING_BILL_DATE": ["bill_date"],
    "MISSING_TOTAL": ["total"], "INVALID_BILL_NO": ["bill_no"], "TOTAL_NOT_POSITIVE": ["total"],
    "TOTAL_MISMATCH": ["subtotal", "tax", "total"], "DUE_BEFORE_BILL": ["bill_date", "due_date"],
    "FUTURE_DATE": ["bill_date"], "DUPLICATE_BILL": ["bill_no", "shop"], "UNUSUAL_AMOUNT": ["total"],
}
drawing = threading.Lock()  # the PDF drawing library can only do one picture at a time


def written_now(bill):
    """What the shop wrote, with any corrections made by a person put on top."""
    together = {**bill["raw"], **bill.get("corrected", {})}
    return {name: value for name, value in together.items() if value}


def text_in_box(bill, name):
    """What the review desk shows in the box for one detail."""
    return bill["clean"][name] or written_now(bill).get(name, "")


def rule_fields(doc_type, code):
    """The details that one check is about."""
    if doc_type == "invoice":
        return RULE_FIELDS.get(code, [])
    if code.startswith("MISSING_"):
        return [code.removeprefix("MISSING_").lower()]
    kind = DOC_TYPES[doc_type]
    return {"DATE_ORDER": ["issue_date", "valid_until"], "EXPIRED": ["valid_until"], "AGE": ["date_of_birth"],
            "ID_FORMAT": ["id_type", "id_number"], "ID_CHECK": ["id_number"],
            "FUTURE_DATE": kind["no_future"], "DUPLICATE": kind["same"]}.get(code, [])


def wrong_fields(bill):
    """The details a person should look at, because a rule about them failed."""
    wrong = {name for check in problems_of(bill) for name in rule_fields(type_of(bill), check["code"])}
    not_rewritten = {name for name in written_now(bill) if bill["clean"][name] is None}
    return wrong | not_rewritten


def count_pages(pdf_bytes):
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            return min(len(pdf.pages), MAX_PAGES)
    except Exception:  # a damaged PDF has no pages we can show
        return 0


def draw_page(pdf_bytes, page_number, wrong, finder):
    """A PNG picture of one page, with a red box around every line that has a wrong detail."""
    with drawing, pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        page = pdf.pages[page_number]
        picture = page.to_image(resolution=72 * 1100 / max(page.width, page.height))
        seen = set()
        for line in page.extract_text_lines():
            new = set(find_fields(line["text"], finder)) - seen
            seen |= new
            if new & wrong:
                box = (line["x0"] - 5, line["top"] - 4, line["x1"] + 5, line["bottom"] + 4)
                picture.draw_rect(box, fill=(220, 60, 61, 35), stroke=(220, 60, 61), stroke_width=2)
        output = io.BytesIO()
        picture.annotated.convert("RGB").save(output, format="PNG")
        output.seek(0)
        return output


def check_again(bill, typed, note):
    """Put a person's corrections in the bill and run every rule again. Returns what changed."""
    corrected, changes = dict(bill.get("corrected", {})), []
    schema = DOC_TYPES[type_of(bill)]["schema"]
    for name, label, kind, required in schema:
        before = text_in_box(bill, name)
        if name in typed and typed[name] != before:
            corrected[name] = typed[name]
            changes.append({"label": label, "before": before or "empty", "after": typed[name] or "empty",
                            "note": note, "time": utc_now()})
    if not changes:
        return []
    bill.setdefault("first_problems", [check["code"] for check in problems_of(bill)])
    bill["corrected"] = corrected
    bill["corrections"] = bill.get("corrections", []) + changes
    raw = written_now(bill)
    bill["clean"] = rewrite_fields(raw, schema)
    # Compare with bills that came before this one, and with later ones already accepted.
    others = [other for other in store.all_bills() if other["document_id"] != bill["document_id"]
              and (other["uploaded_at"] < bill["uploaded_at"] or other["status"] in ("VALID", "APPROVED"))]
    bill["checks"] = run_checks(type_of(bill), raw, bill["clean"], bill["file_hash"], others)
    bill["status"] = "NEEDS_REVIEW" if problems_of(bill) else "VALID"
    return changes


def bills_waiting():
    """Bills that need review, oldest first."""
    return [bill for bill in store.all_bills() if bill["status"] == "NEEDS_REVIEW"][::-1]


def show_desk(bill, message="", typed=None, note=""):
    waiting = [other for other in bills_waiting() if other["document_id"] != bill["document_id"]]
    later = [other for other in waiting if other["uploaded_at"] > bill["uploaded_at"]]
    schema = DOC_TYPES[type_of(bill)]["schema"]
    boxes = {name: text_in_box(bill, name) for name, label, kind, required in schema}
    return render_template(
        "desk_bill.html", bill=bill, schema=schema, boxes={**boxes, **(typed or {})}, note=note,
        wrong=wrong_fields(bill), message=message, waiting=len(waiting),
        next_bill=(later or waiting or [None])[0], pages=count_pages(store.read_file(bill["document_id"])))


@app.get("/desk")
def desk_page():
    return render_template("desk.html", bills=bills_waiting())


@app.get("/desk/<document_id>")
def desk_bill_page(document_id):
    bill = store.get_bill(document_id) or abort(404)
    message = ""
    if "checked" in request.args and bill["status"] == "NEEDS_REVIEW":
        message = "Your changes are saved and the document was checked again, but it still has a problem."
    return show_desk(bill, message)


@app.get("/desk/<document_id>/page/<int:page_number>")
def desk_picture(document_id, page_number):
    bill = store.get_bill(document_id) or abort(404)
    pdf_bytes = store.read_file(document_id)
    if page_number >= count_pages(pdf_bytes):
        abort(404)
    picture = draw_page(pdf_bytes, page_number, wrong_fields(bill), FINDERS[type_of(bill)])
    return send_file(picture, mimetype="image/png")


@app.post("/desk/<document_id>")
def desk_check_again(document_id):
    note = request.form.get("note", "").strip()[:500]
    typed = {name: request.form[name].strip()[:200] for name in ALL_FIELDS if name in request.form}
    with one_at_a_time:
        bill = store.get_bill(document_id) or abort(404)
        if bill["status"] != "NEEDS_REVIEW":
            abort(409, "This document does not need review any more.")
        if not note:
            return show_desk(bill, "Write how you know the correct value.", typed), 400
        changes = check_again(bill, typed, note)
        if not changes:
            return show_desk(bill, "Nothing was changed. Correct a detail first, then check again.", typed, note), 400
        store.save_bill(bill)
        for change in changes:
            store.add_history(document_id, "CORRECTED",
                              f"{change['label']}: {change['before']} changed to {change['after']}. Reason: {note}")
        store.add_history(document_id, "CHECKED",
                          "; ".join(check["problem"] for check in problems_of(bill)) or "No problems found")
        store.add_history(document_id, "SAVED", f"Saved as: {STATUS_LABELS[bill['status']]}")
    return redirect(url_for("desk_bill_page", document_id=document_id, checked=1))


# --- Live track ---

def practice_samples():
    """Sample bills for the live track. Repeated bills are left out: alone, they look fine."""
    path = SAMPLE_FOLDER / "answers.csv"
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as file:
        return [row for row in csv.DictReader(file) if not row["reason"].startswith("Same ")]


@app.get("/live")
def live_page():
    return render_template("live.html", samples=practice_samples())


@app.post("/api/live")
def live_one():
    """Process one bill and send back what happened in every step."""
    sample, file = request.form.get("sample"), request.files.get("bill")
    if sample:  # practice: nothing is saved
        if sample not in [row["file_name"] for row in practice_samples()]:
            return jsonify(error="This sample document does not exist"), 400
        pdf_bytes = (SAMPLE_FOLDER / sample).read_bytes()
        start = time.perf_counter()
        bill, link = {"file_name": sample, **examine(pdf_bytes, [])}, None
    else:       # a real upload, the same as on the upload page
        if not file or not file.filename:
            return jsonify(error="Choose a document first"), 400
        pdf_bytes = file.read()
        if not pdf_bytes.startswith(b"%PDF"):
            return jsonify(error="This is not a PDF file"), 400
        start = time.perf_counter()
        bill = process_bill(file.filename, pdf_bytes)
        page = "desk_bill_page" if bill["status"] == "NEEDS_REVIEW" else "bill_page"
        link = url_for(page, document_id=bill["document_id"])
    return jsonify(
        file_name=bill["file_name"], status=bill["status"], link=link,
        kind=DOC_TYPES[bill["doc_type"]]["label"],
        seconds=round(time.perf_counter() - start, 2), checks=bill["checks"],
        details=[{"label": label, "before": bill["raw"].get(name), "after": bill["clean"][name]}
                 for name, label, kind, required in DOC_TYPES[bill["doc_type"]]["schema"]])


# --- Shop reports ---

# The rules say what is right. These say what went wrong.
MISTAKES = {
    "READABLE": "PDF cannot be read", "MISSING_BILL_NO": "Invoice number missing", "MISSING_SHOP": "Shop name missing",
    "MISSING_BILL_DATE": "Invoice date missing", "MISSING_TOTAL": "Total missing",
    "INVALID_BILL_NO": "Invoice number written wrongly", "INVALID_DATE": "Date is not real",
    "INVALID_AMOUNT": "Amount is not a number", "TOTAL_NOT_POSITIVE": "Total is zero or less",
    "TOTAL_MISMATCH": "Total does not add up", "DUE_BEFORE_BILL": "Due date before invoice date",
    "FUTURE_DATE": "Date is in the future", "DUPLICATE_BILL": "Same invoice sent again",
    "UNUSUAL_AMOUNT": "Unusually high total",
}


def shop_reports(doc_type="invoice"):
    """One report for each shop (for other kinds: each issuer, and so on), most trouble first."""
    shops = {}
    for bill in store.all_bills():
        if type_of(bill) != doc_type:
            continue
        name = summary(bill)["party"]
        report = shops.setdefault((name or "").casefold(),
                                  {"shop": name, "bills": 0, "good": 0, "amount": Decimal(0), "mistakes": Counter()})
        report["bills"] += 1
        # A bill that a person had to correct was still sent wrong by the shop.
        if bill["status"] in ("VALID", "APPROVED") and not bill.get("corrections"):
            report["good"] += 1
        else:
            report["mistakes"].update(bill.get("first_problems") or [check["code"] for check in problems_of(bill)])
        if bill["status"] in ("VALID", "APPROVED"):
            report["amount"] += Decimal(bill["clean"].get("total") or 0)
    for report in shops.values():
        report["share"] = report["good"] / report["bills"]
        top = report["mistakes"].most_common(1)
        report["usual"] = (mistake_name(doc_type, top[0][0]), top[0][1]) if top else None
    return sorted(shops.values(), key=lambda report: (report["share"], -report["bills"]))


def mistake_name(doc_type, code):
    """What went wrong, in a few words."""
    if doc_type == "invoice":
        return MISTAKES[code]
    if code.startswith("MISSING_"):
        labels = {field: label for field, label, k, required in DOC_TYPES[doc_type]["schema"]}
        return f"{labels[code.removeprefix('MISSING_').lower()]} missing"
    return CHECK_MISTAKES.get(code, code)


@app.get("/shops")
def shops_page():
    doc_type = request.args.get("type", "invoice")
    if doc_type not in DOC_TYPES:
        abort(404)
    counts = Counter(type_of(bill) for bill in store.all_bills())
    return render_template("shops.html", reports=shop_reports(doc_type), doc_type=doc_type, counts=counts)


# --- Rule tuner ---

tuner_memory = {}  # reading 50 PDFs takes a few seconds, so remember the answer


def tuner_rows():
    """For every sample bill: is it bad, its total, and did any OTHER rule catch it?"""
    path = SAMPLE_FOLDER / "answers.csv"
    key = (path.stat().st_mtime, datetime.now(INDIA_TIME).date())
    if key not in tuner_memory:
        with open(path, newline="", encoding="utf-8") as file:
            answers = list(csv.DictReader(file))
        earlier, rows = [], []
        for answer in answers:
            name = answer["file_name"]
            result = examine((SAMPLE_FOLDER / name).read_bytes(), earlier)
            earlier.append({"document_id": "sample", "file_name": name, **result})
            total = result["clean"].get("total")  # only invoices have a total
            rows.append({"file_name": name, "bad": answer["is_bad"] == "yes", "reason": answer["reason"],
                         "total": float(total) if total else None,
                         "caught": any(check["code"] != "UNUSUAL_AMOUNT" for check in problems_of(result))})
        tuner_memory.clear()
        tuner_memory[key] = rows
    return tuner_memory[key]


@app.get("/tuner")
def tuner_page():
    return render_template("tuner.html", limit=int(UNUSUAL_TOTAL),
                           has_samples=(SAMPLE_FOLDER / "answers.csv").exists())


@app.get("/api/tuner")
def tuner_data():
    if not (SAMPLE_FOLDER / "answers.csv").exists():
        return jsonify(error="No sample documents found"), 404
    return jsonify(rows=tuner_rows())


# --- Accuracy over time (the chart on the overview page) ---

def accuracy_points():
    """One point for each accuracy test. Accuracy = right decisions / all decisions."""
    points = []
    for test in store.accuracy_history():
        right, total = test["tp"] + test["tn"], test["tp"] + test["tn"] + test["fp"] + test["fn"]
        if total:
            when = datetime.fromisoformat(test["measured_at"]).astimezone(INDIA_TIME)
            points.append({"day": when.date().isoformat(), "when": show_time(test["measured_at"]),
                           "right": right, "total": total, "accuracy": right / total * 100,
                           "precision": show_percent(test["precision"]), "recall": show_percent(test["recall"])})
    return points


if __name__ == "__main__":
    if len(sys.argv) > 1:  # for example:  python app.py add-user vasantha
        manage_users(sys.argv[1:])
        sys.exit()
    # 127.0.0.1 means only this computer can open the website. On EC2 we use HOST=0.0.0.0.
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "5000")), use_reloader=True)
