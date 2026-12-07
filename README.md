# Smart Accounts Payable (Smart AP): automated control of supplier invoices

End-to-end RPA project built with UiPath (REFramework + Orchestrator), Python and a
local generative AI model.

The robot collects supplier invoices from a mailbox, extracts their data with AI, checks each
invoice against SAP-style master data with 7 accounting and anti-fraud controls, and decides:
Approved, Exception (sent to an accountant for review) or Blocked (alert email).
Accountants review exceptions in UiPath Action Center, and the robot collects their decisions
with a full audit trail.

> Helixa Aerospace is a fictional company. All invoices, suppliers, bank details and
> figures in this repository are simulated for demonstration purposes.

---

## A. The business problem

In a finance shared services center (CSP), accounts payable clerks process supplier invoices
by hand: read the PDF, retype the data, look up the purchase order and the goods receipt in SAP,
check prices, quantities, VAT and bank details, then post or block the invoice.

| Pain point | Impact |
|---|---|
| About 8 to 10 minutes of manual work per invoice (estimate) | Low-value workload |
| Typing errors | Wrong postings, supplier disputes |
| Duplicate invoices (reminders) | Risk of paying twice |
| Bank-detail fraud ("our IBAN has changed") | Payment sent to a fraudster |
| Exceptions handled by email, with no shared view | No steering, no audit trail |

The robot handles compliant invoices, blocks the risky ones immediately, and sends only the
real exceptions to a human, each with a clear reason.

---

## B. End-to-end process

```mermaid
flowchart LR
    A[Supplier email<br/>with PDF invoice] --> B[Dispatcher]
    B -->|AI extraction<br/>+ verification| C[(Orchestrator queue<br/>Helixa_Invoices)]
    C --> D[Performer<br/>REFramework]
    D --> E{7 controls}
    E -->|Approved| F[Results<br/>Google Sheets + CSV]
    E -->|Blocked| G[Alert email<br/>do not pay]
    E -->|Exception| H[Action Center task<br/>Approve / Reject + comment]
    G --> F
    H --> F
    H --> I[ReviewDecisions<br/>who, when, why]
```

| Step | Workflow | What it does |
|---|---|---|
| 1. Intake | `GetInvoicesFromGmail.xaml` | Downloads PDF attachments of unread emails from a dedicated mailbox |
| 2. Extraction | `ExtractInvoices.xaml` + `Python/extract_invoice.py` | PDF text → local AI (Ollama) → validated JSON, checked against the PDF text |
| 3. Dispatch | `Dispatcher.xaml` | Sorts invoices by date and adds one queue item per invoice (no duplicates in the queue) |
| 4. Control | `Performer.xaml` + `Framework/Process.xaml` + `CheckInvoice.xaml` | Runs the 7 controls for each queue item |
| 5. Alert | `Framework/Process.xaml` | Blocked invoice → immediate email to the AP team |
| 6. Review | `Framework/Process.xaml` | Exception → Action Center form task for an accountant |
| 7. Reporting | `WriteResultsToSheets.xaml`, `TestResults.xaml` | Results in Google Sheets (colour-coded) and CSV, automatic regression test |
| 8. Decisions | `ReviewDecisions.xaml` | Reads the accountant's decisions through the Orchestrator API → `review_decisions.csv` |

### B.1 The 7 controls

| # | Control | Rule | If it fails |
|---|---|---|---|
| 1 | Duplicate invoice | Same supplier + same invoice number already approved (persistent register) | Blocked |
| 2 | Supplier status | Supplier found by VAT number and not blocked for payment | Exception |
| 3 | Bank details (anti-fraud) | IBAN on the invoice = IBAN in the supplier master data | Blocked |
| 4 | Purchase order | PO exists, is open and belongs to the same supplier | Exception |
| 5 | Price | Unit price within the tolerance of the PO price (Orchestrator asset, 2%) | Exception |
| 6 | Quantity (3-way match) | Quantity invoiced ≤ quantity received | Exception |
| 7 | VAT | Valid rate (20, 10, 5.5 or 0%), VAT = net × rate, net + VAT = gross | Exception |

---

## C. Results

Test set: 15 invoices in 3 different layouts, in French and English, covering the normal
case and every control.

| Expected outcome | Invoices |
|---|---|
| Approved | 8 (including an EU reverse-charge invoice at 0% VAT and a correctly invoiced partial delivery) |
| Blocked | 2 (duplicate reminder, changed IBAN) → 2 alert emails |
| Exception | 5 (price +5%, quantity not received, wrong VAT, unknown PO, blocked supplier) → 5 Action Center tasks |

| Measure | Result |
|---|---|
| AI extraction accuracy (all fields, 15 invoices) | 15 / 15 |
| Robot decisions vs expected outcomes | 15 / 15 |
| Control of 15 queued invoices (Performer) | about 15 to 25 seconds, including emails and Action Center tasks |
| First AI extraction of 15 PDFs on a laptop CPU | about 9 minutes, versus about 2 h 15 manually (estimate) |
| Following extractions (cache) | a few seconds |

---

## D. Architecture and design decisions

Robot architecture
- Dispatcher / Performer with an Orchestrator queue. Each invoice is a queue item: it can be
  retried, tracked and audited on its own. The Dispatcher checks the queue before adding an item,
  so running it twice does not create duplicates.
- REFramework. Business failures (a control fails) raise a `BusinessRuleException` and are
  recorded as Business Exception in the queue, with the reason. Technical failures are System
  Exceptions, retried automatically by the queue. Business data is loaded once, so a technical
  failure never wipes the results of earlier invoices.
