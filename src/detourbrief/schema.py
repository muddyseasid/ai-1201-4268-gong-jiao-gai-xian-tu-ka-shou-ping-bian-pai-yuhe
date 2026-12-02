from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
import hashlib
import json
import math
import re
import time
import unicodedata


class ContractError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def checksum(value):
    return hashlib.sha256(encode(value).encode('utf-8')).hexdigest()


def phrase(value):
    normalized = unicodedata.normalize('NFKC', value).casefold()
    return ' '.join(normalized.split())


def terms(value):
    return tuple(dict.fromkeys(re.findall(r'[^\W_]+', phrase(value))))


def text(value, field, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ContractError('invalid_text', field)
    if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ContractError('invalid_text', field)
    return value.strip()


def key(value, name='key'):
    value = text(value, name, 96)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,95}', value):
        raise ContractError('invalid_key', name)
    return value


def integer(value, name, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ContractError('invalid_integer', name)
    return value


def number(value, name, lower, upper):
    if type(value) not in (float, int) or not lower <= value <= upper:
        raise ContractError('invalid_number', name)
    return float(value)


def choices(value, name, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise ContractError('invalid_choice', name)
    return value


def boolean(value, name):
    if type(value) is not bool:
        raise ContractError('invalid_boolean', name)
    return value


def strings(value, name, normalizer=text):
    if not isinstance(value, (list, tuple)) or len(value) > 32:
        raise ContractError('invalid_list', name)
    return tuple(dict.fromkeys(normalizer(item, name) for item in value))


def instant(value, name):
    return integer(value, name, 0, 32_503_680_000)


def temporal(row):
    begin = instant(row.get('starts', 0), 'starts')
    end = row.get('ends')
    if end is not None and instant(end, 'ends') <= begin:
        raise ContractError('invalid_window', 'ends must be strictly later than starts')
    return begin, end


@dataclass(frozen=True, slots=True)
class DetourInquiry:
    query: str
    at: int
    actor: str
    scope: str
    limit: int
    route_data: dict
    thread: str | None

    @classmethod
    def parse(cls, raw, actor=None):
        unknown = raw.keys() - {'query', 'at', 'actor', 'scope', 'limit', 'facts', 'thread'}
        if unknown:
            raise ContractError('unknown_request_field', min(unknown))
        route_data = raw.get('facts', {})
        if not isinstance(route_data, dict) or len(route_data) > 24:
            raise ContractError('invalid_facts', 'facts must be an object with at most 24 fields')
        claimed_actor = raw.get('actor', actor or 'operator')
        if actor is not None and claimed_actor != actor:
            raise ContractError('actor_mismatch', 'the request actor is determined by the gateway')
        return cls(
            text(raw.get('query'), 'query', 480),
            instant(raw.get('at', int(time.time())), 'at'),
            key(claimed_actor, 'actor'),
            key(raw.get('scope', 'desk'), 'scope'),
            integer(raw.get('limit', 5), 'limit', 1, 20),
            validate_request_filters(route_data),
            key(raw['thread'], 'thread') if raw.get('thread') is not None else None,
        )


@dataclass(frozen=True, slots=True)
class DetourPoster:
    ref: str
    label: str
    group: str
    route_data: dict
    votes: tuple[tuple[str, float], ...] = ()

    @property
    def score(self):
        return math.fsum(weight for _, weight in self.votes)

    def vote(self, name, amount, **updates):
        return replace(self, votes=(*self.votes, (name, amount)), route_data=self.route_data | updates)

    def deliver(self, fields):
        result = {'ref': self.ref, 'label': self.label, 'group': self.group, 'score': round(self.score, 8),
                  'signals': {key: round(weight, 8) for key, weight in self.votes}}
        result.update({name: self.route_data[name] for name in fields if name in self.route_data})
        return result


@dataclass(slots=True)
class CorridorReview:
    demand: DetourInquiry
    stop_terms: tuple[str, ...] = ()
    candidate_posters: dict[str, DetourPoster] = field(default_factory=dict)
    graph_exceptions: Counter = field(default_factory=Counter)
    notice_versions: dict = field(default_factory=dict)
    earlier_detour: dict = field(default_factory=dict)
    feedback: dict = field(default_factory=dict)
    internal: dict = field(default_factory=dict)
    indexed: set[str] | None = None
    withdrawn: set[str] = field(default_factory=set)
    corridor_trace: dict = field(default_factory=dict)
    featured_posters: list[dict] = field(default_factory=list)

    def __post_init__(self):
        self.stop_terms = self.stop_terms or terms(self.demand.query)

    def reject(self, reference, reason):
        if self.candidate_posters.pop(reference, None) is not None:
            self.graph_exceptions[reason] += 1

    def ordered(self):
        return sorted(self.candidate_posters.values(), key=lambda entry: (-entry.score, entry.ref))


def active(row, at):
    return row.starts <= at and (row.ends is None or at < row.ends)



def amount(raw, label, minimum, maximum, precision):
    measurement = number(raw, label, minimum, maximum)
    quantized = round(measurement, precision)
    if abs(quantized - measurement) > 1e-9:
        raise ContractError('invalid_precision', label)
    return quantized


def measurements(raw, name):
    if not isinstance(raw, (list,tuple)) or len(raw) != 3:
        raise ContractError('invalid_dimensions', name)
    return tuple(amount(edge, name, .1, 2000, 2) for edge in raw)


def validate_request_filters(submitted):
    checked = {}
    if 'commute_stops' in submitted:
        commute_stops = submitted['commute_stops']
        checked['commute_stops'] = strings(commute_stops, 'commute_stops')
    if 'notice_at' in submitted:
        notice_at = submitted['notice_at']
        checked['notice_at'] = instant(notice_at, 'notice_at')
    if 'commute_at' in submitted:
        commute_at = submitted['commute_at']
        checked['commute_at'] = instant(commute_at, 'commute_at')
    if 'poster_density' in submitted:
        poster_density = submitted['poster_density']
        checked['poster_density'] = number(poster_density, 'poster_density', 0, 1_000_000)
    if 'desired_stop_count' in submitted:
        desired_stop_count = submitted['desired_stop_count']
        checked['desired_stop_count'] = amount(desired_stop_count, 'desired_stop_count', 0, 10000, 0)
    if 'walk_extension_cap' in submitted:
        walk_extension_cap = submitted['walk_extension_cap']
        checked['walk_extension_cap'] = amount(walk_extension_cap, 'walk_extension_cap', 0, 25000, 3)
    if 'signage_update_limit' in submitted:
        signage_update_limit = submitted['signage_update_limit']
        checked['signage_update_limit'] = amount(signage_update_limit, 'signage_update_limit', 0, 10000, 2)
    if 'min_leg_count' in submitted:
        min_leg_count = submitted['min_leg_count']
        checked['min_leg_count'] = amount(min_leg_count, 'min_leg_count', 0, 10000, 0)
    if 'max_stop_gap' in submitted:
        max_stop_gap = submitted['max_stop_gap']
        checked['max_stop_gap'] = amount(max_stop_gap, 'max_stop_gap', 0, 25000, 3)
    if 'min_alert_subs' in submitted:
        min_alert_subs = submitted['min_alert_subs']
        checked['min_alert_subs'] = amount(min_alert_subs, 'min_alert_subs', 0, 100000, 0)
    if 'expected_loop_length' in submitted:
        expected_loop_length = submitted['expected_loop_length']
        checked['expected_loop_length'] = amount(expected_loop_length, 'expected_loop_length', 0, 25000, 3)
    if 'max_alert_lag' in submitted:
        max_alert_lag = submitted['max_alert_lag']
        checked['max_alert_lag'] = amount(max_alert_lag, 'max_alert_lag', 0, 10000, 2)
    if 'max_review_age' in submitted:
        max_review_age = submitted['max_review_age']
        checked['max_review_age'] = amount(max_review_age, 'max_review_age', 0, 10000, 2)
    if 'min_revised_seg' in submitted:
        min_revised_seg = submitted['min_revised_seg']
        checked['min_revised_seg'] = amount(min_revised_seg, 'min_revised_seg', 0, 10000, 0)
    if 'min_notice_priority' in submitted:
        min_notice_priority = submitted['min_notice_priority']
        checked['min_notice_priority'] = amount(min_notice_priority, 'min_notice_priority', 0, 10, 0)
    if 'max_headway_delta' in submitted:
        max_headway_delta = submitted['max_headway_delta']
        checked['max_headway_delta'] = amount(max_headway_delta, 'max_headway_delta', 0, 10000, 2)
    if 'expected_run_time' in submitted:
        expected_run_time = submitted['expected_run_time']
        checked['expected_run_time'] = amount(expected_run_time, 'expected_run_time', 0, 10000, 2)
    if 'min_service_left' in submitted:
        min_service_left = submitted['min_service_left']
        checked['min_service_left'] = amount(min_service_left, 'min_service_left', 0, 10000, 2)
    if 'max_sign_deploy' in submitted:
        max_sign_deploy = submitted['max_sign_deploy']
        checked['max_sign_deploy'] = amount(max_sign_deploy, 'max_sign_deploy', 0, 10000, 2)
    if 'min_direction_match' in submitted:
        min_direction_match = submitted['min_direction_match']
        checked['min_direction_match'] = amount(min_direction_match, 'min_direction_match', 0, 100, 3)
    if 'duplicate_route_max' in submitted:
        duplicate_route_max = submitted['duplicate_route_max']
        checked['duplicate_route_max'] = amount(duplicate_route_max, 'duplicate_route_max', 0, 10000, 0)
    if 'min_area_coverage' in submitted:
        min_area_coverage = submitted['min_area_coverage']
        checked['min_area_coverage'] = amount(min_area_coverage, 'min_area_coverage', 0, 1000, 0)
    if 'max_patch_age' in submitted:
        max_patch_age = submitted['max_patch_age']
        checked['max_patch_age'] = amount(max_patch_age, 'max_patch_age', 0, 10000, 2)
    extras = submitted.keys() - checked.keys()
    if extras:
        raise ContractError('unknown_business_field', min(extras))
    return checked

def extract_measurements(row):
    resolved = {}
    if 'affected_stops' in row:
        affected_stops = row['affected_stops']
        resolved['affected_stops'] = amount(affected_stops, 'affected_stops', 0, 10000, 0)
    if 'walking_extension' in row:
        walking_extension = row['walking_extension']
        resolved['walking_extension'] = amount(walking_extension, 'walking_extension', 0, 25000, 3)
    if 'signage_age' in row:
        signage_age = row['signage_age']
        resolved['signage_age'] = amount(signage_age, 'signage_age', 0, 10000, 2)
    if 'leg_count' in row:
        leg_count = row['leg_count']
        resolved['leg_count'] = amount(leg_count, 'leg_count', 0, 10000, 0)
    if 'old_stop_gap' in row:
        old_stop_gap = row['old_stop_gap']
        resolved['old_stop_gap'] = amount(old_stop_gap, 'old_stop_gap', 0, 25000, 3)
    if 'agency_followers' in row:
        agency_followers = row['agency_followers']
        resolved['agency_followers'] = amount(agency_followers, 'agency_followers', 0, 100000, 0)
    if 'loop_length' in row:
        loop_length = row['loop_length']
        resolved['loop_length'] = amount(loop_length, 'loop_length', 0, 25000, 3)
    if 'alert_lag' in row:
        alert_lag = row['alert_lag']
        resolved['alert_lag'] = amount(alert_lag, 'alert_lag', 0, 10000, 2)
    if 'field_review_age' in row:
        field_review_age = row['field_review_age']
        resolved['field_review_age'] = amount(field_review_age, 'field_review_age', 0, 10000, 2)
    if 'revised_segments' in row:
        revised_segments = row['revised_segments']
        resolved['revised_segments'] = amount(revised_segments, 'revised_segments', 0, 10000, 0)
    if 'live_priority' in row:
        live_priority = row['live_priority']
        resolved['live_priority'] = amount(live_priority, 'live_priority', 0, 10, 0)
    if 'headway_delta' in row:
        headway_delta = row['headway_delta']
        resolved['headway_delta'] = amount(headway_delta, 'headway_delta', 0, 10000, 2)
    if 'running_time' in row:
        running_time = row['running_time']
        resolved['running_time'] = amount(running_time, 'running_time', 0, 10000, 2)
    if 'remaining_service' in row:
        remaining_service = row['remaining_service']
        resolved['remaining_service'] = amount(remaining_service, 'remaining_service', 0, 10000, 2)
    if 'sign_deploy' in row:
        sign_deploy = row['sign_deploy']
        resolved['sign_deploy'] = amount(sign_deploy, 'sign_deploy', 0, 10000, 2)
    if 'direction_match' in row:
        direction_match = row['direction_match']
        resolved['direction_match'] = amount(direction_match, 'direction_match', 0, 100, 3)
    if 'duplicate_load' in row:
        duplicate_load = row['duplicate_load']
        resolved['duplicate_load'] = amount(duplicate_load, 'duplicate_load', 0, 10000, 0)
    if 'area_spread' in row:
        area_spread = row['area_spread']
        resolved['area_spread'] = amount(area_spread, 'area_spread', 0, 1000, 0)
    if 'patch_age' in row:
        patch_age = row['patch_age']
        resolved['patch_age'] = amount(patch_age, 'patch_age', 0, 10000, 2)
    return resolved
