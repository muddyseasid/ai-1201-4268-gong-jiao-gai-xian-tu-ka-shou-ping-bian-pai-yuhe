from ..schema import instant
from ..schema import number
from .contracts import applicable


def evaluate_window(frame, policies):
    windows = applicable(frame, policies)
    if not windows:
        return
    calendar = windows[0]
    contract = calendar.values
    wanted = instant(frame.demand.route_data.get('commute_at', frame.demand.at), 'commute_at')
    # A request may reserve a future window, but the calendar cannot supply a past reservation.
    first = max(frame.demand.at, wanted)
    for reference, action in list(frame.candidate_posters.items()):
        opens = action.route_data.get(contract['start_field'])
        stops = action.route_data.get(contract['end_field'])
        if opens is None or stops is None:
            frame.reject(reference, 'missing_window')
            continue
        begins = max(opens, first)
        latest = stops - contract['cutoff']
        ends = begins + contract['span']
        if not opens < stops or begins >= latest or ends > latest:
            frame.reject(reference, 'notice_expired')
            continue
        slack = latest - ends
        weight = window_value(begins, first, slack, calendar.weight)
        frame.candidate_posters[reference] = action.vote('commute_fit', weight,
                                                itinerary={'opens': opens, 'start': begins, 'finish': ends, 'deadline': latest})


def window_value(begins, first, slack, weight):
    return weight / (1 + (begins - first) / 30) + min(.3, slack / 45)

def check_headway_delta(record, maximum):
    measured = record.route_data.get('headway_delta')
    if measured is None:
        return None
    maximum = number(maximum, 'max_headway_delta', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (4.0 + clearance)
    return 0.28 * ratio, {'units': 'min', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_running_time(record, target):
    measured = record.route_data.get('running_time')
    if measured is None:
        return None
    target = number(target, 'expected_run_time', 0, 1_000_000)

    gap = abs(measured - target)
    if gap > 13.0:
        return None
    ratio = 1 - gap / 13.0
    return 0.38 * ratio, {'units': 'min', 'observed': measured,
                               'request': target, 'constraint': 'near'}



def check_remaining_service(record, minimum):
    measured = record.route_data.get('remaining_service')
    if measured is None:
        return None
    minimum = number(minimum, 'min_service_left', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (20.0 + clearance)
    return 0.29 * ratio, {'units': 'min', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_sign_deploy(record, maximum):
    measured = record.route_data.get('sign_deploy')
    if measured is None:
        return None
    maximum = number(maximum, 'max_sign_deploy', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (5.0 + clearance)
    return 0.26 * ratio, {'units': 'min', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('max_headway_delta', check_headway_delta, 'headway_delta'),
        ('expected_run_time', check_running_time, 'running_time'),
        ('min_service_left', check_remaining_service, 'remaining_service'),
        ('max_sign_deploy', check_sign_deploy, 'sign_deploy'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'poster_similarity'}
            credibility.append(weight)
        else:
            frame.candidate_posters[ref] = entry.vote('poster_similarity_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_window(frame, policies)
