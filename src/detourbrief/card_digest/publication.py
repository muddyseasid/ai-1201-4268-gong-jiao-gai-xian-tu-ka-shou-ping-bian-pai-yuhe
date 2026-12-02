from collections import Counter, defaultdict
from heapq import heappop, heappush
from .contracts import outlet

def select_representatives(frame, versions):
    proof = outlet(frame, versions)
    cap = Counter()
    results = []
    ready = sorted(frame.candidate_posters.values(),key=lambda row: operational_priority(row,frame))
    preferred = proof.fields.get('mandatory_group')
    if preferred:
        ready.sort(key=lambda row:row.group!=preferred)
    for candidate in ready:
        if len(results)>=frame.demand.limit:
            break
        if candidate.score < proof.min_score:
            frame.reject(candidate.ref,'below_evidence_floor')
        elif cap[candidate.group]>=proof.group_cap:
            frame.reject(candidate.ref,'publication_group_limit')
        else:
            proposal = result_record(candidate,frame)
            if not validate_proof(proposal,frame):
                frame.reject(candidate.ref,'publication_evidence_missing')
                continue
            cap[candidate.group] += 1
            results.append(proposal)
    if len(results)<proof.fields.get('minimum_choices',0) or (preferred and not cap[preferred]):
        frame.graph_exceptions['coverage_below_publication_minimum'] += 1
    return finalize(frame, proof, results)


def operational_priority(option, frame):
    at = frame.demand.at
    request = frame.demand.route_data
    return (option.route_data.get('rank_hint', 10**4), -option.route_data.get('edition_stamp', 0), -option.score, option.ref)


def finalize(frame, proof, delivered):
    frame.featured_posters = delivered
    frame.corridor_trace['decision'] = 'arrange-cards_ready' if delivered else 'arrange-cards_no_action'
    frame.corridor_trace['publication'] = proof.ref
    attach_bundle(frame)
    publication_record(frame)


RESULT_KEYS = ('notice_family', 'edition_stamp', 'itinerary', 'stops', 'recall', 'criteria', 'source_trace')


def result_record(entry, frame):
    record = entry.deliver(RESULT_KEYS)
    record['poster_slot'] = {'corridor': entry.group, 'visible_until': entry.route_data.get('itinerary', {}).get('deadline'), 'revision_at': entry.route_data.get('edition_stamp')}
    return record


KNOWN_CRITERIA = ('desired_stop_count', 'walk_extension_cap', 'signage_update_limit', 'min_leg_count', 'max_stop_gap', 'min_alert_subs', 'expected_loop_length', 'max_alert_lag', 'max_review_age', 'min_revised_seg', 'min_notice_priority', 'max_headway_delta', 'expected_run_time', 'min_service_left', 'max_sign_deploy', 'min_direction_match', 'duplicate_route_max', 'min_area_coverage', 'max_patch_age')

def attach_bundle(frame):
    status = {'missing': [], 'applied': {}, 'active_release_profiles': len(frame.notice_versions)}
    requested = [field for field in KNOWN_CRITERIA if field in frame.demand.route_data]
    for field in requested:
        values = [item['criteria'][field] for item in frame.featured_posters if field in item.get('criteria', {})]
        if not values:
            status['missing'].append(field)
            continue
        readings = [proof['observed'] for proof in values]
        status['applied'][field] = {'stage': values[0]['stage'], 'min': min(readings), 'max': max(readings),
                                    'coverage': len(values), 'units': values[0]['units']}
    if requested:
        frame.corridor_trace['evidence'] = status


def validate_proof(packet, frame):
    placement = packet['poster_slot']
    active_until = placement.get('visible_until')
    if active_until is not None:
        if active_until <= frame.demand.at:
            return False
        stop_order = frame.demand.route_data.get('commute_stops', ())
        observed = set(packet.get('stops', ()))
        packet['commute_overlay'] = {'expires': active_until, 'callouts': [stop for stop in stop_order if stop in observed]}
    return True


from ..schema import checksum


def publication_record(frame):
    if not frame.featured_posters:
        return
    proof = [value['commute_overlay'] for value in frame.featured_posters if 'commute_overlay' in value]
    origin = {name: frame.notice_versions[name] for name in ('stop_glossary', 'detour_cards', 'corridor_balance', 'card_digest') if name in frame.notice_versions}
    packet = {'records': proof, 'catalogue': origin, 'scope': frame.demand.scope, 'time': frame.demand.at}
    if proof:
        frame.corridor_trace['card_digest_receipt'] = {'count': len(proof), 'digest': checksum(packet),
                                                         'versions': {key: value['version'] for key, value in origin.items()}}
