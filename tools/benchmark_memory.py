#!/usr/bin/env python3
"""Reproducible isolated decoder/thumbnail benchmark; Linux RSS, no HA/BLE.

Usage: python tools/benchmark_memory.py --against /path/to/old/checkout
"""
import argparse
import io
import json
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import types


def worker(root, image, repeats):
    # Match the tests: load pure modules without importing HA integration setup.
    package=types.ModuleType('bench_studio')
    package.__path__=[str(Path(root)/'custom_components'/'epaper_studio')]
    sys.modules[package.__name__]=package
    from bench_studio.pipeline import load_image, original_preview
    import PIL
    data=Path(image).read_bytes()
    def peak():
        # VmHWM is reset by exec; ru_maxrss can inherit the parent's peak.
        for line in Path('/proc/self/status').read_text().splitlines():
            if line.startswith('VmHWM:'): return int(line.split()[1])/1024
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024
    before=peak()
    for i in range(repeats):
        im=load_image(data); size=im.size
        thumb=original_preview(im); del im,thumb
        if i==0: first=peak()
    print(json.dumps({'pillow':PIL.__version__,'bytes':len(data),'decoded_size':size,'baseline_mib':round(before,1),'first_peak_mib':round(first,1),'final_peak_mib':round(peak(),1),'repeats':repeats}))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--against',type=Path)
    parser.add_argument('--worker',nargs=3)
    args=parser.parse_args()
    if args.worker:
        worker(args.worker[0],args.worker[1],int(args.worker[2]));return
    from PIL import Image,ImageDraw
    with tempfile.TemporaryDirectory() as tmp:
        files=[]
        for name,size in [('large',(5000,5000)),('common',(4032,3024)),('small',(1200,900))]:
            im=Image.new('RGB',size,(124,172,184));draw=ImageDraw.Draw(im)
            for i in range(32):
                draw.rectangle((i*size[0]//32,0,(i+1)*size[0]//32,size[1]//2),fill=(i*8,170-i*4,100+i*3))
            for ext in (('png','jpg') if name=='large' else ('jpg',)):
                path=Path(tmp)/f'{name}.{ext}';im.save(path);files.append((path,100 if name=='small' else 1))
            del im,draw
        roots=[('new',Path(__file__).resolve().parents[1])]
        if args.against: roots.insert(0,('old',args.against.resolve()))
        for label,root in roots:
            for path,repeats in files:
                result=subprocess.check_output([sys.executable,__file__,'--worker',str(root),str(path),str(repeats)],text=True)
                print(label,path.name,result.strip(),flush=True)


if __name__=='__main__':main()
