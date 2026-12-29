#!/usr/bin/env python3
"""
Show the layout of a statement without showing what's in it

    backend\\venv\\Scripts\\python tools\\mask_layout.py "path\\to\\statement.pdf"

Run this yourself, on your own computer. It reads one PDF, Excel or CSV file and prints where the
columns are and what dates and amounts look like. Every letter becomes x and every digit becomes 9,
except:
  - the words of column headings and balance labels, from the fixed list in HEADING_WORDS
  - a month name, shown as Mon, and Dr / Cr next to an amount
  - with --gpay (Google Pay PDFs), the wording Google prints on every statement, from GPAY_PHRASES
  - with --codes, the banks' own payment codes (UPI, NEFT, ...) from the fixed list in CODES

It prints to this window only: it saves nothing and can't use the network. READ THE OUTPUT before
sharing it. The number of digits still shows how big an amount is, and the number of letters how
long a name is, so remove any line you'd rather not share.
"""

import argparse
import getpass
import re
import socket
import sys
import unicodedata
import warnings
from collections import Counter
from pathlib import Path


def _no_network(*args, **kwargs):
    raise RuntimeError("This script doesn't use the network.")


socket.socket = _no_network
socket.create_connection = _no_network

# The only words ever printed as they are, and only in a heading or a balance label
HEADING_WORDS = set("""
    a account ac amount amt and at available balance bal bank branch brought by card carried charges cheque chq
    closing count cr credit credits currency date dated debit debits deposit deposits description details dr due
    forward from id in inr instrument interest limit minimum mode narration no number of opening out outstanding
    paid particulars payment payments period post posting previous purchase purchases rate ref reference remarks
    reward points rs rupees s serial sl sr statement summary the time to total tran transaction transactions
    sol init br chqno
    txn type upi value dt withdrawal withdrawals withdraws your
""".split())
# A line made only of heading words is a heading if it has one of these, or one is a label
KEY_WORDS = {"date", "narration", "description", "particulars", "remarks", "details", "debit", "credit", "withdrawal",
             "withdrawals", "deposit", "deposits", "balance", "bal", "amount", "amt", "txn", "transaction"}
LABEL = re.compile(
    r"^\W*((?:opening|closing|previous|available|total|minimum|statement|payment|account|credit|debit)\s*"
    r"(?:balance|bal|amount|payment|due|date|period|no|number|limit|debits?|credits?|from)"
    r"(?:\s*(?:due|date|no|number))?)\b", re.IGNORECASE
)
CODES = {"UPI", "NEFT", "IMPS", "RTGS", "ATM", "POS", "ACH", "NACH", "ECS", "ECOM", "BIL", "INFT", "CLG", "CHQ", "EMI",
         "NWD", "AWB", "BBPS", "INT", "MMT", "VPS", "IPS", "TRANSFER", "BY", "TO", "CR", "DR", "P2A", "P2M", "SI"}
MONTHS = r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
MONTH_IN_DATE = re.compile(rf"(?<=\d)([\s\-/.,]*)({MONTHS})(?=[\s\-/.,']*\d)", re.IGNORECASE)
AMOUNT_SIDE = re.compile(r"(?<=\d)(\s*\(?)(cr|dr)\b(?=\.?\)?\s*$|\.?\)?\s)", re.IGNORECASE)


def hide(text):
    """Every letter to x and every digit to 9, in any script; punctuation stays"""
    out = []
    for ch in text:
        kind = unicodedata.category(ch)
        out.append("9" if kind[0] == "N" else "x" if kind[0] in "LM" else " " if ch.isspace() else "?" if kind[0] == "C" else ch)
    return "".join(out)


def _split_words(letters):
    """'withdrawalamt' -> True if it is heading words run together"""
    ok = [True] + [False] * len(letters)
    for end in range(1, len(letters) + 1):
        ok[end] = any(ok[start] and letters[start:end] in HEADING_WORDS and (end - start > 1 or len(letters) == 1)
                      for start in range(max(0, end - 14), end))
    return ok[-1]


