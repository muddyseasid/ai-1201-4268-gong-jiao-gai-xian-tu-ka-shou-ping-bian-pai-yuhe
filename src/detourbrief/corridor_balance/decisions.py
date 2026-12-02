from collections import Counter
from dataclasses import replace

from ..schema import number
from .contracts import applicable


def duplicate_fraction(left, right):
    a, b = set(left), set(right)
    if not a or not b:
        return 0.
    return overlap(a, b)


def evaluate_spread(frame, policies):
    versions = applicable(frame, policies)
    if not versions:
        return
    quota = versions[0]
    settings = quota.values
    available = frame.ordered()
    counts = Counter()
    ordered = []
    while available and len(ordered) < frame.demand.limit:
        def contribution(item):
            repeated = max((duplicate_fraction(item.route_data.get('stops', ()),
                                                head.route_data.get('stops', ())) for head in ordered), default=0.)
            prominence = repeated * settings['strength'] if repeated >= settings['near'] else 0.
            penalty = prominence + counts[item.group] * settings['strength'] / 2
            return item.score - penalty, penalty

        remain = [item for item in available if counts[item.group] < settings['cap']]
        if not remain:
            break
        picked = min(remain, key=lambda item: (-contribution(item)[0], item.ref))
        available.remove(picked)
        _, penalty = contribution(picked)
        ordered.append(picked.vote('corridor_mix', -quota.weight * penalty, rank_hint=len(ordered)))
        counts[picked.group] += 1
    for item in available:
        if counts[item.group] >= settings['cap']:
            frame.reject(item.ref, 'corridor_cap')
    for evaluated in ordered:
        frame.candidate_posters[evaluated.ref] = evaluated
    frame.corridor_trace['diversified'] = len(ordered)


def overlap(a, b):
    return len(a & b) / len(a | b)

def check_direction_match(record, minimum):
    measured = record.route_data.get('direction_match')
    if measured is None:
        return None
    minimum = number(minimum, 'min_direction_match', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (26.0 + clearance)
    return 0.35 * ratio, {'units': 'percent', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_duplicate_load(record, maximum):
    measured = record.route_data.get('duplicate_load')
    if measured is None:
        return None
    maximum = number(maximum, 'duplicate_route_max', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (3.0 + clearance)
    return 0.3 * ratio, {'units': 'count', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_area_spread(record, minimum):
    measured = record.route_data.get('area_spread')
    if measured is None:
        return None
    minimum = number(minimum, 'min_area_coverage', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (2.0 + clearance)
    return 0.27 * ratio, {'units': '处', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_patch_age(record, maximum):
    measured = record.route_data.get('patch_age')
    if measured is None:
        return None
    maximum = number(maximum, 'max_patch_age', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (11.0 + clearance)
    return 0.27 * ratio, {'units': 'min', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('min_direction_match', check_direction_match, 'direction_match'),
        ('duplicate_route_max', check_duplicate_load, 'duplicate_load'),
        ('min_area_coverage', check_area_spread, 'area_spread'),
        ('max_patch_age', check_patch_age, 'patch_age'),
    )
    filtered = [(field, evaluator, metric, frame.demand.route_data[field]) for field, evaluator, metric in checks
                if field in frame.demand.route_data]
    if not filtered:
        return
    for ref, entry in list(frame.candidate_posters.items()):
        explanations = dict(entry.route_data.get('criteria', {}))
        credibility = []
        for field, verify, metric, value in filtered:
            admissible = verify(entry, value)
            if admissible is None:
                frame.reject(ref, metric + '_constraint')
                break
            weight, proof = admissible
            explanations[field] = proof | {'field': metric, 'stage': 'corridor_balance'}
            credibility.append(weight)
        else:
            frame.candidate_posters[ref] = entry.vote('corridor_balance_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_spread(frame, policies)
