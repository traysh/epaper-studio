"""Unicode, layout and optional official-font contract."""
import io
import os
import unicodedata
import asyncio
import pytest
from PIL import Image,ImageFont
from studio_under_test import recipes,documents
from studio_under_test.render_actions import perform_render
from test_render_actions import make_studio

SAMPLE='Açúcar, limão, café, pão, maçã, räksmörgås, blåbär, crème, ½ ¼ ¾ 180 °C 10 µg'

@pytest.fixture(params=['classic','atkinson'])
def style(request):
    s=request.param
    if s=='atkinson' and not (recipes.FONT_DIR/'AtkinsonHyperlegibleNext.ttf').is_file():
        if os.getenv('REQUIRE_FONTS')=='1': pytest.fail('Official Atkinson missing; run tools/prepare_fonts.py')
        pytest.skip('Official Atkinson not provisioned')
    return s

@pytest.mark.parametrize('size,bold,serif',[(16,True,False),(22,False,False),(22,True,False),(29,False,False),(38,True,True)])
def test_coverage(style,size,bold,serif):
    f=recipes.font(size,bold,serif,style)
    missing=bytes(f.getmask('\u0378'))
    for c in SAMPLE:
        if c!=' ': assert bytes(f.getmask(c))!=missing,c

@pytest.mark.parametrize('large',[False,True])
def test_nfc_native_inks_and_bounds(style,large):
    r=recipes.Recipe('Café e açúcar', (SAMPLE,), (SAMPLE,)*5, '180 °C','pt')
    decomposed=recipes.Recipe(*(unicodedata.normalize('NFD',x) if isinstance(x,str) else tuple(unicodedata.normalize('NFD',i) for i in x) for x in (r.title,r.ingredients,r.steps,r.meta,r.language)))
    p=recipes.render(r,large,style)
    assert p==recipes.render(decomposed,large,style)
    for _,data in p+documents.render_document(r.title,[SAMPLE]*20,large,style):
        im=Image.open(io.BytesIO(data)); assert im.size==(800,480)
        assert set(im.getdata())<=set((recipes.RED,recipes.BLACK,recipes.WHITE))
        assert set(im.crop((0,0,20,480)).getdata())=={recipes.WHITE}
        assert set(im.crop((780,0,800,480)).getdata())=={recipes.WHITE}
    for section,cols in recipes.paginate(r,large,style):
        width=260 if section=='both' else 740 if large else 355
        f=recipes.font(29 if large else 22,style=style)
        assert all(f.getlength(line)<=max(width,435 if section=='both' else width) for col in cols for line in col)


def test_missing_font_never_falls_back(monkeypatch,tmp_path):
    recipes.font.cache_clear();monkeypatch.setattr(recipes,'FONT_DIR',tmp_path)
    def fail(*a,**kw): raise OSError('absent')
    monkeypatch.setattr(ImageFont,'truetype',fail)
    try:
        with pytest.raises(ValueError,match='unavailable'): recipes.font(22)
        with pytest.raises(ValueError,match='unavailable'): recipes.font(22,style='atkinson')
    finally: recipes.font.cache_clear()


def test_action_font_persisted_and_invalid_rejected(tmp_path,style):
    async def run():
        s=await make_studio(tmp_path)
        result=await perform_render(s,{'device_id':'d','text':SAMPLE,'font':style},'document')
        assert s.pages.collection(result['collection_id'])['font']==style
        with pytest.raises(ValueError,match='Font must'): await perform_render(s,{'device_id':'d','text':SAMPLE,'font':'bad'},'document')
        assert len(s.pages.data['collections'])==1
    asyncio.run(run())


def test_decomposed_markdown_headings_and_title():
    text='# Café\n## Ingredientes\n- Açúcar\n## Preparação\n1. Cozinhe até o ponto.'
    assert recipes.parse_recipe(unicodedata.normalize('NFD',text))==recipes.parse_recipe(text)


def test_atkinson_path_uses_medium_bold_and_serif(monkeypatch,tmp_path):
    # Contract only: fake font object, not an Atkinson rendering or glyph test.
    calls=[]
    class Face:
        def set_variation_by_axes(self,axes): calls.append(axes)
    def load(name,size): calls.append((name,size));return Face()
    recipes.font.cache_clear();monkeypatch.setattr(recipes,'FONT_DIR',tmp_path);monkeypatch.setattr(ImageFont,'truetype',load)
    try:
        recipes.font(22,style='atkinson');recipes.font(22,True,style='atkinson');recipes.font(38,True,True,'atkinson')
        assert calls==[('AtkinsonHyperlegibleNext.ttf',22),[500],('AtkinsonHyperlegibleNext.ttf',22),[700],('DejaVuSerif-Bold.ttf',38)]
    finally: recipes.font.cache_clear()