def _is_heading_text(text):
    words = re.findall(r"[^\W\d_]+", text.lower())
    return bool(words) and not re.search(r"\d", text) and all(_split_words(w) for w in words)


def is_heading_row(cells):
    """A row of column headings: at least three, all from the fixed list, one a key word"""
    filled = [c for c in cells if c.strip()]
    text = " ".join(filled).lower()
    return len(re.findall(r"\S+", text)) >= 3 and all(_is_heading_text(c) for c in filled) and any(k in text for k in KEY_WORDS)


def mask(text, codes=False):
    """A masked copy of one piece of text that isn't a heading"""
    text = " ".join(str(text).split())
    label = LABEL.match(text)
    keep = [(label.start(1), label.end(1), None)] if label else []
    keep += [(m.start(2), m.end(2), "Mon") for m in MONTH_IN_DATE.finditer(text)]
    keep += [(m.start(2), m.end(2), None) for m in AMOUNT_SIDE.finditer(text)]
    if codes:
        keep += [(m.start(), m.end(), None) for m in re.finditer(r"(?<![^\W_])[A-Za-z0-9]+(?![^\W_])", text) if m.group().upper() in CODES]
    out, at = [], 0
    for start, end, instead in sorted(keep, key=lambda k: k[:2]):
        if start < at:
            continue
        out += [hide(text[at:start]), instead or text[start:end]]
        at = end
    return "".join(out + [hide(text[at:])])


def show_row(cells, codes):
    heading = is_heading_row(cells)
    return heading, [" ".join(c.split()) if heading else mask(c, codes) for c in cells]


# ---------- PDF ----------

SHORT_PDF = 5  # pages; longer files show the first two, the last, and the first with column headings


def _pages_to_show(pdf, wanted):
    count = len(pdf.pages)
    if wanted:
        return [n - 1 for n in wanted if 1 <= n <= count]
    if count <= SHORT_PDF:
        return list(range(count))
    table = next((i for i, page in enumerate(pdf.pages[:10])
                  if any(is_heading_row([t for _, _, t in cells]) for _, cells in _pdf_rows(page))), 0)
    return sorted({0, 1, table, min(table + 1, count - 1), count - 1})


def pdf_layout(path, codes, limit, gpay=False, wanted=None):
    import pdfplumber
    from pdfminer.pdfdocument import PDFPasswordIncorrect

    try:
        pdf = pdfplumber.open(path)
    except PDFPasswordIncorrect:
        print("Password needed: yes")
        try:
            pdf = pdfplumber.open(path, password=getpass.getpass("PDF password (not shown, not saved): "))
        except PDFPasswordIncorrect:
            sys.exit("That password doesn't open this file.")
    with pdf:
        count = len(pdf.pages)
        print(f"PDF, {count} page(s)")
        if not any(p.chars for p in pdf.pages):
            sys.exit("No text in this PDF: it's a scan or a photo, which the app can't read.")
        if gpay:
            gpay_app_check(pdf)
        for index in _pages_to_show(pdf, wanted):
            page = pdf.pages[index]
            print(f"\n--- page {index + 1}: {page.width:.0f} x {page.height:.0f} points, "
                  f"{len(page.lines)} ruled lines, {len(page.rects)} boxes, {len(page.images)} pictures")
            if gpay:
                gpay_page(page, limit)
                continue
            print("    y | x:text  x:text ...   (points from the top left)")
            rows = _pdf_rows(page)
            for top, cells in rows if len(rows) <= limit else rows[: limit - 12] + [(None, [])] + rows[-12:]:
                if top is None:
                    print(f"      ... {len(rows) - limit} more lines like these ...")
                    continue
                heading, texts = show_row([t for _, _, t in cells], codes)
                print(f"{top:5.0f} | " + "  ".join(f"{x0:.0f}-{x1:.0f}:{t}" for (x0, x1, _), t in zip(cells, texts))
                      + ("   <- HEADINGS" if heading else ""))


