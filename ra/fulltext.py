"""Full-text reader: downloads an open-access PDF and keeps the parts that matter for a review."""
import io
import re
import requests

UA = {"User-Agent": "research-assistant-agent/0.1"}


def fetch_text(pdf_url, max_pages=18, timeout=30, max_bytes=20_000_000):
    """Returns plain text of the PDF, or '' if it is not an accessible PDF."""
    if not pdf_url:
        return ""
    try:
        r = requests.get(pdf_url, headers=UA, timeout=timeout)
        if not r.ok or not r.content[:5] == b"%PDF-" or len(r.content) > max_bytes:
            return ""
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(r.content))
        text = "\n".join((pg.extract_text() or "") for pg in reader.pages[:max_pages])
    except Exception:
        return ""
    text = re.sub(r"-\n(?=[a-z])", "", text)          # un-hyphenate line breaks
    return re.sub(r"[ \t]+", " ", text)


KEYS = ("we propose", "our method", "we evaluate", "experiment", "dataset", "benchmark", "results show",
        "outperform", "accuracy", "limitation", "future work", "we find", "participants", "sample")


def key_sections(text, budget=7000):
    """Head of the paper + passages around key phrases + the conclusion, without the reference list."""
    if len(text) < 1500:
        return text
    cut = max(text.lower().rfind("\nreferences"), text.lower().rfind("\nbibliography"))
    if cut > len(text) * 0.5:
        text = text[:cut]
    head, tail = text[:2600], text[-2200:]
    mid = text[2600:-2200]
    picks, used = [], 0
    low = mid.lower()
    for k in KEYS:
        i = low.find(k)
        if i >= 0 and used < budget - 4800:
            seg = mid[max(0, i - 200): i + 650]
            picks.append(seg); used += len(seg)
    return (head + "\n...\n" + "\n...\n".join(picks) + "\n...\n" + tail)[:budget + 2000]
