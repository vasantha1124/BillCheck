# STEP 1: the whole project idea in one small file.
# Read a messy invoice -> clean it -> check it -> decide what to do with it.

from datetime import datetime

# This is the messy text, as if we had read it from a document.
invoice_text = """
Invoice No: inv-0042
Vendor: Sri Lakshmi Traders
Date: 5 March 2026
Total: Rs. 1,200/-
"""

# 1. EXTRACT: split each line at the ":" into a name and a value.
fields = {}
for line in invoice_text.splitlines():
    if ":" in line:
        name, value = line.split(":", 1)
        fields[name.strip()] = value.strip()

print("1. EXTRACTED: ", fields)

# 2. NORMALIZE: put every value into one standard format.
clean = {}
clean["invoice_id"] = fields.get("Invoice No", "").upper()
clean["vendor"] = fields.get("Vendor", "")

try:
    date = datetime.strptime(fields.get("Date", ""), "%d %B %Y")
    clean["invoice_date"] = date.strftime("%Y-%m-%d")
except ValueError:
    clean["invoice_date"] = ""  # missing, or not a real date

try:
    amount = fields.get("Total", "").replace("Rs.", "").replace("/-", "").replace(",", "")
    clean["total"] = float(amount)
except ValueError:
    clean["total"] = None  # missing, or not a number

print("2. NORMALIZED:", clean)

# 3. VALIDATE: write down every problem we find.
problems = []
if clean["invoice_id"] == "":
    problems.append("MISSING_INVOICE_ID")
if clean["vendor"] == "":
    problems.append("MISSING_VENDOR")
if clean["invoice_date"] == "":
    problems.append("BAD_OR_MISSING_DATE")
if clean["total"] is None:
    problems.append("BAD_OR_MISSING_TOTAL")
elif clean["total"] <= 0:
    problems.append("TOTAL_MUST_BE_POSITIVE")

# 4. DECIDE: save it, or send it to a person.
if problems:
    print("3. RESULT:     NEEDS REVIEW", problems)
else:
    print("3. RESULT:     VALID")