# Wording Google Pay prints itself. Shown as it is with --gpay, wherever it appears
GPAY_PHRASES = [
    "Transaction statement period", "Transaction statement", "Transaction details", "Transaction ID", "Transactions",
    "UPI Transaction ID", "UPI reference number", "UPI reference no", "UPI reference ID", "UPI Ref No", "UPI Ref", "UTR", "Google Pay", "Google Transaction ID", "Date & time", "Date and time",
    "Date", "Time", "Amount", "Status", "Sent", "Received from", "Received by", "Received", "Paid to", "Paid by", "Paid",
    "Self transfer", "Refund", "Completed", "Successful", "Failed", "Pending", "Total", "Note", "Page", "AM", "PM",
]
GPAY_KEEP = re.compile(
    r"(?<![^\W\d_])(?:" + "|".join(re.escape(p).replace(r"\ ", r"\s*") for p in sorted(GPAY_PHRASES, key=len, reverse=True))
    + r")(?![^\W\d_])", re.IGNORECASE
)


def _gpay_rows(page):
    """[(top, [(x, word)])], built from characters in the order they're drawn, as the app's reader does"""
    rows, previous = [], None
    for char in page.chars:
        if char["text"].isspace():
            previous = None
            continue
        row = next((r for r in rows if abs(r[0] - char["top"]) <= 2), None)
        if row is None:
            row = (char["top"], [])
            rows.append(row)
        if previous and row[1] and abs(previous["top"] - char["top"]) <= 2 and abs(char["x0"] - previous["x1"]) <= 0.05:
            row[1][-1][1] += char["text"]
        else:
            row[1].append([char["x0"], char["text"]])
        previous = char
    return sorted(rows, key=lambda r: r[0])


def _mask_gpay_text(line):
    shown = ["9" if unicodedata.category(c)[0] == "N" else "x" if unicodedata.category(c)[0] in "LM" else hide(c) for c in line]
    for m in MONTH_IN_DATE.finditer(line):
        shown[m.start(2):m.end(2)] = "M" * (m.end(2) - m.start(2))
    for m in GPAY_KEEP.finditer(line):
        shown[m.start():m.end()] = line[m.start():m.end()]
    return "".join(shown)


def _mask_gpay_row(words):
    shown = _mask_gpay_text(" ".join(w for _, w in words))
    out, at = [], 0
    for x, word in words:
        out.append(f"{x:.0f}:{shown[at:at + len(word)]}")
        at += len(word) + 1
    return "  ".join(out)


def gpay_page(page, limit):
    drawn = re.sub(r"\s+", "", "".join(c["text"] for c in page.chars)).lower()
    laid_out = re.sub(r"\s+", "", page.extract_text() or "").lower()
    print(f"{len(page.chars)} characters, {drawn.count('(cid:')} without a readable letter, {drawn.count(chr(0xfffd))} unknown")
    print("Google Pay wording found (as drawn / as laid out):")
    for phrase in ("Date & time", "Transaction details", "Amount", "Date & time Transaction details Amount",
                   "UPI Transaction ID:", "UPI Transaction ID", "Paid to", "Paid by", "Received from", "Google Pay"):
        key = phrase.replace(" ", "").lower()
        print(f"  {phrase!r}: {'yes' if key in drawn else 'NO'} / {'yes' if key in laid_out else 'NO'}")
    print("    y | x:word  x:word ...   (points from the top left)")
    for top, words in _gpay_rows(page)[:limit]:
        print(f"{top:5.0f} | {_mask_gpay_row(words)}")


