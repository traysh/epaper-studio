"""Bounded, paginated plain text/Markdown subset. No HTML, network or execution."""
from __future__ import annotations
import io
from PIL import Image, ImageDraw
from .recipes import W,H,MAX_PAGES,WHITE,BLACK,RED,font,wrap,_palette,normalize,draw_text


def parse_document(text, title=None):
    if not isinstance(text,str) or not text.strip() or len(text)>16000:
        raise ValueError('Text must contain 1–16000 characters')
    if title is not None and (not isinstance(title,str) or not title.strip() or len(title)>120):
        raise ValueError('Title must contain 1–120 characters')
    lines=normalize(text).splitlines()
    if title is None and lines and lines[0].startswith('# '):
        title=lines.pop(0)[2:].strip()
    title=title or 'Document'
    if len(title)>120 or not any(x.strip() for x in lines):
        raise ValueError('Document needs a title of at most 120 characters and nonempty body')
    # Keep list numbers, punctuation, and all text. Markdown headings are styled;
    # other Markdown syntax stays literal instead of silently dropping content.
    return title, lines


def paginate_document(lines,large=False,font_style="classic"):
    body=font(29 if large else 22,style=font_style); heading=font(29 if large else 22,True,style=font_style)
    width=748 if large else 355; rows=7 if large else 10; cols=1 if large else 2
    stream=[]
    for line in lines:
        stripped=normalize(line).strip()
        head=stripped.startswith(('## ','### ','#### '))
        if head: stripped=stripped.lstrip('#').strip()
        stream.extend((part,head) for part in (wrap(stripped,heading if head else body,width) or ['']))
    pages=[]
    while stream:
        chunk,stream=stream[:rows*cols],stream[rows*cols:]
        pages.append([chunk[i:i+rows] for i in range(0,len(chunk),rows)])
        if len(pages)>MAX_PAGES: raise ValueError('Document exceeds 40 pages; split the text')
    return pages


def render_document(title,lines,large=False,font_style="classic"):
    if type(large) is not bool: raise ValueError('Invalid layout')
    title=normalize(title)
    pages=paginate_document(lines,large,font_style)
    def face(size,bold=False,serif=False): return font(size,bold,serif,font_style)
    if not pages: raise ValueError('Empty document')
    titlefont=face(38,True,True); titles=wrap(title,titlefont,748)
    if len(titles)>1:
        titlefont=face(29,True,True); titles=wrap(title,titlefont,748)
    if len(titles)>2: raise ValueError('Title too long for header')
    body=face(29 if large else 22); bold=face(29 if large else 22,True)
    small=face(16,True); row=39 if large else 29; output=[]
    for i,cols in enumerate(pages):
        im=Image.new('RGB',(W,H),WHITE); d=ImageDraw.Draw(im)
        if font_style=='atkinson': d.fontmode='1'
        draw_text(d,(26,8),'DOCUMENT',font=small,fill=RED)
        for n,t in enumerate(titles): draw_text(d,(26,26+n*30),t,font=titlefont,fill=BLACK)
        d.line((26,97,774,97),fill=BLACK,width=2)
        if len(cols)==2: d.line((397,117,397,425),fill=BLACK)
        for col,x in zip(cols,(26,412)):
            for j,(line,head) in enumerate(col):
                draw_text(d,(x,119+j*row),line,font=bold if head else body,fill=RED if head else BLACK)
        d.line((26,440,774,440),fill=BLACK)
        draw_text(d,(774,449),f'{i+1} / {len(pages)}',font=small,fill=BLACK,anchor='ra')
        buf=io.BytesIO(); im.quantize(palette=_palette(),dither=Image.Dither.NONE).convert('RGB').save(buf,format='PNG'); output.append(('text',buf.getvalue()))
    return output
