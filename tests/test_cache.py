import threading
import time
import unittest

from core.cache import TTLLRUCache


class TestTTLLRUCache(unittest.TestCase):
    def test_set_get_and_none_value(self):
        cache = TTLLRUCache(max_size=10, default_ttl=5.0)
        self.assertEqual(cache.lookup("missing"), (False, None))

        cache.set("neg", None)
        self.assertEqual(cache.lookup("neg"), (True, None))
        self.assertIsNone(cache.get("neg", "fallback"))

    def test_lru_eviction(self):
        cache = TTLLRUCache(max_size=2, default_ttl=10.0)
        cache.set("a", 1)
        cache.set("b", 2)
        # Touch 'a' so 'b' becomes LRU
        self.assertEqual(cache.get("a"), 1)
        cache.set("c", 3)

        self.assertEqual(cache.lookup("a"), (True, 1))
        self.assertEqual(cache.lookup("b"), (False, None))
        self.assertEqual(cache.lookup("c"), (True, 3))

    def test_ttl_expiration(self):
        cache = TTLLRUCache(max_size=10, default_ttl=0.05)
        cache.set("k", "v")
        self.assertEqual(cache.get("k"), "v")
        time.sleep(0.08)
        self.assertEqual(cache.lookup("k"), (False, None))

    def test_delete_where(self):
        cache = TTLLRUCache(max_size=20, default_ttl=10.0)
        cache.set(("f1", 1), "a")
        cache.set(("f1", 2), "b")
        cache.set(("f2", 1), "c")
        removed = cache.delete_where(lambda k: k[0] == "f1")
        self.assertEqual(removed, 2)
        self.assertEqual(len(cache), 1)
        self.assertEqual(cache.get(("f2", 1)), "c")

    def test_thread_safety(self):
        cache = TTLLRUCache(max_size=64, default_ttl=5.0)
        errors = []

        def worker(tid):
            try:
                for i in range(200):
                    key = (tid, i % 32)
                    cache.set(key, i)
                    cache.lookup(key)
                    if i % 25 == 0:
                        cache.delete_where(lambda k: k[0] == tid and k[1] == 0)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertLessEqual(len(cache), 64)


if __name__ == "__main__":
    unittest.main()
