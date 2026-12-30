"""Offline coverage: real handlers and SQLite, synthetic Telegram and Firestore."""
import asyncio
import sqlite3
import sys
import unittest
from contextlib import closing, redirect_stdout
from importlib import import_module
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from src.bot.store.db import DBConfig, ensure_db


def load_modules():
    # Stub external SDKs and unrelated handler dependencies at the import boundary.
    stubs = {name: Mock() for name in (
        "yaml", "dotenv", "telegram", "telegram.ext", "src.bot.router",
        "src.bot.services.firestore_sync_service",
        "src.bot.services.history_presenter", "src.bot.services.time_service",
        "src.bot.store.repos.segment_repo", "src.bot.store.repos.session_attribute_repo",
        "src.bot.store.repos.session_repo", "src.bot.store.repos.tag_repo",
        "src.bot.ui.chat_cleanup",
    )}
    stubs["telegram"].InlineKeyboardButton = lambda text, **kw: SimpleNamespace(text=text, **kw)
    stubs["telegram"].InlineKeyboardMarkup = lambda rows: rows
    with patch.dict(sys.modules, stubs):
        return import_module("src.bot.main"), import_module("src.bot.handlers.records")


main, records = load_modules()


class StartupTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "checkout"
        self.entry = self.root / "src" / "bot" / "main.py"
        self.entry.parent.mkdir(parents=True)
        self.db = self.base / "sample.sqlite"

    def test_invalid_owner_does_not_enable_sync(self):
        for raw in (None, "", "0", "ab12", "-1", "1_2", "１", "1" * 100):
            with self.subTest(raw=raw):
                self.assertIsNone(main._parse_owner_id(raw))
        self.assertEqual(main._parse_owner_id(" 123 "), 123)

    def test_root_without_dotenv(self):
        with patch.object(main, "__file__", str(self.entry)):
            self.assertEqual(main._project_root(), self.root)

    def test_ignore_unrelated_dotenv(self):
        (self.base / ".env").touch()
        (self.root / "src" / ".env").touch()
        with patch.object(main, "__file__", str(self.entry)):
            self.assertEqual(main._project_root(), self.root)

    def test_startup_uses_project_paths_with_environment_only(self):
        fake_env = {"BOT_TOKEN": "synthetic", "OWNER_USER_ID": "123"}
        settings = {"app": {"data_dir": "data", "db_filename": "sample.sqlite"}}
        with (
            patch.object(main, "__file__", str(self.entry)),
            patch.object(main, "os", SimpleNamespace(getenv=fake_env.get)),
            patch.object(main, "load_dotenv") as dotenv,
            patch.object(main, "load_settings", return_value=settings) as load_settings,
            patch.object(main, "load_activities", return_value={}) as load_activities,
            patch.object(main, "ensure_db") as init_db,
            patch.object(main, "Application") as application,
            patch.object(main, "_run_bot", new_callable=AsyncMock),
            redirect_stdout(StringIO()),
        ):
            app = application.builder.return_value.token.return_value.build.return_value
            app.bot_data = {}
            asyncio.run(main._main_async())
        dotenv.assert_called_once_with(self.root / ".env")
        load_settings.assert_called_once_with(self.root)
        load_activities.assert_called_once_with(self.root)
        self.assertEqual(init_db.call_args.args[0].db_path, self.root / "data" / "sample.sqlite")
        self.assertEqual(app.bot_data["owner_user_id"], 123)

    def test_project_migrations_run_once(self):
        migrations = main._project_root() / "src" / "bot" / "store" / "migrations"
        cfg = DBConfig(self.db, migrations / "001_init.sql")
        expected = sorted(p.name for p in migrations.glob("*.sql"))
        self.assertIn("005_bidirectional_sync.sql", expected)
        ensure_db(cfg)
        ensure_db(cfg)
        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute("SELECT name FROM schema_migrations ORDER BY name")
            self.assertEqual([row[0] for row in rows], expected)
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_failed_alter_rolls_back_and_can_retry(self):
        first = self.base / "001.sql"
        first.write_text("CREATE TABLE sample (id INTEGER);")
        second = self.base / "002.sql"
        alter = "ALTER TABLE sample ADD COLUMN label TEXT;"
        second.write_text(alter + " INSERT INTO missing VALUES (1);")
        cfg = DBConfig(self.db, first)
        with self.assertRaises(sqlite3.OperationalError):
            ensure_db(cfg)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT name FROM schema_migrations").fetchall(), [(first.name,)])
            self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(sample)")], ["id"])
        second.write_text(alter)
        ensure_db(cfg)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(sample)")], ["id", "label"])

    def test_failed_ledger_insert_also_rolls_back_schema(self):
        script = self.base / "001.sql"
        cfg = DBConfig(self.db, script)
        ensure_db(cfg)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("CREATE TRIGGER reject_write BEFORE INSERT ON schema_migrations "
                         "BEGIN SELECT RAISE(ABORT, 'test failure'); END;")
        script.write_text("CREATE TABLE sample (id INTEGER);")
        with self.assertRaises(sqlite3.IntegrityError):
            ensure_db(cfg)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("PRAGMA table_info(sample)").fetchall(), [])


class SyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = SimpleNamespace(id=123)
        self.chat = SimpleNamespace(type="private", id=123)
        self.query = SimpleNamespace(from_user=self.user, data="records:sync_firestore",
                                     message=None, answer=AsyncMock(), edit_message_text=AsyncMock())
        self.update = SimpleNamespace(effective_user=self.user, effective_chat=self.chat,
                                      callback_query=self.query, message=None)
        self.context = SimpleNamespace(user_data={}, bot_data={
            "owner_user_id": 123, "db_path": "fake.sqlite", "root": "fake",
            "settings": {"app": {"timezone": "UTC"}, "ui": {"time_format": "%H:%M"}},
        })
        sync = patch.object(records, "sync_sqlite_to_firestore")
        self.sync = sync.start()
        self.addCleanup(sync.stop)

    async def assert_blocked(self):
        await records.on_records_callback(self.update, self.context)
        self.sync.assert_not_called()
        self.query.edit_message_text.assert_not_awaited()
        self.assertTrue(self.query.answer.await_args.kwargs["show_alert"])

    async def test_missing_or_invalid_owner_disables_sync(self):
        del self.context.bot_data["owner_user_id"]
        await self.assert_blocked()
        for owner in (None, 0, -1, "123"):
            with self.subTest(owner=owner):
                self.context.bot_data["owner_user_id"] = owner
                await self.assert_blocked()

    async def test_old_button_after_owner_change(self):
        self.context.bot_data["owner_user_id"] = 456
        await self.assert_blocked()

    async def test_actor_and_chat_must_both_match(self):
        self.user.id = 456
        await self.assert_blocked()
        self.user.id, self.chat.id = 123, 456
        await self.assert_blocked()

    async def test_group_or_missing_chat_is_rejected(self):
        self.chat.type = "group"
        await self.assert_blocked()
        self.update.effective_chat = None
        await self.assert_blocked()

    async def test_owner_private_chat_invokes_service_once(self):
        await records.on_records_callback(self.update, self.context)
        self.sync.assert_called_once_with("fake.sqlite", root="fake", default_timezone="UTC")
        self.assertIn("同步完成", self.query.edit_message_text.await_args.args[0])

    async def test_sync_error_does_not_echo_server_details(self):
        self.sync.side_effect = RuntimeError("private-server-detail")
        await records.on_records_callback(self.update, self.context)
        message = self.query.edit_message_text.await_args.args[0]
        self.assertIn("同步失敗", message)
        self.assertNotIn("private-server-detail", message)

    async def test_button_visibility_and_navigation(self):
        def has_sync(rows):
            return any(button.callback_data == "records:sync_firestore"
                       for row in rows for button in row)

        self.assertFalse(has_sync(records.build_records_root_kb()))
        self.assertFalse(has_sync(records.build_records_result_kb()))
        self.query.data = "records:back_root"
        for owner, visible in [(123, True), (456, False), (None, False)]:
            with self.subTest(owner=owner):
                self.context.bot_data["owner_user_id"] = owner
                await records.on_records_callback(self.update, self.context)
                rows = self.query.edit_message_text.await_args.kwargs["reply_markup"]
                self.assertEqual(has_sync(rows), visible)
        self.sync.assert_not_called()
