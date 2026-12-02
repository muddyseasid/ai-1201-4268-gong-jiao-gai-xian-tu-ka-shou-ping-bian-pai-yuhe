"""同一会话（thread）续查回归。

覆盖任务约定的四条边界：

1. 同一会话后续只说“绕行”，仍接着首轮的原站查询；
2. 词表更新使旧别名改指别处后，凭首屏独立证据仍召回原站当前有效图卡；
3. 中间一轮查空不会抹掉此前查到的站点，后续轮次仍能接上；
4. 补查较早时段时，晚于查询时刻发布/生效的记录不参与召回。

验收口径是续查首屏 ``result`` 中的图卡引用与对应 ``stops`` 站点。
"""

import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import threading
from tempfile import TemporaryDirectory
from unittest import TestCase
import urllib.error
import urllib.request

from detourbrief.cli import SAMPLES
from detourbrief.desk import TransitDesk
from detourbrief.gateway import Gateway, RequestHandler
from detourbrief import session_memory

ROOT = Path(__file__).resolve().parents[1]
ACCESS_CONFIG = ROOT / 'configs' / 'demo-access.json'
REPLAY_TOKEN = 'detourbrief-replay-local'
THREAD = 'thread-accept'
SAMPLE = json.loads(SAMPLES.read_text(encoding='utf-8'))


def make_card(ref, label, group, field, keywords, stops, starts, issued,
              notice_from, notice_to, quality=0.8):
    return {
        'ref': ref,
        'label': label,
        'group': group,
        'field': field,
        'keywords': keywords,
        'location_code': f'loc-{group}',
        'starts': starts,
        'ends': None,
        'quality': quality,
        'stops': stops,
        'notice_family': f'fam-{group}',
        'issued_at': issued,
        'notice_from': notice_from,
        'notice_to': notice_to,
        'leg_count': 2.0,
        'affected_stops': 4.0,
        'field_review_age': 10.0,
    }


def baseline_seed():
    return {
        'command': 'load-baseline',
        'expected': 0,
        'reason': '会话续查验收台账',
        'operations': {
            'stop_glossary': [
                {'ref': 'station-form', 'form': '滨河南站', 'expansions': ['滨河改线'],
                 'scope': 'desk', 'priority': 5, 'starts': 19000},
                {'ref': 'detour-word', 'form': '绕行', 'expansions': ['detour'],
                 'scope': 'global', 'priority': 0, 'starts': 19000},
                # 旧别名首轮指向原站。
                {'ref': 'old-alias', 'form': '河桥', 'expansions': ['滨河南站'],
                 'scope': 'desk', 'priority': 4, 'starts': 19000},
            ],
            'detour_cards': [
                make_card('card-binhe-old', '滨河南站绕行图卡', 'north',
                          '滨河南站 河桥 绕行 滨河改线。',
                          ['滨河改线', 'detour', '滨河南站'],
                          ['binhe-south', 'heqiao'], 19000, 19100, 19050, 21000, 0.8),
                make_card('card-park-decoy', '公园环线绕行图卡', 'south',
                          '公园环线 绕行 detour。',
                          ['detour', '公园环线'],
                          ['park-east', 'park-west'], 19000, 19120, 19050, 21000, 0.7),
                # 晚于补查时刻的记录：任何较早查询都不得召回。
                make_card('card-future-binhe', '滨河南站新走廊图卡', 'north',
                          '滨河南站 河桥 绕行 滨河改线 新走廊。',
                          ['滨河改线', 'detour', '滨河南站', '河桥'],
                          ['binhe-south', 'heqiao', 'new-seg'],
                          19600, 19550, 19500, 22000, 0.95),
            ],
            'corridor_overlap': [
                {'ref': 'policy-tags', 'starts': 19000, 'weight': 0.55,
                 'tags': ['binhe-south', 'heqiao', 'park-east'],
                 'minimum': 0.12, 'boost': 1},
            ],
            'live_notices': [
                {'ref': 'policy-notice', 'starts': 19000, 'weight': 0.55,
                 'field': 'issued_at', 'ceiling': 22000, 'tenure': 1},
            ],
            'poster_similarity': [
                {'ref': 'policy-window', 'starts': 19000, 'weight': 0.55,
                 'start_field': 'notice_from', 'end_field': 'notice_to',
                 'span': 100, 'cutoff': 0},
            ],
            'corridor_balance': [
                {'ref': 'policy-balance', 'starts': 19000, 'weight': 0.9,
                 'cap': 2, 'strength': 0.9, 'near': 0.55},
            ],
            'card_digest': [
                {'ref': 'policy-digest', 'group_cap': 5, 'min_score': -10, 'starts': 19000},
            ],
        },
    }


