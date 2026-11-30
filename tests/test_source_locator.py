import hashlib

import pytest

from ai36_pdf.source_locator import source_path, relocated_pdf


def test_relocated_path_is_contextual_not_an_artifact_edit(tmp_path):
    data=b'sample file'; digest=hashlib.sha256(data).hexdigest()
    p=tmp_path/'original.pdf'; p.write_bytes(data)
    doc={'sha256':digest, 'path':'/historical/location'}
    with relocated_pdf(doc,p):
        assert source_path(doc)==str(p)
        with pytest.raises(ValueError,match='another PDF'):
            source_path({**doc,'sha256':'0'*64})
        assert doc['path']=='/historical/location'
    assert source_path(doc)==doc['path']
    p.write_bytes(data+b'x')
    with pytest.raises(ValueError,match='Original PDF mismatch'), relocated_pdf(doc,p):
        pytest.fail('accepted altered file')
