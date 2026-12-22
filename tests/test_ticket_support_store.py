import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from utils.ticket_support_store import SupportCardStore


class SupportCardStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "nested" / "support.sqlite3"

    def test_open_and_read_of_missing_store_are_lazy(self):
        with patch.dict(os.environ, {"DISCORD_SUPPORT_DB_PATH": str(self.path)}):
            store = SupportCardStore()
            self.assertEqual(store.path, self.path)
            self.assertIsNone(store.get(10))
            store.clear(10)
            self.assertFalse(self.path.parent.exists())

    def test_location_survives_a_new_store_and_can_be_replaced(self):
        store = SupportCardStore(self.path)
        store.put(10, 20)
        store.put(11, 30)
        other = SupportCardStore(self.path)
        self.assertEqual(other.get(10), 20)
        other.put(10, 21)
        self.assertEqual(store.get(10), 21)
        self.assertEqual(store.get(11), 30)
        other.clear(10)
        self.assertIsNone(store.get(10))
        self.assertEqual(store.get(11), 30)

    def test_metadata_only_and_unsigned_snowflake_round_trip(self):
        channel_id, message_id = 2**64 - 2, 2**64 - 1
        store = SupportCardStore(self.path)
        store.put(channel_id, message_id)
        self.assertEqual(store.get(channel_id), message_id)
        with closing(sqlite3.connect(self.path)) as db:
            columns = db.execute("PRAGMA table_info(support_card_locations)").fetchall()
            self.assertEqual([column[1] for column in columns], ["channel_id", "message_id"])
        with self.assertRaises(ValueError):
            store.put(10, 2**64)
        with self.assertRaises(ValueError):
            store.get(True)

    def test_threaded_calls_use_independent_connections(self):
        store = SupportCardStore(self.path)

        def store_location(channel_id):
            store.put(channel_id, channel_id + 1000)
            return store.get(channel_id)

        channels = list(range(100, 112))
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(store_location, channels)), [i + 1000 for i in channels])
