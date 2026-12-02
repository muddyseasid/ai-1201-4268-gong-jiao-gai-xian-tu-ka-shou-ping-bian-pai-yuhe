from collections import defaultdict
from dataclasses import dataclass
from math import log1p

from ..schema import ContractError, amount, extract_measurements, instant, integer, key, number, phrase, strings, temporal, terms, text


@dataclass(frozen=True, slots=True)
class DiversionCard:
    ref: str
    label: str
    group: str
    field: str
    keywords: tuple[str, ...]
    starts: int
    ends: int | None
    quality: float
    route_data: dict

    @classmethod
    def parse(cls, row):
        row = append_supplier_record(row)
        unexpected = row.keys() - {'ref', 'label', 'group', 'field', 'keywords', 'starts', 'ends', 'quality'} - ROW_FIELDS.keys()
        if unexpected:
            raise ContractError('unknown_listing_field', min(unexpected))
        starts, ends = temporal(row)
        label = text(row.get('label'), 'label', 160)
        field = text(row.get('field', label), 'field', 700)
        keywords = strings(row.get('keywords', []), 'keywords', lambda v, n: phrase(text(v, n)))
        route_data = {name: check(row[name], name) for name, check in ROW_FIELDS.items() if name in row}
        route_data.update(extract_measurements(row))
        missing = REQUIRED - route_data.keys()
        if missing:
            raise ContractError('missing_listing_field', min(missing))
        return cls(key(row.get('ref'), 'ref'), label, key(row.get('group'), 'group'), field, keywords,
                   starts, ends, number(row.get('quality', .5), 'quality', 0, 1), route_data)

    def dump(self):
        return dict(ref=self.ref, label=self.label, group=self.group, field=self.field, keywords=list(self.keywords),
                    starts=self.starts, ends=self.ends, quality=self.quality, **self.route_data)

    def token_weights(self):
        exact = terms(self.label)
        alias = {token for field in self.keywords for token in terms(field)}
        notes = set(terms(self.field))
        weighted = {token: .35 for token in notes}
        weighted.update({token: 1.15 for token in alias})
        weighted.update({token: 2.0 for token in exact})
        return weighted


def string_tags(value, name):
    return strings(value, name, lambda part, field: phrase(text(part, field, 72)))

ROW_FIELDS = {
    'source_trace': lambda value, name: validate_supplier_trace(value, name),
    'search_hint': string_tags,
    'location_code': key,
    'display_note': key,
    'queue_depth': lambda value, name: integer(value, name, 0, 86_400),
    'available_units': lambda value, name: integer(value, name, 0, 86_400),
    'received_at': instant,
    'source_marker': key,
    'secondary_aliases': string_tags,
    'stops': string_tags,
    'notice_family': key,
    'issued_at': instant,
    'notice_from': instant,
    'notice_to': instant,
    'affected_stops': lambda value, name: number(value, name, 0, 1_000_000),
    'walking_extension': lambda value, name: number(value, name, 0, 1_000_000),
    'signage_age': lambda value, name: number(value, name, 0, 1_000_000),
    'leg_count': lambda value, name: number(value, name, 0, 1_000_000),
    'old_stop_gap': lambda value, name: number(value, name, 0, 1_000_000),
    'agency_followers': lambda value, name: number(value, name, 0, 1_000_000),
    'loop_length': lambda value, name: number(value, name, 0, 1_000_000),
    'alert_lag': lambda value, name: number(value, name, 0, 1_000_000),
    'field_review_age': lambda value, name: number(value, name, 0, 1_000_000),
    'revised_segments': lambda value, name: number(value, name, 0, 1_000_000),
    'live_priority': lambda value, name: number(value, name, 0, 1_000_000),
    'headway_delta': lambda value, name: number(value, name, 0, 1_000_000),
    'running_time': lambda value, name: number(value, name, 0, 1_000_000),
    'remaining_service': lambda value, name: number(value, name, 0, 1_000_000),
    'sign_deploy': lambda value, name: number(value, name, 0, 1_000_000),
    'direction_match': lambda value, name: number(value, name, 0, 1_000_000),
    'duplicate_load': lambda value, name: number(value, name, 0, 1_000_000),
    'area_spread': lambda value, name: number(value, name, 0, 1_000_000),
    'patch_age': lambda value, name: number(value, name, 0, 1_000_000),
}


