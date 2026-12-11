from pathlib import Path


def is_fb2_zip(path) -> bool:
    return str(path).lower().endswith(".fb2.zip")


def book_stem(path) -> tuple[Path, str]:
    """(путь без расширения, расширение результата): book.fb2.zip -> (book, .fb2)."""
    p = Path(path)
    if is_fb2_zip(p):
        return p.with_name(p.name[: -len(".fb2.zip")]), ".fb2"
    return p.with_suffix(""), p.suffix.lower()


def open_book(path):
    """Открывает книгу по расширению файла."""
    if is_fb2_zip(path):
        import zipfile
        from .fb2 import Fb2Book
        with zipfile.ZipFile(path) as z:
            name = next((n for n in z.namelist() if n.lower().endswith(".fb2")), None)
            if name is None:
                raise ValueError(f"В архиве {path} нет файла .fb2")
            return Fb2Book(path, data=z.read(name))
    suffix = Path(path).suffix.lower()
    if suffix == ".fb2":
        from .fb2 import Fb2Book
        return Fb2Book(path)
    if suffix == ".epub":
        from .epub import EpubBook
        return EpubBook(path)
    raise ValueError(f"Неподдерживаемый формат: {suffix} (нужен .fb2, .fb2.zip или .epub)")
