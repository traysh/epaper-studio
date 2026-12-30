"""Private content-addressed asset storage. All functions run in an executor.

Metadata is committed by HA Store before collecting any unreachable assets.
A failed migration or interrupted commit leaves the old Store readable.
"""
from __future__ import annotations
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

IMAGE_FIELDS = ('source', 'original', 'preview', 'result_photo', 'external_source', 'page_source', 'page_original')
JSON_FIELDS = ('colour24_live_config','colour24_cached_config','colour24_reread_config','colour24_effective_config')
FIELDS = IMAGE_FIELDS + JSON_FIELDS
MAX_BLOB = 12 * 1024 * 1024  # includes legacy PNG previews
MAX_DISK = 256 * 1024 * 1024
KEY = re.compile(r'[0-9a-f]{64}')

class Assets:
    def __init__(self, path):
        self.path = Path(path)

    def _file(self, key):
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise ValueError('Invalid asset ID')
        return self.path / key

    def backup_legacy(self, source):
        """One private rollback snapshot, without copying legacy JSON into RAM."""
        source=Path(source)
        backup=source.with_name(source.name+'.pre-v0.1.9')
        if not source.is_file() or backup.exists(): return
        fd,tmp=tempfile.mkstemp(prefix='.epaper-backup-',dir=source.parent)
        try:
            with os.fdopen(fd,'wb') as out, source.open('rb') as src:
                shutil.copyfileobj(src,out,1024*1024)
                out.flush(); os.fsync(out.fileno())
            os.replace(tmp,backup)
            directory=os.open(source.parent,os.O_RDONLY)
            try: os.fsync(directory)
            finally: os.close(directory)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)

    def put(self, value):
        if isinstance(value, dict):
            self.read(value)  # validate existing reference
            return value.copy()
        data = value if isinstance(value, bytes) else base64.b64decode(value, validate=True)
        if not data or len(data)>MAX_BLOB:
            raise ValueError('Invalid asset size')
        key = hashlib.sha256(data).hexdigest()
        path = self._file(key)
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.exists():
            if self.read({'sha256':key,'size':len(data)}) != data:
                raise OSError('Asset checksum mismatch')
        else:
            # Bound interrupted writes/orphans, in addition to the live-reference budget.
            used=sum(f.stat().st_size for f in self.path.iterdir() if f.is_file())
            if used+len(data)>MAX_DISK+len(FIELDS)*MAX_BLOB:
                raise OSError('Asset staging budget exhausted; free disk space or inspect failed migrations')
            fd, tmp = tempfile.mkstemp(prefix='.pending-', dir=self.path)
            try:
                with os.fdopen(fd, 'wb') as out:
                    out.write(data); out.flush(); os.fsync(out.fileno())
                os.replace(tmp, path)
                # Persist the directory entry before metadata can reference it.
                directory=os.open(self.path, os.O_RDONLY)
                try: os.fsync(directory)
                finally: os.close(directory)
            finally:
                if os.path.exists(tmp): os.unlink(tmp)
        return {'sha256': key, 'size': len(data)}

    def read(self, ref):
        size = ref.get('size')
        if type(size) is not int or not 0<size<=MAX_BLOB:
            raise ValueError('Invalid asset size')
        with self._file(ref['sha256']).open('rb') as f:
            data = f.read(size+1)
        if len(data)!=size or hashlib.sha256(data).hexdigest()!=ref['sha256']:
            raise OSError('Missing or damaged experiment asset')
        return data

    def compact(self, record):
        rec = dict(record)
        for field in FIELDS:
            if rec.get(field) is not None:
                value=rec[field]
                if field in JSON_FIELDS and not (isinstance(value,dict) and set(value)=={'sha256','size'}):
                    value=json.dumps(value,separators=(',',':'),ensure_ascii=False).encode('utf-8')
                rec[field]=self.put(value)
        return rec

    def hydrate(self, record, fields=FIELDS, thumbnail_result=False):
        rec = dict(record)
        for field in FIELDS:
            if field not in fields: rec.pop(field,None)
            elif rec.get(field) is not None:
                data=self.read(rec[field])
                if field in JSON_FIELDS: rec[field]=json.loads(data)
                elif field=='result_photo' and thumbnail_result:
                    from .pipeline import load_image, original_preview
                    rec[field]=original_preview(load_image(data,1000)); rec['result_photo_mime']='image/jpeg'
                else: rec[field]=base64.b64encode(data).decode('ascii')
        return rec

    @staticmethod
    def needs_migration(history):
        return any(r.get(f) is not None and not (isinstance(r[f],dict) and set(r[f])=={'sha256','size'}) for r in history for f in FIELDS)

    @staticmethod
    def refs(history):
        return {r[f]['sha256']:r[f]['size'] for r in history for f in FIELDS if isinstance(r.get(f),dict)}

    @classmethod
    def size(cls, history):
        return sum(cls.refs(history).values())

    def collect(self, history):
        live=self.refs(history)
        if not self.path.exists(): return
        for f in self.path.iterdir():
            if (KEY.fullmatch(f.name) and f.name not in live) or f.name.startswith('.pending-'):
                if f.is_file(): f.unlink()
