import unittest
from systemstats import memory_stats

class MemoryDisplayTests(unittest.TestCase):
    def test_free_available_and_cache_are_distinct(self):
        ram,swap=memory_stats('MemTotal: 2000000 kB\nMemFree: 100000 kB\nMemAvailable: 1100000 kB\nBuffers: 50000 kB\nCached: 950000 kB\nSReclaimable: 50000 kB\nSwapTotal: 1000000 kB\nSwapFree: 750000 kB\n')
        self.assertEqual(ram['free'],100000*1024)
        self.assertEqual(ram['available'],1100000*1024)
        self.assertEqual(ram['buffers_cache'],1050000*1024)
        self.assertEqual(ram['used'],900000*1024)
        self.assertEqual(ram['percent'],45)
        self.assertEqual(swap['used'],250000*1024)
