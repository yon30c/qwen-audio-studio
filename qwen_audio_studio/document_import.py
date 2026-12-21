from __future__ import annotations

import html
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree


class _TextHTMLParser(HTMLParser):
    _BLOCKS = {"address", "article", "blockquote", "br", "div", "h1", "h2", "h3", "h4", "li", "p", "section", "tr"}
    _IGNORED = {"script", "style", "noscript", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.ignored = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._IGNORED:
            self.ignored += 1
        elif not self.ignored and tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self._IGNORED and self.ignored:
            self.ignored -= 1
        elif not self.ignored and tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.ignored:
            self.parts.append(data)


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _read_text(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _xml_text(data: bytes, tags: set[str]) -> str:
    root = ElementTree.fromstring(data)
    pieces = []
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] in tags:
            value = "".join(element.itertext()).strip()
            if value:
                pieces.append(value)
    return "\n\n".join(pieces)


def _docx(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        return _xml_text(archive.read("word/document.xml"), {"p"})


def _odt(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        return _xml_text(archive.read("content.xml"), {"p", "h"})


def _epub(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        container = ElementTree.fromstring(archive.read("META-INF/container.xml"))
        rootfile = next((node.attrib.get("full-path") for node in container.iter() if node.tag.endswith("rootfile")), None)
        if not rootfile:
            raise ValueError("El EPUB no contiene un índice de lectura válido.")
        package = ElementTree.fromstring(archive.read(rootfile))
        manifest = {
            node.attrib["id"]: node.attrib["href"]
            for node in package.iter()
            if node.tag.endswith("item") and "id" in node.attrib and "href" in node.attrib
        }
        spine = next((node for node in package.iter() if node.tag.endswith("spine")), None)
        if spine is None:
            raise ValueError("El EPUB no contiene un orden de lectura válido.")
        base = Path(rootfile).parent
        chapters = []
        for itemref in spine:
            item = manifest.get(itemref.attrib.get("idref", ""))
            if not item:
                continue
            member = (base / item).as_posix()
            parser = _TextHTMLParser()
            parser.feed(archive.read(member).decode("utf-8", errors="replace"))
            chapters.append("".join(parser.parts))
        return "\n\n".join(chapters)


def _rtf(path: Path) -> str:
    raw = _read_text(path)
    raw = re.sub(r"\\'[0-9a-fA-F]{2}", lambda m: bytes([int(m.group()[2:], 16)]).decode("cp1252"), raw)
    raw = re.sub(r"\\u(-?\d+)\??", lambda m: chr(int(m.group(1)) % 65536), raw)
    raw = re.sub(r"\\(par|line)\b ?", "\n", raw)
    raw = re.sub(r"\\tab\b ?", "\t", raw)
    raw = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", raw)
    raw = re.sub(r"\\[^a-zA-Z]", "", raw)
    raw = raw.replace("{", "").replace("}", "")
    return raw


def extract_document_text(path: str | Path) -> str:
    """Extract readable text locally from supported document formats."""
    source = Path(path)
    suffix = source.suffix.lower()
    if suffix in {".txt", ".md", ".markdown", ".csv", ".log"}:
        text = _read_text(source)
    elif suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise RuntimeError("Falta el lector PDF. Reinstala la aplicación para habilitar la importación PDF.") from exc
        reader = PdfReader(str(source))
        text = "\n\n".join(page.extract_text() or "" for page in reader.pages)
        if not text.strip():
            raise ValueError("Este PDF no contiene texto seleccionable. Si es un escaneo, primero necesita OCR.")
    elif suffix == ".docx":
        text = _docx(source)
    elif suffix == ".odt":
        text = _odt(source)
    elif suffix == ".epub":
        text = _epub(source)
    elif suffix in {".html", ".htm", ".xhtml"}:
        parser = _TextHTMLParser()
        parser.feed(_read_text(source))
        text = "".join(parser.parts)
    elif suffix == ".rtf":
        text = _rtf(source)
    else:
        raise ValueError(f"Formato no compatible: {suffix or 'sin extensión'}")
    text = _clean(html.unescape(text))
    if not text:
        raise ValueError("No se encontró texto para importar en este archivo.")
    return text
