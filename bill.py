# Asks for the details of one bill, then says if it is good or has a problem.

from datetime import datetime

print()
print("Type the bill details. If something is blank on the bill, just press Enter.")
print()

# READ the bill
bill_no = input("Bill No: ").strip()
shop = input("Shop: ").strip()
date_text = input("Date (like 12 April 2026): ").strip()
total_text = input("Total: ").strip()

problems = []

# CHECK the bill number and the shop
if bill_no == "":
    problems.append("Bill number is missing")
if shop == "":
    problems.append("Shop name is missing")

# CHECK the date, and REWRITE it in one standard style
date = ""
if date_text == "":
    problems.append("Date is missing")
else:
    try:
        date = datetime.strptime(date_text, "%d %B %Y").strftime("%Y-%m-%d")
    except ValueError:
        problems.append("Date is not correct: " + date_text)

# CHECK the total, and REWRITE it as a plain number
total = ""
if total_text == "":
    problems.append("Total is missing")
else:
    try:
        plain = total_text.lower().replace("rs.", "").replace("rs", "")
        total = float(plain.replace("/-", "").replace(",", ""))
        if not 0 < total < float("inf"):
            problems.append("Total must be more than zero")
    except ValueError:
        problems.append("Total is not a number: " + total_text)

# DECIDE
print()
if problems:
    print("PUT ASIDE. This bill has a problem:")
    for problem in problems:
        print("  -", problem)
else:
    print("GOOD BILL. Here it is, rewritten neatly:")
    print("  Bill No:", bill_no)
    print("  Shop:   ", shop)
    print("  Date:   ", date)
    print("  Total:  ", total)
print()
