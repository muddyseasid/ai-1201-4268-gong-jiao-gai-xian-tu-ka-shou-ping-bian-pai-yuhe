import json
from pathlib import Path
from unittest import TestCase

from detourbrief.schema import DetourInquiry, DetourPoster, CorridorReview
from detourbrief.corridor_balance import service
from detourbrief.corridor_balance import decisions as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'live_detour_posters.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['corridor_balance']
BASE_FACTS = ('commute_stops', 'notice_at', 'commute_at')
CLOCK = DATA['demand']['at']


def incoming(at=CLOCK, **route_data):
    request = DATA['demand'] | {'at': at, 'facts': {name: value for name, value in DATA['demand']['facts'].items()
                                                    if name in BASE_FACTS} | route_data}
    return CorridorReview(DetourInquiry.parse(request))



def ready(values, **request):
    frame = incoming(**request)
    frame.candidate_posters['option'] = DetourPoster('option','candidate','north',values)
    return frame


class TestBusinessRules(TestCase):
    def test_reject_duplicate_references(self):
        # TRAP-14: same sheet has two competing updates for a single business key.
        updates = [ROWS[0], ROWS[0]]
        stored, denied = service.apply_patch([], updates, 1)
        self.assertEqual(stored, [])
        self.assertEqual([row['code'] for row in denied], ['duplicate_patch_key'] * 2)

    def test_all_supplied_rows_round_trip(self):
        stored, denied = service.apply_patch([], ROWS, 1)
        self.assertEqual(denied, [])
        self.assertEqual(len(stored), len(ROWS))
        actual = [type(row['ref']) for row in stored]
        self.assertEqual(actual, [str] * len(ROWS))

    def test_tombstone_writes_one_record(self):
        stored, _ = service.apply_patch([], ROWS, 1)
        after, denied = service.apply_patch(stored, [{'ref': ROWS[0]['ref'], 'delete': True}], 2)
        self.assertEqual(denied, [])
        self.assertEqual(len(after), len(stored) - 1)
        self.assertNotIn(ROWS[0]['ref'], {row['ref'] for row in after})


    def test_group_cap_preserves_next_group(self):
        profile = ready({'stops':['cluster']})
        profile.candidate_posters['sibling'] = DetourPoster('sibling', 'close', 'north', {'stops':['cluster']})
        profile.candidate_posters['far'] = DetourPoster('far', 'other', 'south', {'stops':['different']})
        service.evaluate(profile, ROWS)
        self.assertIn('far', profile.candidate_posters)
        self.assertEqual(sum(entry.group == 'north' for entry in profile.candidate_posters.values()), 1)

    def test_empty_signatures_produce_no_penalty(self):
        self.assertEqual(engine.duplicate_fraction([], []), 0)

    def test_repeated_tags_do_not_inflate_penalty(self):
        self.assertEqual(engine.duplicate_fraction(['line','line'], ['line']), 1)
