"""Qinghe evidence selection and source-preserving member attributes.

Identity resolution and object generation remain in the course platform.
S1 identity/attributes and S2 sourceful contact policy are independently versioned.
"""
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
from pathlib import Path
import csv
import io
import unicodedata


RULE_VERSION = 'qinghe-w05-rules-20261130.1'
MISSING = {'', 'NULL', '-', '无'}
NAME_MISSING = {'NA', 'N/A'}
SOURCE_FILES = {'CRM': ('crm_member_export.csv', 'hy_id'),
                'POS': ('pos_member_export.csv', 'pos_member_id')}


def _date(value):
    return date.fromisoformat(value)


def _clean(value, *, code=False):
    if value is None:
        return None
    value = unicodedata.normalize('NFKC', str(value)).strip()
    if value in MISSING:
        return None
    return value.upper() if code else value


def _account_ids(record):
    return {record[k] for k in ('source_id', 'left_source_id', 'right_source_id',
                               'pos_source_id', 'crm_source_id') if record.get(k)}


def _basis_index(materials):
    result = {}
    for number, row in enumerate(materials.get('business_basis.csv', []), 1):
        key = row.get('document_id')
        if not key or key in result:
            raise ValueError('MISSING_OR_DUPLICATE_BASIS_DOCUMENT_ID')
        result[key] = (number, row)
    return result


def _basis_error(record, materials, index, ref, kind):
    """Validate the actual cited row and scope before applying a replacement."""
    entry = index.get(record.get('basis_document_id'))
    if not entry:
        return 'BASIS_DOCUMENT_NOT_FOUND'
    try:
        number = int(record.get('basis_row', ''))
        rows = materials[record['basis_file']]
        if number < 1:
            return 'INVALID_BASIS_ROW'
        cited = rows[number - 1]
    except (ValueError, TypeError, IndexError, KeyError):
        return 'BASIS_POSITION_NOT_FOUND'
    # Identity and registration audits in this delivery cite the business register.
    if record['basis_file'] != 'business_basis.csv':
        return 'UNSUPPORTED_IDENTITY_BASIS_SOURCE'
    basis = entry[1]
    if cited != basis or cited.get('document_id') != record['basis_document_id']:
        return 'BASIS_POSITION_MISMATCH'
    if basis.get('kind') != kind:
        return 'BASIS_KIND_MISMATCH'
    if not _account_ids(record) <= set(basis.get('source_accounts', '').split('|')):
        return 'BASIS_ACCOUNT_SCOPE_MISMATCH'
    if not basis.get('checked_material', '').strip() or not basis.get('issuer', '').strip():
        return 'BASIS_DESCRIPTION_MISSING'
    try:
        if _date(basis['checked_at']) > ref:
            return 'BASIS_AFTER_REFERENCE_DATE'
    except (KeyError, ValueError, TypeError):
        return 'INVALID_BASIS_DATE'
    return None


def _record_error(record, ref, state, confirmed_field):
    if record.get('status') != state:
        return 'INACTIVE_OR_UNCONFIRMED_RECORD'
    try:
        if not _date(record['valid_from']) <= ref < _date(record['valid_until']):
            return 'OUTSIDE_EFFECTIVE_INTERVAL'
        if _date(record[confirmed_field]) > ref:
            return 'CONFIRMATION_AFTER_REFERENCE_DATE'
    except (KeyError, ValueError, TypeError):
        return 'INVALID_RECORD_DATE'
    return None


def _finding(filename, number, record, reason, **extra):
    return {'source_file': filename, 'source_row': number,
            'record_id': record.get('record_id'), 'reason': reason,
            'source_ids': sorted(_account_ids(record)), 'raw': dict(record),
            'rule_version': RULE_VERSION, **extra}


def _validate_accounts(accounts):
    ids = set()
    for account in accounts:
        system = account.get('system')
        if system not in SOURCE_FILES:
            raise ValueError('UNSUPPORTED_SOURCE_SYSTEM')
        filename, id_field = SOURCE_FILES[system]
        sid = account.get('source_id')
        raw_id = account.get('raw', {}).get(id_field)
        if (not raw_id or sid != system + ':' + raw_id or sid in ids
                or account.get('source_file') != filename
                or type(account.get('source_row')) is not int
                or account['source_row'] < 1):
            raise ValueError('INVALID_OR_DUPLICATE_SOURCE_ACCOUNT')
        ids.add(sid)
    return ids


