"""Read small office attachments in a separate, bounded process."""
import io
import os
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree
import zipfile


def extract(data, suffix):
    process = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve()), suffix],
                             input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
    if process.returncode or not process.stdout:
        raise ValueError("unreadable document")
    return process.stdout.decode("utf-8")


def paragraphs(data, suffix):
    if suffix == ".docx":
        with zipfile.ZipFile(io.BytesIO(data)) as doc:
            entry = doc.getinfo("word/document.xml")
            if entry.file_size > 3_000_000:
                raise ValueError("document body too large")
            xml = doc.read(entry)
        if b"<!DOCTYPE" in xml.upper():
            raise ValueError("unsupported document XML")
        root = ElementTree.fromstring(xml)
        word = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        for paragraph in root.iter(word + "p"):
            yield "".join(node.text or "" for node in paragraph.iter(word + "t"))
    elif suffix == ".pdf":
        sys.path.insert(0, str(Path(__file__).parent / "vendor/pypdf-7.2.0-py3-none-any.whl"))
        from pypdf import PdfReader
        doc = PdfReader(io.BytesIO(data))
        if doc.is_encrypted or len(doc.pages) > 30:
            raise ValueError("unsupported PDF")
        for page in doc.pages:
            yield page.extract_text() or ""
    else:
        raise ValueError("unsupported format")


def reading_copy(text):
    """Render a short, legible reading copy with the original paragraph order."""
    from PIL import Image, ImageDraw, ImageFont
    paths = (os.environ.get("PAIMON_DOCUMENT_FONT", ""), "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
             "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "C:/Windows/Fonts/msyh.ttc")
    font = ImageFont.truetype(next(p for p in paths if Path(p).is_file()), 27)
    pages = []
    for paragraph in text.splitlines() or [""]:
        for start in range(0, max(1, len(paragraph)), 26):
            if not pages or y > 1080:
                if len(pages) == 8:
                    raise ValueError("reading copy too long")
                pages.append(Image.new("RGB", (840, 1188), "white"))
                canvas = ImageDraw.Draw(pages[-1])
                y = 68
            canvas.text((60, y), paragraph[start:start + 26], font=font, fill="black")
            y += 40
    buf = io.BytesIO()
    pages[0].save(buf, format="PDF", save_all=True, append_images=pages[1:], resolution=110)
    return buf.getvalue()


if __name__ == "__main__":
    if sys.platform.startswith("linux"):
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (320 << 20, 320 << 20))
        resource.setrlimit(resource.RLIMIT_CPU, (6, 7))
    raw = sys.stdin.buffer.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("large attachment")
    result = []
    size = 0
    for part in paragraphs(raw, sys.argv[1]):
        size += len(part) + 1
        if size > 100_000:
            raise ValueError("document text too long")
        result.append(part)
    sys.stdout.buffer.write("\n".join(result).strip().encode("utf-8"))
