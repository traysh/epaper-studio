"""Bounded editorial recipe renderer. Native RGB inks, no external fonts or network."""
from dataclasses import dataclass, replace
from fractions import Fraction
import io
import json
import re
import unicodedata
from pathlib import Path
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFont

W,H=800,480
MAX_PAGES=40
RED=(255,0,0); BLACK=(0,0,0); WHITE=(255,255,255)

@dataclass(frozen=True)
class Recipe:
    title:str
    ingredients:tuple[str,...]
    steps:tuple[str,...]
    meta:str=''
    language:str='en'


def parse_recipe(text):
    if not isinstance(text,str) or not 1<=len(text)<=16000: raise ValueError('Recipe must contain 1–16000 characters')
    title=''; ingredients=[]; steps=[]; meta=[]; section=meta; language='en'; table=None
    for line in normalize(text).splitlines():
        line=line.strip()
        if not line: continue
        if line.startswith('# ' ) and not title: title=line[2:].strip(); continue
        heading=line.lstrip('#').strip().rstrip(':').casefold()
        if heading in ('ingredientes','ingredients'):
            section=ingredients; language='pt' if heading=='ingredientes' else language; table=None; continue
        if heading in ('preparo','modo de preparo','instructions','method','steps','preparation','preparação'):
            section=steps; language='pt' if heading in ('preparo','modo de preparo','preparação') else language; table=None; continue
        if heading in ('equipamentos','equipment','utensílios'):
            section=meta; meta.append(line.lstrip('#').strip()); table=None; continue
        if line.startswith('#') and re.match(r'^\d+[.)]\s+',heading):
            section=steps; line='### '+line.lstrip('#').strip()
        if line.startswith('|') and line.endswith('|'):
            cells=[x.strip() for x in line.strip('|').split('|')]
            if all(re.fullmatch(r':?-{3,}:?',x) for x in cells): continue
            if section is ingredients and table is None and cells[0].casefold() in ('ingrediente','ingredient','ingredients','ingredientes') and len(cells)>=2 and cells[1].casefold() in ('quantidade','quantity','amount'):
                table=cells; continue
            if section is ingredients and table and len(cells)==len(table):
                line=' '.join((cells[1],cells[0]))+(' · '+' · '.join(f'{k}: {v}' for k,v in zip(table[2:],cells[2:]) if v) if any(cells[2:]) else '')
            else: line=' · '.join(cells)
        line=line.replace('**','').replace('__','')
        # Preserve text; strip only structural list syntax, not quantities or punctuation.
        if section is steps: line=re.sub(r'^\d+[.)]\s+','',line)
        line=re.sub(r'^[-*+]\s+','',line)
        section.append(line)
    if not title or not ingredients or not steps: raise ValueError('Use # Title, ## Ingredients and ## Instructions (Portuguese headings also accepted)')
    if len(title)>120 or len(ingredients)>100 or len(steps)>100: raise ValueError('Recipe exceeds title or section limits')
    return Recipe(title,tuple(ingredients),tuple(steps),' · '.join(meta),language)


def from_json(raw):
    if not isinstance(raw,dict) or set(raw)-{'title','ingredients','steps','meta','servings','target_servings','language'}: raise ValueError('Invalid recipe JSON')
    language=raw.get('language','en')
    if language not in ('en','pt'): raise ValueError('Language must be en or pt')
    title=raw.get('title'); ing=raw.get('ingredients'); steps=raw.get('steps'); meta=raw.get('meta','')
    if not isinstance(title,str) or not isinstance(ing,list) or not isinstance(steps,list) or not isinstance(meta,str): raise ValueError('Invalid recipe fields')
    scale=Fraction(1)
    if 'servings' in raw or 'target_servings' in raw:
        a,b=raw.get('servings'),raw.get('target_servings')
        if type(a) is not int or type(b) is not int or not 1<=a<=100 or not 1<=b<=100: raise ValueError('Servings must be integers 1–100')
        scale=Fraction(b,a); meta=(f'{b} porções' if language=='pt' else f'{b} servings')+(' · '+meta if meta else '')
    lines=[]
    for i in ing:
        if isinstance(i,str):
            if scale!=1: raise ValueError('Scaling requires structured ingredient quantities')
            lines.append(i)
        elif isinstance(i,dict) and set(i)=={'quantity','unit','name'} and all(isinstance(i[k],str) for k in ('unit','name')):
            q=i['quantity']
            if not isinstance(q,(str,int,float)) or isinstance(q,bool) or len(str(q))>24: raise ValueError('Invalid quantity')
            try: amount=Fraction(str(q))*scale
            except (ValueError,ZeroDivisionError): raise ValueError('Invalid quantity') from None
            if not 0<=amount<=100000: raise ValueError('Quantity outside bounds')
            lines.append(f'{amount} {i["unit"]} {i["name"]}'.strip())
        else: raise ValueError('Invalid ingredient')
    if not all(isinstance(x,str) and x.strip() for x in lines+steps): raise ValueError('Empty ingredient or instruction')
    if not title.strip() or len(title)>120 or not lines or not steps or len(lines)>100 or len(steps)>100 or sum(map(len,lines+steps+[title,meta]))>16000: raise ValueError('Recipe exceeds limits')
    return Recipe(title,tuple(lines),tuple(steps),meta,language)


