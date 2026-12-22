# Creates 50 practice bills, plus certificates, identity documents and application forms (PDF)
# in "sample_bills", and answers.csv.
# answers.csv is OUR answer for each document: what kind is it, is it really bad, and why?
# The Accuracy page compares the program's decisions with these answers.
#
# Run it with:  python make_samples.py

import csv
import random
from datetime import date, timedelta
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A5
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle

FOLDER = Path(__file__).parent / "sample_bills"
random.seed(42)  # the same 50 bills every time

SHOPS = ["Ravi Stores", "Sri Lakshmi Traders", "Anand Electricals", "City Book House",
         "Green Valley Foods", "Metro Office Supplies", "Kaveri Textiles", "Star Hardware"]
ITEMS = [("Notebook", 45), ("Printer paper", 320), ("LED bulb", 110), ("Rice bag", 1250),
         ("Desk lamp", 890), ("Cotton cloth", 240), ("Paint tin", 675), ("Pen box", 150)]


def money(value, style):
    """The same amount, written the different ways shops write it."""
    return [f"Rs. {value:,.2f}", f"{value:.2f}", f"INR {value:,.2f}", f"Rs {value:,.0f}/-"][style]


def day(value, style):
    return [f"{value.day} {value:%B %Y}", f"{value:%d/%m/%Y}", f"{value:%d-%b-%Y}", f"{value:%Y-%m-%d}"][style]


def good_bill(number):
    """Make one correct bill. Bad bills start as a good one, then get damaged."""
    lines = []
    for name, price in random.sample(ITEMS, 3):
        # Quantities in tens keep every amount a whole number of rupees.
        quantity = random.choice([10, 20, 30])
        lines.append((name, quantity, price, quantity * price))
    subtotal = sum(line[3] for line in lines)
    tax = round(subtotal * 0.18)
    bill_date = date(2026, 1, 5) + timedelta(days=number * 6)
    money_style, day_style = random.randrange(4), random.randrange(4)
    return {
        "layout": number % 3,
        "items": lines,
        "bill_no": f"INV-2026-{number:04d}",
        "shop": random.choice(SHOPS),
        "bill_date": day(bill_date, day_style),
        "due_date": day(bill_date + timedelta(days=30), day_style),
        "subtotal": money(subtotal, money_style),
        "tax": money(tax, money_style),
        "total": money(subtotal + tax, money_style),
    }


def big_order(bill, quantity):
    """Turn a bill into a genuine large order that still adds up correctly."""
    subtotal = quantity * 1250
    tax = round(subtotal * 0.18)
    bill.update(items=[("Rice bag", quantity, 1250, subtotal)], subtotal=money(subtotal, 0),
                tax=money(tax, 0), total=money(subtotal + tax, 0))


def draw(path, bill):
    """Draw the bill as a PDF in one of three different layouts."""
    pdf = canvas.Canvas(str(path), pagesize=A5, invariant=1)
    width, height = A5
    y = height - 50
    pdf.setFont("Helvetica-Bold", 18)
    pdf.drawString(40, y, ["INVOICE", "TAX INVOICE", "CASH BILL"][bill["layout"]])
    y -= 34
    pdf.setFont("Helvetica", 10.5)

    def write(x, text):
        pdf.drawString(x, y, text)

    if bill["layout"] == 0:  # one detail per line, with a colon
        for label, key in [("Invoice No", "bill_no"), ("Vendor", "shop"),
                           ("Invoice Date", "bill_date"), ("Due Date", "due_date")]:
            write(40, f"{label}: {bill[key]}")
            y -= 18
        labels = ("Subtotal:", "Tax (18%):", "Total:")
    elif bill["layout"] == 1:  # a table, with no colons
        rows = [["Invoice Number", bill["bill_no"]], ["Supplier", bill["shop"]],
                ["Date of Issue", bill["bill_date"]], ["Payment Due", bill["due_date"]]]
        table = Table(rows, colWidths=[110, 220], rowHeights=20)
        table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                                   ("BACKGROUND", (0, 0), (0, -1), colors.whitesmoke)]))
        table.wrapOn(pdf, width, height)
        table.drawOn(pdf, 40, y - 66)
        y -= 90
        labels = ("Sub Total", "GST (18%)", "Grand Total")
    else:  # two details side by side
        write(40, f"Bill No: {bill['bill_no']}")
        write(230, f"Date: {bill['bill_date']}")
        y -= 18
        write(40, f"Shop: {bill['shop']}")
        write(230, f"Pay By: {bill['due_date']}")
        y -= 18
        labels = ("Amount before tax:", "GST:", "Amount payable:")

    y -= 14
    pdf.setFont("Helvetica-Bold", 10)
    for x, text in [(40, "Item"), (190, "Qty"), (240, "Rate"), (310, "Amount")]:
        write(x, text)
    pdf.line(40, y - 5, width - 40, y - 5)
    pdf.setFont("Helvetica", 10)
    for name, quantity, price, amount in bill["items"]:
        y -= 18
        write(40, name)
        write(190, str(quantity))
        write(240, str(price))
        write(310, str(amount))
    y -= 32
    for label, key in zip(labels, ("subtotal", "tax", "total")):
        if label.startswith(("Total", "Grand", "Amount payable")):
            pdf.setFont("Helvetica-Bold", 11)
        write(190, label)
        write(310, bill[key])
        y -= 18
    pdf.save()


