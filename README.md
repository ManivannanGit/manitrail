<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="frontend/public/logo-on-dark.svg">
    <img src="frontend/public/logo.svg" alt="" width="88">
  </picture>
</p>

<h1 align="center">ManiTrail</h1>

<h3 align="center">Local. Private. Yours.</h3>

<p align="center">See where your money went, from your own bank statement, on your own computer.</p>

<p align="center">
Most expense apps in India read your SMS, ask for access to your account,<br>
or upload your transactions to their servers, and many charge a subscription.
</p>

<p align="center">
ManiTrail reads the statement your bank already gives you, makes sense<br>
of Indian UPI and NEFT lines, and keeps everything on your computer.
</p>

<p align="center"><b>Free and open source.</b></p>

<p align="center">
  <img src="docs/screenshots/overview-light.png" alt="The ManiTrail report: spent, income, saved and budget left for the month, and where the money went" width="900">
</p>

ManiTrail reads the statement you download from your bank and turns it into a report: what came in, what went out, where it went, how your budgets are doing and what repeats every month. It cleans up the cryptic lines banks print (`UPI-MC DONALDS-MCDONALDS.4117…@HDFCBANK-…`) into names you recognise and sorts them into categories.

It runs on your computer. There's no account, no sign-in and no server: your statements and transactions never leave your machine. AI is optional, off by default, and only ever runs on your computer (Ollama).

> **Bank support:** ManiTrail reads **HDFC Bank** statements (PDF and Excel), **SBI** e-statements (PDF) and **Google Pay** statements (PDF). More banks are planned; see [adding a bank](docs/adding-a-bank.md).

## What it does

- **Import a statement** (PDF or Excel from HDFC NetBanking, or a Google Pay statement). Re-importing overlapping months is safe: duplicates are skipped. A payment in both your bank statement and your GPay statement is counted once. A GPay statement on its own gives a report of your UPI payments only: salary, card payments and auto-debits aren't in it. The file is deleted once its transactions are saved, unless you choose to keep a copy.
- **One report per period** (a month, 3 months, a year or everything): money in and out, where it went, cash flow over time, what changed since last time, budgets, savings and every transaction.
- **Categories that learn.** Rules sort most payments; change one and ManiTrail remembers that payee next time. UPI payments to people are kept apart from businesses.
- **Budgets** per category and a monthly savings target, with what's over, near or under.
- **Recurring payments**: subscriptions, EMIs, SIPs and bills, and what's coming up next.
- **Optional AI on your own computer** (Ollama): a written summary of the period with ways to save, and a review of payee names and categories. There is no cloud AI.
- **Locked PDFs**: the password is used once, in memory, and never saved. Scanned PDFs are refused rather than guessed at.
- **A check on every bank statement**: opening balance + money in − money out = closing balance, with a warning when it doesn't.
- **Transfers between your own accounts** and payments towards an imported card don't count as spending or income.
- **Light and dark**, and it works on a phone-sized window.

<p align="center">
  <img src="docs/screenshots/budgets-light.png" alt="Budgets: each category against its monthly limit" width="440">
  <img src="docs/screenshots/transactions-dark.png" alt="Transactions in dark mode, with clean payee names and categories" width="440">
</p>

## Get started

You need **Python 3.10 to 3.14** ([python.org](https://www.python.org/downloads/); on Windows, tick "Add Python to PATH" while installing).

1. Download the latest release from the [Releases page](https://github.com/Abhishek-J-Sudo/rupeetrail/releases) and unzip it.
2. Start it:
   - **Windows:** double-click `start.bat`.
   - **Mac:** double-click `start.command` (the first time, right-click → Open).
   - **Linux:** run `python3 start.py` in the folder. On Ubuntu or Debian, first run `sudo apt install python3-venv`.
3. Your browser opens ManiTrail at http://localhost:5175. The first start takes a few minutes while it installs what it needs; after that it starts in seconds.

Not ready to use your own statement? Click **Try with sample data** on the welcome screen to look around with six months of a made-up person's account. Importing a real statement clears it.

To stop ManiTrail, close the window it runs in (or press Ctrl+C there).

### Getting your statement from HDFC

In HDFC NetBanking, open your account statement, pick the months you want and download it as **Excel** or **PDF**. It works with the statement as the bank gives it, not with scanned or photographed pages.

## Your data

- Everything is saved in the `data` folder inside the ManiTrail folder. Settings shows the exact path, and `RUPEETRAIL_DATA_DIR` in `backend/.env` can move it.
- Nothing is collected: no analytics, no tracking, no accounts. Once installed, ManiTrail doesn't talk to the internet at all.
- To remove everything, delete the `data` folder.

Read [PRIVACY.md](PRIVACY.md) for the details.

## Run from the source code

For development, or to run the latest code. You need Python 3.10–3.14 and [Node.js](https://nodejs.org) 20.19 or newer.

```sh
git clone https://github.com/Abhishek-J-Sudo/rupeetrail.git
cd rupeetrail
python start.py          # builds the screens, then runs like a release
python start.py --dev    # for development: live-reloading screens (5175) and API (8000)
```

On Windows, `dev.bat` does the same as `--dev`. Tests (once `--dev` has installed the developer tools): `cd backend && venv/Scripts/python -m pytest` (`venv/bin/python` on Mac and Linux).

How it's built: a Python app (FastAPI, pdfplumber, pandas, SQLite) reads statements and stores transactions; the screens are React (Vite, Tailwind, Recharts). Both run on your computer, and `start.py` serves them together on `127.0.0.1` only.

## Contributing

Bug reports and pull requests are welcome, especially readers for other banks: see [docs/adding-a-bank.md](docs/adding-a-bank.md). **Never attach or commit a real statement**, not even with parts blanked out; make a fake one in the same layout instead.

## Disclaimer

ManiTrail sorts and totals what's in your statement. It isn't financial advice, and the AI can be wrong. Check totals against your bank statement. ManiTrail is not affiliated with HDFC Bank or any other bank.

## Licence

[MIT](LICENSE)

ManiTrail is a personal version of [RupeeTrail](https://github.com/Abhishek-J-Sudo/rupeetrail), used under its MIT licence.