def alias_repoint_change():
    """词表更新：旧别名“河桥”改指公园环线；旧原站图卡下架，当前图卡上线。"""
    return {
        'command': 'revise-alias-and-cards',
        'expected': 1,
        'reason': '更新站名别名指向并下架旧图卡、发布原站当前图卡',
        'operations': {
            'stop_glossary': [
                {'ref': 'old-alias', 'form': '河桥', 'expansions': ['公园环线'],
                 'scope': 'desk', 'priority': 4, 'starts': 19000},
            ],
            'detour_cards': [
                make_card('card-binhe-current', '滨河南站当前改线图卡', 'north',
                          '滨河南站 河桥 绕行 滨河改线 当前有效。',
                          ['滨河改线', 'detour', '滨河南站', '河桥'],
                          ['binhe-south', 'heqiao'], 19300, 19320, 19280, 21000, 0.9),
            ],
        },
        'withdrawals': {'card-binhe-old': True},
    }


def inquiry(query, at, thread=THREAD, facts=None, actor='operator'):
    request = {'query': query, 'at': at, 'actor': actor, 'scope': 'desk', 'limit': 5}
    if thread is not None:
        request['thread'] = thread
    if facts is not None:
        request['facts'] = facts
    return request


def refs(response):
    return [card['ref'] for card in response['result']]


def card_by_ref(response, reference):
    return next(card for card in response['result'] if card['ref'] == reference)


class ThreadContinuationTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = Path(self.temp.name) / 'session.sqlite3'
        self.desk = TransitDesk(self.database)
        receipt = self.desk.publish(baseline_seed())
        self.assertEqual(receipt['revision'], 1)
        self.assertEqual(receipt['rejected'], {})

    def lookup(self, request):
        return self.desk.lookup(request)

    def test_first_turn_establishes_original_station(self):
        first = self.lookup(inquiry('滨河南站 河桥 绕行', 19200,
                                     facts={'commute_stops': ['binhe-south', 'heqiao']}))
        self.assertEqual(refs(first), ['card-binhe-old'])
        self.assertEqual(list(card_by_ref(first, 'card-binhe-old')['stops']),
                         ['binhe-south', 'heqiao'])
        # 首轮线索落库，供后续轮次读取。
        with self.desk.journal.transaction() as db:
            row = db.execute(
                'SELECT clue FROM lookups WHERE actor=? AND thread=? ORDER BY id DESC LIMIT 1',
                ('operator', THREAD)).fetchone()
        clue = session_memory.decode_clue(row['clue'])
        self.assertEqual(clue['stops'], ['binhe-south', 'heqiao'])
        self.assertIn('滨河南站', clue['query_terms'])

    def test_bare_detour_continues_original_station_without_update(self):
        self.lookup(inquiry('滨河南站 河桥 绕行', 19200,
                            facts={'commute_stops': ['binhe-south', 'heqiao']}))
        follow = self.lookup(inquiry('绕行', 19210, facts={}))
        self.assertTrue(follow['result'])
        target = card_by_ref(follow, 'card-binhe-old')
        self.assertEqual(list(target['stops']), ['binhe-south', 'heqiao'])
        self.assertTrue(follow['context']['session']['continued'])

    def test_repointed_alias_keeps_current_original_card(self):
        # 首轮：原站完整查询。
        first = self.lookup(inquiry('滨河南站 河桥 绕行', 19200,
                                     facts={'commute_stops': ['binhe-south', 'heqiao']}))
        self.assertEqual(refs(first), ['card-binhe-old'])

        # 词表更新 + 旧卡下架 + 原站当前卡发布。
        change_receipt = self.desk.publish(alias_repoint_change())
        self.assertEqual(change_receipt['revision'], 2)
        self.assertEqual(change_receipt['rejected'], {})

        # 中间一轮查空：与原站无关的新说法，正常检索为空。
        empty_turn = self.lookup(inquiry('滨河新区接驳', 19250))
        self.assertEqual(empty_turn['result'], [])
        self.assertFalse(empty_turn['context']['session']['continued'])

        # 续查只说“绕行”：不得沿新别名展开到公园环线，而要凭会话独立
        # 依据召回原站当前有效的 card-binhe-current，并排在首屏首位。
        continuation = self.lookup(inquiry('绕行', 19400, facts={}))
        self.assertEqual(refs(continuation)[0], 'card-binhe-current')
        current = card_by_ref(continuation, 'card-binhe-current')
        self.assertEqual(list(current['stops']), ['binhe-south', 'heqiao'])
        self.assertTrue(continuation['context']['session']['continued'])
        self.assertEqual(continuation['context']['session']['anchor_stops'],
                         ['binhe-south', 'heqiao'])
        # 被新别名指向的“别处”图卡因站序不覆盖原站锚点而被走廊规则淘汰。
        self.assertNotIn('card-park-decoy', refs(continuation))
        self.assertIn('missed_stops', continuation['reasons'])

    def test_repointed_alias_word_still_anchors_original(self):
        # 首轮用旧别名“河桥”指向原站的完整说法建立会话。
        self.lookup(inquiry('滨河南站 河桥 绕行', 19200,
                            facts={'commute_stops': ['binhe-south', 'heqiao']}))
        self.desk.publish(alias_repoint_change())
        # 更新后旧别名“河桥”的展开已改指公园环线；续查只说这个旧别名词，
        # 当前词表会把错误展开带进文本通道，但会话独立依据仍把首屏锚回原站
        # 当前有效的 card-binhe-current，并淘汰被改指的别处图卡。
        follow = self.lookup(inquiry('河桥', 19400, facts={}))
        self.assertEqual(refs(follow)[0], 'card-binhe-current')
        self.assertEqual(list(card_by_ref(follow, 'card-binhe-current')['stops']),
                         ['binhe-south', 'heqiao'])
        self.assertNotIn('card-park-decoy', refs(follow))
        self.assertTrue(follow['context']['session']['continued'])

    def test_empty_turn_carries_clue_forward(self):
        self.lookup(inquiry('滨河南站 河桥 绕行', 19200,
                            facts={'commute_stops': ['binhe-south', 'heqiao']}))
        empty = self.lookup(inquiry('滨河新区接驳', 19250))
        self.assertEqual(empty['result'], [])
        with self.desk.journal.transaction() as db:
            rows = db.execute(
                'SELECT id, count, clue FROM lookups WHERE actor=? AND thread=? ORDER BY id',
                ('operator', THREAD)).fetchall()
        self.assertEqual([row['count'] for row in rows], [1, 0])
        # 查空轮写入的线索与首轮一致，而不是 NULL。
        self.assertEqual(rows[1]['clue'], rows[0]['clue'])
        carried = session_memory.decode_clue(rows[1]['clue'])
        self.assertEqual(carried['stops'], ['binhe-south', 'heqiao'])

        follow = self.lookup(inquiry('绕行', 19400, facts={}))
        self.assertIn('card-binhe-old', refs(follow))  # 台账尚未变更，旧卡仍有效
        self.assertEqual(list(card_by_ref(follow, 'card-binhe-old')['stops']),
                         ['binhe-south', 'heqiao'])

    def test_backfill_clock_excludes_later_records(self):
        self.lookup(inquiry('滨河南站 河桥 绕行', 19200,
                            facts={'commute_stops': ['binhe-south', 'heqiao']}))
        self.desk.publish(alias_repoint_change())
        # 补查较早时段：早于当前卡 starts=19300 与未来卡 starts=19600。
        backfill = self.lookup(inquiry('绕行', 19225, facts={}))
        self.assertEqual(backfill['result'], [])
        self.assertNotIn('card-binhe-current', refs(backfill))
        self.assertNotIn('card-future-binhe', refs(backfill))
        # 同一线程在更晚时刻复查，晚记录按各自时钟正常参与召回。
        later = self.lookup(inquiry('绕行', 19700, facts={}))
        self.assertIn('card-future-binhe', refs(later))
        self.assertEqual(list(card_by_ref(later, 'card-future-binhe')['stops']),
                         ['binhe-south', 'heqiao', 'new-seg'])

    def test_thread_and_actor_memory_is_isolated(self):
        self.lookup(inquiry('滨河南站 河桥 绕行', 19200,
                            facts={'commute_stops': ['binhe-south', 'heqiao']}))
        # 另一个线程没有历史线索：不继承原站锚点。
        other_thread = self.lookup(inquiry('绕行', 19210, thread='thread-other', facts={}))
        self.assertNotIn('session', other_thread['context'])
        # 同一线程标识但不同调用者：记忆按 actor 隔离。
        other_actor = self.lookup(inquiry('绕行', 19210, actor='partner', facts={}))
        self.assertNotIn('session', other_actor['context'])

    def test_continuation_gate_recognizes_bare_context_words(self):
        clue = session_memory.decode_clue(session_memory.encode_clue({
            'at': 19200, 'scope': 'desk',
            'query_terms': ('滨河南站', '河桥', '绕行'),
            'stops': ('binhe-south', 'heqiao'),
        }))
        self.assertTrue(session_memory.is_continuation('绕行', clue))
        self.assertTrue(session_memory.is_continuation(' 绕行。 ', clue))
        self.assertTrue(session_memory.is_continuation('那绕行呢', clue))
        self.assertFalse(session_memory.is_continuation('滨河新区接驳', clue))
        self.assertFalse(session_memory.is_continuation('公园环线', clue))

    def test_clue_round_trip_and_rejects_foreign_payload(self):
        clue = session_memory.encode_clue({
            'at': 1, 'scope': 'desk', 'query_terms': ['绕行'], 'stops': ['s1']})
        decoded = session_memory.decode_clue(clue)
        self.assertEqual(decoded['kind'], 'detourbrief.thread-clue')
        self.assertEqual(decoded['stops'], ['s1'])
        self.assertIsNone(session_memory.decode_clue(None))
        self.assertIsNone(session_memory.decode_clue('not-json'))
        self.assertIsNone(session_memory.decode_clue(json.dumps({'kind': 'other'})))


