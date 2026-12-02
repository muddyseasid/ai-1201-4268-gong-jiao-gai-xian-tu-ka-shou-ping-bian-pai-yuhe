from ..schema import phrase, strings, text
from ..schema import number
from .contracts import applicable


def normalized_overlap(planned, present):
    wanted, listed = set(planned), set(present)
    if not wanted:
        return 0.
    shared = wanted & listed
    if not shared:
        return 0.
    return similarity(len(shared), len(wanted), len(listed))


def evaluate_affinity(frame, policies):
    settings = applicable(frame, policies)
    if not settings:
        return
    rule = settings[0]
    target = frame.demand.route_data.get('commute_stops', rule.values['tags'])
    tags = strings(target, 'commute_stops', lambda value, name: phrase(text(value, name)))
    for reference, candidate in list(frame.candidate_posters.items()):
        coverage = normalized_overlap(tags, candidate.route_data.get('stops', ()))
        if coverage < rule.values['minimum']:
            frame.reject(reference, 'missed_stops')
        else:
            frame.candidate_posters[reference] = candidate.vote('corridor_coverage', coverage * rule.values['boost'] * rule.weight,
                                                        overlap=round(coverage, 6))


def similarity(matches, wanted, listed):
    return 2 * matches / (wanted + listed)

def check_leg_count(record, minimum):
    measured = record.route_data.get('leg_count')
    if measured is None:
        return None
    minimum = number(minimum, 'min_leg_count', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (3.0 + clearance)
    return 0.32 * ratio, {'units': 'count', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_old_stop_gap(record, maximum):
    measured = record.route_data.get('old_stop_gap')
    if measured is None:
        return None
    maximum = number(maximum, 'max_stop_gap', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (45.0 + clearance)
    return 0.36 * ratio, {'units': 'm', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_agency_followers(record, minimum):
    measured = record.route_data.get('agency_followers')
    if measured is None:
        return None
    minimum = number(minimum, 'min_alert_subs', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (9.0 + clearance)
    return 0.23 * ratio, {'units': '人', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_loop_length(record, target):
    measured = record.route_data.get('loop_length')
    if measured is None:
        return None
    target = number(target, 'expected_loop_length', 0, 1_000_000)

    gap = abs(measured - target)
    if gap > 5.0:
        return None
    ratio = 1 - gap / 5.0
    return 0.32 * ratio, {'units': 'km', 'observed': measured,
                               'request': target, 'constraint': 'near'}


def operational_constraints(frame):
    checks = (
        ('min_leg_count', check_leg_count, 'leg_count'),
        ('max_stop_gap', check_old_stop_gap, 'old_stop_gap'),
        ('min_alert_subs', check_agency_followers, 'agency_followers'),
        ('expected_loop_length', check_loop_length, 'loop_length'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'corridor_overlap'}
            credibility.append(weight)
        else:
            frame.candidate_posters[ref] = entry.vote('corridor_overlap_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_affinity(frame, policies)
