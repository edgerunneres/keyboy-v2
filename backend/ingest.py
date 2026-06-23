import hashlib
import os
import re
from dataclasses import dataclass, asdict

try:
    import pypdf
except ImportError:
    pypdf = None

try:
    import docx
except ImportError:
    docx = None

try:
    import pptx
except ImportError:
    pptx = None

@dataclass
class ParsedPage:
    page_number: int | None
    slide_number: int | None
    section_title: str
    text: str
    char_start: int
    char_end: int
    metadata: dict


def _build_document(pages: list[ParsedPage]) -> dict:
    cursor = 0
    normalized_pages: list[dict] = []
    text_parts = []
    for idx, page in enumerate(pages, start=1):
        text = (page.text or "").strip()
        if not text:
            continue
        if text_parts:
            cursor += 2
        start = cursor
        text_parts.append(text)
        cursor += len(text)
        page.char_start = start
        page.char_end = cursor
        if page.page_number is None and page.slide_number is None:
            page.page_number = idx
        normalized_pages.append(asdict(page))
    return {"text": "\n\n".join(text_parts), "pages": normalized_pages}


def _single_page(text: str, *, section_title: str = "正文", metadata: dict | None = None) -> dict:
    return _build_document([ParsedPage(1, None, section_title, text or "", 0, 0, metadata or {})])


def parse_document(file_path: str) -> dict:
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".txt" or ext == ".md":
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            return _single_page(f.read(), section_title=os.path.basename(file_path), metadata={"file_type": ext})
    elif ext == ".pdf":
        if pypdf is None:
            return _single_page("pypdf not installed. Cannot parse PDF.", metadata={"parse_error": "missing_pypdf"})
        pages: list[ParsedPage] = []
        try:
            reader = pypdf.PdfReader(file_path)
            for idx, page in enumerate(reader.pages, start=1):
                page_text = page.extract_text() or ""
                pages.append(ParsedPage(idx, None, f"PDF page {idx}", page_text, 0, 0, {"file_type": ext}))
        except Exception as e:
            return _single_page(f"Error reading PDF: {e}", metadata={"parse_error": str(e)})
        return _build_document(pages)
    elif ext == ".docx":
        if docx is None:
            return _single_page("python-docx not installed. Cannot parse DOCX.", metadata={"parse_error": "missing_python_docx"})
        pages: list[ParsedPage] = []
        try:
            doc = docx.Document(file_path)
            section_title = os.path.basename(file_path)
            section_lines: list[str] = []
            page_no = 1
            for para in doc.paragraphs:
                value = para.text.strip()
                if not value:
                    continue
                style_name = getattr(getattr(para, "style", None), "name", "") or ""
                if style_name.lower().startswith("heading") and section_lines:
                    pages.append(ParsedPage(page_no, None, section_title, "\n".join(section_lines), 0, 0, {"file_type": ext, "style": style_name}))
                    page_no += 1
                    section_lines = []
                    section_title = value
                else:
                    if style_name.lower().startswith("heading"):
                        section_title = value
                    section_lines.append(value)
            if section_lines:
                pages.append(ParsedPage(page_no, None, section_title, "\n".join(section_lines), 0, 0, {"file_type": ext}))
        except Exception as e:
            return _single_page(f"Error reading DOCX: {e}", metadata={"parse_error": str(e)})
        return _build_document(pages)
    elif ext == ".pptx":
        if pptx is None:
            return _single_page("python-pptx not installed. Cannot parse PPTX.", metadata={"parse_error": "missing_python_pptx"})
        pages: list[ParsedPage] = []
        try:
            prs = pptx.Presentation(file_path)
            for idx, slide in enumerate(prs.slides, start=1):
                slide_lines = []
                for shape in slide.shapes:
                    if hasattr(shape, "text"):
                        value = (shape.text or "").strip()
                        if value:
                            slide_lines.append(value)
                title = slide_lines[0][:80] if slide_lines else f"Slide {idx}"
                pages.append(ParsedPage(idx, idx, title, "\n".join(slide_lines), 0, 0, {"file_type": ext}))
        except Exception as e:
            return _single_page(f"Error reading PPTX: {e}", metadata={"parse_error": str(e)})
        return _build_document(pages)
    else:
        return _single_page(f"Unsupported file type: {ext}", metadata={"parse_error": "unsupported_file_type", "file_type": ext})


def parse_text(file_path: str) -> str:
    return parse_document(file_path).get("text", "")

def chunk_text(text: str, max_length: int = 1000) -> list[str]:
    # Very basic chunking by double newlines or length
    paragraphs = re.split(r'\n\s*\n', text)
    chunks = []
    current_chunk = ""
    for para in paragraphs:
        if len(current_chunk) + len(para) < max_length:
            current_chunk += para + "\n\n"
        else:
            if current_chunk:
                chunks.append(current_chunk.strip())
            current_chunk = para + "\n\n"
    if current_chunk:
        chunks.append(current_chunk.strip())
    return chunks


def estimate_tokens(text: str) -> int:
    chinese_chars = len(re.findall(r"[\u4e00-\u9fff]", text or ""))
    latin_words = len(re.findall(r"[A-Za-z0-9_+#./-]+", text or ""))
    return max(1, int(chinese_chars * 0.7 + latin_words * 1.2))


def content_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", errors="ignore")).hexdigest()


def chunk_document(parsed: dict, max_length: int = 1000, overlap: int = 120) -> list[dict]:
    chunks: list[dict] = []
    ordinal = 0
    for page in parsed.get("pages") or []:
        text = (page.get("text") or "").strip()
        if not text:
            continue
        local_chunks = chunk_text(text, max_length=max_length)
        page_start = int(page.get("char_start") or 0)
        search_from = 0
        for local in local_chunks:
            if not local.strip():
                continue
            local_start = text.find(local, search_from)
            if local_start < 0:
                local_start = search_from
            local_end = local_start + len(local)
            search_from = max(0, local_end - overlap)
            ordinal += 1
            chunks.append(
                {
                    "ordinal": ordinal,
                    "page_number": page.get("page_number"),
                    "slide_number": page.get("slide_number"),
                    "section_title": page.get("section_title") or "",
                    "char_start": page_start + local_start,
                    "char_end": page_start + local_end,
                    "text": local,
                    "content_hash": content_hash(local),
                    "token_count": estimate_tokens(local),
                    "document_page_id": page.get("id"),
                }
            )
    if not chunks and parsed.get("text"):
        for idx, chunk in enumerate(chunk_text(parsed["text"], max_length=max_length), start=1):
            chunks.append(
                {
                    "ordinal": idx,
                    "page_number": idx,
                    "slide_number": None,
                    "section_title": "正文",
                    "char_start": 0,
                    "char_end": len(chunk),
                    "text": chunk,
                    "content_hash": content_hash(chunk),
                    "token_count": estimate_tokens(chunk),
                    "document_page_id": None,
                }
            )
    return chunks