class SampleLedgerThreadTests(TestCase):
    """用随附的 live_detour_posters 台账验证真实数据上的会话续查。"""

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.desk = TransitDesk(Path(self.temp.name) / 'sample-session.sqlite3')
        self.desk.publish(SAMPLE['seed'])

    def test_thread_continuation_on_shipped_ledger(self):
        thread = 'sample-thread'
        first = self.desk.lookup(dict(SAMPLE['demand'], thread=thread))
        # 首轮完整查询把原站（滨河南站走廊，bridge/river）图卡带上首屏。
        self.assertIn('replacement-a', refs(first))
        self.assertEqual(list(card_by_ref(first, 'replacement-a')['stops']),
                         ['bridge', 'river'])

        # 词表替换丢弃旧展开、撤回 replacement-a、发布 revision 2。
        self.desk.publish(SAMPLE['change'])

        # 中间无关轮查空，线索跨进程/跨轮保留。
        empty = self.desk.lookup(inquiry('完全不存在的接驳站zzz', 20002,
                                          thread=thread, facts={}))
        self.assertEqual(empty['result'], [])
        self.assertTrue(empty['context']['session']['carried_forward'])

        # 续查只说“绕行”（不带 facts）：原站当前仍有效的 replacement-c
        # （与 replacement-a 同场域、stops 同为 bridge/river）必须在首屏。
        follow = self.desk.lookup(inquiry('绕行', 20005, thread=thread, facts={}))
        self.assertTrue(follow['context']['session']['continued'])
        self.assertIn('replacement-c', refs(follow))
        current = card_by_ref(follow, 'replacement-c')
        self.assertEqual(list(current['stops']), ['bridge', 'river'])

        # 补查早于会话各轮的时刻：不读取后续会话线索，且未来卡 replacement-d
        # （starts=20080）不参与召回。
        early = self.desk.lookup(inquiry('绕行', 19970, thread=thread, facts={}))
        self.assertNotIn('session', early['context'])
        self.assertNotIn('replacement-d', refs(early))
        self.assertIn('replacement-c', refs(early))


