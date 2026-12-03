import re
from io import BytesIO
from pathlib import Path
from pypdf import PdfReader
from docx import Document as DocxDocument

async def extract_text(filename: str, content: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(BytesIO(content))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    elif suffix == ".docx":
        doc = DocxDocument(BytesIO(content))
        text = "\n".join(p.text for p in doc.paragraphs)
    elif suffix == ".txt":
        text = content.decode("utf-8", errors="replace")
    else:
        raise ValueError("Поддерживаются только PDF, DOCX и TXT")
    text = re.sub(r"\s+", " ", text).strip()
    return text
