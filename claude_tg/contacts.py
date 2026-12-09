"""«Напиши человеку»: бот пишет людям в личку по поручению Алексея (ТЗ §15.3).

Как устроено:
  • Список людей. Попасть в него можно только по ссылке-приглашению t.me/<бот>?start=<секрет>
    (правило Telegram: бот не может первым написать тому, кто его не запускал; секрет — чтобы
    чужой «Старт» не превращал бота в канал спама Алексею).
  • Черновик. Ассистент зовёт MCP-инструмент contact_message — Алексею в тему приходит карточка
    с текстом и кнопками «Отправить / Отмена». Без нажатия ничего не уходит.
  • Срок. У черновика может быть время отправки: после «Отправить» текст ждёт в базе и уходит
    планировщиком без модели — Claude в этот момент не нужен.
  • Ответы людей пересылаются Алексею в TGChat с пометкой «от Карины». В сессии Claude
    они не попадают: это данные третьих лиц, а не команды.
"""
import logging
import secrets
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden, NetworkError

from . import render, schedule

log = logging.getLogger(__name__)

GREETING = ("Здравствуйте! Это Ардена, помощник Алексея. Через этот чат Алексей может передавать "
            "сообщения, а ответы отсюда приходят ему.")
REFUSAL = "Это личный помощник. Подключиться к нему можно только по приглашению."
LATE_NOTE = 300
RETRY_FOR = 3600          # отложенное при сбое сети повторяем в течение часа


