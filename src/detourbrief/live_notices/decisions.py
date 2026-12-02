from collections import defaultdict

from ..schema import instant
from ..schema import number
from .contracts import applicable


def evaluate_editions(frame, policies):
    settings = applicable(frame, policies)
    if not settings:
        return
    rule = settings[0]
    requested_at = instant(frame.demand.route_data.get('notice_at', frame.demand.at), 'notice_at')
    reference_time = min(requested_at, frame.demand.at, rule.values['ceiling'])
    group_versions = defaultdict(list)
    for ref, entry in list(frame.candidate_posters.items()):
        issue = entry.route_data.get(rule.values['field'])
        family = entry.route_data.get('notice_family', '')
        if not family or type(issue) is not int or issue > reference_time:
            frame.reject(ref, 'old_diversion')
        else:
            group_versions[family].append((issue, ref))
    for revisions in group_versions.values():
        latest = max(issue for issue, _ in revisions)
        for index, (issue, ref) in enumerate(sorted(revisions, key=lambda item: (-item[0], item[1]))):
            if index >= rule.values['tenure']:
                frame.reject(ref, 'old_diversion')
                continue
            penalty = (latest - issue) / max(1, reference_time - issue)
            frame.candidate_posters[ref] = frame.candidate_posters[ref].vote('notice_recency', rule.weight * (1 - penalty),
                                                           edition_stamp=issue)




def check_alert_lag(record, maximum):
    measured = record.route_data.get('alert_lag')
    if measured is None:
        return None
    maximum = number(maximum, 'max_alert_lag', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (5.0 + clearance)
    return 0.35 * ratio, {'units': 'min', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_field_review_age(record, maximum):
    measured = record.route_data.get('field_review_age')
    if measured is None:
        return None
    maximum = number(maximum, 'max_review_age', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (10.0 + clearance)
    return 0.31 * ratio, {'units': 'min', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_revised_segments(record, minimum):
    measured = record.route_data.get('revised_segments')
    if measured is None:
        return None
    minimum = number(minimum, 'min_revised_seg', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (2.0 + clearance)
    return 0.31 * ratio, {'units': 'count', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_live_priority(record, minimum):
    measured = record.route_data.get('live_priority')
    if measured is None:
        return None
    minimum = number(minimum, 'min_notice_priority', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (2.0 + clearance)
    return 0.29 * ratio, {'units': 'grade', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}


def operational_constraints(frame):
    checks = (
        ('max_alert_lag', check_alert_lag, 'alert_lag'),
        ('max_review_age', check_field_review_age, 'field_review_age'),
        ('min_revised_seg', check_revised_segments, 'revised_segments'),
        ('min_notice_priority', check_live_priority, 'live_priority'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'live_notices'}
            credibility.append(weight)
        else:
            frame.candidate_posters[ref] = entry.vote('live_notices_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_editions(frame, policies)