def gpay_app_check(pdf):
    """Run the app's own Google Pay reader on the file and print only counts and masked shapes"""
    import logging
    import os
    import tempfile
    logging.disable(logging.CRITICAL)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:  # never the app's real data folder
        os.environ["RUPEETRAIL_DATA_DIR"] = scratch
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
        from app.parser import extract_gpay as reader
        from app.parser.readers import _looks_like_gpay, _squash
        first = pdf.pages[0]
        sample = _squash((first.extract_text() or "") + "\n" + "".join(c["text"] for c in first.chars))
        print("\n--- what the app makes of this file")
        print(f"Recognised as Google Pay: {'yes' if _looks_like_gpay(sample) else 'NO'}")
        read, totals, column, pages_without, shapes = [], None, None, 0, Counter()
        for page in pdf.pages:
            lines = reader._page_lines(page)
            column = reader._details_column(lines) or column
            totals = totals or reader._statement_totals(lines)
            blocks = reader._blocks(lines, column)
            pages_without += not blocks
            for block in blocks:
                payment = reader._parse_block(block)
                if payment:
                    read.append(payment)
                else:
                    shape = " / ".join(_mask_gpay_text(line) for line in block["details"]) or "(no details)"
                    shapes[f"{shape}  amount: {'yes' if block['amount'] else 'NO'}"] += 1
        print(f"Payments read: {len(read)}. Not read: {sum(shapes.values())}. Pages without payments: {pages_without}")
        sums = [round(sum(t["amount"] for t in read if t["txn_type"] == kind and not reader.is_self_transfer(t)), 2)
                for kind in ("debit", "credit")]
        for name, mine, printed in zip(("Sent", "Received"), sums, totals or (None, None)):
            print(f"Adds up to the statement's {name} total: "
                  + ("total not found" if printed is None else "yes" if mine == printed else "NO"))
        for shape, times in shapes.most_common(8):
            print(f"  {times} x  {shape[:300]}")


def _pdf_rows(page):
    """[(top, [(x0, x1, text)])]: words on a line, joined when only a space apart"""
    rows = []
    for word in sorted(page.extract_words(), key=lambda w: (w["top"], w["x0"])):
        if not rows or abs(rows[-1][0] - word["top"]) > 3:
            rows.append((word["top"], []))
        rows[-1][1].append((word["x0"], word["x1"], word["text"]))
    joined = []
    for top, words in rows:
        cells = []
        for x0, x1, text in sorted(words):
            if cells and x0 - cells[-1][1] < 4.5:
                cells[-1] = (cells[-1][0], max(x1, cells[-1][1]), f"{cells[-1][2]} {text}")
            else:
                cells.append((x0, x1, text))
        joined.append((top, cells))
    return joined


# ---------- Excel and CSV ----------

def _csv_rows(path):
    import csv
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "cp1252", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    first = text[:20000]
    separator = max(",;\t|", key=first.count)
    print(f"CSV, {encoding}, separated by {separator!r}")
    return [[(c, "text") for c in row] for row in csv.reader(text.splitlines(), delimiter=separator)]


def _excel_rows(path):
    import pandas as pd
    book = pd.read_excel(path, sheet_name=None, header=None)
    print(f"Excel ({path.suffix.lower()}), {len(book)} sheet(s); showing the first")
    frame = next(iter(book.values()))
    return [[("" if pd.isna(v) else str(v), "" if pd.isna(v) else type(v).__name__) for v in row] for row in frame.to_numpy()]


def _is_text(path):
    """Some banks' .xls downloads are tab-separated text with an Excel name"""
    start = path.read_bytes()[:8]
    return not start.startswith((b"PK", b"\xd0\xcf\x11\xe0", b"\x09\x08"))