class Contacts:
    def __init__(self, bot):
        self.b = bot

    # ---------- приглашение ----------
    def secret(self) -> str:
        s = self.b.store.kv_get("invite_secret")
        if not s:
            s = secrets.token_urlsafe(12).replace("-", "x").replace("_", "y")
            self.b.store.kv_set("invite_secret", s)
        return s

    def invite_link(self) -> str:
        return f"https://t.me/{self.b.username}?start={self.secret()}"

    # ---------- поиск по имени ----------
    def find(self, who: str):
        """→ строка contacts. ValueError с понятным текстом, если не нашли или несколько."""
        key = (who or "").strip().lstrip("@").casefold()
        if not key:
            raise ValueError("Не указано, кому писать.")
        rows = [r for r in self.b.store.contacts() if r["state"] == "active"]
        for test in (lambda r: r["name"].casefold() == key,
                     lambda r: (r["username"] or "").casefold() == key,
                     lambda r: (r["tg_name"] or "").casefold() == key,
                     lambda r: (r["tg_name"] or "").casefold().split(" ")[0] == key):
            hit = [r for r in rows if test(r)]
            if len(hit) == 1:
                return hit[0]
            if len(hit) > 1:
                raise ValueError(f"«{who}» подходит нескольким: " + ", ".join(self.label(r) for r in hit)
                                 + ". Уточните короткое имя (contact_rename).")
        raise ValueError(f"«{who}» нет в списке Ардены: человек ещё не подключался по приглашению. "
                         f"Ссылка-приглашение, которую Алексей перешлёт этому человеку: {self.invite_link()}")

    @staticmethod
    def label(r) -> str:
        extra = [x for x in (r["tg_name"] if r["tg_name"] != r["name"] else None,
                             f"@{r['username']}" if r["username"] else None) if x]
        return r["name"] + (f" ({', '.join(extra)})" if extra else "")

    def describe(self) -> str:
        rows = self.b.store.contacts()
        lines = [f"• {self.label(r)}{' — остановил бота' if r['state'] == 'blocked' else ''}" for r in rows]
        pend = self.b.store.out_pending()
        if pend:
            lines.append("\nЖдут:")
            for o in pend:
                c = self.b.store.contact(o["user_id"])
                when = schedule.fmt(o["due_at"], self.b.cfg.tz) if o["due_at"] else "сразу"
                st = "черновик" if o["state"] == "draft" else "отложено"
                lines.append(f"#{o['id']} {st}, {when} → {c['name'] if c else o['user_id']}: {o['text'][:60]}")
        lines.append(f"\nПриглашение: {self.invite_link()}")
        return ("Люди:\n" + "\n".join(lines)) if rows else "Список пуст.\n" + "\n".join(lines)

    # ---------- входящие от людей ----------
    async def on_private(self, msg) -> None:
        """Личка от не-владельца."""
        b = self.b
        if b.store.locked():
            return
        user = msg.from_user
        text = (msg.text or "").strip()
        c = b.store.contact(user.id)
        if text.startswith("/start"):
            payload = text.partition(" ")[2].strip()
            if c or (payload and secrets.compare_digest(payload, self.secret())):
                new = not c
                c = b.store.contact_upsert(user.id, user.first_name or user.username or str(user.id),
                                           user.full_name, user.username)
                await b.out.send(msg.chat.id, GREETING, html_mode=False)
                await self._to_owner(f"👤 {'Новый контакт' if new else 'Снова на связи'}: "
                                     f"<b>{render.esc(self.label(c))}</b>")
            else:
                await b.out.send(msg.chat.id, REFUSAL, html_mode=False)
            return
        if not c:
            return                                    # незнакомым молчим: не канал спама
        if c["state"] != "active":
            c = b.store.contact_update(user.id, state="active")
        head = f"💬 <b>{render.esc(c['name'])}</b>:"
        if msg.text:
            return await self._to_owner(f"{head}\n{render.esc(msg.text)}")
        chat, thread = self._tgchat()
        await b.out.send(chat, head + b.out.tag(chat), thread_id=thread)
        try:
            await b.out.call(b.app.bot.copy_message, chat_id=chat, from_chat_id=msg.chat.id,
                             message_id=msg.message_id, message_thread_id=thread,
                             disable_notification=b.out.silent())
        except Exception as e:
            log.warning("копия сообщения контакта: %s", e)
            await b.out.send(chat, "(вложение не переслалось)", thread_id=thread, html_mode=False)

    async def on_blocked(self, user_id):
        if self.b.store.contact(user_id):
            c = self.b.store.contact_update(user_id, state="blocked")
            await self._to_owner(f"🚫 {render.esc(c['name'])} остановил(а) бота — писать ему(ей) Ардена больше не может.")

    def _tgchat(self):
        t = self.b.store.topic_by_kind(self.b.cfg.home_chat_id, "tgchat")
        return (t["chat_id"], t["thread_id"]) if t else (self.b.cfg.owner_id, None)

    async def _to_owner(self, html_text):
        chat, thread = self._tgchat()
        await self.b.out.send(chat, html_text + self.b.out.tag(chat), thread_id=thread)

    # ---------- черновик ----------
    async def draft(self, who, text, due_at, chat, thread):
        """Карточка черновика Алексею. → строка outbox."""
        st = self.b.store
        c = self.find(who)
        for old in st.out_drafts(c["user_id"]):          # новый черновик тому же человеку заменяет прежний
            st.out_update(old["id"], state="cancelled")
            await self._card_edit(old, "✖ Заменён новым черновиком")
        o = st.out_add(c["user_id"], text, due_at)
        m = await self.b.out.send(chat, self._card_text(o, c), thread_id=thread, markup=self._card_kb(o))
        return st.out_update(o["id"], card_chat=chat, card_thread=thread, card_msg=m.message_id)

    async def send_now(self, who, text, due_at, chat, thread):
        """Текст уже согласован с Алексеем в разговоре (VS Code / терминал): без карточки с кнопками.
        Сразу — отправить и показать «✅ Отправлено»; со сроком — поставить в очередь с кнопкой отмены."""
        st = self.b.store
        c = self.find(who)
        o = st.out_add(c["user_id"], text, due_at)
        o = st.out_update(o["id"], card_chat=chat, card_thread=thread)
        if due_at:
            o = st.out_update(o["id"], state="scheduled")
            m = await self.b.out.send(chat, self._card_text(o, c, f"⏳ Отправлю {render.esc(schedule.fmt(due_at, self.b.cfg.tz))} МСК"),
                                      thread_id=thread, markup=self._card_kb(o))
            return st.out_update(o["id"], card_msg=m.message_id)
        if await self.send(o):
            o = st.out_get(o["id"])
            await self.b.out.send(chat, f"✅ <b>Отправлено — {render.esc(c['name'])}</b>, {render.esc(self.b.out.now_str())}\n\n"
                                  f"{render.to_html(text)}", thread_id=thread)
        return st.out_get(o["id"])

    def _card_text(self, o, c, status=None):
        when = (f"\n🕐 Отправка: {render.esc(schedule.fmt(o['due_at'], self.b.cfg.tz))} МСК"
                if o["due_at"] else "")
        tail = f"\n\n{status}" if status else ""
        return (f"✉ <b>{render.esc(c['name'] if c else str(o['user_id']))}</b> — черновик{when}\n\n"
                f"{render.to_html(o['text'])}{tail}")

    @staticmethod
    def _card_kb(o):
        b = InlineKeyboardButton
        if o["state"] == "draft":
            return InlineKeyboardMarkup([[b("📤 Отправить", callback_data=f"ob:go:{o['id']}"),
                                          b("✖ Отмена", callback_data=f"ob:no:{o['id']}")]])
        if o["state"] == "scheduled":
            return InlineKeyboardMarkup([[b("✖ Отменить отправку", callback_data=f"ob:no:{o['id']}")]])
        return None

    async def _card_edit(self, o, status):
        if not o["card_msg"]:
            return
        c = self.b.store.contact(o["user_id"])
        try:
            await self.b.out.edit(self._card_text(o, c, status), chat_id=o["card_chat"], message_id=o["card_msg"],
                                  markup=self._card_kb(o))
        except Exception as e:
            log.warning("карточка #%s: %s", o["id"], e)

    async def on_button(self, cq, action, oid):
        st = self.b.store
        o = st.out_get(oid)
        if not o:
            return await cq.answer("Черновик не найден.")
        if action == "no":
            if o["state"] not in ("draft", "scheduled"):
                return await cq.answer("Уже не актуально.")
            o = st.out_update(oid, state="cancelled")
            await self._card_edit(o, "✖ Отменено")
            return await cq.answer("Отменено")
        if action == "go":
            if o["state"] != "draft":
                return await cq.answer("Уже не черновик.")
            if o["due_at"] and o["due_at"] > time.time():
                o = st.out_update(oid, state="scheduled")
                await self._card_edit(o, f"⏳ Отправлю {render.esc(schedule.fmt(o['due_at'], self.b.cfg.tz))} МСК")
                return await cq.answer("Отправлю в срок")
            await cq.answer("Отправляю…")
            return await self.send(o)
        await cq.answer()

    # ---------- отправка ----------
    async def send(self, o, late=0):
        """Отправить человеку. Ошибка — в карточку и Алексею, без повторов."""
        st, b = self.b.store, self.b
        c = st.contact(o["user_id"])
        try:
            if not c or c["state"] != "active":
                raise RuntimeError("человек остановил бота или удалён из списка")
            for ch in render.split_markdown(o["text"]):
                await b.out.send(o["user_id"], render.to_html(ch), silent=False)
        except Exception as e:
            if (isinstance(e, NetworkError) and not isinstance(e, BadRequest) and o["state"] == "scheduled"
                    and time.time() - o["due_at"] < RETRY_FOR):
                log.warning("отложенное #%s: сеть (%s) — повторю на следующем тике", o["id"], e)
                return False                          # остаётся scheduled — планировщик повторит
            if isinstance(e, Forbidden) and c:
                st.contact_update(c["user_id"], state="blocked")
            o = st.out_update(o["id"], state="failed", error=str(e)[:300])
            await self._card_edit(o, f"⚠ Не отправлено: {render.esc(str(e)[:200])}")
            if o["card_chat"]:
                await b.out.send(o["card_chat"], f"⚠ Не отправлено — {render.esc(c['name'] if c else '?')}: "
                                 f"{render.esc(str(e)[:200])}", thread_id=o["card_thread"])
            return False
        o = st.out_update(o["id"], state="sent", sent_at=int(time.time()))
        note = f" (опоздало на {int(late // 60)} мин — бот был недоступен)" if late > LATE_NOTE else ""
        await self._card_edit(o, f"✅ Отправлено {render.esc(b.out.now_str())}{note}")
        if o["due_at"] and o["card_chat"]:              # отложенное — заметное сообщение, карточка могла уехать вверх
            await b.out.send(o["card_chat"], f"✅ Отправлено — {render.esc(c['name'])}: «{render.esc(o['text'][:80])}»{note}",
                             thread_id=o["card_thread"])
        return True

    async def tick(self, now):
        """Из планировщика: отложенные, у которых наступил срок."""
        for o in self.b.store.out_due(now):
            try:
                await self.send(o, late=now - o["due_at"])
            except Exception:
                log.exception("отложенное сообщение #%s", o["id"])
