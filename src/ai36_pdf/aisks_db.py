"""Scoped, read-only access to AIS KS PDF document metadata."""

from datetime import date, datetime

_FIELDS = ('object_id', 'object_code', 'pd_id', 'pd_name', 'pd_number',
           'file_id', 'file_name', 'file_extension', 'plan_comissioning_date')


class AISDatabaseError(RuntimeError):
    """AIS KS metadata could not be read safely."""


def fetch_documents(*, dsn: str, object_code: str, limit: int = 20,
                    include_catalogs: bool = False, connect=None) -> list[dict]:
    if not isinstance(object_code, str) or not object_code.strip():
        raise ValueError('object_code must be a nonempty string')
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('limit must be an integer between 1 and 100')
    if not isinstance(dsn, str) or not dsn.strip():
        raise ValueError('AISKS_DB_DSN is required')

    fields = _FIELDS
    catalog_columns = ''
    catalog_joins = ''
    if include_catalogs:
        fields += ('object_type', 'voltage_group')
        catalog_columns = ', ot.full_name AS object_type, vg.name AS voltage_group'
        catalog_joins = '''LEFT JOIN oc_object_type ot ON ot.id=oo.type_id
        LEFT JOIN oc_voltage_group vg ON vg.id=oo.voltage_group_id'''
    sql = f"""SELECT oo.id AS object_id, oo.code AS object_code,
        pd.id AS pd_id, pd.name AS pd_name, pd.number AS pd_number,
        rf.id AS file_id, rf.name AS file_name, rf.extension AS file_extension,
        oo.plan_comissioning_date{catalog_columns}
        FROM os_object oo JOIN ds_document ddo ON ddo.id=oo.id AND ddo.next_version_id IS NULL
        LEFT JOIN ds_document pd ON pd.object_id=ddo.base_version_id
            AND pd.next_version_id IS NULL AND pd.type_id=4
        LEFT JOIN ds_file df ON df.document_id=pd.id
        LEFT JOIN rs_file rf ON rf.id=df.file_id AND rf.extension='.pdf'
        {catalog_joins}
        WHERE oo.code = %s AND rf.id IS NOT NULL
        ORDER BY pd.id, rf.id LIMIT %s"""
    try:
        if connect is None:
            try:
                import psycopg
            except ImportError:
                raise AISDatabaseError('Install the aisks extra for PostgreSQL support') from None
            connect = lambda value: psycopg.connect(value, connect_timeout=10)
        with connect(dsn) as connection:
            with connection.cursor() as cursor:
                cursor.execute('SET TRANSACTION READ ONLY')
                cursor.execute("SET LOCAL statement_timeout = '10s'")
                cursor.execute(sql, (object_code, limit + 1))
                rows = cursor.fetchall()
    except AISDatabaseError:
        raise
    except Exception:
        raise AISDatabaseError('AIS KS document query failed') from None
    if len(rows) > limit:
        raise AISDatabaseError('AIS KS row limit exceeded; narrow scope or increase --db-limit (maximum 100)')
    result = []
    seen = {}
    for row in rows:
        item = dict(zip(fields, row, strict=True))
        for field in ('object_id', 'pd_id', 'file_id'):
            item[field] = str(item[field]) if item[field] is not None else None
        value = item['plan_comissioning_date']
        if isinstance(value, datetime):
            value = value.date()
        if isinstance(value, str):
            try:
                value = date.fromisoformat(value)
            except ValueError:
                raise AISDatabaseError('Invalid AIS KS commissioning date') from None
        if value is not None and not isinstance(value, date):
            raise AISDatabaseError('Invalid AIS KS commissioning date')
        item['plan_comissioning_date'] = value.isoformat() if value is not None else None
        identity = (item['object_id'], item['pd_id'], item['file_id'])
        if identity in seen:
            if seen[identity] != item:
                raise AISDatabaseError('Inconsistent AIS KS document metadata')
            continue
        seen[identity] = item
        result.append(item)
    return result