def _verified_coverage(accounts, materials, ref, findings):
    """Coverage is tied to actual bytes, the supplied rows and the exception file."""
    coverage = materials.get('coverage', {})
    review = coverage.get('account_review', {})
    try:
        valid_time = (_date(coverage['reference_date']) == ref
                      and _date(review['reviewed_at']) <= ref)
    except (KeyError, ValueError, TypeError):
        valid_time = False
    if not valid_time or not review.get('statement', '').strip():
        findings.append({'reason': 'ACCOUNT_REVIEW_COVERAGE_MISSING_OR_INVALID',
                         'source_file': 'coverage.json', 'rule_version': RULE_VERSION})
        return set(), False
    root = Path(materials.get('raw_dir', '')).resolve()
    manifest = materials.get('manifest', {})
    scope = review.get('scope_files', [])
    by_file = defaultdict(list)
    for account in accounts:
        by_file[account['source_file']].append(account)

    def file_ok(filename, expected=None, *, supplied_rows=None):
        # Material files are local, flat filenames; never follow arbitrary references.
        if not filename or Path(filename).name != filename:
            return False
        path = root / filename
        if not path.is_file() or path.resolve().parent != root:
            return False
        data = path.read_bytes()
        actual = sha256(data).hexdigest()
        declared = manifest.get('sha256', {}).get(filename)
        if actual != declared or (expected is not None and actual != expected):
            return False
        if supplied_rows is not None:
            # Check the same bytes that passed the hash, in source-row order.
            # DictWriter fills omitted optional cells with empty strings.
            try:
                reader = csv.DictReader(io.StringIO(data.decode('utf-8-sig'), newline=''))
                fields = reader.fieldnames or []
                disk_rows = list(reader)
            except (UnicodeError, csv.Error):
                return False
            return (len(disk_rows) == len(supplied_rows)
                    and all(isinstance(row, dict) and set(row) <= set(fields)
                            and disk == {key: row.get(key, '') for key in fields}
                            for disk, row in zip(disk_rows, supplied_rows)))
        return True

    exception_file = review.get('exceptions_file')
    exceptions_ok = (exception_file == 'operational_verification.csv'
                     and isinstance(materials.get(exception_file), list)
                     and file_ok(exception_file, supplied_rows=materials[exception_file]))
    if not exceptions_ok:
        findings.append({'reason': 'ACCOUNT_REVIEW_EXCEPTIONS_NOT_VERIFIED',
                         'source_file': 'coverage.json', 'rule_version': RULE_VERSION})
    covered = set()
    for filename, group in sorted(by_file.items()):
        expected = review.get('file_sha256', {}).get(filename)
        rows = materials.get(filename, [])
        positions = [a['source_row'] for a in group]
        provenance_ok = (len(group) == len(rows) and len(set(positions)) == len(rows)
                         and all(0 < a['source_row'] <= len(rows)
                                 and rows[a['source_row']-1] == a['raw'] for a in group))
        ok = (filename in scope and bool(expected) and file_ok(filename, expected)
              and provenance_ok and exceptions_ok)
        findings.append({'reason': 'ACCOUNT_REVIEW_COVERAGE_CHECK', 'source_file': filename,
                         'coverage_file': 'coverage.json', 'covered': bool(ok),
                         'source_count': len(group), 'reviewed_at': review['reviewed_at'],
                         'expected_sha256': expected, 'source_rows_match': provenance_ok,
                         'exceptions_verified': exceptions_ok, 'rule_version': RULE_VERSION})
        if ok:
            covered.update(a['source_id'] for a in group)
    return covered, exceptions_ok


