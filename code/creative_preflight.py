"""Read an existing scored export to estimate opt-in creative pilot coverage; no model calls."""
import csv
import json
from collections import Counter
from pathlib import Path
from api import EvidenceAPI
from archive import Archive
from contract import HEADER, decode
from hybrid_creative import make_packet
from hybrid_review import prepare, route
from media import HERE


def preview(archive, output, traces):
    api=EvidenceAPI(archive)
    with Path(output).open(encoding='utf8',newline='') as f:
        reader=csv.DictReader(f)
        if tuple(reader.fieldnames or [])!=HEADER: raise ValueError('CSV header')
        plans=[decode(row) for row in reader]
    if [p['case_id'] for p in plans]!=list(archive.requests): raise ValueError('CSV coverage')
    final={}; frames={}; revisions=set()
    with Path(traces).open(encoding='utf8') as f:
        for line in f:
            event=json.loads(line); key=event['case_id']; revisions.add(event['run_id'])
            if event['step']=='evaluation':
                if key in final: raise ValueError('duplicate verdict')
                final[key]=event['data']
            if event['step']=='local_media':
                if key in frames: raise ValueError('duplicate media trace')
                frames[key]=event['data']['frames']
    if len(revisions)!=1 or set(final)!=set(archive.requests) or set(frames)!=set(final):
        raise ValueError('trace coverage or revision')
    counts=Counter(); max_bytes=0; max_images=0
    for p in plans:
        key=p['case_id']; data=final[key]
        if p!=data['plan']: raise ValueError('output and trace disagree')
        counts['requests']+=1
        if data['verdict']!='REVIEW': continue
        counts['review_cases']+=1
        packet=make_packet(api.analyze(key),p,frames[key],archive.root)
        if packet is None:
            counts['not_supported_by_narrow_creative_pilot']+=1
            extra=prepare(api.analyze(key),p,data['issues'])
            if extra is not None:
                counts['text_review_candidates']+=1
                for topic in route(data['issues']): counts['review_topic_'+topic]+=1
                max_bytes=max(max_bytes,len(extra[1].encode()))
            else: counts['unsupported_by_both_routes']+=1
            continue
        _,payload,images=packet
        counts['pilot_candidates']+=1
        counts['candidates_with_attached_media' if images else 'text_only_candidates']+=1
        max_bytes=max(max_bytes,len(payload.encode())+sum(map(len,images)))
        max_images=max(max_images,len(images))
    return dict(revision=next(iter(revisions)),counts=dict(counts),maximum_calls_without_cache=2*(counts['pilot_candidates']+counts['text_review_candidates']),
                largest_packet_bytes=max_bytes,largest_image_count=max_images,
                note='Local eligibility estimate only. No model call, no changes to predictions. Actual approval, review and quota remain separate.')


if __name__=='__main__':
    print(json.dumps(preview(Archive(),HERE.parent/'output.csv',HERE/'traces'/'decisions.jsonl'),indent=2))
