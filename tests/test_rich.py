"""Разбор «богатых» постов Telegram (claude_tg/rich.py). Запуск: python -m unittest tests/test_rich.py"""
import unittest
from types import SimpleNamespace

from claude_tg.rich import rich_of, rich_photos, rich_text

# Сокращённая структура реального поста канала (19-12-2026), на котором бот получил пустое сообщение
POST = {"blocks": [
    {"type": "heading", "text": {"type": "bold", "text": "Вышел TypeScript 7.1!"}, "size": 1},
    {"type": "paragraph", "text": ""},
    {"type": "paragraph", "text": "\n\nВ этом релизе появилась поддержка content mappers."},
    {"type": "photo", "photo": [
        {"file_id": "small", "width": 90, "height": 56},
        {"file_id": "big", "width": 562, "height": 350},
        {"file_id": "mid", "width": 320, "height": 199}]},
    {"type": "heading", "text": "Content mappers", "size": 2},
    {"type": "paragraph", "text": ["Зарегистрируйте их в ", {"type": "code", "text": "tsconfig.json"},
                                   " для ", {"type": "code", "text": ".vue"}, "."]},
    {"type": "video", "video": {"file_id": "v", "file_size": 6103038}, "caption": {"text": "Content mappers"}},
    {"type": "list", "items": [
        {"label": "•", "blocks": [{"type": "paragraph", "text": "Сборка быстрее на 17–54%."}]},
        {"label": "•", "blocks": [{"type": "paragraph", "text": "Памяти меньше на 27–49%."}]}]},
    {"type": "slideshow", "caption": {"text": "Производительность"}, "blocks": [
        {"type": "photo", "photo": [{"file_id": "s1", "width": 800, "height": 446}]},
        {"type": "photo", "photo": [{"file_id": "s2", "width": 800, "height": 446}]}]},
    {"type": "pre", "text": "npm install -D typescript"},
    {"type": "paragraph", "text": ["Подробнее: ",
                                   {"type": "text_link", "text": "в блоге", "url": "https://example.com/ts71"}]},
]}


class RichText(unittest.TestCase):
    def setUp(self):
        self.text = rich_text(POST)

    def test_headings_and_paragraphs(self):
        self.assertTrue(self.text.startswith("# Вышел TypeScript 7.1!"))
        self.assertIn("\n## Content mappers\n", self.text)
        self.assertIn("В этом релизе появилась поддержка content mappers.", self.text)
        self.assertNotIn("\n\n\n", self.text)

    def test_inline_code_and_links(self):
        self.assertIn("Зарегистрируйте их в `tsconfig.json` для `.vue`.", self.text)
        self.assertIn("Подробнее: в блоге (https://example.com/ts71)", self.text)

    def test_list_media_and_pre(self):
        self.assertIn("• Сборка быстрее на 17–54%.\n• Памяти меньше на 27–49%.", self.text)
        self.assertIn("[фото]", self.text)
        self.assertIn("[видео: Content mappers]", self.text)
        self.assertIn("[слайд-шоу: Производительность, 2 фото]", self.text)
        self.assertIn("```\nnpm install -D typescript\n```", self.text)

    def test_unknown_block_does_not_break(self):
        self.assertEqual(rich_text({"blocks": [{"type": "poll"}, {"type": "x", "text": "есть"}]}), "[poll]\nесть")


class RichPhotosAndDetect(unittest.TestCase):
    def test_largest_size_top_level_only(self):
        self.assertEqual(rich_photos(POST), ["big"])   # слайд-шоу не качаем, только пометка

    def test_photo_limit(self):
        many = {"blocks": [{"type": "photo", "photo": [{"file_id": f"p{i}", "width": 1, "height": 1}]}
                           for i in range(9)]}
        self.assertEqual(len(rich_photos(many)), 5)

    def test_rich_of(self):
        self.assertIs(rich_of(SimpleNamespace(api_kwargs={"rich_message": POST})), POST)
        self.assertIsNone(rich_of(SimpleNamespace(api_kwargs={})))
        self.assertIsNone(rich_of(SimpleNamespace(api_kwargs={"rich_message": {"blocks": []}})))
        self.assertIsNone(rich_of(SimpleNamespace()))


if __name__ == "__main__":
    unittest.main()
