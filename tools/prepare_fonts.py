#!/usr/bin/env python3
"""Provision official redistributable fonts at release build time, never in HA runtime.
Run from any directory using Python 3 + Pillow. Commit resulting assets before tagging.
"""
import io
from pathlib import Path
import hashlib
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
    # Validate all binaries before changing the release tree.
    for name in FACES+('AtkinsonHyperlegibleNext.ttf',):
        f=ImageFont.truetype(io.BytesIO(files[name]),22)
        if name.startswith('Atkinson'):
            if 'Atkinson Hyperlegible Next' not in f.getname()[0]: raise ValueError('Unexpected Atkinson family')
            f.set_variation_by_axes([500]); f.set_variation_by_axes([700])
        elif 'DejaVu' not in f.getname()[0]: raise ValueError('Unexpected DejaVu family')
        missing=bytes(f.getmask('\u0378'))
        if any(bytes(f.getmask(c))==missing for c in CHECK if c!=' '): raise ValueError(f'Missing expected glyph in {name}')
    DEST.mkdir(parents=True,exist_ok=True)
    for name,content in files.items():
        with tempfile.NamedTemporaryFile(dir=DEST,delete=False) as out:
            out.write(content); temp=Path(out.name)
        temp.chmod(0o644);temp.replace(DEST/name)
        print(hashlib.sha256(content).hexdigest(),name)


if __name__=='__main__': main()
