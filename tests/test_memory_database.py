
import tempfile
import unittest
from pathlib import Path

from nexus.memory.database import MemoryDatabase


class MemoryDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "memory.db"
        self.db = MemoryDatabase(self.database_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_create_and_load_conversation(self):
        conversation_id = self.db.create_conversation("Test")
        self.db.save_message(conversation_id, "user", "Hello")
        self.db.save_message(conversation_id, "assistant", "Greetings")

        messages = self.db.load_messages(conversation_id)

        self.assertEqual(
            [message["content"] for message in messages],
            ["Hello", "Greetings"],
        )

    def test_messages_persist_after_reopening_database(self):
        conversation_id = self.db.create_conversation("Persistent")
        self.db.save_message(conversation_id, "user", "Remember this")

        reopened = MemoryDatabase(self.database_path)
        messages = reopened.load_messages(conversation_id)

        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["content"], "Remember this")

    def test_delete_conversation(self):
        conversation_id = self.db.create_conversation()
        self.db.save_message(conversation_id, "user", "Temporary")

        self.assertTrue(self.db.delete_conversation(conversation_id))
        self.assertEqual(self.db.load_messages(conversation_id), [])
        self.assertFalse(self.db.delete_conversation(conversation_id))

    def test_reject_invalid_role(self):
        conversation_id = self.db.create_conversation()

        with self.assertRaises(ValueError):
            self.db.save_message(conversation_id, "system", "Invalid")

    def test_list_conversations(self):
        conversation_id = self.db.create_conversation("Test session")
        self.db.save_message(conversation_id, "user", "Hello")

        conversations = self.db.list_conversations()

        self.assertEqual(len(conversations), 1)
        self.assertEqual(conversations[0]["title"], "Test session")
        self.assertEqual(conversations[0]["message_count"], 1)


if __name__ == "__main__":
    unittest.main()
