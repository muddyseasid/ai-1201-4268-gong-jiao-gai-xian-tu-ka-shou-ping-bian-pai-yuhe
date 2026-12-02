from collections import Counter, defaultdict
from math import log1p
import re

from ..schema import DetourPoster, active, instant, number, phrase, terms

class Shelf:
    def __init__(self, listings):
        self.listings = tuple(listings)

    @staticmethod
    def relevance(wanted, record, table):
        featured_posters = {term:value for term,value in table.items() if term in wanted}
        if not featured_posters:
            return 0., featured_posters
        count = len(featured_posters)
        left = len(wanted) - count
        right = len(table) - count
        denominator = count + .8 * left + .04 * right
        tversky = count / denominator
        anchors = sum(1 for term in featured_posters if term.isascii() and len(term)>2)
        relevance = tversky * (1 + max(featured_posters.values())) + min(.5, anchors / 5)
        return relevance * (.9 + record.quality/5), featured_posters

    def lexical(self, frame, eligible):
        wanted = set(frame.stop_terms)
        refs = frame.indexed if frame.indexed is not None else eligible
        for ref in refs:
            record = eligible.get(ref)
            if not record:
                continue
            value, terms_found = self.relevance(wanted,record,record.token_weights())
            if terms_found:
                yield record, value, terms_found


def lexical_candidates(frame, rows):
    shelf = Shelf(rows)
    visible = {}
    for row in shelf.listings:
        if row.ref in frame.withdrawn or not active(row, frame.demand.at):
            continue
        if permitted(frame, row):
            visible[row.ref] = row
    scores = list(shelf.lexical(frame, visible))
    for row, weight, hits in scores:
        route_data = row.route_data | {'starts': row.starts, 'ends': row.ends, 'field': row.field,
                             'keywords': row.keywords, 'matched': sorted(hits)}
        frame.candidate_posters[row.ref] = DetourPoster(row.ref, row.label, row.group, route_data).vote('lexical', weight)
    augment(frame, visible)
    operational_constraints(frame)


def permitted(frame, row):
    return True
RRF_OFFSET = 10
LEXICAL_WEIGHT = 0.9
DOMAIN_WEIGHT = 0.85
DOMAIN_LABEL = 'corridor_overlap'

def domain_lane(frame, inventory):
    stops = frame.demand.route_data.get('commute_stops', ())
    if not isinstance(stops, (list, tuple)):
        return ()
    clean = tuple(stop for stop in stops if isinstance(stop, str))
    stations = set(clean)
    if not stations:
        return ()
    return ordered((sum(2 if index < 2 else 1 for index, stop in enumerate(clean)
                        if stop in row.route_data.get('stops', ())), ref) for ref, row in inventory.items())


def ordered(scored):
    above_zero = (pair for pair in scored if pair[0] > 0)
    return tuple(ref for _, ref in sorted(above_zero, key=lambda pair: (-pair[0], pair[1]))[:120])


def reciprocal(lanes):
    sums = defaultdict(float)
    for weight, ranking in lanes:
        for position, ref in enumerate(dict.fromkeys(ranking), 1):
            sums[ref] += weight / (RRF_OFFSET + position)
    return dict(sums)


def augment(frame, visible):
    rank_based = tuple(item.ref for item in frame.ordered())
    policy_based = domain_lane(frame, visible)
    fused = reciprocal(((LEXICAL_WEIGHT, rank_based), (DOMAIN_WEIGHT, policy_based)))
    for ref, normal in fused.items():
        previous = frame.candidate_posters.get(ref)
        listing = visible[ref]
        if previous is None:
            route_data = listing.route_data | {'starts': listing.starts, 'ends': listing.ends, 'field': listing.field,
                                     'keywords': listing.keywords, 'matched': []}
        else:
            route_data = previous.route_data
        methods = tuple(method for method, ordering in (('term', rank_based), (DOMAIN_LABEL, policy_based)) if ref in ordering)
        frame.candidate_posters[ref] = DetourPoster(ref, listing.label, listing.group, route_data | {'recall': methods}).vote('rank_fusion', normal * RRF_OFFSET)
    frame.corridor_trace['recall'] = {'terms': len(rank_based), DOMAIN_LABEL: len(policy_based)}


def check_affected_stops(record, minimum):
    measured = record.route_data.get('affected_stops')
    if measured is None:
        return None
    minimum = number(minimum, 'desired_stop_count', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (5.0 + clearance)
    return 0.33 * ratio, {'units': 'count', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_walking_extension(record, maximum):
    measured = record.route_data.get('walking_extension')
    if measured is None:
        return None
    maximum = number(maximum, 'walk_extension_cap', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (100.0 + clearance)
    return 0.37 * ratio, {'units': 'm', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_signage_age(record, maximum):
    measured = record.route_data.get('signage_age')
    if measured is None:
        return None
    maximum = number(maximum, 'signage_update_limit', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (19.0 + clearance)
    return 0.28 * ratio, {'units': 'min', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('desired_stop_count', check_affected_stops, 'affected_stops'),
        ('walk_extension_cap', check_walking_extension, 'walking_extension'),
        ('signage_update_limit', check_signage_age, 'signage_age'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'detour_cards'}
            credibility.append(weight)
        else:
            frame.candidate_posters[ref] = entry.vote('detour_cards_measurements', sum(credibility), criteria=explanations)
