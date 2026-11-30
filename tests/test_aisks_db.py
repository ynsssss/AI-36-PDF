import unittest
from datetime import date
from uuid import UUID


class FakeConnection:
    def __init__(self, rows=(), failure=None):
        self.rows = rows
        self.failure = failure
        self.calls = []
        self.exited = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.exited = True

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        if self.failure:
            raise self.failure

    def fetchall(self):
        return self.rows


class DatabaseTests(unittest.TestCase):
    def test_current_object_filter_keeps_base_pd_link_and_both_files(self):
        from ai36_pdf.aisks_db import fetch_documents
        rows = [
            (6619555, 'x', 6520907, 'PD', '42', file_id, 'drawing', '.pdf', date(2026, 8, 10))
            for file_id in (6175276, 6299033)
        ]
        db = FakeConnection(rows)
        result = fetch_documents(dsn='private', object_code='x', connect=lambda _: db)
        query = db.calls[-1][0]
        self.assertIn('ddo.id=oo.id AND ddo.next_version_id IS NULL', query)
        self.assertIn('pd.object_id=ddo.base_version_id', query)
        self.assertEqual({row['object_id'] for row in result}, {'6619555'})
        self.assertEqual({row['plan_comissioning_date'] for row in result}, {'2026-08-10'})
        self.assertEqual({row['file_id'] for row in result}, {'6175276', '6299033'})

    def test_catalogs_are_explicit_opt_in_and_limits_are_bound(self):
        from ai36_pdf.aisks_db import fetch_documents
        row = (1, ' x ', 2, 'PD', '42', 3, 'drawing', '.pdf', None, 'Substation', '110 kV')
        for limit in (1, 100):
            db = FakeConnection([row])
            result = fetch_documents(dsn='private', object_code=' x ', limit=limit, include_catalogs=True, connect=lambda _: db)
            self.assertEqual(result[0]['object_type'], 'Substation')
            self.assertEqual(result[0]['voltage_group'], '110 kV')
            query, params = db.calls[-1]
            self.assertIn('LEFT JOIN oc_object_type', query)
            self.assertIn('LEFT JOIN oc_voltage_group', query)
            self.assertEqual(params, (' x ', limit + 1))
            self.assertIn('ot.id=oo.type_id', query)
            self.assertIn('ot.full_name AS object_type', query)

    def test_duplicate_identity_is_deduplicated_but_conflicts_rejected(self):
        from ai36_pdf.aisks_db import AISDatabaseError, fetch_documents
        row = (1, 'x', 2, 'PD', '42', 3, 'drawing', '.pdf', None)
        other_file = (*row[:5], 4, *row[6:])
        other_pd = (*row[:2], 5, *row[3:])
        result = fetch_documents(dsn='private', object_code='x', connect=lambda _: FakeConnection([row, row, other_file, other_pd]))
        self.assertEqual([(r['pd_id'], r['file_id']) for r in result], [('2', '3'), ('2', '4'), ('5', '3')])
        self.assertIsNone(result[0]['plan_comissioning_date'])
        conflict = (*row[:6], 'different', *row[7:])
        with self.assertRaises(AISDatabaseError):
            fetch_documents(dsn='private', object_code='x', connect=lambda _: FakeConnection([row, conflict]))

    def test_database_errors_are_sanitized(self):
        import traceback
        from ai36_pdf.aisks_db import AISDatabaseError, fetch_documents
        secret = 'postgres://user:***@private-server/db'
        def broken(_):
            raise RuntimeError(secret)
        for connector in (broken, lambda _: FakeConnection(failure=RuntimeError(secret))):
            with self.assertRaises(AISDatabaseError) as caught:
                fetch_documents(dsn=secret, object_code='x', connect=connector)
            rendered = ''.join(traceback.format_exception(caught.exception))
            self.assertNotIn(secret, rendered)
            self.assertIsNone(caught.exception.__cause__)

    def test_invalid_scope_and_bounds_never_connect(self):
        from ai36_pdf.aisks_db import fetch_documents
        def forbidden(_):
            self.fail('must validate before connecting')
        for code, limit in [('', 20), ('  ', 20), (None, 20), (42, 20), ('x', 0), ('x', 101), ('x', True), ('x', 1.5), ('x', '20')]:
            with self.subTest(code=code, limit=limit), self.assertRaises(ValueError):
                fetch_documents(dsn='private', object_code=code, limit=limit, connect=forbidden)

    def test_scoped_readonly_query_and_serialization(self):
        from ai36_pdf.aisks_db import fetch_documents
        identity = UUID('00000000-0000-0000-0000-000000000001')
        db = FakeConnection([(identity, "x' OR TRUE --", 2, 'PD', '42', 3, 'drawing', '.pdf', date(2026, 1, 2))])
        seen = []
        def connect(dsn):
            seen.append(dsn)
            return db
        result = fetch_documents(dsn='private', object_code="x' OR TRUE --", connect=connect)
        self.assertEqual(seen, ['private'])
        self.assertEqual(result, [dict(object_id=str(identity), object_code="x' OR TRUE --", pd_id='2', pd_name='PD', pd_number='42', file_id='3', file_name='drawing', file_extension='.pdf', plan_comissioning_date='2026-01-02')])
        self.assertTrue(db.exited)
        sql = ' '.join(call[0] for call in db.calls).lower()
        self.assertIn('set transaction read only', sql)
        self.assertIn('set local statement_timeout', sql)
        query, params = db.calls[-1]
        self.assertEqual(params, ("x' OR TRUE --", 21))
        self.assertNotIn("x' OR TRUE --", query)
        for fragment in ('oo.code = %s', 'LIMIT %s', 'rf.id IS NOT NULL', 'ddo.id=oo.id', 'pd.object_id=ddo.base_version_id', 'pd.next_version_id IS NULL', 'pd.type_id=4', 'df.document_id=pd.id', 'rf.id=df.file_id', "rf.extension='.pdf'"):
            self.assertIn(fragment, query)
        self.assertNotIn('oc_object_type', query)
        self.assertNotIn('oc_voltage_group', query)
        self.assertNotIn('file_link', sql)

    def test_truncated_query_is_rejected_instead_of_hiding_documents(self):
        from ai36_pdf.aisks_db import AISDatabaseError, fetch_documents
        row = (1, 'x', 2, 'PD', '42', 3, 'drawing', '.pdf', None)
        with self.assertRaises(AISDatabaseError):
            fetch_documents(dsn='private', object_code='x', limit=1,
                            connect=lambda _: FakeConnection([row, row]))

    def test_datetime_and_date_string_normalize_to_date_only(self):
        from datetime import datetime
        from ai36_pdf.aisks_db import fetch_documents
        for value in [datetime(2026, 1, 2, 13, 14), '2026-01-02']:
            row = (1, 'x', 2, 'PD', '42', 3, 'drawing', '.pdf', value)
            result = fetch_documents(dsn='private', object_code='x', connect=lambda _: FakeConnection([row]))
            self.assertEqual(result[0]['plan_comissioning_date'], '2026-01-02')