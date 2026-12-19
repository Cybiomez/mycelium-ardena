"""«Богатые» посты Telegram (rich message): разбор блоков в обычный текст.

Новый формат постов каналов: вместо text/caption у сообщения поле `rich_message` с блоками
(заголовки, абзацы, списки, фото, видео, слайд-шоу, код). python-telegram-bot 22.8 поля не знает
и кладёт его в `msg.api_kwargs`. Без разбора такой пост доходил до сессии пустым (19-12-2026).
Модуль без Telegram и сети: на входе словарь, на выходе текст и file_id фото.
"""

MAX_PHOTOS = 5  # больше фото из одного поста не качаем: сессии хватит текста и пары картинок


def rich_of(msg) -> dict | None:
    """Блоки поста, если сообщение в новом формате; иначе None."""
    rich = getattr(msg, "rich_message", None)  # если библиотека однажды узнает поле
    if rich is None:
        rich = (getattr(msg, "api_kwargs", None) or {}).get("rich_message")
    if rich is not None and not isinstance(rich, dict):
        rich = rich.to_dict() if hasattr(rich, "to_dict") else None
    return rich if isinstance(rich, dict) and rich.get("blocks") else None


def inline(t) -> str:
    """Текст блока: строка, объект {type, text, url?} или список из них."""
    if t is None:
        return ""
    if isinstance(t, str):
        return t
    if isinstance(t, list):
        return "".join(inline(x) for x in t)
    if isinstance(t, dict):
        s = inline(t.get("text", ""))
        kind = t.get("type")
        if kind in ("code", "pre"):
            return f"`{s}`" if s else ""
        url = t.get("url")
        if url and url != s:
            return f"{s} ({url})" if s else url
        return s
    return ""


def _caption(b: dict) -> str:
    cap = b.get("caption")
    if isinstance(cap, dict):
        return inline(cap.get("text")).strip()
    return inline(cap).strip()


def _media_mark(kind: str, b: dict) -> str:
    names = {"video": "видео", "animation": "анимация", "audio": "аудио", "document": "файл",
             "photo": "фото", "slideshow": "слайд-шоу"}
    cap = _caption(b)
    extra = ""
    if kind == "slideshow":
        n = len(b.get("blocks") or [])
        extra = f", {n} фото" if n else ""
    return f"[{names.get(kind, kind)}{': ' + cap if cap else ''}{extra}]"


def _lines(blocks, indent: str = "") -> list[str]:
    out = []
    for b in blocks or []:
        if not isinstance(b, dict):
            continue
        kind = b.get("type")
        if kind == "heading":
            s = inline(b.get("text")).strip()
            if s:
                out.append("")
                out.append(f"{indent}{'#' * max(1, min(int(b.get('size') or 1), 6))} {s}")
        elif kind == "paragraph":
            s = inline(b.get("text")).strip()
            if s:
                out.append(indent + s)
        elif kind == "list":
            for item in b.get("items") or []:
                label = (item.get("label") or "-").strip() or "-"
                sub = _lines(item.get("blocks"), indent + "  ")
                first = sub[0].strip() if sub else ""
                out.append(f"{indent}{label} {first}".rstrip())
                out.extend(sub[1:])
        elif kind == "pre":
            code = inline(b.get("text")).rstrip("\n")
            lang = b.get("language") or ""
            out.append(f"{indent}```{lang}")
            out.extend(indent + line for line in code.split("\n"))
            out.append(f"{indent}```")
        elif kind in ("blockquote", "quote"):
            inner = _lines(b.get("blocks"), "") if b.get("blocks") else [inline(b.get("text")).strip()]
            out.extend(f"{indent}> {line}" if line else f"{indent}>" for line in inner)
        elif kind in ("photo", "video", "animation", "audio", "document", "slideshow"):
            out.append(indent + _media_mark(kind, b))
        elif b.get("blocks"):
            out.extend(_lines(b["blocks"], indent))
        else:
            s = inline(b.get("text")).strip()
            out.append(f"{indent}{s}" if s else f"{indent}[{kind}]")
    return out


def rich_text(rich: dict) -> str:
    """Пост целиком обычным текстом: заголовки с #, списки с маркерами, код в обратных кавычках."""
    text = "\n".join(_lines(rich.get("blocks")))
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text.strip()


def rich_photos(rich: dict, limit: int = MAX_PHOTOS) -> list[str]:
    """file_id самого крупного размера у каждого фото верхнего уровня поста (слайд-шоу — пометкой)."""
    ids = []
    for b in rich.get("blocks") or []:
        if isinstance(b, dict) and b.get("type") == "photo" and b.get("photo"):
            sizes = [p for p in b["photo"] if isinstance(p, dict) and p.get("file_id")]
            if sizes:
                best = max(sizes, key=lambda p: (p.get("width") or 0) * (p.get("height") or 0))
                ids.append(best["file_id"])
    return ids[:limit]
