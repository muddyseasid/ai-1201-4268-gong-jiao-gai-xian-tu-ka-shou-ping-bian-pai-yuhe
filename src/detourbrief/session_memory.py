"""同一会话（thread）的站点续查记忆。

编排接口的每个请求都可以携带 ``thread``。首轮完整查询把原站的身份锚点
（用户说出的站点词、首屏图卡实际覆盖的规范站序标签、位置码）写进
``lookups.clue``；之后只说“绕行”这类省略了站点的续查，就凭这份独立于
词表别名展开的依据把召回重新锚回原站当前有效的图卡。

边界约定：

- 线索只来自同一 ``actor + thread + scope`` 且 ``search_at <= 查询时刻``
  的历史轮次（见 :meth:`detourbrief.journal.DetourRegister.remembered`），
  补查较早时段时不会借用“未来”的会话记录。
- 中间一轮查空时原样携带上一轮线索，空结果不会把站点记忆抹掉。
- 线索是站点级锚点而不是图卡引用：续查仍走当前发布版本的召回与全部
  可见性、窗口、禁用、撤回规则，因此词表更新使旧别名改指别处后，
  召回的仍是原站“当前有效”的图卡。
"""

from __future__ import annotations

import json
import re
from dataclasses import replace

from .schema import phrase, terms

CLUE_KIND = 'detourbrief.thread-clue'
CLUE_VERSION = 1
MAX_TERMS = 24
MAX_STOPS = 32

# 省略句里常见的口语衬词/动作词；命中后从核心词中剔除，避免“那绕行呢”
# 之类的说法被当成引入了新站点。
_FILLER_WORDS = (
    '请问一下', '麻烦您', '麻烦一下', '麻烦', '帮我', '帮忙', '一下', '继续',
    '接着', '然后', '再查一下', '再查', '再看一下', '再看', '再搜', '还有',
    '还是', '就是', '这个', '那个', '什么', '请问', '请', '查一下', '查询',
    '查看', '查', '看看', '看下', '看一下', '搜一下', '搜索', '搜', '的话',
    '那', '的', '了', '呢', '吧', '啊', '呀', '哦', '嘛', '吗', '嗯',
)
_FILLER_RE = re.compile(
    '|'.join(sorted((re.escape(word) for word in _FILLER_WORDS), key=len, reverse=True))
)