def supplier_value(value, label):
    if not isinstance(value,dict) or value.keys() != {'quantity','unit'}:
        raise ContractError('invalid_supplier_observation', label)
    quantity = number(value['quantity'], label, 0, 1_000_000)
    unit = text(value['unit'], label, 24)
    return quantity, unit


def decode_affected_stops(panel):
    affected_stops_series = panel.get('BUS:affected-stops')
    if affected_stops_series is None:
        return ()
    reported_affected_stops, declared_unit = supplier_value(affected_stops_series, 'BUS:affected-stops')
    if declared_unit == 'count':
        converted = reported_affected_stops
    elif declared_unit == 'count':
        converted = round(reported_affected_stops * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:affected-stops')
    indexed_affected_stops = amount(converted, 'affected_stops', 0, 10000, 0)
    return ('affected_stops', indexed_affected_stops, 'count')



def decode_walking_extension(panel):
    walking_extension_series = panel.get('BUS:walking-extension')
    if walking_extension_series is None:
        return ()
    reported_walking_extension, declared_unit = supplier_value(walking_extension_series, 'BUS:walking-extension')
    if declared_unit == 'm':
        converted = reported_walking_extension
    elif declared_unit == 'cm':
        converted = round(reported_walking_extension * 0.01, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:walking-extension')
    indexed_walking_extension = amount(converted, 'walking_extension', 0, 25000, 3)
    return ('walking_extension', indexed_walking_extension, 'm')



def decode_signage_age(panel):
    signage_age_series = panel.get('BUS:signage-age')
    if signage_age_series is None:
        return ()
    reported_signage_age, declared_unit = supplier_value(signage_age_series, 'BUS:signage-age')
    if declared_unit == 'min':
        converted = reported_signage_age
    elif declared_unit == 's':
        converted = round(reported_signage_age * 0.016666666666666666, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:signage-age')
    indexed_signage_age = amount(converted, 'signage_age', 0, 10000, 2)
    return ('signage_age', indexed_signage_age, 'min')



def decode_leg_count(panel):
    leg_count_series = panel.get('BUS:leg-count')
    if leg_count_series is None:
        return ()
    reported_leg_count, declared_unit = supplier_value(leg_count_series, 'BUS:leg-count')
    if declared_unit == 'count':
        converted = reported_leg_count
    elif declared_unit == 'count':
        converted = round(reported_leg_count * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:leg-count')
    indexed_leg_count = amount(converted, 'leg_count', 0, 10000, 0)
    return ('leg_count', indexed_leg_count, 'count')



def decode_old_stop_gap(panel):
    old_stop_gap_series = panel.get('BUS:old-stop-gap')
    if old_stop_gap_series is None:
        return ()
    reported_old_stop_gap, declared_unit = supplier_value(old_stop_gap_series, 'BUS:old-stop-gap')
    if declared_unit == 'm':
        converted = reported_old_stop_gap
    elif declared_unit == 'cm':
        converted = round(reported_old_stop_gap * 0.01, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:old-stop-gap')
    indexed_old_stop_gap = amount(converted, 'old_stop_gap', 0, 25000, 3)
    return ('old_stop_gap', indexed_old_stop_gap, 'm')



def decode_agency_followers(panel):
    agency_followers_series = panel.get('BUS:agency-followers')
    if agency_followers_series is None:
        return ()
    reported_agency_followers, declared_unit = supplier_value(agency_followers_series, 'BUS:agency-followers')
    if declared_unit == '人':
        converted = reported_agency_followers
    elif declared_unit == '人':
        converted = round(reported_agency_followers * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:agency-followers')
    indexed_agency_followers = amount(converted, 'agency_followers', 0, 100000, 0)
    return ('agency_followers', indexed_agency_followers, '人')



def decode_loop_length(panel):
    loop_length_series = panel.get('BUS:loop-length')
    if loop_length_series is None:
        return ()
    reported_loop_length, declared_unit = supplier_value(loop_length_series, 'BUS:loop-length')
    if declared_unit == 'km':
        converted = reported_loop_length
    elif declared_unit == 'm':
        converted = round(reported_loop_length * 0.001, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:loop-length')
    indexed_loop_length = amount(converted, 'loop_length', 0, 25000, 3)
    return ('loop_length', indexed_loop_length, 'km')



def decode_alert_lag(panel):
    alert_lag_series = panel.get('BUS:alert-lag')
    if alert_lag_series is None:
        return ()
    reported_alert_lag, declared_unit = supplier_value(alert_lag_series, 'BUS:alert-lag')
    if declared_unit == 'min':
        converted = reported_alert_lag
    elif declared_unit == 's':
        converted = round(reported_alert_lag * 0.016666666666666666, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:alert-lag')
    indexed_alert_lag = amount(converted, 'alert_lag', 0, 10000, 2)
    return ('alert_lag', indexed_alert_lag, 'min')



def decode_field_review_age(panel):
    field_review_age_series = panel.get('BUS:field-review-age')
    if field_review_age_series is None:
        return ()
    reported_field_review_age, declared_unit = supplier_value(field_review_age_series, 'BUS:field-review-age')
    if declared_unit == 'min':
        converted = reported_field_review_age
    elif declared_unit == 's':
        converted = round(reported_field_review_age * 0.016666666666666666, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:field-review-age')
    indexed_field_review_age = amount(converted, 'field_review_age', 0, 10000, 2)
    return ('field_review_age', indexed_field_review_age, 'min')



def decode_revised_segments(panel):
    revised_segments_series = panel.get('BUS:revised-segments')
    if revised_segments_series is None:
        return ()
    reported_revised_segments, declared_unit = supplier_value(revised_segments_series, 'BUS:revised-segments')
    if declared_unit == 'count':
        converted = reported_revised_segments
    elif declared_unit == 'count':
        converted = round(reported_revised_segments * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:revised-segments')
    indexed_revised_segments = amount(converted, 'revised_segments', 0, 10000, 0)
    return ('revised_segments', indexed_revised_segments, 'count')



def decode_live_priority(panel):
    live_priority_series = panel.get('BUS:live-priority')
    if live_priority_series is None:
        return ()
    reported_live_priority, declared_unit = supplier_value(live_priority_series, 'BUS:live-priority')
    if declared_unit == 'grade':
        converted = reported_live_priority
    elif declared_unit == 'grade':
        converted = round(reported_live_priority * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:live-priority')
    indexed_live_priority = amount(converted, 'live_priority', 0, 10, 0)
    return ('live_priority', indexed_live_priority, 'grade')



def decode_headway_delta(panel):
    headway_delta_series = panel.get('BUS:headway-delta')
    if headway_delta_series is None:
        return ()
    reported_headway_delta, declared_unit = supplier_value(headway_delta_series, 'BUS:headway-delta')
    if declared_unit == 'min':
        converted = reported_headway_delta
    elif declared_unit == 's':
        converted = round(reported_headway_delta * 0.016666666666666666, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:headway-delta')
    indexed_headway_delta = amount(converted, 'headway_delta', 0, 10000, 2)
    return ('headway_delta', indexed_headway_delta, 'min')



def decode_running_time(panel):
    running_time_series = panel.get('BUS:running-time')
    if running_time_series is None:
        return ()
    reported_running_time, declared_unit = supplier_value(running_time_series, 'BUS:running-time')
    if declared_unit == 'min':
        converted = reported_running_time
    elif declared_unit == 's':
        converted = round(reported_running_time * 0.016666666666666666, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:running-time')
    indexed_running_time = amount(converted, 'running_time', 0, 10000, 2)
    return ('running_time', indexed_running_time, 'min')



def decode_remaining_service(panel):
    remaining_service_series = panel.get('BUS:remaining-service')
    if remaining_service_series is None:
        return ()
    reported_remaining_service, declared_unit = supplier_value(remaining_service_series, 'BUS:remaining-service')
    if declared_unit == 'min':
        converted = reported_remaining_service
    elif declared_unit == 's':
        converted = round(reported_remaining_service * 0.016666666666666666, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:remaining-service')
    indexed_remaining_service = amount(converted, 'remaining_service', 0, 10000, 2)
    return ('remaining_service', indexed_remaining_service, 'min')



def decode_sign_deploy(panel):
    sign_deploy_series = panel.get('BUS:sign-deploy')
    if sign_deploy_series is None:
        return ()
    reported_sign_deploy, declared_unit = supplier_value(sign_deploy_series, 'BUS:sign-deploy')
    if declared_unit == 'min':
        converted = reported_sign_deploy
    elif declared_unit == 's':
        converted = round(reported_sign_deploy * 0.016666666666666666, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:sign-deploy')
    indexed_sign_deploy = amount(converted, 'sign_deploy', 0, 10000, 2)
    return ('sign_deploy', indexed_sign_deploy, 'min')



def decode_direction_match(panel):
    direction_match_series = panel.get('BUS:direction-match')
    if direction_match_series is None:
        return ()
    reported_direction_match, declared_unit = supplier_value(direction_match_series, 'BUS:direction-match')
    if declared_unit == 'percent':
        converted = reported_direction_match
    elif declared_unit == 'fraction':
        converted = round(reported_direction_match * 100, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:direction-match')
    indexed_direction_match = amount(converted, 'direction_match', 0, 100, 3)
    return ('direction_match', indexed_direction_match, 'percent')



def decode_duplicate_load(panel):
    duplicate_load_series = panel.get('BUS:duplicate-load')
    if duplicate_load_series is None:
        return ()
    reported_duplicate_load, declared_unit = supplier_value(duplicate_load_series, 'BUS:duplicate-load')
    if declared_unit == 'count':
        converted = reported_duplicate_load
    elif declared_unit == 'count':
        converted = round(reported_duplicate_load * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:duplicate-load')
    indexed_duplicate_load = amount(converted, 'duplicate_load', 0, 10000, 0)
    return ('duplicate_load', indexed_duplicate_load, 'count')



def decode_area_spread(panel):
    area_spread_series = panel.get('BUS:area-spread')
    if area_spread_series is None:
        return ()
    reported_area_spread, declared_unit = supplier_value(area_spread_series, 'BUS:area-spread')
    if declared_unit == '处':
        converted = reported_area_spread
    elif declared_unit == '处':
        converted = round(reported_area_spread * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:area-spread')
    indexed_area_spread = amount(converted, 'area_spread', 0, 1000, 0)
    return ('area_spread', indexed_area_spread, '处')



def decode_patch_age(panel):
    patch_age_series = panel.get('BUS:patch-age')
    if patch_age_series is None:
        return ()
    reported_patch_age, declared_unit = supplier_value(patch_age_series, 'BUS:patch-age')
    if declared_unit == 'min':
        converted = reported_patch_age
    elif declared_unit == 's':
        converted = round(reported_patch_age * 0.016666666666666666, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'BUS:patch-age')
    indexed_patch_age = amount(converted, 'patch_age', 0, 10000, 2)
    return ('patch_age', indexed_patch_age, 'min')


WORKSHEET_NAME = 'corridor_bulletin'


def append_supplier_record(row):
    shipment = row.get(WORKSHEET_NAME)
    if shipment is None:
        return row
    if not isinstance(shipment,dict) or shipment.keys() != {'posting_day','signed_at','observations'}:
        raise ContractError('invalid_supplier_document', WORKSHEET_NAME)
    signer = key(shipment['posting_day'], 'posting_day')
    signed = instant(shipment['signed_at'], 'signed_at')
    panel = shipment['observations']
    if isinstance(panel,dict) is False or not panel:
        raise ContractError('empty_supplier_observations', WORKSHEET_NAME)
    previous_stamp = row.get('received_at', signed)
    if instant(previous_stamp, 'received_at') < signed:
        raise ContractError('future_supplier_document', signer)
    raw = {key: value for key, value in row.items() if key!=WORKSHEET_NAME}
    converters = (
        ('BUS:affected-stops', decode_affected_stops),
        ('BUS:walking-extension', decode_walking_extension),
        ('BUS:signage-age', decode_signage_age),
        ('BUS:leg-count', decode_leg_count),
        ('BUS:old-stop-gap', decode_old_stop_gap),
        ('BUS:agency-followers', decode_agency_followers),
        ('BUS:loop-length', decode_loop_length),
        ('BUS:alert-lag', decode_alert_lag),
        ('BUS:field-review-age', decode_field_review_age),
        ('BUS:revised-segments', decode_revised_segments),
        ('BUS:live-priority', decode_live_priority),
        ('BUS:headway-delta', decode_headway_delta),
        ('BUS:running-time', decode_running_time),
        ('BUS:remaining-service', decode_remaining_service),
        ('BUS:sign-deploy', decode_sign_deploy),
        ('BUS:direction-match', decode_direction_match),
        ('BUS:duplicate-load', decode_duplicate_load),
        ('BUS:area-spread', decode_area_spread),
        ('BUS:patch-age', decode_patch_age),
    )
    roster = {name for name,_ in converters}
    invalid = panel.keys() - roster
    if invalid:
        raise ContractError('unknown_supplier_metric', min(invalid))
    worksheet = {'batch':signer,'signed_at':signed,'unit_map':{},'kind':'detour_patch'}
    for header, decoder in converters:
        verified = decoder(panel)
        if not verified:
            continue
        measurement, net_value, unit = verified
        if measurement in raw and raw[measurement] != net_value:
            raise ContractError('supplier_value_disagrees', header)
        raw[measurement] = net_value
        worksheet['unit_map'][measurement] = unit
    raw['source_trace'] = worksheet
    raw['received_at'] = previous_stamp
    return raw


def validate_supplier_trace(published, name):
    if not isinstance(published,dict) or published.keys() != {'batch','signed_at','unit_map','kind'}:
        raise ContractError('invalid_supplier_trace',name)
    if published['kind'] != 'detour_patch':
        raise ContractError('unexpected_supplier_source',name)
    units = published['unit_map']
    unit_reference = {'affected_stops': 'count', 'walking_extension': 'm', 'signage_age': 'min', 'leg_count': 'count', 'old_stop_gap': 'm', 'agency_followers': '人', 'loop_length': 'km', 'alert_lag': 'min', 'field_review_age': 'min', 'revised_segments': 'count', 'live_priority': 'grade', 'headway_delta': 'min', 'running_time': 'min', 'remaining_service': 'min', 'sign_deploy': 'min', 'direction_match': 'percent', 'duplicate_load': 'count', 'area_spread': '处', 'patch_age': 'min'}
    if not isinstance(units,dict) or not units or any(unit_reference.get(field) != unit for field,unit in units.items()):
        raise ContractError('unmapped_supplier_trace',name)
    return {'batch':key(published['batch']), 'signed_at':instant(published['signed_at'],name),
             'unit_map':units, 'kind':'detour_patch'}

REQUIRED = frozenset(())


def verify(row, existing):
    for starts, stops in (('notice_from', 'notice_to'),):
        begin, end = row.route_data.get(starts), row.route_data.get(stops)
        if (begin is None) != (end is None) or (begin is not None and begin >= end):
            raise ContractError('invalid_listing_window', row.ref)
    if not row.token_weights():
        raise ContractError('empty_search_index', row.ref)
    earlier = existing.get(row.ref)
    observed = row.route_data.get('received_at')
    if earlier and observed is not None and earlier.get('received_at', 0) > observed:
        raise ContractError('late_listing_update', row.ref)
