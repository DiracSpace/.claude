"""fastio.py: the BSON reader, the range splitter and the process pool."""
import datetime
import operator
import unittest
import uuid

import fixtures
from support import TempDirCase  # importing it also puts scripts/ on sys.path

import fastio

UTC = datetime.timezone.utc


class DecodeTests(TempDirCase):
    SAMPLE = {
        "text": "héllo",
        "small": 7,
        "big": 2**40,
        "ratio": 1.5,
        "flag": True,
        "nothing": None,
        "when": datetime.datetime(2026, 10, 26, 21, 36, 20, 123000, tzinfo=UTC),
        "id": uuid.UUID(int=5),
        "nested": {"a": 1, "b": ["x", {"c": 2}]},
    }

    def write_bson(self, docs) -> str:
        path = self.path("sample.bson")
        fixtures.write_bson(docs, path)
        return path

    def test_every_type_round_trips(self):
        path = self.write_bson([self.SAMPLE])
        buf = fastio.open_map(path)
        (start,) = fastio.document_starts(buf)
        doc = fastio.decode_document(buf, start)
        self.assertEqual(doc["text"], "héllo")
        self.assertEqual((doc["small"], doc["big"], doc["ratio"], doc["flag"], doc["nothing"]), (7, 2**40, 1.5, True, None))
        self.assertEqual(doc["when"], {"$date": "2026-10-26T21:36:20.123Z"})
        self.assertEqual(doc["id"], {"$uuid": str(uuid.UUID(int=5))})
        self.assertEqual(doc["nested"], {"a": 1, "b": ["x", {"c": 2}]})

    def test_field_reader_takes_only_what_it_is_asked_for(self):
        path = self.write_bson([self.SAMPLE])
        buf = fastio.open_map(path)
        read = fastio.field_reader(frozenset({b"when", b"nested"}))
        found = read(buf, 0)
        self.assertEqual(sorted(found), ["nested", "when"])
        self.assertEqual(found["when"], datetime.datetime(2026, 10, 26, 21, 36, 20, 123000, tzinfo=UTC), "dates stay datetimes")

    def test_field_names_match_without_regard_to_case(self):
        buf = fastio.open_map(self.write_bson([{"EventName": "X", "other": 1}]))
        self.assertEqual(fastio.field_reader(frozenset({b"eventname"}))(buf, 0), {"EventName": "X"})

    def test_a_date_out_of_range_is_not_a_crash(self):
        year_one = datetime.datetime(1, 1, 1, tzinfo=UTC)
        buf = fastio.open_map(self.write_bson([{"d": year_one}]))
        self.assertEqual(fastio.decode_document(buf, 0)["d"], {"$date": "0001-01-01T00:00:00.000Z"})

    def test_an_empty_file_has_no_documents(self):
        path = self.path("empty.bson")
        open(path, "wb").close()
        self.assertEqual(list(fastio.document_starts(fastio.open_map(path))), [])


class RangeTests(TempDirCase):
    def test_ranges_cover_the_file_on_document_boundaries(self):
        path = self.path("many.bson")
        fixtures.write_bson([{"n": i, "pad": "x" * 200} for i in range(500)], path)
        buf = fastio.open_map(path)
        starts = set(fastio.document_starts(buf))
        ranges = fastio.split_ranges(path, 10_000)
        self.assertGreater(len(ranges), 5)
        self.assertEqual(ranges[0][0], 0)
        self.assertEqual(ranges[-1][1], len(buf))
        for (_, end), (start, _) in zip(ranges, ranges[1:]):
            self.assertEqual(end, start)
        self.assertTrue(all(low in starts for low, _ in ranges))
        seen = [s for low, high in ranges for s in fastio.document_starts(buf, low, high)]
        self.assertEqual(seen, sorted(starts), "every document is read exactly once")

    def test_hits_are_found_inside_a_range(self):
        path = self.path("hits.bson")
        fixtures.write_bson([{"n": i, "tag": "needle" if i in (3, 250, 499) else "hay"} for i in range(500)], path)
        buf = fastio.open_map(path)
        found = []
        for low, high in fastio.split_ranges(path, 5_000):
            found += [fastio.decode_document(buf, s)["n"] for s in fastio.hit_document_starts(buf, _all(buf, b"needle", low, high), low)]
        self.assertEqual(found, [3, 250, 499])


def _all(buf, needle: bytes, low: int, high: int):
    position = buf.find(needle, low, high)
    while position >= 0:
        yield position
        position = buf.find(needle, position + 1, high)


class PoolTests(unittest.TestCase):
    def test_results_come_back_in_input_order(self):
        items = list(range(1, 9))
        weights = [fastio.PARALLEL_MIN_BYTES] * len(items)  # heavy enough to start the pool
        self.assertEqual(fastio.parallel_map(operator.neg, items, weights), [-i for i in items])

    def test_small_inputs_run_in_this_process(self):
        self.assertEqual(fastio.parallel_map(operator.neg, [1, 2, 3], [10, 10, 10]), [-1, -2, -3])

    def test_largest_first_does_not_reorder_results(self):
        items = [1, 2, 3]
        self.assertEqual(fastio.parallel_map(operator.neg, items, [fastio.PARALLEL_MIN_BYTES, 5, fastio.PARALLEL_MIN_BYTES * 2]), [-1, -2, -3])


if __name__ == "__main__":
    unittest.main()
