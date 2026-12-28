"""The baselines do the ordinary operations; their behaviour under faults is what the runs measure."""
import shutil
import tempfile
import unittest
from pathlib import Path

from memlab import adapters
from memlab.facts import FactSource

NAMES = ["md-folder", "md-file", "sqlite-fts5"]


class Baselines(unittest.TestCase):
    def test_save_search_listing_change_delete(self):
        for name in NAMES:
            with self.subTest(name=name):
                folder = Path(tempfile.mkdtemp())
                self.addCleanup(shutil.rmtree, folder)
                system = adapters.get(name)(folder)
                system.prepare()
                self.addCleanup(system.procs.kill_all)
                client = system.open_client("a")
                old, other, new = FactSource(1).many(3)
                ack = client.save(old, 10)
                self.assertTrue(client.save(other, 10).ok)
                self.assertEqual(client.search(old.question, 10, 10)[0].lstrip("- "), old.sentence)
                self.assertEqual(client.listing(old.token), 1)
                changed = client.change(ack, new, 10)
                self.assertTrue(changed.ok, changed.error)
                self.assertEqual((client.listing(old.token), client.listing(new.token)), (0, 1))
                self.assertTrue(client.delete(changed, 10).ok)
                self.assertEqual((client.listing(new.token), client.listing(other.token)), (0, 1))
                self.assertFalse(client.delete(changed, 10).ok, "an error answer is not swallowed")
                client.close()
                client = system.open_client("b")
                self.assertEqual(client.listing(other.token), 1)
                client.close()
