# BillCheck: final plan

A website that reads PDF bills, rewrites them in one style, checks them, saves the good ones,
and puts the bad ones aside for a person. Every step is written in a history.

## Day 1: on the laptop (built)

| Part | Where to see it |
|---|---|
| Read the PDF with pdfplumber (free, open source) | app.py, Part 2 |
| Rewrite dates, amounts and names in one style | app.py, Part 3 |
| Check the bill with 14 rules | app.py, Part 4, and the Rules page |
| Save good bills, bills to review, and history | app.py, Part 5, and the `data` folder |
| Approve or reject a bill that was put aside | open any bill that needs review |
| Measure precision and recall on 50 sample bills | Accuracy page |

To start it: `python app.py`, then open http://127.0.0.1:5000. To stop it: Ctrl + C.

## Day 2: on AWS

1. Account safety: Mumbai region, zero spend budget, MFA.
2. DynamoDB: create the three tables below.
3. S3: create a private bucket for the original PDFs.
4. SNS: create a topic and confirm your email, to get an alert when a bill needs review.
5. IAM: create a role for EC2 that can use only these tables, bucket and topic,
   and cannot change or delete the audit history.
6. app.py: add the Boto3 code (only Part 5 changes).
7. EC2: run the website there, open only to your own IP address.
8. Test, take screenshots, then stop EC2.

### DynamoDB tables

| Table name | Partition key | Sort key | Holds |
|---|---|---|---|
| ValidDocuments | document_id (String) | none | Good and approved documents |
| ReviewDocuments | document_id (String) | none | Documents to review, and rejected documents |
| AuditHistory | document_id (String) | event_id (String) | Every step, add only |

## The six objectives

| Objective | Covered by |
|---|---|
| 1. Document and metadata schemas | SCHEMA in app.py, Rules page, document ID, upload time, status |
| 2. Validation | Mandatory, format and business rules |
| 3. Normalization | Part 3, and the "Rewritten" column on each bill |
| 4. Flagging for manual review | Needs review status, with reasons and approve or reject |
| 5. Records and unchangeable history in DynamoDB | Local files on day 1, DynamoDB and IAM on day 2 |
| 6. Precision and recall | Accuracy page |

## Later, only if there is time

- Correct a bad bill on the website and check it again
- Catch duplicates when the bill number is typed differently
- Read scanned or photographed bills with Tesseract
