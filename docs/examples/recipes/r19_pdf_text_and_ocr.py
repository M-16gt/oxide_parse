import json

from oxide_parse import extract_pdf_text

pdf_text = b"%PDF-1.4\n1 0 obj\n<< /Length 38 >>\nstream\nBT /F1 12 Tf (Invoice #1042) Tj ET\nendstream\nendobj\n%%EOF\n"
pdf_scan = b"%PDF-1.4\n1 0 obj\n<< /Subtype /Image >>\nstream\n\xff\xd8\xff\xe0\x00\nendstream\nendobj\n%%EOF\n"

embedded = extract_pdf_text(pdf_text)
scanned = extract_pdf_text(pdf_scan, ocr=lambda raw: f"OCR text from {len(raw)} bytes")

print(json.dumps({"embedded": embedded, "scanned": scanned}, indent=2))