def identity_evidence(accounts,materials):
    """Select locatable evidence; the public resolver owns graph/identity decisions."""
    ids = _validate_accounts(accounts)
    ref = _date(materials['reference_date'])
    basis = _basis_index(materials)
    findings, entries, candidates, evidence = [], {}, {}, []
    blocked_singletons = set()
    specs = [('migration_records.csv', 'success', 'business_date',
              'pos_source_id', 'crm_source_id', 'MIGRATION_RECEIPT'),
             ('account_review_records.csv', 'current', 'confirmed_at',
              'left_source_id', 'right_source_id', 'ACCOUNT_REVIEW')]
    for filename, state, confirmed, left_key, right_key, kind in specs:
        if filename not in materials:
            raise ValueError('IDENTITY_MATERIAL_MISSING:' + filename)
        for number, record in enumerate(materials[filename], 1):
            rid = record.get('record_id')
            if not rid or rid in entries:
                raise ValueError('MISSING_OR_DUPLICATE_BUSINESS_RECORD_ID')
            left, right = record.get(left_key), record.get(right_key)
            relation = 'same' if state == 'success' else record.get('conclusion')
            item = {'file': filename, 'row': number, 'record': record,
                    'left': left, 'right': right, 'relation': relation}
            entries[rid] = item
            reason = _record_error(record, ref, state, confirmed)
            if reason is None and record.get('scope') != 'specified_accounts':
                reason = 'IDENTITY_SCOPE_UNCONFIRMED'
            if reason is None and relation not in {'same', 'different', 'unresolved'}:
                reason = 'IDENTITY_CONCLUSION_UNCONFIRMED'
            if reason is None and (not left or not right or left == right):
                reason = 'INVALID_IDENTITY_ENDPOINTS'
            if reason is None:
                reason = _basis_error(record, materials, basis, ref, kind)
            if reason:
                findings.append(_finding(filename, number, record, reason))
                if reason not in {'INACTIVE_OR_UNCONFIRMED_RECORD', 'OUTSIDE_EFFECTIVE_INTERVAL'} or record.get('status') == 'unknown':
                    blocked_singletons.update(_account_ids(record) & ids)
            else:
                candidates[rid] = item

    # Only fully checked corrections can retire older evidence. Ambiguous corrections
    # become unresolved evidence, so a newer date never silently decides a conflict.
    targets = defaultdict(list)
    issues = {}
    for rid, item in candidates.items():
        target = item['record'].get('replaces_record_id')
        if not target:
            continue
        targets[target].append(rid)
        old = entries.get(target)
        if not old:
            issues[rid] = 'REPLACEMENT_TARGET_NOT_FOUND'
        elif not _account_ids(old['record']) <= set(basis[item['record']['basis_document_id']][1]['source_accounts'].split('|')):
            issues[rid] = 'REPLACEMENT_SCOPE_NOT_SUPPORTED'
    for target, replacement_ids in targets.items():
        if len(replacement_ids) > 1:
            for rid in replacement_ids:
                issues[rid] = 'COMPETING_REPLACEMENTS'
    for rid in candidates:
        chain, current = [], rid
        while current in candidates and candidates[current]['record'].get('replaces_record_id'):
            if current in chain:
                for cyclic in chain[chain.index(current):]:
                    issues[cyclic] = 'CYCLIC_REPLACEMENT'
                break
            chain.append(current)
            current = candidates[current]['record']['replaces_record_id']
    retired = {item['record']['replaces_record_id'] for rid, item in candidates.items()
               if rid not in issues and item['record'].get('replaces_record_id')}
    for rid, item in candidates.items():
        filename, number, record = item['file'], item['row'], item['record']
        if rid in retired:
            findings.append(_finding(filename, number, record, 'EXPLICITLY_REPLACED',
                                     replaced_by=sorted(targets[rid])))
            continue
        left, right = item['left'], item['right']
        missing = sorted({left, right} - ids)
        if missing:
            findings.append(_finding(filename, number, record, 'SOURCE_NOT_IN_EXPORT', missing_source_ids=missing))
            continue
        relation = item['relation']
        if rid in issues:
            findings.append(_finding(filename, number, record, issues[rid]))
            relation = 'unresolved'
        evidence.append({'left': left, 'right': right, 'relation': relation,
                         'evidence_id': rid, 'source_file': filename,
                         'source_row': number, 'rule_version': RULE_VERSION})

    covered, _ = _verified_coverage(accounts, materials, ref, findings)
    # Account-registration exceptions qualify the independent-opening declaration.
    # Employee status is an operational restriction, not an identity ambiguity.
    op_ids = set()
    for number, record in enumerate(materials.get('operational_verification.csv', []), 1):
        rid = record.get('record_id')
        if not rid or rid in op_ids:
            raise ValueError('MISSING_OR_DUPLICATE_OPERATIONAL_RECORD_ID')
        op_ids.add(rid)
        if record.get('kind') == 'employee':
            continue
        reason = _record_error(record, ref, 'current', 'confirmed_at')
        if reason in {'INACTIVE_OR_UNCONFIRMED_RECORD', 'OUTSIDE_EFFECTIVE_INTERVAL'} and record.get('status') != 'unknown':
            continue
        sid = record.get('source_id')
        if sid not in ids:
            findings.append(_finding('operational_verification.csv', number, record, 'EXCEPTION_SOURCE_NOT_IN_EXPORT'))
            continue
        if reason is None:
            reason = _basis_error(record, materials, basis, ref, 'REGISTRATION_AUDIT')
        blocked_singletons.add(sid)
        if reason is None and (record.get('kind') != 'abnormal_identity'
                               or record.get('conclusion') not in {'confirmed', 'suspected', 'unknown'}
                               or record.get('scope') not in {'account', 'member'}):
            reason = 'ACCOUNT_REVIEW_EXCEPTION_UNCONFIRMED'
        findings.append(_finding('operational_verification.csv', number, record,
                                 reason or 'ACCOUNT_REGISTRATION_EXCEPTION',
                                 identity_effect='not_an_independently_verified_singleton',
                                 operational_effect='evaluated_separately_in_contact_constraints'))
    linked = {sid for edge in evidence if edge['relation'] in {'same', 'unresolved'}
              for sid in (edge['left'], edge['right'])}
    singletons = sorted(covered - blocked_singletons - linked)
    findings.append({'reason': 'INDEPENDENT_OPENING_DECISION', 'source_file': 'coverage.json',
                     'covered_sources': len(covered), 'excluded_source_count': len(blocked_singletons),
                     'verified_singleton_count': len(singletons), 'rule_version': RULE_VERSION,
                     'note': 'Only the exported scope and this reference date; no global natural-person total.'})
    return {'rule_version': RULE_VERSION, 'evidence': evidence,
            'verified_singletons': singletons, 'findings': findings}

