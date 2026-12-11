"""FictionBook 2."""
from __future__ import annotations

import sys

from lxml import etree

from ..inline import Segment, extract, localname

NS = "http://www.gribuser.ru/xml/fictionbook/2.0"
BLOCKS = {"p", "v", "subtitle", "text-author", "td", "th"}
OPAQUE_INLINE = {"image", "code"}


def _q(name: str) -> str:
    return f"{{{NS}}}{name}"


def _is_opaque(el) -> bool:
    return localname(el) in OPAQUE_INLINE


class Fb2Book:
    def __init__(self, path, data: bytes | None = None):
        self.path = path
        if data is None:
            with open(path, "rb") as f:
                data = f.read()
        parser = etree.XMLParser(huge_tree=True, resolve_entities=False, no_network=True)
        try:
            self.tree = etree.fromstring(data, parser).getroottree()
        except etree.XMLSyntaxError as e:
            print(f"Внимание: FB2 содержит ошибки XML ({e}), пробую восстановить", file=sys.stderr)
            parser = etree.XMLParser(huge_tree=True, recover=True, resolve_entities=False, no_network=True)
            self.tree = etree.fromstring(data, parser).getroottree()
        self.root = self.tree.getroot()
        self._segments: list[Segment] | None = None

    def _title_info(self):
        return self.root.find(f"{_q('description')}/{_q('title-info')}")

    def segments(self) -> list[Segment]:
        if self._segments is not None:
            return self._segments
        segs: list[Segment] = []

        def add(el):
            s = extract(el, _is_opaque)
            if s is not None:
                segs.append(s)

        ti = self._title_info()
        if ti is not None:
            bt = ti.find(_q("book-title"))
            if bt is not None:
                add(bt)
            ann = ti.find(_q("annotation"))
            if ann is not None:
                for el in ann.iter():
                    if localname(el) in BLOCKS:
                        add(el)
        for body in self.root.findall(_q("body")):
            for el in body.iter():
                if localname(el) in BLOCKS:
                    add(el)
        self._segments = segs
        return segs

    def set_language(self, src: str, tgt: str) -> None:
        ti = self._title_info()
        if ti is None:
            return
        lang = ti.find(_q("lang"))
        if lang is None:
            lang = etree.SubElement(ti, _q("lang"))
        lang.text = tgt
        src_lang = ti.find(_q("src-lang"))
        if src_lang is None:
            src_lang = etree.Element(_q("src-lang"))
            src_lang.tail = lang.tail
            lang.addnext(src_lang)
        src_lang.text = src

    def save(self, path) -> None:
        self.tree.write(str(path), encoding="utf-8", xml_declaration=True)