FONT_STYLES=('classic','atkinson')
FONT_DIR=Path(__file__).with_name('fonts')


def normalize(text):
    return unicodedata.normalize('NFC',text)


def validate_font(style):
    if style not in FONT_STYLES: raise ValueError('Font must be classic or atkinson')
    return style


@lru_cache(maxsize=32)
def font(size,bold=False,serif=False,style='classic'):
    validate_font(style)
    name=('DejaVuSerif-Bold.ttf' if serif else 'DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf')
    if style=='atkinson' and not serif:
        name='AtkinsonHyperlegibleNext.ttf'
    path=FONT_DIR/name
    try:
        # Prefer release assets. Only the exact classic system face is accepted
        # for developer installations; never fall back to Pillow's limited font.
        f=ImageFont.truetype(str(path) if path.is_file() else name,size)
        if name=='AtkinsonHyperlegibleNext.ttf':
            f.set_variation_by_axes([700 if bold else 500])
            f._studio_fallback=(size,bold)
            coverage_path=FONT_DIR/'coverage.json'
            if coverage_path.is_file():
                f._studio_coverage=frozenset(json.loads(coverage_path.read_text(encoding='utf-8'))[name])
        return f
    except (OSError,ValueError) as err:
        raise ValueError(f'Font {name} unavailable or invalid; install the official font assets before publishing (tools/prepare_fonts.py)') from err



def _glyph_signature(f,c):
    mask=f.getmask(c)
    return mask.size,bytes(mask)


@lru_cache(maxsize=4096)
def _has_glyph(f,c):
    if c.isspace(): return True
    coverage=getattr(f,'_studio_coverage',None)
    if coverage is not None: return ord(c) in coverage
    return _glyph_signature(f,c)!=_glyph_signature(f,'\u0378')


def font_runs(f,text):
    """Use DejaVu only for characters absent from the selected Atkinson face."""
    spec=getattr(f,'_studio_fallback',None)
    if spec is None or not text: return [(f,text)]
    runs=[]; chars=[]; current=f
    for c in text:
        face=f
        if not _has_glyph(f,c):
            face=font(*spec,style='classic')
            if not _has_glyph(face,c):
                raise ValueError(f'Unsupported text character U+{ord(c):04X} {c!r}')
        if face is not current and chars:
            runs.append((current,''.join(chars))); chars=[]
        current=face; chars.append(c)
    if chars: runs.append((current,''.join(chars)))
    return runs


@lru_cache(maxsize=2048)
def _short_length(f,text):
    return sum(face.getlength(run) for face,run in font_runs(f,text))


def text_length(f,text):
    # Cache bounded strings only; repeated measurements dominate wrapping.
    return _short_length(f,text) if len(text)<=160 else sum(face.getlength(run) for face,run in font_runs(f,text))


def draw_text(d,xy,text,*,font,fill,anchor=None):
    runs=font_runs(font,text)
    if len(runs)==1 and runs[0][0] is font:
        d.text(xy,text,font=font,fill=fill,anchor=anchor)
        return
    # Align mixed faces on the same baseline, not on their ascender boxes.
    x,y=xy
    if anchor=='ra': x-=text_length(font,text)
    elif anchor not in (None,'la'): raise ValueError('Unsupported mixed-font anchor')
    y+=font.getmetrics()[0]
    for face,run in runs:
        d.text((x,y),run,font=face,fill=fill,anchor='ls')
        x+=face.getlength(run)