def member_attributes(member_id,source_records):
    """Preserve all source values; a representative exists only for a unique value."""
    if not member_id or not source_records:
        raise ValueError('MEMBER_SOURCE_RECORDS_REQUIRED')
    _validate_accounts(source_records)
    names, phones, tiers, stores = set(), set(), set(), set()
    sources = []
    for source in sorted(source_records, key=lambda x: x['source_id']):
        crm = source['system'] == 'CRM'
        fields = {'name': 'nm' if crm else 'name', 'masked_mobile': 'mobile',
                  'tier': 'lv' if crm else None,
                  'registered_store': 'reg_shop' if crm else None}
        values, provenance = {}, {}
        for name, field in fields.items():
            raw = source['raw'].get(field) if field else None
            value = _clean(raw, code=name == 'registered_store')
            if name == 'name' and value in NAME_MISSING:
                value = None
            values[name] = value
            provenance[name] = {'field': field, 'raw': raw, 'normalized': value,
                                'status': 'known' if value is not None else 'missing'}
        expected_store = _clean(source.get('registered_store'), code=True)
        if values['registered_store'] != expected_store:
            raise ValueError('SOURCE_REGISTRATION_PROVENANCE_MISMATCH')
        for target, key in [(names, 'name'), (phones, 'masked_mobile'), (tiers, 'tier'), (stores, 'registered_store')]:
            if values[key] is not None:
                target.add(values[key])
        sources.append({**source, 'raw': dict(source['raw']), 'fields': provenance})
    names, phones, tiers, stores = map(sorted, (names, phones, tiers, stores))
    conflicts = {}
    for field, values in [('name', names), ('mobile', phones), ('tier', tiers)]:
        if len(values) > 1:
            conflicts[field] = values
    return {'display_name': names[0] if len(names) == 1 else None,
            'names': names, 'masked_mobiles': phones,
            'tier': tiers[0] if len(tiers) == 1 else None,
            'conflicts': conflicts, 'source_ids': [s['source_id'] for s in sources],
            'registered_stores': stores, 'sources': sources}

_CONTACT_MODULE = None


def contact_constraints(member_id,source_records,materials,channel):
    """S2 over an immutable material batch; S1 supplies the verified grouping.

    Pass a fresh materials object for corrected data. This function neither
    computes financial eligibility nor authorizes customer contact.
    """
    global _CONTACT_MODULE
    if _CONTACT_MODULE is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'qinghe_contact_rules', Path(__file__).with_name('contact_rules.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _CONTACT_MODULE = module
    return _CONTACT_MODULE.contact_constraints(member_id,source_records,materials,channel)
