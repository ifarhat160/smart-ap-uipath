"""
Compare the AI extraction of every PDF in Invoices/ with Data/invoices_extracted.csv.
Run from the Python folder:  python check_extraction.py
The cache is not used here: this test measures the AI itself.
"""
import csv
import json
import time
from pathlib import Path

from extract_invoice import extract_invoice

PROJECT = Path(__file__).resolve().parent.parent
PAUSE_SECONDS = 0  # local model: no rate limit


def same(field: str, expected: str, got: str) -> bool:
    if field == "IBAN":  # spaces in an IBAN don't matter
        return expected.replace(" ", "").upper() == got.replace(" ", "").upper()
    if field == "SupplierName":  # some invoices print the name in capitals
        return expected.strip().casefold() == got.strip().casefold()
    return expected.strip() == got.strip()


with open(PROJECT / "Data" / "invoices_extracted.csv", encoding="utf-8") as f:
    expected_rows = {row["FileName"]: row for row in csv.DictReader(f)}

pdfs = sorted((PROJECT / "Invoices").glob("*.pdf"))
perfect = 0
for pdf in pdfs:
    got = json.loads(extract_invoice(str(pdf), use_cache=False))  # always ask the AI
    exp = expected_rows[pdf.name]
    diffs = [f"{k}: expected '{exp[k]}' got '{got.get(k, '')}'"
             for k in exp if not same(k, exp[k], got.get(k, ""))]
    print(("OK    " if not diffs else "DIFF  ") + pdf.name)
    for d in diffs:
        print("        " + d)
    perfect += not diffs
    time.sleep(PAUSE_SECONDS)

print(f"\n{perfect}/{len(pdfs)} invoices extracted exactly")
