"""EPUB 2/3: zip с XHTML-главами, OPF и (опционально) NCX."""
from __future__ import annotations

import html.entities
import posixpath
import re
import sys
import zipfile

from lxml import etree

from ..inline import Segment, extract, has_letters, localname

XHTML_TYPES = {"application/xhtml+xml", "text/html"}
NCX_TYPE = "application/x-dtbncx+xml"
DC_NS = "http://purl.org/dc/elements/1.1/"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

# Элементы, которые могут быть «абзацем». Берём только листовые: без вложенных кандидатов.
BLOCKS = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "dt", "dd", "td", "th",
    "caption", "figcaption", "blockquote", "div", "address", "center",
    "section", "article", "aside", "header", "footer", "figure", "title",
}
SKIP = {"pre", "code", "script", "style", "svg", "math", "head"}
# Внутри абзаца эти элементы переносятся как есть (не переводятся)
OPAQUE_INLINE = {"img", "br", "hr", "svg", "math", "code", "kbd", "samp", "script", "style", "pre",
                 "image", "object", "iframe", "video", "audio", "input"}
# Элементы, разделяющие «свободный» текст внутри неконечного блока
STRUCTURAL = BLOCKS | SKIP | {"ul", "ol", "dl", "table", "thead", "tbody", "tfoot", "tr", "hr",
                              "nav", "form", "fieldset", "hgroup", "main", "details", "summary", "body"}

XML_ENTITIES = {b"amp", b"lt", b"gt", b"quot", b"apos"}
ENTITY_RE = re.compile(rb"&([A-Za-z][A-Za-z0-9]*);")


def _fix_entities(data: bytes) -> bytes:
    """HTML-сущности (&nbsp; &mdash; …) не определены в XML без DTD — заменяем на числовые.

    Работаем с байтами, не перекодируя файл: имена сущностей — ASCII, поэтому это безопасно
    для UTF-8, windows-1251 и других ASCII-совместимых кодировок.
    """
    def sub(m):
        name = m.group(1)
        if name in XML_ENTITIES:
            return m.group(0)
        cp = html.entities.name2codepoint.get(name.decode("ascii"))
        return b"&#%d;" % cp if cp else m.group(0)
    return ENTITY_RE.sub(sub, data)


def _parse_xml(data: bytes, name: str):
    parser = etree.XMLParser(huge_tree=True, resolve_entities=False, no_network=True, load_dtd=False)
    data = _fix_entities(data)
    try:
        return etree.fromstring(data, parser).getroottree()
    except etree.XMLSyntaxError as e:
        print(f"Внимание: {name}: ошибки XML ({e}), пробую восстановить", file=sys.stderr)
        parser = etree.XMLParser(huge_tree=True, recover=True, resolve_entities=False,
                                 no_network=True, load_dtd=False)
        return etree.fromstring(data, parser).getroottree()


def _is_opaque(el) -> bool:
    return localname(el) in OPAQUE_INLINE


def _has_block_inside(el) -> bool:
    return any(localname(d) in BLOCKS for d in el.iterdescendants())


def _add_text(target, text: str) -> None:
    if len(target):
        target[-1].tail = (target[-1].tail or "") + text
    else:
        target.text = (target.text or "") + text


def _wrap_loose(parent) -> list:
    """Находит «свободный» текст в неконечном блоке (<li>Текст<ul>…</ul></li>,
    <blockquote>Строка<p>…</p></blockquote>) и возвращает элементы-абзацы для него.
    Если такой текст — это ровно один встроенный элемент (как <a> в оглавлении), берём его;
    иначе оборачиваем текст в <span>."""
    ns = etree.QName(parent).namespace
    items: list = []
    if parent.text:
        items.append(parent.text)
    for ch in list(parent):
        tail, ch.tail = ch.tail, None
        parent.remove(ch)
        items.append(ch)
        if tail:
            items.append(tail)
    parent.text = None

    found = []
    group: list = []

    def flush():
        if not group:
            return
        text = "".join(x if isinstance(x, str) else
                       ("".join(x.itertext()) if isinstance(x.tag, str) else "") for x in group)
        elems = [x for x in group if not isinstance(x, str)]
        if not has_letters(text):
            for x in group:
                _add_text(parent, x) if isinstance(x, str) else parent.append(x)
        elif (len(elems) == 1 and isinstance(elems[0].tag, str)
              and localname(elems[0]) not in OPAQUE_INLINE
              and all(not x.strip() for x in group if isinstance(x, str))):
            for x in group:
                _add_text(parent, x) if isinstance(x, str) else parent.append(x)
            found.append(elems[0])
        else:
            span = etree.Element(f"{{{ns}}}span" if ns else "span")
            for x in group:
                _add_text(span, x) if isinstance(x, str) else span.append(x)
            parent.append(span)
            found.append(span)
        group.clear()

    for x in items:
        if not isinstance(x, str) and isinstance(x.tag, str) and (
                localname(x) in STRUCTURAL or _has_block_inside(x)):
            flush()
            parent.append(x)
        else:
            group.append(x)
    flush()
    return found


