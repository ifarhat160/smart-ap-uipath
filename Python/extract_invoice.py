"""
Helixa Smart AP - supplier invoice data extraction.

Step 1: pdfplumber reads the text of the PDF.
Step 2: a local AI model (Ollama) turns that text into structured fields (JSON schema).
        The model runs on this PC: invoice data never leaves the company.
Step 3: the function returns a JSON string that UiPath can read.

Configuration (not in the code): a .env file in the same folder with
    OLLAMA_MODEL=qwen3.5:4b
"""
import hashlib
import json
import os
import re
import sys
from pathlib import Path

import pdfplumber
from dotenv import load_dotenv
from ollama import chat
from pydantic import BaseModel, Field


class Invoice(BaseModel):
    """Fields the AI must return. Names match Data/invoices_extracted.csv."""
    SupplierName: str = Field(description="Legal name of the company that issued the invoice (not Helixa Aerospace)")
    SupplierVAT: str = Field(description="VAT number of the supplier, without spaces, e.g. FR40512345678")
    InvoiceNumber: str = Field(description="Invoice number exactly as printed")
    InvoiceDate: str = Field(description="Invoice date in YYYY-MM-DD format")
    PONumber: str = Field(description="Customer purchase order number (Helixa PO), digits only")
    Description: str = Field(description="Description of the invoiced item")
    Quantity: float = Field(description="Invoiced quantity")
    UnitPrice: float = Field(description="Unit price excluding VAT")
    NetAmount: float = Field(description="Total amount excluding VAT")
    VATRate: float = Field(description="VAT rate in percent, e.g. 20 for 20 %, 0 for reverse charge")
    VATAmount: float = Field(description="VAT amount as printed")
    GrossAmount: float = Field(description="Total amount including VAT")
    Currency: str = Field(description="ISO currency code, e.g. EUR")
    IBAN: str = Field(description="Supplier IBAN exactly as printed")


PROMPT = """You extract data from supplier invoices for an accounts payable team.
Rules:
- Copy the values exactly as printed. Never correct, recalculate or complete a value,
  even if it looks wrong: the controls are done later by the robot.
- Amounts may use the French format (space for thousands, comma for decimals):
  "8 500,00" means 8500.00. English format "10,600.00" means 10600.00.
- The supplier is the company that issued the invoice. Helixa Aerospace is the customer.
- If a field is missing, return an empty string for text and 0 for numbers.

Invoice text:
"""


def _base_dir() -> Path:
    """Folder of this script (falls back to the working folder when run from UiPath)."""
    try:
        return Path(__file__).resolve().parent
    except NameError:
        return Path.cwd()


def read_pdf_text(pdf_path: str) -> str:
    """Return all the text of a PDF."""
    with pdfplumber.open(pdf_path) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def _cache_file(pdf_path: str, model: str) -> Path:
    """One cache file per PDF content + model (a changed PDF is extracted again)."""
    digest = hashlib.sha256(Path(pdf_path).read_bytes()).hexdigest()[:16]
    safe_model = model.replace(":", "_").replace("/", "_")
    return _base_dir() / "extraction_cache" / f"{digest}_{safe_model}.json"


def extract_invoice(pdf_path: str, use_cache: bool = True) -> str:
    """Extract one invoice and return a JSON string (all values as text).

    use_cache=True: a PDF already extracted is not sent to the AI again.
    """
    load_dotenv(_base_dir() / ".env")
    model = os.getenv("OLLAMA_MODEL")
    if not model:
        raise RuntimeError("OLLAMA_MODEL is missing in the .env file")

    cache_file = _cache_file(pdf_path, model)
    if use_cache and cache_file.exists():
        row = json.loads(cache_file.read_text(encoding="utf-8"))
        row["FileName"] = Path(pdf_path).name
        return json.dumps(row, ensure_ascii=False)

    text = read_pdf_text(pdf_path)
    if not text.strip():
        raise ValueError(f"No text found in {pdf_path} (scanned PDF?)")

    response = chat(
        model=model,
        messages=[{"role": "user", "content": PROMPT + text}],
        format=Invoice.model_json_schema(),   # the answer must follow the schema
        options={"temperature": 0},           # most stable answer possible
        think=False,                          # no "reasoning" step: much faster on a laptop
    )
    invoice = Invoice.model_validate_json(response.message.content)
    row = verify_against_text(to_row(invoice, Path(pdf_path).name), text)
    result = json.dumps(row, ensure_ascii=False)
    cache_file.parent.mkdir(exist_ok=True)
    cache_file.write_text(result, encoding="utf-8")
    return result


def _in_text(value: str, text: str) -> bool:
    """True if the value is printed in the PDF (spaces ignored)."""
    return value.replace(" ", "") in text.replace(" ", "")


def verify_against_text(row: dict, text: str) -> dict:
    """Never trust the AI blindly: key identifiers must be printed in the PDF.

    - PONumber: if the AI value is not in the PDF, recover the SAP PO number
      (10 digits starting with 45) directly from the text.
    - InvoiceNumber, SupplierVAT, IBAN: if not found in the PDF, add a warning.
    The warnings go into the ExtractionCheck field (empty = all good).
    """
    warnings = []
    if not _in_text(row["PONumber"], text):
        candidates = set(re.findall(r"\b45\d{8}\b", text))
        if len(candidates) == 1:
            found = candidates.pop()
            warnings.append(f"PONumber corrected from {row['PONumber']} to {found}")
            row["PONumber"] = found
        else:
            warnings.append(f"PONumber {row['PONumber']} not found in PDF")
    for field in ("InvoiceNumber", "SupplierVAT", "IBAN"):
        if row[field] and not _in_text(row[field], text):
            warnings.append(f"{field} {row[field]} not found in PDF")
    row["ExtractionCheck"] = "; ".join(warnings)
    return row


def to_row(inv: Invoice, file_name: str) -> dict:
    """Format the values like Data/invoices_extracted.csv (dot decimals)."""
    return {
        "FileName": file_name,
        "SupplierName": inv.SupplierName.strip(),
        "SupplierVAT": inv.SupplierVAT.replace(" ", "").strip(),
        "InvoiceNumber": inv.InvoiceNumber.strip(),
        "InvoiceDate": inv.InvoiceDate.strip(),
        "PONumber": inv.PONumber.strip(),
        "Description": inv.Description.strip(),
        "Quantity": f"{inv.Quantity:g}",
        "UnitPrice": f"{inv.UnitPrice:.2f}",
        "NetAmount": f"{inv.NetAmount:.2f}",
        "VATRate": f"{inv.VATRate:g}",
        "VATAmount": f"{inv.VATAmount:.2f}",
        "GrossAmount": f"{inv.GrossAmount:.2f}",
        "Currency": inv.Currency.strip().upper(),
        "IBAN": inv.IBAN.strip(),
    }


if __name__ == "__main__":
    # Command-line test:  python extract_invoice.py "..\Invoices\Facture_AMF-2026-0412.pdf"
    for path in sys.argv[1:]:
        print(extract_invoice(path))
