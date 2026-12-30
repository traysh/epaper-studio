"""Compact HA status model. No Bluetooth connections, images or private payloads."""
from datetime import datetime
import math
from .pages import hardware_info


def timestamp(value):
    try:
        dt=datetime.fromisoformat(value)
        return dt if dt.tzinfo else None
    except (ValueError,TypeError): return None


def device_snapshot(studio,device):
    dev=device['id']; pages=studio.pages
    session=pages.data['sessions'].get(dev) or {}
    collection=pages.data['collections'].get(session.get('collection'))
    kind=collection['kind'] if collection else 'idle'
    job=studio.jobs.get(dev) or {}
    busy=bool(device.get('busy') or job or studio.bulk_busy or studio.processing.locked() or studio.request_tasks)
    count=len(collection['pages']) if collection else 0
    index=session.get('index')
    current=index+1 if type(index) is int and 0<=index<count else None
    last=next((x for x in studio.data['history'] if x.get('device_id')==dev),None) or {}
    stamp=timestamp(last.get('at'))
    rendered=max((c for c in pages.data['collections'].values() if c.get('render_device')==dev and c.get('rendered_at')),key=lambda c:c['rendered_at'],default={})
    # Latest attempt in Studio, not necessarily a change on the physical panel.
    confirmed=bool(collection and current and session.get('confirmed'))
    total=job.get('total'); done=job.get('done'); progress=None
    if type(total) in (float,int) and type(done) in (float,int) and math.isfinite(total) and math.isfinite(done) and total>0:
        progress=round(max(0,min(100,done/total*100)),1)
    thermal=None; lo=hi=None
    try:
        temp=studio.temperature_snapshot(dev)['device_temperature']
        cfg=studio.entry(dev).runtime_data.device_config
        try: cfg,_=studio.colour24_config(dev,cfg)
        except (ValueError,TypeError): pass
        mode=next((x for x in hardware_info(cfg,temp)['modes'] if x['name']=='colour24'),None)
        if mode: thermal=mode['within_window']; lo=mode['min']; hi=mode['max']
    except (ValueError,TypeError,AttributeError,KeyError): pass
    return {'session':kind,'collection':collection['name'] if collection else None,'collection_id':collection['id'] if collection else None,
            'page':current,'page_count':count,'page_confirmed':confirmed,'slideshow':bool(collection and kind=='gallery' and session.get('playing')),
            'busy':busy,'progress':progress,'last_attempt':stamp,'last_result':last.get('status'),
            'last_mode':(last.get('settings') or {}).get('mode'),'last_history_id':last.get('id'),
            'last_render':timestamp(rendered.get('rendered_at')),'last_render_id':rendered.get('id'),'last_render_title':rendered.get('name'),'last_render_kind':rendered.get('kind'),'last_render_pages':len(rendered.get('pages',[])),
            'colour24_eligible':thermal,'colour24_min':lo,'colour24_max':hi}