def recipe_nfc(recipe):
    return replace(recipe,title=normalize(recipe.title),ingredients=tuple(map(normalize,recipe.ingredients)),steps=tuple(map(normalize,recipe.steps)),meta=normalize(recipe.meta))


def wrap(text,f,width):
    """Split long unbroken words too; never truncate content."""
    lines=[]; line=''
    for word in text.split():
        if text_length(f,word)>width:
            if line: lines.append(line); line=''
            chunk=''
            for char in word:
                if chunk and text_length(f,chunk+char)>width: lines.append(chunk); chunk=''
                chunk+=char
            line=chunk; continue
        candidate=(line+' '+word).strip()
        if line and text_length(f,candidate)>width: lines.append(line); line=word
        else: line=candidate
    if line: lines.append(line)
    return lines


class LayoutLine(str):
    """String-compatible line with typographic spacing, never blank filler."""
    def __new__(cls,text,heading=False,gap=0):
        obj=super().__new__(cls,text); obj.heading=heading; obj.gap=gap; return obj


def heading_text(text):
    match=re.match(r'^#{2,6}\s+(.+)$',text)
    return match.group(1).strip() if match else None


def layout_rows(items,width,large=False,font_style='classic',numbered=False,document=False,compact=False):
    size=29 if large else 20 if compact else 22
    body=font(size,style=font_style)
    bold=font(size,True,style=font_style)
    rows=[]; number=0; explicit_section=False; pending_gap=0
    for item in items:
        item=normalize(item).strip()
        if not item:
            if document: pending_gap=5
            continue
        head=heading_text(item)
        if head is not None:
            if numbered and re.match(r'^\d+[.)]\s+',head): explicit_section=True
            text=head
        else:
            if numbered and not explicit_section:
                number+=1; text=f'{number}. {item}'
            else: text=item
        gap=((4 if compact else 7) if head is not None else (pending_gap if document else 3 if compact else 6)) if rows else 0
        for i,line in enumerate(wrap(text,bold if head is not None else body,width)):
            rows.append(LayoutLine(line,head is not None,gap if i==0 else 0))
        pending_gap=0
    return rows


def split_columns(rows,row,budget):
    """Pack by height, suppress first-line gap and avoid orphan headings."""
    columns=[]; i=0
    while i<len(rows):
        col=[]; used=0
        while i<len(rows):
            line=rows[i]; gap=line.gap if col else 0
            # Keep a complete heading with the following line when possible.
            if line.heading and col and (i==0 or not rows[i-1].heading or line.gap):
                j=i+1
                while j<len(rows) and rows[j].heading and not rows[j].gap: j+=1
                required=gap+(j-i)*row
                if j<len(rows): required+=rows[j].gap+row
                if required<=budget and used+required>budget: break
            if col and used+gap+row>budget: break
            col.append(LayoutLine(str(line),line.heading,gap)); used+=gap+row; i+=1
        columns.append(col)
    return columns


def paginate(recipe,large=False,font_style="classic",compact=False):
    if type(compact) is not bool or (compact and large): raise ValueError("Choose standard, compact or large reading mode")
    recipe=recipe_nfc(recipe)
    row=37 if large else 24 if compact else 27; budget=285
    def entries(items,width,numbered=False):
        return split_columns(layout_rows(items,width,large,font_style,numbered,compact=compact),row,budget)
    left=entries(recipe.ingredients,260); right=entries(recipe.steps,435,True)
    if not large and len(left)==1 and len(right)==1:
        return [('both',[left[0],right[0]])]
    pages=[]
    for section,items,numbered in [('ingredients',recipe.ingredients,False),('steps',recipe.steps,True)]:
        cols=1 if large else 2; width=740 if large else 355
        columns=entries(items,width,numbered)
        for i in range(0,len(columns),cols):
            pages.append((section,columns[i:i+cols]))
            if len(pages)>MAX_PAGES: raise ValueError('Recipe exceeds 40 pages; split into separate recipes')
    return pages


