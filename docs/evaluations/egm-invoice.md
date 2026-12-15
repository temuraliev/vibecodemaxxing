# Receive a supplier invoice
## Goal and scope
At a single warehouse, a receiving clerk uploads an invoice through a chat bot. Inventory must increase once per delivery. The clerk must be able to receive another delivery with identical lines on the same day. The pilot uses a simulated inventory service, one currency (UZS) and no customer records.

## Current process
Today the clerk manually enters a paper bill in the inventory ledger, checks the invoice number and saves the document. Our new bot will replace that entry. A posted document adds its lines to the warehouse stock.

## New flow
The bot extracts the supplier, supplier invoice number, invoice date, quantities in base units and line totals. The clerk corrects missing fields, sees the sum of line totals and confirms the preview. From then on the bot handles the posting. No person other than the clerk needs to act. The bot shows the remote document number on success. A rejected request leaves the draft available for correction. The clerk can reopen a draft after restarting the bot.
The service can accept a request even when its reply is lost. A second request creates another document. There is no remote idempotency key.
The pilot succeeds if a confirmed invoice is posted once and distinct invoices are never collapsed.

## Detailed Implementation Plan
Create a local database with one row per (supplier, invoice date, total in UZS). Store the extracted fields, current state and returned remote document number. A matching upload opens the existing row. New rows start in DRAFT.
Create a confirmation handler. For DRAFT it sends the posting request and then changes the row to POSTED on success. For POSTED it displays the document number. The service returns a document number on success and a reason on rejection. If the reply times out, send the same request once more, then show an error if it times out again.
Create a fake service that allocates consecutive document numbers on every accepted request. Test the normal confirmation and a second click after success. Both must show the same number. Reject an invoice with a missing supplier and check that stock stays unchanged.
