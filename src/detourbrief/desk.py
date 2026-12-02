from .journal import DetourRegister
from .schema import ContractError, DetourInquiry, CorridorReview, boolean, checksum, encode, instant, integer, key, text
from . import session_memory

from .stop_glossary import service as stop_glossary
from .detour_cards import service as detour_cards
from .corridor_overlap import service as corridor_overlap
from .live_notices import service as live_notices
from .poster_similarity import service as poster_similarity
from .corridor_balance import service as corridor_balance
from .card_digest import service as card_digest

ORDER = (stop_glossary, detour_cards, corridor_overlap, live_notices, poster_similarity, corridor_balance, card_digest)
OPERATORS = {module.STAGE: module for module in ORDER}
LEXICON, INVENTORY, *RULES, DELIVERY = ORDER
PROTECTED = ()


def parse_operations(raw):
    commands = raw.get('operations', {})
    if not isinstance(commands, dict) or set(commands) - OPERATORS.keys():
        raise ContractError('unknown_stage', 'operation keys must identify known stages')
    for stage, items in commands.items():
        if not isinstance(items, list) or len(items) > 1000:
            raise ContractError('invalid_patch', stage)
    return commands


def parse_blocks(raw):
    items = raw.get('withdrawals', {})
    if not isinstance(items, dict) or len(items) > 1000:
        raise ContractError('invalid_withdrawals', 'withdrawals must be keyed by reference')
    return {key(ref, 'reference'): boolean(block, ref) for ref, block in items.items()}


def parse_release(raw):
    unexpected = raw.keys() - {'command', 'expected', 'reason', 'operations', 'withdrawals', 'restore'}
    if unexpected:
        raise ContractError('unknown_release_field', min(unexpected))
    identifier = key(raw.get('command'), 'command')
    expected = integer(raw.get('expected'), 'expected', 0, 2**63 - 1)
    restore = raw.get('restore')
    if restore is not None:
        restore = integer(restore, 'restore', 0, 2**63 - 1)
    return identifier, expected, text(raw.get('reason'), 'reason'), restore


class TransitDesk:
    def __init__(self, filename):
        self.journal = DetourRegister(filename)

    def publish(self, raw):
        identifier, expected, reason, restore = parse_release(raw)
        commands = parse_operations(raw)
        withdrawals = parse_blocks(raw)
        if restore is not None and (commands or withdrawals):
            raise ContractError('mixed_restore', 'restore must be submitted independently')
        digest = checksum(raw)
        with self.journal.transaction(change=True) as db:
            replay = self.journal.load_replay(db, identifier, digest)
            if replay is not None:
                return replay | {'replayed': True}
            previous = self.journal.head(db)
            if previous != expected:
                raise ContractError('revision_conflict', f'expected {expected}, current {previous}')
            if restore is not None and not db.execute('SELECT 1 FROM releases WHERE revision=?', (restore,)).fetchone():
                raise ContractError('unknown_release', str(restore))
            current = self.journal.read_profiles(db, previous)
            if restore is None:
                source = current
            else:
                source = self.journal.read_profiles(db, restore)
                for stage in PROTECTED:
                    if stage in current:
                        source[stage] = current[stage]
            revision = previous + 1
            bindings = {stage: profile for stage, (profile, _, _) in source.items()}
            rejected = {}
            changes = {}
            for stage, operations in commands.items():
                module = OPERATORS[stage]
                profile, old_sum, original = current.get(stage, (0, '', []))
                rows, failures = module.apply_patch(original, operations, revision)
                if failures:
                    rejected[stage] = failures
                if checksum(rows) != old_sum and (rows or original):
                    index = module.index_rows if module is INVENTORY else None
                    self.journal.build_profile(db, stage, revision, (profile, original), rows, index)
                    bindings[stage] = revision
                    changes[stage] = {'before': len(original), 'after': len(rows)}
            if not changes and not withdrawals and restore is None:
                revision = previous
            else:
                self.journal.commit_release(db, revision, previous, restore, reason, bindings, withdrawals)
            receipt = dict(revision=revision, parent=previous, restored_from=restore,
                           profiles=bindings, changes=changes, rejected=rejected,
                           withdrawal_changes=len(withdrawals), replayed=False)
            db.execute('INSERT INTO commands VALUES (?,?,?)', (identifier, digest, encode(receipt)))
            return receipt

    def lookup(self, raw, actor=None):
        demand = DetourInquiry.parse(raw, actor)
        with self.journal.transaction(change=True) as db:
            revision = self.journal.head(db)
            source = self.journal.read_profiles(db, revision)
            frame = CorridorReview(demand, earlier_detour=self.journal.remembered(db, demand),
                          withdrawn=self.journal.withdrawal_refs(db))

            for module in ORDER:
                profile, digest, rows = source.get(module.STAGE, (0, '', []))
                frame.notice_versions[module.STAGE] = {'version': profile, 'digest': digest[:16]}
                if module is INVENTORY:
                    frame.indexed = self.journal.find_refs(db, module.STAGE, profile, frame.stop_terms)
                module.evaluate(frame, rows)
            # 汇总本轮首屏证据，生成下一轮可用的会话线索；查空时携带旧线索。
            session_memory.remember_clue(frame)
            exposure = self.journal.record_lookup(db, demand, revision, frame.corridor_trace.get('remember'),
                                                  len(frame.featured_posters), frame.corridor_trace.pop('allocation', None))
        for private_field in ('remember',):
            frame.corridor_trace.pop(private_field, None)
        return {'revision': revision, 'request': exposure, 'profiles': frame.notice_versions, 'result': frame.featured_posters,
                'context': frame.corridor_trace, 'reasons': dict(sorted(frame.graph_exceptions.items()))}

    def feedback(self, raw, actor=None):
        raise ContractError('unsupported_feedback', 'this workflow does not allocate exposures')

    def status(self):
        with self.journal.transaction() as db:
            parent = self.journal.head(db)
            current = self.journal.read_profiles(db, parent)
            history = [dict(row) for row in db.execute('SELECT * FROM releases ORDER BY revision DESC LIMIT 15')]
            return {'revision': parent, 'history': history,
                    'withdrawn': sorted(self.journal.withdrawal_refs(db)),
                    'profiles': {stage: {'version': ver, 'rows': len(rows), 'digest': digest[:16]}
                                 for stage, (ver, digest, rows) in current.items()}}