def table_layout(rows, codes, limit):
    print(f"{len(rows)} rows, {max((len(r) for r in rows), default=0)} columns\n")
    header = next((i for i, r in enumerate(rows) if is_heading_row([c for c, _ in r])), None)
    print(f"Headings: {'not found' if header is None else f'row {header + 1}'}\n")

    first = min(len(rows), (header or 0) + limit // 2)
    shown = list(range(first)) + list(range(max(first, len(rows) - 12), len(rows)))
    before = -1
    for i in shown:
        if i != before + 1:
            print(f"      ... {i - before - 1} more rows ...")
        before = i
        _, texts = show_row([c for c, _ in rows[i]], codes)
        print(f"{i + 1:5} | " + " | ".join(texts))

    if header is None:
        return
    print("\nWhat each column holds under the headings (kind of cell, then its most common patterns):")
    for column, (title, _) in enumerate(rows[header]):
        cells = [r[column] for r in rows[header + 1:] if column < len(r) and r[column][0].strip()]
        kinds = Counter(kind for _, kind in cells)
        patterns = Counter(re.sub(r"9+", lambda m: m.group()[:4], mask(c, codes))[:40] for c, _ in cells)
        print(f"  {column + 1}. {title.strip() or '(no heading)'}: {len(cells)} filled, {dict(kinds)}")
        for pattern, times in patterns.most_common(4):
            print(f"       {times} x  {pattern}")


def app_check(path):
    """Read the file as the app would, saving nothing, and print only counts and yes or no"""
    import logging
    import os
    import tempfile
    logging.disable(logging.CRITICAL)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:  # never the app's real data folder
        os.environ["RUPEETRAIL_DATA_DIR"] = scratch
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
        from app.parser.readers import PasswordNeeded, UnrecognisedStatement, read_statement
        kind = path.suffix.lower().lstrip(".")
        try:
            try:
                found = read_statement(str(path), kind)
            except PasswordNeeded:
                found = read_statement(str(path), kind, password=getpass.getpass("PDF password (not shown, not saved): "))
        except PasswordNeeded:
            sys.exit("That password doesn't open this file.")
        except UnrecognisedStatement as e:
            # Its own messages are safe; an unexpected error's text could quote the file
            sys.exit("Not readable by the app: " + (str(e) if "Couldn't open" not in str(e) else "couldn't open the file"))
    kinds = Counter(t["txn_type"] for t in found.transactions)
    print(f"Recognised as: {found.reader.label}")
    print(f"Transactions read: {len(found.transactions)} ({kinds['credit']} in, {kinds['debit']} out)")
    print(f"Account and dates found: {'yes' if found.coverage else 'NO'}")
    print(f"Without a description: {sum(t['narration'] == 'No description' for t in found.transactions)}")
    status = {"ok": "yes", "mismatch": "NO", "not_checked": "no balances to check against"}[found.balance["status"]]
    print(f"Adds up: {status}. Against printed opening and closing balances: {'yes' if found.balance.get('printed') else 'no'}")


def main():
    parser = argparse.ArgumentParser(description="Show a statement's layout with everything in it masked")
    parser.add_argument("file", type=Path)
    parser.add_argument("--codes", action="store_true", help="keep the banks' own payment codes, such as UPI and NEFT")
    parser.add_argument("--gpay", action="store_true", help="for a Google Pay PDF: show why the app can or can't recognise it")
    parser.add_argument("--check", action="store_true", help="only say whether the app can read this file, with counts")
    parser.add_argument("--pages", type=lambda v: [int(n) for n in v.split(",")], help="only these pages, such as 3 or 3,4")
    parser.add_argument("--lines", type=int, default=50, help="how many lines to show per page (default 50)")
    args = parser.parse_args()
    warnings.filterwarnings("ignore")
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    if not args.file.is_file():
        sys.exit("No such file.")

    if args.check:
        try:
            return app_check(args.file)
        except Exception as e:
            sys.exit(f"The app couldn't read this file ({type(e).__name__}).")

    kind, limit = args.file.suffix.lower(), max(args.lines, 20)
    print("===== MASKED LAYOUT: read all of it before you share it =====")
    try:
        if kind == ".pdf":
            pdf_layout(args.file, args.codes, limit, args.gpay, args.pages)
        elif kind in (".csv", ".tsv", ".txt") or (kind in (".xls", ".xlsx") and _is_text(args.file)):
            if kind in (".xls", ".xlsx"):
                print(f"Named {kind}, but it's really a text file")
            table_layout(_csv_rows(args.file), args.codes, limit)
        elif kind in (".xls", ".xlsx"):
            table_layout(_excel_rows(args.file), args.codes, limit)
        else:
            sys.exit("Give it a PDF, Excel or CSV file.")
    except Exception as e:
        # The error's own text could quote the file
        sys.exit(f"Couldn't read this file ({type(e).__name__}). Is it locked, or open in another program?")
    print("\n===== END. Check for anything you recognise, and delete it before sharing =====")


if __name__ == "__main__":
    main()