class ThreadHttpApiTests(TestCase):
    """编排接口端到端：鉴权、replay 时钟、thread 透传与首屏验收。"""

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = Path(self.temp.name) / 'http-session.sqlite3'
        self.desk = TransitDesk(self.database)
        self.gateway = Gateway(ACCESS_CONFIG)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), RequestHandler)
        self.server.desk = self.desk
        self.server.gateway = self.gateway
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.server_close)
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}'

    def post(self, route, body, token=REPLAY_TOKEN):
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        request = urllib.request.Request(
            f'{self.base}{route}', data=data, method='POST',
            headers={'Content-Type': 'application/json',
                     'Authorization': f'Bearer {token}'})
        try:
            with urllib.request.urlopen(request, timeout=8) as response:
                return response.status, json.loads(response.read().decode('utf-8'))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode('utf-8'))

    def test_session_sequence_over_http_api(self):
        status, receipt = self.post('/api/releases', baseline_seed())
        self.assertEqual(status, 200, receipt)
        self.assertEqual(receipt['revision'], 1)

        status, first = self.post('/api/arrange-cards',
                                  inquiry('滨河南站 河桥 绕行', 19200,
                                           facts={'commute_stops': ['binhe-south', 'heqiao']}))
        self.assertEqual(status, 200, first)
        self.assertEqual(refs(first), ['card-binhe-old'])

        status, change = self.post('/api/releases', alias_repoint_change())
        self.assertEqual(status, 200, change)
        self.assertEqual(change['revision'], 2)

        status, empty = self.post('/api/arrange-cards',
                                 inquiry('滨河新区接驳', 19250))
        self.assertEqual(status, 200, empty)
        self.assertEqual(empty['result'], [])

        status, continuation = self.post('/api/arrange-cards',
                                         inquiry('绕行', 19400, facts={}))
        self.assertEqual(status, 200, continuation)
        self.assertEqual(refs(continuation)[0], 'card-binhe-current')
        self.assertEqual(list(card_by_ref(continuation, 'card-binhe-current')['stops']),
                         ['binhe-south', 'heqiao'])

        # 无凭据调用被网关拒绝。
        status, denied = self.post('/api/arrange-cards', inquiry('绕行', 19400), token='')
        self.assertEqual(status, 401)
        self.assertEqual(denied['error']['code'], 'identity_required')


if __name__ == '__main__':
    unittest_main = __import__('unittest').main
    unittest_main()
