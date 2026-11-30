"""Explicit source review may add readable Notes, never engineering writes."""
import hashlib
import json
from .discovery import records_for_discovery


def reviewed_notes(extracted, payload):
    sha = extracted['document']['sha256']
    if not isinstance(payload, dict) or set(payload) != {'document_sha256', 'notes'} or payload['document_sha256'] != sha:
        raise ValueError('Source review document mismatch')
    if not isinstance(payload['notes'], list):
        raise ValueError('Invalid source review notes')
    records = {r['evidence_id']: r for r in records_for_discovery(extracted)}
    notes = {}
    for entry in payload['notes']:
        if (not isinstance(entry, dict) or set(entry) != {'text','evidence_refs'} or
                not isinstance(entry['text'], str) or not entry['text'].strip() or
                not isinstance(entry['evidence_refs'], list) or not entry['evidence_refs'] or
                not all(isinstance(i,str) and i in records for i in entry['evidence_refs'])):
            raise ValueError('Source review requires readable text and registered PDF evidence')
        ids = sorted(set(entry['evidence_refs']))
        refs = [{'document_sha256':sha, 'source_id':i, 'page':records[i]['page'],
                 ('native_block_indices' if records[i]['source']=='native_text' else 'block_indices'):[records[i]['block_index']]} for i in ids]
        pages = ', '.join(str(n) for n in sorted({r['page'] for r in refs}))
        key = hashlib.sha256(json.dumps([sha,ids,entry['text']],ensure_ascii=False).encode()).hexdigest()[:24]
        notes[key] = {'note_id':key,'source_id':ids[0],'source_ids':ids,'document_sha256':sha,
            'source_position':{'page':refs[0]['page'],'block_indices':[]},'parent_entity_id':None,
            'evidence_refs':refs,'reason':'explicit_local_source_review','representation_kind':'review_proposal',
            'raw_text':entry['text'],'text':f"Сверка источника · стр. PDF {pages}\n{entry['text']}\nИсточники: {', '.join(ids)}"}
    return list(notes.values())