def _in_skip(el) -> bool:
    for anc in el.iterancestors():
        if localname(anc) in SKIP:
            return True
    return False


class EpubBook:
    def __init__(self, path):
        self.path = path
        with zipfile.ZipFile(path) as z:
            self.infos = z.infolist()
            self.data = {i.filename: z.read(i.filename) for i in self.infos}
        self.trees: dict[str, etree._ElementTree] = {}  # изменённые файлы
        container = _parse_xml(self.data["META-INF/container.xml"], "container.xml")
        rootfile = next(el for el in container.iter() if localname(el) == "rootfile")
        self.opf_path = rootfile.get("full-path")
        self.opf = _parse_xml(self.data[self.opf_path], self.opf_path)
        self.trees[self.opf_path] = self.opf
        self._segments: list[Segment] | None = None

    def _href(self, href: str) -> str:
        base = posixpath.dirname(self.opf_path)
        from urllib.parse import unquote
        return posixpath.normpath(posixpath.join(base, unquote(href.split("#")[0])))

    def _documents(self):
        """Порядок: главы по spine, затем прочие XHTML (оглавление nav), затем NCX."""
        manifest = {}
        for item in self.opf.iter():
            if localname(item) == "item":
                manifest[item.get("id")] = (self._href(item.get("href", "")), item.get("media-type", ""))
        ordered: list[str] = []
        for ref in self.opf.iter():
            if localname(ref) == "itemref":
                path, mt = manifest.get(ref.get("idref"), (None, None))
                if path and mt in XHTML_TYPES and path not in ordered:
                    ordered.append(path)
        for path, mt in manifest.values():
            if mt in XHTML_TYPES and path not in ordered:
                ordered.append(path)
        ncx = [p for p, mt in manifest.values() if mt == NCX_TYPE]
        return [p for p in ordered if p in self.data], [p for p in ncx if p in self.data]

    def segments(self) -> list[Segment]:
        if self._segments is not None:
            return self._segments
        segs: list[Segment] = []

        def add(el):
            s = extract(el, _is_opaque)
            if s is not None:
                segs.append(s)

        for el in self.opf.iter():
            if isinstance(el.tag, str) and el.tag == f"{{{DC_NS}}}title":
                add(el)
                break

        xhtml, ncx = self._documents()
        for path in xhtml:
            tree = _parse_xml(self.data[path], path)
            self.trees[path] = tree
            root = tree.getroot()
            # Свободный текст в неконечных блоках превращаем в отдельные «абзацы»
            loose: list = []
            for el in list(root.iter()):
                if (localname(el) in BLOCKS | {"body"} and not _in_skip(el)
                        and _has_block_inside(el)):
                    loose.extend(_wrap_loose(el))
            loose_ids = {id(x) for x in loose}
            for el in root.iter():
                if id(el) in loose_ids:
                    add(el)
                    continue
                name = localname(el)
                head_title = name == "title" and localname(el.getparent()) == "head"
                if name not in BLOCKS or (_in_skip(el) and not head_title):
                    continue
                if _has_block_inside(el):
                    continue  # не листовой блок — переведутся вложенные
                add(el)
        for path in ncx:
            tree = _parse_xml(self.data[path], path)
            self.trees[path] = tree
            for el in tree.getroot().iter():
                if localname(el) == "text":
                    add(el)
        self._segments = segs
        return segs

    def set_language(self, src: str, tgt: str) -> None:
        for el in self.opf.iter():
            if isinstance(el.tag, str) and el.tag == f"{{{DC_NS}}}language":
                el.text = tgt
        for path, tree in self.trees.items():
            root = tree.getroot()
            if localname(root) == "html":
                if root.get(XML_LANG) is not None or root.get("lang") is None:
                    root.set(XML_LANG, tgt)
                if root.get("lang") is not None:
                    root.set("lang", tgt)

    def save(self, path) -> None:
        with zipfile.ZipFile(path, "w") as z:
            if "mimetype" in self.data:
                z.writestr(zipfile.ZipInfo("mimetype"), self.data["mimetype"], compress_type=zipfile.ZIP_STORED)
            for info in self.infos:
                name = info.filename
                if name == "mimetype":
                    continue
                if name in self.trees:
                    content = etree.tostring(self.trees[name], encoding="utf-8", xml_declaration=True)
                else:
                    content = self.data[name]
                z.writestr(name, content, compress_type=zipfile.ZIP_DEFLATED)