def encode_clue(payload):
    envelope = {'kind': CLUE_KIND, 'version': CLUE_VERSION, **payload}
    return json.dumps(envelope, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def decode_clue(value):
    """Return the normalized clue mapping, or ``None`` when there is no usable clue."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        raw = json.loads(value)
    except (ValueError, TypeError):
        return None
    if not isinstance(raw, dict) or raw.get('kind') != CLUE_KIND:
        return None
    return raw


def conversation_core(query):
    """Token runs of an utterance after stripping conversational filler."""
    text = _FILLER_RE.sub(' ', phrase(query))
    return tuple(terms(text))


def _vocabulary(clue):
    values = []
    for key in ('query_terms', 'anchor_terms', 'stops', 'locations'):
        for item in clue.get(key, ()) or ():
            token = str(item).strip()
            if token and token not in values:
                values.append(token)
    return tuple(values)


def is_continuation(query, clue):
    """Whether the utterance is an elliptical follow-up to the remembered station.

    A turn whose own content introduces a new station token (for example an
    unrelated place name) is treated as a fresh request and is not anchored to
    the old thread clue. Bare context words such as ``绕行`` are continuations.
    """
    core = conversation_core(query)
    if not core:
        return True
    vocabulary = _vocabulary(clue)
    for token in core:
        if token in vocabulary:
            continue
        # 兼容无空格中文整串：当前说法包含已知站点锚点，或锚点包含当前整串。
        if any(len(anchor) >= 2 and (anchor in token or token in anchor)
               for anchor in vocabulary):
            continue
        return False
    return True


def apply_session_anchor(frame):
    """Augment the query frame with the thread's independent station clue.

    Runs right after the stop-glossary stage has built ``frame.stop_terms`` so
    that the inventory posting scan (which happens before the inventory stage
    evaluates) already sees the station anchor terms.
    """
    earlier = frame.earlier_detour or {}
    clue = decode_clue(earlier.get('clue'))
    if frame.demand.thread is None or clue is None:
        frame.internal.pop('session_clue', None)
        frame.internal.pop('session_continued', None)
        return
    continued = is_continuation(frame.demand.query, clue)
    frame.internal['session_clue'] = clue
    frame.internal['session_continued'] = continued
    trace = {
        'thread': frame.demand.thread,
        'clue_at': clue.get('at'),
        'continued': continued,
    }
    if continued:
        anchor_terms = tuple(dict.fromkeys(
            [*(str(t) for t in clue.get('query_terms', ())),
             *(str(t) for t in clue.get('anchor_terms', ()))]
        ))[:MAX_TERMS]
        frame.stop_terms = tuple(dict.fromkeys((*frame.stop_terms, *anchor_terms)))[:40]
        stops = tuple(str(stop) for stop in clue.get('stops', ()) if str(stop))[:MAX_STOPS]
        # 调用方没有显式给出业务站序时，用会话证据补齐独立业务召回通道；
        # 显式 facts.commute_stops 始终以调用方为准。
        if stops and not frame.demand.route_data.get('commute_stops'):
            frame.demand = replace(
                frame.demand,
                route_data={**frame.demand.route_data, 'commute_stops': stops},
            )
        trace['anchor_terms'] = list(anchor_terms)
        trace['anchor_stops'] = list(stops)
    frame.corridor_trace['session'] = trace


def _ordered_unique(values, limit):
    result = []
    for value in values or ():
        text = str(value)
        if text and text not in result:
            result.append(text)
    return tuple(result)[:limit]


def remember_clue(frame):
    """Set ``corridor_trace['remember']`` to the clue persisted for the next turn.

    A successful first screen refreshes the station evidence from the delivered
    cards (merging stable anchors on continuation turns). An empty turn carries
    the previous clue forward unchanged so the conversation does not lose the
    station it had already found.
    """
    if frame.demand.thread is None:
        return None
    prior = decode_clue((frame.earlier_detour or {}).get('clue'))
    continued = bool(frame.internal.get('session_continued'))
    posters = frame.featured_posters

    if not posters:
        if prior is not None:
            carried = (frame.earlier_detour or {}).get('clue')
            frame.corridor_trace['remember'] = carried
            frame.corridor_trace.setdefault('session', {})['carried_forward'] = True
            return carried
        frame.corridor_trace['remember'] = None
        return None

    current_terms = _ordered_unique(
        terms(frame.corridor_trace.get('rewritten') or frame.demand.query), MAX_TERMS)
    current_stops = _ordered_unique(
        (stop for poster in posters for stop in (poster.get('stops') or ())), MAX_STOPS)
    refs = _ordered_unique((poster.get('ref') for poster in posters), 20)
    locations = []
    for poster in posters:
        candidate = frame.candidate_posters.get(poster.get('ref'))
        location = candidate.route_data.get('location_code') if candidate is not None else None
        if location and location not in locations:
            locations.append(str(location))
    locations = tuple(locations)[:16]

    if continued and prior is not None:
        # 续查轮的 utterance 可能只有“绕行”，保留首轮证明原站的站点词与站序。
        query_terms = _ordered_unique(
            (*(prior.get('query_terms', ())), *current_terms), MAX_TERMS)
        stops = _ordered_unique((*current_stops, *(prior.get('stops', ()))), MAX_STOPS)
        locations = _ordered_unique((*locations, *(prior.get('locations', ()))), 16)
    else:
        query_terms, stops = current_terms, current_stops

    clue = encode_clue({
        'at': frame.demand.at,
        'scope': frame.demand.scope,
        'query_terms': query_terms,
        'stops': stops,
        'locations': locations,
        'refs': refs,
    })
    frame.corridor_trace['remember'] = clue
    session_trace = frame.corridor_trace.get('session')
    if isinstance(session_trace, dict):
        session_trace['remember_refs'] = list(refs)
    return clue
