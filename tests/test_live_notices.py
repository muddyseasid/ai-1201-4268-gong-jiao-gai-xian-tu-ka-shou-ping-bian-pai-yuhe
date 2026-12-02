import json
from pathlib import Path
from unittest import TestCase

from detourbrief.schema import DetourInquiry, DetourPoster, CorridorReview
from detourbrief.live_notices import service
from detourbrief.live_notices import decisions as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'live_detour_posters.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['live_notices']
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


    def test_blocks_future_edition(self):
        field = ROWS[0]['field']
        future = ready({'notice_family': 'series', field: CLOCK+1})
        service.evaluate(future, ROWS)
        self.assertEqual(future.graph_exceptions['old_diversion'], 1)

    def test_selects_newest_for_family(self):
        field = ROWS[0]['field']
        trial = ready({'notice_family': 'series', field: CLOCK-1})
        for ref in ('old', 'earlier'):
            trial.candidate_posters[ref] = DetourPoster(ref, 'old', 'north', {'notice_family':'series', field:CLOCK-30})
        service.evaluate(trial, ROWS)
        self.assertEqual(trial.candidate_posters['option'].route_data['edition_stamp'], CLOCK-1)
        self.assertEqual(len(trial.candidate_posters), ROWS[0]['tenure'])

    def test_plain_query_cannot_read_ahead(self):
        field = ROWS[0]['field']
        too_soon = ready({'notice_family':'series', field:CLOCK+2}, **{'notice_at': CLOCK+300})
        service.evaluate(too_soon, ROWS)
        self.assertNotIn('option', too_soon.candidate_posters)
