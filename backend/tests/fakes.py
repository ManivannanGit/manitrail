"""Made-up statement files built in code, so tests never need real statements or binary fixtures."""

# Helvetica with Latin-1 text, plus ₹ on a spare code (PDF's standard encoding has no ₹)
RUPEE_CODE = b'\x80'


def text_pdf(*pages, broken_widths=False, size=10):
    """
    A PDF with one page per argument; each page is a list of lines, top to bottom

    A line is a string (drawn at the left margin) or a list of (x, text) pieces, for
    statements laid out in columns.

    broken_widths copies GPay's PDFs: the font says every character is as wide as the
    font size, and each word is placed on its own at its real position. Words then
    overlap, and pdfplumber's text layout scrambles their letters.
    """
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', None]
    font = 3
    widths = b' /FirstChar 0 /LastChar 255 /Widths [%s]' % (b'1000 ' * 256) if broken_widths else b''
    objects.append(
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding << /Type /Encoding '
        b'/BaseEncoding /WinAnsiEncoding /Differences [128 /uni20B9] >>%s >>' % widths
    )
    kids = []
    for lines in pages:
        stream = _page_stream(lines, broken_widths, size)
        objects.append(b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream')
        objects.append(
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] '
            b'/Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>' % (font, len(objects))
        )
        kids.append(len(objects))
    objects[1] = b'<< /Type /Pages /Kids [%s] /Count %d >>' % (
        b' '.join(b'%d 0 R' % k for k in kids), len(kids)
    )

    out = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b'%d 0 obj\n' % number + body + b'\nendobj\n'
    xref = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1)
    out += b''.join(b'%010d 00000 n \n' % offset for offset in offsets)
    out += b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objects) + 1, xref)
    return bytes(out)


def _page_stream(lines, word_by_word, size):
    ops = [b'BT /F1 %d Tf' % size]
    for row, line in enumerate(lines):
        y = 800 - row * 16
        for x, text in ([(40, line)] if isinstance(line, str) else line):
            if not word_by_word:
                ops.append(b'1 0 0 1 %d %d Tm (%s) Tj' % (x, y, _encode(text)))
                continue
            for word in text.split():
                ops.append(b'1 0 0 1 %d %d Tm (%s) Tj' % (x, y, _encode(word)))
                x += 5 * len(word) + 3   # roughly where the real font would put the next word
    ops.append(b'ET')
    return b'\n'.join(ops)


def _encode(text):
    raw = text.replace('₹', '\x80').encode('latin-1')
    return raw.replace(b'\\', b'\\\\').replace(b'(', b'\\(').replace(b')', b'\\)')


# HDFC's PDF columns, as x positions
_HDFC_X = (20, 65, 212, 315, 365, 445, 515)
_HDFC_HEADER = ('Date', 'Narration', 'Chq./Ref.No.', 'ValueDt', 'WithdrawalAmt.', 'DepositAmt.', 'ClosingBalance')


def hdfc_pdf(rows, account='50100000001234', period=('01/09/2026', '30/09/2026'), summary=None):
    """
    A made-up HDFC statement; rows are (date, narration, ref, withdrawal, deposit, balance) as text

    summary: (opening, dr count, cr count, debits, credits, closing) for the box at the end
    """
    lines = [f'AccountNo : {account} SAVINGS', f'From : {period[0]} To : {period[1]}', list(zip(_HDFC_X, _HDFC_HEADER))]
    for date, narration, ref, withdrawal, deposit, balance in rows:
        cells = (date, narration, ref, date, withdrawal, deposit, balance)
        lines.append([(x, text) for x, text in zip(_HDFC_X, cells) if text])
    if summary:
        lines += ['STATEMENTSUMMARY :-', 'OpeningBalance DrCount CrCount Debits Credits ClosingBal', ' '.join(summary)]
    return text_pdf(lines)


def locked(pdf: bytes, password: str) -> bytes:
    import io
    import warnings
    from pypdf import PdfReader, PdfWriter
    writer = PdfWriter()
    writer.append(PdfReader(io.BytesIO(pdf)))
    out = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')  # pypdf's ARC4 deprecation notice from cryptography
        writer.encrypt(password)
        writer.write(out)
    return out.getvalue()


def scan() -> bytes:
    """A PDF that is only a picture"""
    import io
    from PIL import Image
    out = io.BytesIO()
    Image.new('RGB', (200, 280), 'white').save(out, 'PDF')
    return out.getvalue()
