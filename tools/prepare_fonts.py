#!/usr/bin/env python3
"""Provision official redistributable fonts at release build time, never in HA runtime.
Run from any directory using Python 3 + Pillow + fontTools. Commit resulting assets before tagging.
"""
import io
from pathlib import Path
import hashlib
import json
from fontTools.ttLib import TTFont
import tarfile
import urllib.request
import tempfile
from PIL import ImageFont

DEST=Path(__file__).resolve().parents[1]/'custom_components/epaper_studio/fonts'
UPSTREAM='https://raw.githubusercontent.com/googlefonts/atkinson-hyperlegible-next/7925f50f649b3813257faf2f4c0b381011f434f1/'
DEJAVU='https://github.com/dejavu-fonts/dejavu-fonts/releases/download/version_2_37/dejavu-fonts-ttf-2.37.tar.bz2'
FACES=('DejaVuSans.ttf','DejaVuSans-Bold.ttf','DejaVuSerif-Bold.ttf')
CHECK='áéíóúãõçåäöÁÉÍÓÚÃÕÇÅÄÖ½¼¾°Cµg'


def fetch(url,limit):
    with urllib.request.urlopen(url,timeout=60) as response:
        data=response.read(limit+1)
    if not data or len(data)>limit: raise ValueError(f'Invalid download size: {url}')
    return data


def main():
    files={'AtkinsonHyperlegibleNext.ttf':fetch(UPSTREAM+'fonts/variable/AtkinsonHyperlegibleNext%5Bwght%5D.ttf',2_000_000),'Atkinson-OFL.txt':fetch(UPSTREAM+'OFL.txt',100_000)}
    dejavu=fetch(DEJAVU,20_000_000)
    if hashlib.sha256(dejavu).hexdigest()!='fa9ca4d13871dd122f61258a80d01751d603b4d3ee14095d65453b4e846e17d7':
        raise ValueError('DejaVu archive SHA-256 mismatch')
    with tarfile.open(fileobj=io.BytesIO(dejavu),mode='r:bz2') as archive:
        for name in FACES+('LICENSE',):
            member=archive.getmember('dejavu-fonts-ttf-2.37/'+('ttf/' if name in FACES else '')+name)
            if not member.isfile() or member.size>2_000_000: raise ValueError('Unexpected archive member')
            files[name if name in FACES else 'DejaVu-LICENSE.txt']=archive.extractfile(member).read()
    # Use cmap membership, not raw mask bytes alone (different mask geometry
    # can produce the same bytes). Check the rendered requested glyphs as well.
    coverage={}
    for name in FACES+('AtkinsonHyperlegibleNext.ttf',):
        data=files[name]
        with TTFont(io.BytesIO(data)) as tt:
            cmap={cp for cp,glyph in tt.getBestCmap().items() if glyph!='.notdef'}
        f=ImageFont.truetype(io.BytesIO(data),22)
        atkinson=name.startswith('Atkinson')
        if atkinson:
            if 'Atkinson Hyperlegible Next' not in f.getname()[0]: raise ValueError('Unexpected Atkinson family')
        elif 'DejaVu' not in f.getname()[0]: raise ValueError('Unexpected DejaVu family')
        missing=set()
        for weight in ([500,700] if atkinson else [None]):
            if weight is not None: f.set_variation_by_axes([weight])
            def signature(c):
                mask=f.getmask(c)
                return mask.size,bytes(mask)
            absent=signature('\u0378')
            missing.update(ord(c) for c in CHECK if ord(c) not in cmap or signature(c)==absent)
        if missing:
            details=', '.join(f'U+{cp:04X} {chr(cp)!r}' for cp in sorted(missing))
            if not atkinson: raise ValueError(f'Missing expected glyph in {name}: {details}')
            print(f'{name}: fallback to DejaVu for {details}')
        coverage[name]=sorted(cmap-missing)
    files['coverage.json']=json.dumps(coverage,separators=(',',':')).encode('utf-8')
    DEST.mkdir(parents=True,exist_ok=True)
    for name,content in files.items():
        with tempfile.NamedTemporaryFile(dir=DEST,delete=False) as out:
            out.write(content); temp=Path(out.name)
        temp.chmod(0o644);temp.replace(DEST/name)
        print(hashlib.sha256(content).hexdigest(),name)


if __name__=='__main__': main()