# ---------------------------------------------------------------- Other kinds of documents
# Made the same way as the bills: good ones first, then some are damaged on purpose.
# All names and numbers are made up. The ID samples say clearly that they are not real.

PEOPLE = ["Ananya Rao", "Karthik Reddy", "Priya Sharma", "Rahul Verma", "Sneha Iyer", "Vikram Naidu",
          "Divya Menon", "Arjun Patel", "Lakshmi Devi", "Mohammed Irfan", "Neha Gupta", "Suresh Babu"]
COURSES = ["Python Programming", "Cloud Computing Basics", "Data Analysis with Excel", "Web Design",
           "First Aid Training", "Spoken English"]
INSTITUTES = ["Vidya Institute of Technology", "Sunrise Skill Centre", "Deccan Training Academy"]
POSTS = ["Junior Developer", "Data Entry Operator", "B.Tech Admission", "Library Assistant", "Summer Internship"]
ID_KINDS = ["AADHAAR CARD", "PAN CARD", "PASSPORT", "VOTER ID CARD", "DRIVING LICENCE"]
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
# Tables for the Verhoeff check digit, which Aadhaar numbers use.
VERHOEFF_D = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
              [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
              [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
              [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
VERHOEFF_P = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
              [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
              [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]
VERHOEFF_INVERSE = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def make_id(kind, rng):
    """A made-up number in the right form for each kind of ID."""
    def letters(count):
        return "".join(rng.choice(LETTERS) for _ in range(count))

    def digits(count):
        return "".join(str(rng.randrange(10)) for _ in range(count))

    if kind == "AADHAAR CARD":  # 11 digits, then the check digit
        number = str(rng.randint(2, 9)) + digits(10)
        check = 0
        for position, digit in enumerate(reversed(number)):
            check = VERHOEFF_D[check][VERHOEFF_P[(position + 1) % 8][int(digit)]]
        number += str(VERHOEFF_INVERSE[check])
        return f"{number[:4]} {number[4:8]} {number[8:]}"
    if kind == "PAN CARD":
        return letters(3) + "P" + letters(1) + digits(4) + letters(1)
    if kind == "PASSPORT":
        return letters(1) + digits(7)
    if kind == "VOTER ID CARD":
        return letters(3) + digits(7)
    return f"TS09 {rng.randint(2005, 2020)} {digits(7)}"


def draw_document(path, document):
    """One page: a title, then each detail as 'Label: value' (layout 0) or in a table (layout 1).
    A detail with an empty value is left out, like a form where it was not filled in."""
    pdf = canvas.Canvas(str(path), pagesize=A5, invariant=1)
    width, height = A5
    if document.get("note"):
        pdf.setFont("Helvetica-Oblique", 8)
        pdf.drawString(40, height - 30, document["note"])
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(40, height - 55, document["title"])
    rows = [[label, value] for label, value in document["details"].items() if value]
    if document["layout"] == 0:
        pdf.setFont("Helvetica", 10.5)
        for number, (label, value) in enumerate(rows):
            pdf.drawString(40, height - 95 - number * 20, f"{label}: {value}")
    else:
        table = Table(rows, colWidths=[120, 220], rowHeights=22)
        table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                                   ("BACKGROUND", (0, 0), (0, -1), colors.whitesmoke)]))
        table.wrapOn(pdf, width, height)
        table.drawOn(pdf, 40, height - 85 - 22 * len(rows))
    pdf.save()


def copy_of(document, layout):
    """The same document again, drawn in the other layout so the file is different."""
    return {**document, "details": dict(document["details"]), "layout": layout}


def certificates(rng):
    docs, reasons = {}, {}
    for n in range(1, 13):
        issued = date(2025, 6, 1) + timedelta(days=n * 23)
        style = rng.randrange(4)
        docs[n] = {"title": rng.choice(["CERTIFICATE OF COMPLETION", "CERTIFICATE OF ACHIEVEMENT", "TRAINING CERTIFICATE"]),
                   "layout": n % 2, "details": {
                       "Certificate No": f"CERT-2026-{100 + n}",
                       "Awarded to": PEOPLE[n - 1],
                       "Course": rng.choice(COURSES),
                       "Issued by": rng.choice(INSTITUTES),
                       "Date of Issue": day(issued, style),
                       "Valid until": day(issued.replace(year=issued.year + 3), style) if n % 3 else ""}}

    def damage(n, reason, changes):
        docs[n]["details"].update(changes)
        reasons[n] = reason

    damage(3, "Holder name is missing", {"Awarded to": ""})
    damage(5, "Valid until is before the issue date", {"Valid until": "01/01/2024"})
    damage(7, "Issue date is in the future", {"Date of Issue": "10 March 2031", "Valid until": ""})
    damage(8, "Certificate has expired", {"Date of Issue": "15/01/2023", "Valid until": "15/01/2025"})
    damage(10, "30 February does not exist", {"Date of Issue": "30 February 2026"})
    damage(11, "Certificate number is written wrongly", {"Certificate No": "CERT#2026#111"})
    docs[9] = copy_of(docs[2], 1 - docs[2]["layout"])
    reasons[9] = "Same certificate as cert_02.pdf"
    return "cert", "certificate", docs, reasons


def identity_documents(rng):
    docs, reasons = {}, {}
    for n in range(1, 13):
        kind = ID_KINDS[(n - 1) % len(ID_KINDS)]
        born = date(1975, 1, 1) + timedelta(days=rng.randrange(9000))
        style = rng.randrange(4)
        details = {"ID Type": kind.title(), "ID Number": make_id(kind, rng), "Full Name": PEOPLE[-n],
                   "Date of Birth": day(born, style), "Issued by": "Demo ID Office, Hyderabad"}
        if kind in ("PASSPORT", "DRIVING LICENCE"):
            issued = date(2021, 1, 1) + timedelta(days=rng.randrange(900))
            details["Date of Issue"] = day(issued, style)
            details["Valid until"] = day(issued.replace(year=issued.year + 10), style)
        docs[n] = {"title": kind, "layout": n % 2, "details": details,
                   "note": "SAMPLE FOR TESTING - NOT A REAL ID"}

    def damage(n, reason, changes):
        docs[n]["details"].update(changes)
        reasons[n] = reason

    wrong = docs[6]["details"]["ID Number"]
    damage(6, "Aadhaar number is mistyped (wrong check digit)", {"ID Number": wrong[:-1] + str((int(wrong[-1]) + 1) % 10)})
    damage(7, "PAN number has the wrong form", {"ID Number": "ABCD1234F"})
    damage(4, "Date of birth is in the future", {"Date of Birth": "05/08/2030"})
    damage(8, "Passport has expired", {"Date of Issue": "10/02/2012", "Valid until": "09/02/2022"})
    damage(9, "Name is missing", {"Full Name": ""})
    damage(12, "Age over 120 is not believable", {"Date of Birth": "01/01/1890"})
    docs[11] = copy_of(docs[1], 1 - docs[1]["layout"])
    reasons[11] = "Same ID as id_01.pdf"
    return "id", "identity", docs, reasons


def application_forms(rng):
    docs, reasons = {}, {}
    for n in range(1, 13):
        person = PEOPLE[(n + 3) % len(PEOPLE)]
        first, last = person.lower().split()[0], person.lower().split()[-1]
        mobile = str(rng.randint(6, 9)) + "".join(str(rng.randrange(10)) for _ in range(9))
        applied = date(2026, 9, 1) + timedelta(days=n * 5)
        born = date(1995, 1, 1) + timedelta(days=rng.randrange(3000))
        style = rng.randrange(4)
        docs[n] = {"title": rng.choice(["APPLICATION FORM", "JOB APPLICATION FORM", "ADMISSION APPLICATION"]),
                   "layout": n % 2, "details": {
                       "Application No": f"APP-2026-{n:03d}",
                       "Applicant Name": person,
                       "Applied for": rng.choice(POSTS),
                       "Email": f"{first}.{last}@example.com",
                       "Mobile Number": [f"{mobile[:5]} {mobile[5:]}", f"+91 {mobile}", f"0{mobile}", mobile][n % 4],
                       "Date of Application": day(applied, style),
                       "Date of Birth": day(born, style)}}

    def damage(n, reason, changes):
        docs[n]["details"].update(changes)
        reasons[n] = reason

    damage(3, "Email address is incomplete", {"Email": docs[3]["details"]["Email"].replace("example.com", "gmail")})
    damage(5, "Mobile number has only 9 digits", {"Mobile Number": "98480 2233"})
    damage(7, "Applicant name is missing", {"Applicant Name": ""})
    damage(8, "Date of application is in the future", {"Date of Application": "20 March 2031"})
    damage(10, "Applicant is younger than 18", {"Date of Birth": "14/06/2012"})
    docs[9]["details"]["Email"] = docs[9]["details"]["Email"].upper()  # still right: only the style differs
    docs[11] = copy_of(docs[4], 1 - docs[4]["layout"])
    reasons[11] = "Same application as form_04.pdf"
    return "form", "application", docs, reasons


def unsupported(rng):
    """Two documents of a kind the program does not know. They must go to a person."""
    docs = {1: {"title": "LEAVE LETTER", "layout": 0,
                "details": {"Ref No": "HR/2026/114", "From": "Ravi Kumar", "Date": "02/11/2026"}},
            2: {"title": "MEETING NOTICE", "layout": 1,
                "details": {"Ref No": "ADM-77", "From": "Office of the Principal", "Date": "18 November 2026"}}}
    return "other", "other", docs, {1: "Not a supported kind of document", 2: "Not a supported kind of document"}


def make_other_kinds(writer):
    """Draw every other kind of document and add our answers. Returns how many, and how many are bad."""
    rng = random.Random(7)  # its own random numbers, so the 50 bills stay exactly the same
    made = bad = 0
    for make in (certificates, identity_documents, application_forms, unsupported):
        prefix, doc_type, docs, reasons = make(rng)
        for number, document in docs.items():
            name = f"{prefix}_{number:02d}.pdf"
            draw_document(FOLDER / name, document)
            writer.writerow([name, "yes" if number in reasons else "no", reasons.get(number, ""), doc_type])
        made, bad = made + len(docs), bad + len(reasons)
    return made, bad


def main():
    FOLDER.mkdir(exist_ok=True)
    bills = {number: good_bill(number) for number in range(1, 51)}
    reasons = {}

    def damage(number, reason, **changes):
        bills[number].update(changes)
        reasons[number] = reason

    # Something is missing
    damage(4, "Invoice number is missing", bill_no="")
    damage(17, "Invoice number is missing", bill_no="")
    damage(6, "Shop name is missing", shop="")
    damage(23, "Shop name is missing", shop="")
    damage(9, "Date is missing", bill_date="")
    damage(28, "Date is missing", bill_date="")
    damage(11, "Total is missing", total="")
    damage(33, "Total is missing", total="")
    # Something is written wrongly
    damage(13, "45 March does not exist", bill_date="45 March 2026")
    damage(30, "31 February does not exist", bill_date="31/02/2026")
    damage(20, "Total is not a number", total="Rs. 12O5.OO")
    # Details that disagree with each other
    damage(15, "Total does not add up", total="Rs. 500.00")
    damage(26, "Total does not add up", total="Rs. 99,000.00")
    damage(38, "Total does not add up", total="Rs. 7,777.00")
    damage(19, "Due date is before the invoice date", due_date="01/01/2026")
    damage(41, "Due date is before the invoice date", due_date="02/01/2026")
    damage(35, "Date is in the future", bill_date="15 August 2031", due_date="15 September 2031")
    damage(43, "Total is zero", subtotal="Rs. 0.00", tax="Rs. 0.00", total="Rs. 0.00")
    # The same bill sent twice
    for copy, original in [(24, 2), (45, 21)]:
        bills[copy] = dict(bills[original])
        reasons[copy] = f"Same invoice as bill_{original:02d}.pdf"
    # An order far too big to be real
    big_order(bills[37], 9000)
    reasons[37] = "Quantity typed wrongly, amount is far too high"
    # Hard cases: simple rules are expected to struggle with these.
    for copy, original in [(47, 5), (49, 8)]:  # sent twice, but the number is typed differently
        bills[copy] = dict(bills[original], bill_no=bills[original]["bill_no"].replace("-", ""))
        reasons[copy] = f"Same invoice as bill_{original:02d}.pdf, number typed differently"
    big_order(bills[31], 90)   # real large orders: nothing is wrong with them
    big_order(bills[46], 120)

    with open(FOLDER / "answers.csv", "w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["file_name", "is_bad", "reason", "doc_type"])
        for number, bill in bills.items():
            name = f"bill_{number:02d}.pdf"
            draw(FOLDER / name, bill)
            writer.writerow([name, "yes" if number in reasons else "no", reasons.get(number, ""), "invoice"])
        others, others_bad = make_other_kinds(writer)

    print(f"Made {len(bills)} bills in sample_bills: "
          f"{len(bills) - len(reasons)} good and {len(reasons)} bad.")
    print(f"Made {others} other documents: {others - others_bad} good and {others_bad} bad.")


if __name__ == "__main__":
    main()
