# Privacy

RupeeTrail runs on your own computer. There is no RupeeTrail server, account or sign-in, and we collect nothing: no analytics, no crash reports, no usage data.

## Where your data is

- Your transactions, budgets and settings are saved in a folder on your computer (`data/` next to the app, or the folder set in `RUPEETRAIL_DATA_DIR`). Settings → Your data shows the exact path.
- When you import a statement, the file goes from your browser to the RupeeTrail app running on the same computer. It doesn't go over the internet.
- The statement file is deleted once its transactions are saved, unless you turn on "Keep a copy of statement files".
- Settings → Your data → "Delete all transactions" removes your transactions. Deleting the `data/` folder removes everything.

- A PDF's password is used once, in memory, to read that file. It's never saved or written to a log.
- Log messages have counts and the kind of problem, never payees, amounts, file names or text from a statement.

## The network

- The app listens on `127.0.0.1` only, and refuses requests that come from other websites open in your browser.
- The screens load nothing from the internet (no CDN, no web fonts), and tell the browser not to let them.
- Installing and updating use the internet (Python and Node packages). None of your data is involved.

## AI (optional, off by default)

RupeeTrail works fully without AI. The only AI it can use is **Ollama running on this computer**:

- Only an address on this computer is accepted (`localhost`, `127.0.0.1` or `::1`). Requests skip any proxy and don't follow redirects.
- Ollama's "cloud" models run on its servers, so RupeeTrail leaves them out and refuses them.
- The model is asked only when you press an AI button, and every AI screen has "Show exactly what gets sent".

## Not financial advice

RupeeTrail sorts and totals what's in your statement. It isn't financial advice, and the AI can be wrong. Check totals against your bank statement. RupeeTrail is not affiliated with HDFC Bank or any other bank.