def render(recipe,large=False,font_style="classic",compact=False):
    recipe=recipe_nfc(recipe)
    pages=paginate(recipe,large,font_style,compact); output=[]
    def face(size,bold=False,serif=False): return font(size,bold,serif,font_style)
    titlefont=face(38,True,True); small=face(16,True); body_size=29 if large else 20 if compact else 22; body=face(body_size); row=37 if large else 24 if compact else 27
    titles=wrap(recipe.title,titlefont,748)
    if len(titles)>2: raise ValueError('Title needs more than two lines; shorten it')
    # Two-line title uses a smaller, still legible header (not body text).
    if len(titles)>1:
        titlefont=face(29,True,True); titles=wrap(recipe.title,titlefont,748)
        if len(titles)>2: raise ValueError('Title too long for header')
    # Metadata is never silently cropped; put excess in an introductory page.
    meta=wrap(recipe.meta,face(17),635) if recipe.meta else []
    if len(meta)>1:
        chunks=[meta[i:i+10] for i in range(0,len(meta),10)]
        pages=[('notes',[c]) for c in chunks]+pages; meta=[]
    if len(pages)>MAX_PAGES: raise ValueError('Too many pages')
    labels={'ingredients':'INGREDIENTES','steps':'PREPARO','notes':'INFORMAÇÕES','both':'RECEITAS'} if recipe.language=='pt' else {'ingredients':'INGREDIENTS','steps':'INSTRUCTIONS','notes':'NOTES','both':'RECIPES'}
    for i,(section,cols) in enumerate(pages):
        im=Image.new('RGB',(W,H),WHITE); d=ImageDraw.Draw(im)
        if font_style=='atkinson': d.fontmode='1'
        draw_text(d,(26,8),labels['both'],font=small,fill=RED)
        for n,t in enumerate(titles): draw_text(d,(26,26+n*30),t,font=titlefont,fill=BLACK)
        d.line((26,97,774,97),fill=BLACK,width=2)
        if section=='both': xs=[26,332]; headers=[labels['ingredients'],labels['steps']]; divider=305
        elif len(cols)==2: xs=[26,412]; headers=[labels[section],labels[section]+' · CONT.']; divider=397
        else: xs=[26]; headers=[labels[section]]; divider=None
        if divider: d.line((divider,117,divider,425),fill=BLACK,width=1)
        for x,head,lines in zip(xs,headers,cols):
            draw_text(d,(x,112),head,font=small,fill=RED)
            y=141
            for j,line in enumerate(lines):
                y+=getattr(line,'gap',0) if j else 0
                draw_y=y
                y+=29 if section=='notes' else row
                if getattr(line,'heading',False):
                    draw_text(d,(x,draw_y),line,font=face(body_size,True),fill=RED); continue
                f=face(17) if section=='notes' else body
                ingredient=section=='ingredients' or (section=='both' and x==26)
                match=re.match(r'^(\d+(?:[.,/–-]\d+)*(?:\s*(?:g|kg|ml|l|mg|tsp|tbsp))?)(\s+.*)$',line,re.I) if ingredient else None
                if match:
                    bold=face(body_size,True)
                    span=text_length(bold,match[1])+text_length(f,match[2])
                    width=260 if section=='both' else 740 if large else 355
                    if span<=width:
                        draw_text(d,(x,draw_y),match[1],font=bold,fill=BLACK); draw_text(d,(x+text_length(bold,match[1]),draw_y),match[2],font=f,fill=BLACK); continue
                draw_text(d,(x,draw_y),line,font=f,fill=BLACK)
        d.line((26,440,774,440),fill=BLACK,width=1)
        if meta: draw_text(d,(26,449),meta[0],font=face(17),fill=BLACK)
        draw_text(d,(774,449),f'{i+1} / {len(pages)}',font=face(17),fill=BLACK,anchor='ra')
        # Binarize antialiased glyph coverage; only nominal native inks.
        im=im.quantize(palette=_palette(),dither=Image.Dither.NONE).convert('RGB')
        buf=io.BytesIO(); im.save(buf,format='PNG'); output.append((section,buf.getvalue()))
    return output


def _palette():
    p=Image.new('P',(1,1)); p.putpalette(list(BLACK+WHITE+RED)+list(WHITE)*253); return p
