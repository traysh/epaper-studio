"""Bounded, paginated plain text/Markdown subset. No HTML, network or execution."""
from __future__ import annotations
import io
from PIL import Image, ImageDraw
from .recipes import W,H,MAX_PAGES,WHITE,BLACK,RED,font,wrap,_palette,normalize,draw_text,layout_rows,split_columns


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
    row=37 if large else 27; cols=1 if large else 2
    stream=layout_rows(lines,748 if large else 355,large,font_style,document=True)
    columns=split_columns(stream,row,307)
    pages=[[[ (line,line.heading) for line in col] for col in columns[i:i+cols]] for i in range(0,len(columns),cols)]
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
    small=face(16,True); row=37 if large else 27; output=[]
    for i,cols in enumerate(pages):
        im=Image.new('RGB',(W,H),WHITE); d=ImageDraw.Draw(im)
        if font_style=='atkinson': d.fontmode='1'
        draw_text(d,(26,8),'DOCUMENT',font=small,fill=RED)
        for n,t in enumerate(titles): draw_text(d,(26,26+n*30),t,font=titlefont,fill=BLACK)
        d.line((26,97,774,97),fill=BLACK,width=2)
        if len(cols)==2: d.line((397,117,397,425),fill=BLACK)
        for col,x in zip(cols,(26,412)):
            y=119
            for j,(line,head) in enumerate(col):
                y+=line.gap if j else 0
                draw_text(d,(x,y),line,font=bold if head else body,fill=RED if head else BLACK)
                y+=row
        d.line((26,440,774,440),fill=BLACK)
        draw_text(d,(774,449),f'{i+1} / {len(pages)}',font=small,fill=BLACK,anchor='ra')
        im=im.quantize(palette=_palette(),dither=Image.Dither.NONE).convert('RGB')
        buf=io.BytesIO(); im.save(buf,format='PNG'); output.append(('text',buf.getvalue()))
    return output
