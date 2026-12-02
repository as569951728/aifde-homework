"""Generate and round-trip S1 objects only, using the unchanged course projection.

This is not full prepare, service binding, transaction calculation or A-E.
Usage: python tests/w05/run_s1_projection.py IDENTITY_RUN NEW_OUTPUT
"""
import csv
import hashlib
import json
from pathlib import Path
import sys
import time
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'platform'))
from fde_product.w05.projection import build, query, read_objects, validate_data
from jsonschema import Draft202012Validator


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    source, out = map(lambda p: Path(p).resolve(), sys.argv[1:])
    if out.exists():
        raise ValueError('NEW_S1_PROJECTION_OUTPUT_REQUIRED')
    started = time.monotonic()
    schema = ROOT / 'customer/w05/member.linkml.yaml'
    raw = ROOT / 'data/w05-v2'
    attributes = [json.loads(line) for line in (source / 'member-attributes.jsonl').read_text().splitlines()]
    source_rows = []
    for system, filename, key, store in [('CRM', 'crm_member_export.csv', 'hy_id', 'reg_shop'),
                                          ('POS', 'pos_member_export.csv', 'pos_member_id', None)]:
        with (raw / filename).open() as f:
            for number, row in enumerate(csv.DictReader(f), 1):
                source_rows.append({'source_id': system + ':' + row[key], 'system': system,
                                    'source_file': filename, 'source_row': number,
                                    'registered_store': unicodedata.normalize('NFKC', row[store]).strip().upper() if store else None,
                                    'raw': row})
    with (ROOT / 'artifacts/w04/cleaned/stores.csv').open() as f:
        stores = [{'id': row['store_id'], 'name': row['store_name']} for row in csv.DictReader(f)]
    data = {'stores': stores,
            'accounts': [{'id': r['source_id'], 'system': r['system'], 'source_file': r['source_file'],
                          'source_row': r['source_row'],
                          **({'registered_store': r['registered_store']} if r.get('registered_store') else {}),
                          'payload': json.dumps(r, ensure_ascii=False)} for r in source_rows],
            'members': [{'id': r['member_id'], **({'display_name': r['display_name']} if r.get('display_name') else {}),
                         'identity_status': r['identity_status'], 'source_accounts': r['source_ids'],
                         'registered_stores': r['registered_stores'], 'payload': json.dumps(r, ensure_ascii=False),
                         **r.get('model_fields', {})} for r in attributes]}
    expected = {'counts': {k: len(v) for k, v in data.items()},
                'checks': ['generated schema rejects invalid source row', 'generated relations reject missing reference',
                           'all member fields and source relations round-trip', 'all source rows and raw attributes round-trip',
                           'POS registration remains unknown', 'actual sample queries preserve identity and store relations'],
                'scope': 'Standalone S1 object generation/load/query; not full prepare/bind or operational candidates',
                'input_identity_summary_sha256': digest(source / 'summary.json'),
                'input_attributes_sha256': digest(source / 'member-attributes.jsonl')}
    out.mkdir(parents=True)
    (out / 'expected.json').write_text(json.dumps(expected, ensure_ascii=False, indent=2))
    build(schema, data, out)
    validators = {c: Draft202012Validator(json.loads((out / 'generated' / (c + '.schema.json')).read_text()))
                  for c in ['Member', 'SourceAccount', 'Store']}
    negative = []
    for label, changed, prefix in [
        ('invalid_source_row', {**data, 'accounts': [{**data['accounts'][0], 'source_row': 'invalid'}, *data['accounts'][1:]]}, 'INSTANCE_INVALID:SourceAccount:1:source_row'),
        ('missing_reference', {**data, 'members': [{**data['members'][0], 'source_accounts': ['MISSING:NOT_AN_ACCOUNT']}, *data['members'][1:]]}, 'MISSING_REFERENCE:')]:
        try:
            validate_data(changed, validators)
        except ValueError as exc:
            assert str(exc).startswith(prefix), str(exc)
            negative.append({'case': label, 'status': 'passed', 'error': str(exc)})
        else:
            raise AssertionError('Invalid input accepted: ' + label)
    members, accounts = read_objects(out / 'objects.duckdb', out / 'generated/orm.py')
    assert len(members) == len(attributes) and len(accounts) == len(source_rows)
    for expected_member in attributes:
        actual = members[expected_member['member_id']]
        target = {**expected_member, 'source_ids': sorted(expected_member['source_ids']),
                  'registered_stores': sorted(expected_member['registered_stores'])}
        assert actual == target, expected_member['member_id']
    assert accounts == {r['source_id']: r for r in source_rows}
    assert all(r['registered_store'] is None for r in accounts.values() if r['system'] == 'POS')
    samples = json.loads((source / 'sample-members.json').read_text())
    queried = []
    for mid, member in samples.items():
        result = query(out / 'objects.duckdb', out / 'generated/orm.py', mid)
        assert result['identity_status'] == member['identity_status']
        assert {r['id'] for r in result['source_accounts']} == set(member['source_ids'])
        assert result['registered_stores'] == sorted(member['registered_stores'])
        queried.append(result)
    (out / 'query-samples.json').write_text(json.dumps(queried, ensure_ascii=False, indent=2))
    summary = {**expected, 'status': 'passed', 'elapsed_seconds': round(time.monotonic() - started, 3),
               'schema_sha256': digest(schema), 'customer_code_sha256': digest(ROOT / 'customer/w05/solution.py'),
               'negative_checks': negative, 'sample_queries': len(queried), 'round_trip_all_rows': True,
               'generated_files_patched': False, 'full_prepare': False, 'service_bound': False,
               'transactions_recalculated': False, 'candidate_list_generated': False, 'official_A_E': 'not_run'}
    (out / 'verification.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