- Configuration outside the code. The price tolerance and the alert recipient are Orchestrator
  assets; process settings are in `Data/Config.json`. Changing a business rule needs no code change.

AI extraction
- Local AI instead of a cloud API. Invoices contain supplier bank details. With Ollama, the
  model runs on the machine and the data never leaves the company.
- The AI extracts, the code verifies, the robot controls, a human decides. The prompt forbids
  the model to correct values (otherwise it could "fix" a wrong VAT amount and hide the anomaly).
  Key identifiers are checked against the PDF text: during testing, the model once dropped a digit
  from a PO number (`450001099` instead of `4500001099`); the verification step detects and fixes it.
- Extraction cache. Each PDF is sent to the AI only once (cache key = PDF content + model).

Human in the loop
- Blocked → alert email, not a task. Fraud and duplicates need immediate action, not a queue.
  The email gives the reason and the rule: never use the bank details printed on the invoice.
- Exception → Action Center form task. The accountant sees the invoice data and the reason,
  then approves or rejects with a comment. The robot does not wait: it continues with the next invoice.
- Audit trail. `ReviewDecisions.xaml` reads each task through the Orchestrator API and records
  the decision, the comment, who decided and when.

Control rules
- Suppliers are identified by VAT number, not by name (names are printed differently from one
  invoice to another; a VAT number is unique).
- Invoices are processed by invoice date, so the duplicate check sees the original before its reminder.
- Normalization before comparison. IBANs without spaces and in capitals; amounts parsed with an
  invariant culture and compared with a one-cent tolerance.

Quality and security
- Automated regression test. `TestResults.xaml` compares every decision with
  `Tests/expected_results.csv`; `Python/check_extraction.py` measures the AI extraction field by field.
- Secrets and personal data. No credentials in the code: Gmail and Google Sheets are reached
  through UiPath Integration Service connections on a dedicated project mailbox; `.env`, outputs and
  exception screenshots are excluded by `.gitignore`; the repository is scanned with
  [Gitleaks](https://github.com/gitleaks/gitleaks).

---

## E. Project structure

```
Dispatcher.xaml           Mailbox → AI extraction → queue items
Performer.xaml            REFramework state machine (Init, Get transaction, Process, End)
Framework/Process.xaml    One invoice: controls, results, alert email, Action Center task
CheckInvoice.xaml         The 7 controls for one invoice → outcome + reason
ReadSapData.xaml          Loads the SAP-style extracts
ExtractInvoices.xaml      Calls the Python extraction for each PDF
GetInvoicesFromGmail.xaml Downloads invoice attachments from the mailbox
WriteResultsToSheets.xaml Publishes the results to Google Sheets
ReviewDecisions.xaml      Reads accountants' decisions from Action Center
TestResults.xaml          Regression test against the expected results
ResetDemo.xaml            Resets queue, register and folders for a new demo run
Main.xaml                 Single-process version (fast local tests without Orchestrator)
Python/
  extract_invoice.py      PDF text → local AI → validated JSON (+ verification and cache)
  check_extraction.py     Field-by-field accuracy test of the AI extraction
Data/                     Simulated SAP extracts (LFA1/LFBK, ME2N, MB51) + Config.json
Tests/                    Sample invoices (PDF) and expected outcome for each
```

---

## F. Run it

Prerequisites
- UiPath Studio (Community edition), Windows project, VB, connected to UiPath Automation Cloud
- Python 3.14 (64-bit) with `pip install pdfplumber ollama pydantic python-dotenv`
- [Ollama](https://ollama.com) with a small model: `ollama pull qwen3.5:4b`
- .NET Desktop Runtime 6 or later (for the UiPath Python activities)

Orchestrator setup (once)
- Queue `Helixa_Invoices` (auto retry: yes, max 2)
- Text assets `Helixa_PriceTolerance` (`0.02`) and `Helixa_AlertEmail` (recipient of alerts)
- Integration Service connections: Gmail and Google Sheets
- Action Center enabled

Configuration
Create `Python/.env` (not versioned):
```
OLLAMA_MODEL=qwen3.5:4b
```
In `ExtractInvoices.xaml`, set the Python Scope path to your Python installation.

Demo run (right-click each file → Run File)
1. `ResetDemo.xaml` (clean start)
2. `Dispatcher.xaml` (send the test invoices to the mailbox first, or use the local `Invoices/` folder)
3. `Performer.xaml`. The last line of the output should be:
   ```
   TEST RESULTS: 15 passed, 0 failed (out of 15)
   ```
4. Open Action Center, approve or reject the 5 review tasks with a comment
5. `ReviewDecisions.xaml` → `Output/review_decisions.csv`

---

## G. Roadmap

- [x] Control engine with 7 controls and regression test
- [x] AI extraction from PDFs with source verification
- [x] Invoice intake from a mailbox and results in Google Sheets
- [x] REFramework, Orchestrator queue and assets (retries, recovery)
- [x] Alert emails and human-in-the-loop review in Action Center, with audit trail
- [ ] Post approved invoices in an ERP (SAP test system or API)
- [ ] KPI dashboard: automation rate, exceptions by control, hours saved
- [ ] Unattended robot with a schedule trigger

---

## H. Tech stack

UiPath Studio · REFramework · Orchestrator (queues, assets) · Action Center · Integration Service
(Gmail, Google Sheets) · VB.NET expressions · Python · pdfplumber · Ollama (Qwen 3.5 4B) ·
Pydantic · Git / GitHub · Gitleaks
