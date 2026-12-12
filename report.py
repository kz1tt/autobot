"""Mobile PDF renderer. All statements are supplied by the inspector and reviewed."""
from pathlib import Path
import re
from io import BytesIO
from datetime import date
from urllib.parse import urlparse
from PIL import Image, ImageOps
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics as fm
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.colors import HexColor

LABELS = {
    'car':'Автомобиль', 'mileage':'Пробег по одометру', 'price':'Цена продавца',
    'verdict':'Вывод подборщика', 'body':'Кузов и окрасы', 'engine':'Двигатель',
    'gearbox':'Коробка передач', 'running':'Ходовая часть',
    'interior':'Салон', 'electronics':'Электроника', 'wheels':'Колёса и шины',
    'documents':'Документы','other':'Другие замечания',
    'cost':'Расходы по оценке подборщика', 'next':'Что уточнить до сделки'
}
LIMITS = {k: (65 if k=='car' else 36 if k in ('price','mileage') else 900) for k in LABELS}
PHOTO_KEYS=('body','interior','engine','gearbox','running','electronics','wheels','documents','other')
DEFAULT_BRAND='PERFECT AUTO'
ASSETS=Path(__file__).parent/'assets'

def prepare_photo(data):
    """Bound memory and drop metadata before embedding a Telegram photo in the PDF."""
    try:
        with Image.open(BytesIO(data),formats=('JPEG','PNG','WEBP')) as im:
            if im.width*im.height>16_000_000:raise ValueError('Photo dimensions')
            im.thumbnail((1200,1200))
            image=ImageOps.exif_transpose(im).convert('RGB')
            for quality in (83,64,45):
                out=BytesIO()
                image.save(out,format='JPEG',quality=quality)
                if out.tell()<950_000:return out.getvalue()
    except (OSError,ValueError,Image.DecompressionBombError,SyntaxError):
        pass
    raise ValueError('Photo could not be processed')

def demo_photos():
    def frame(i,caption):
        return (ASSETS/f'example-{i}.jpg').read_bytes(),caption
    return {'body':[frame(0,'Общий вид автомобиля'),frame(1,'Два скола на капоте')],
            'interior':[frame(2,'Боковина водительского сиденья')],
            'wheels':[frame(3,'Протектор передней шины')]}

EXAMPLE = dict.fromkeys(LABELS,'')
EXAMPLE.update(car='Kia K5 · 2021',mileage='83 400 км',price='2 150 000 ₽',
    verdict='Можно рассматривать после диагностики подвески. Для торга есть два аргумента — окрас двери и износ передних шин.',
    body='Левую переднюю дверь перекрашивали. На ней 215–240 мкм, на соседних деталях 105–125 мкм. На капоте два скола.',
    engine='При холодном запуске посторонних звуков не услышал. Видимых подтёков сверху нет.',
    gearbox='На короткой поездке переключения плавные. На трассе коробку не проверял.',
    running='На неровностях слышен стук спереди справа. Причину пока не установил.',
    interior='На боковине водительского кресла видны потёртости.',
    electronics='Кондиционер и подогрев сидений работают.',
    wheels='Передние шины изношены. Рекомендую заменить пару.',
    cost='Пара передних шин — около 24 000 ₽. Стоимость ремонта подвески пока неизвестна.',
    next='Осмотреть подвеску на подъёмнике и запросить у продавца документы об обслуживании.')

def clean(s):
    return ' '.join(''.join(c for c in s if c in '\n\t' or (ord(c)>=32 and ord(c)<0x10000 and not 0x202a<=ord(c)<=0x202e)).split())

def album(s):
    """Only make links to selected photo services clickable. Never fetch the URL."""
    if not s or len(s)>1500 or re.search(r'[\s\\<>\x00-\x1f]',s):
        return False
    try:
        p=urlparse(s)
        return bool(p.scheme=='https' and p.netloc.lower() in {
            'disk.yandex.ru','disk.yandex.by','disk.yandex.com','disk.yandex.kz',
            'yadi.sk','disk.360.yandex.ru','drive.google.com','photos.app.goo.gl',
            'photos.google.com','cloud.mail.ru','www.dropbox.com','dropbox.com',
            '1drv.ms','onedrive.live.com','www.icloud.com','icloud.com','vk.com'
        } and p.path.strip('/'))
    except ValueError:
        return False

F=Path(__file__).parent/'fonts'
for tag,file in [('I','Inter_400Regular.ttf'),('B','Inter_700Bold.ttf')]:
    fm.registerFont(TTFont(tag,str(F/file)))

def width(s,font,size):
    return fm.stringWidth(s,font,size)

def lines(s,max_w,size,font='I'):
    result=[]
    wordline=''
    for w in clean(s).split():
        candidate=(wordline+' '+w).strip()
        if width(candidate,font,size)<=max_w:
            wordline=candidate
            continue
        if wordline:
            result.append(wordline)
        wordline=''
        for ch in w:
            if width(wordline+ch,font,size)>max_w:
                result.append(wordline)
                wordline=''
            wordline+=ch
    if wordline:
        result.append(wordline)
    return result

W,H,M=440,780,26
INK='#221F2C'
NAVY='#201B21'
FADE='#635F72'
WHITE='#FFFFFF'
LILAC='#C4A5FF'
VIOLET='#632CC6'
RULE='#E6E2ED'
END=H-52                          # content never goes below this line, the footer sits under it
HEAD_FIRST,HEAD_SLIM,HEAD_NEXT=183,140,91
GAP=10                            # between two photos of one row
SCALES=(1,.95,.9,.85,.8,.75,.7)   # photo size steps, 1 is the nominal size
TARGET_FILL=.8                    # below this average page fill, smaller photos may save a page
TAIL_WEIGHT=.8                    # how strongly an empty bottom of the last page is penalised

# Odometer and price are optional. An empty value or a bare placeholder is not printed.
PLACEHOLDERS={'-','—','–','?','нет данных','нет','не указано','не указана','не указан',
              'не названа','не названо','неизвестно','не известно','n/a','na','none','null'}

def blank(s):
    t=clean(s or '').strip(' .:;!').lower()
    return not t or t in PLACEHOLDERS

def header_stats(data):
    """Blocks for the first-page header. Missing values are left out, never filled with a stub."""
    return [(label,data[k]) for k,label in (('mileage','ОДОМЕТР'),('price','ЦЕНА ПРОДАВЦА'))
            if not blank(data[k])]

class Atom:
    """The smallest piece of the flow that is never cut: one text line or one photo row."""
    def __init__(self,kind,key,num,**kw):
        self.kind,self.key,self.num=kind,key,num   # kind: v verdict line, t text line, r photo row, L link
        self.h=self.trail=self.head=self.foot=0    # own height, gap after, heading above a run, box bottom
        self.rule=None                             # where a divider is drawn below the atom
        self.first=False                           # first atom of its section
        self.text,self.row,self.x=('',None,M)
        self.pos=self.count=0
        self.__dict__.update(kw)

def photo_rows(items,scale):
    """Photos go two per row, in the order they were sent. An odd last photo takes the full width."""
    for i in range(0,len(items),2):
        group=items[i:i+2]
        box_w=(W-2*M-GAP)/2 if len(group)==2 else W-2*M
        top=(178 if len(group)==2 else 200)*scale
        frames=[]
        for reader,w,h,caption in group:
            k=min(box_w/w,top/h)
            frames.append((reader,w*k,h*k,lines(caption,box_w-4,11)))
        yield frames,box_w,max(f[2] for f in frames),max(len(f[3]) for f in frames)*14

def build_atoms(data,blocks,items,scale,link):
    atoms=[]
    num=0
    for k in blocks:
        verdict=k=='verdict'
        num+=int(not verdict)
        x=M+16 if verdict else M+33
        text=lines(data[k],W-M-x-(16 if verdict else 0),15)
        rows=list(photo_rows(items.get(k,[]),scale))
        mine=[]
        for n,l in enumerate(text):
            a=Atom('v' if verdict else 't',k,None if verdict else num,h=20,text=l,x=x,pos=n,count=len(text))
            if verdict:
                a.head=24
                if n==len(text)-1:a.h,a.trail=40,16      # box bottom and the gap after the box
                else:a.foot=20                           # box bottom if the page ends here
            else:
                a.head=17
                if n==len(text)-1:
                    a.trail=15 if rows else 30
                    if not rows:a.rule=15
            mine.append(a)
        for frames,box_w,height,cap_h in rows:
            mine.append(Atom('r',k,None if verdict else num,h=height+cap_h+4,trail=13,head=29,
                             row=(frames,box_w,height)))
        if rows:
            mine[-1].trail=28
            mine[-1].rule=13
        if mine:mine[0].first=True
        atoms+=mine
    if link:atoms.append(Atom('L','link',None,h=47))
    return atoms

def breaks(atoms,cap_first):
    """Where a page may start. Short texts stay whole, a text keeps its first photo, the link keeps its row."""
    ok=[True]*len(atoms)
    for i in range(1,len(atoms)):
        a,b=atoms[i-1],atoms[i]
        if b.kind=='L':ok[i]=False
        elif a.key==b.key:
            if a.kind==b.kind and a.kind in ('t','v'):
                ok[i]=b.count>=4 and 2<=b.pos<=b.count-2
            elif a.kind=='t' and b.kind=='r':
                ok[i]=17+20*a.count+15+b.h>cap_first
    return ok

def paginate(atoms,ok,cap_first,cap_next):
    """Choose page breaks for the whole report at once and spread the free space evenly.

    Returns [(first atom, end atom, used height, page height)]. The cost is the number of pages
    first, then the squared free space left under each page, so no page is left almost empty.
    """
    n=len(atoms)
    P=[0]*(n+1)
    R=[0]*(n+1)
    for i,a in enumerate(atoms):
        P[i+1]=P[i]+a.h+a.trail
        R[i+1]=R[i]+(a.head if i and a.key!=atoms[i-1].key else 0)
    def used(i,j):
        last=atoms[j-1]
        return P[j]-P[i]-last.trail+atoms[i].head+R[j]-R[i+1]+last.foot
    INF=float('inf')
    best=[INF]*(n+1)
    prev=[0]*(n+1)
    best[0]=0
    for j in range(1,n+1):
        for i in range(j-1,-1,-1):
            cap=cap_first if i==0 else cap_next
            c=used(i,j)
            if c>cap+40 and j-i>1:break
            if (i and not ok[i]) or best[i]==INF:continue
            if c>cap:
                if j-i>1:continue
                slack=1                       # one piece taller than a page still has to go somewhere
            else:slack=(cap-c)/cap
            pen=1000+(TAIL_WEIGHT if j==n else 1)*slack*slack
            if best[i]+pen<best[j]:
                best[j],prev[j]=best[i]+pen,i
    if best[n]==INF:return None
    pages=[]
    j=n
    while j:
        i=prev[j]
        pages.append((i,j,used(i,j),cap_first if i==0 else cap_next))
        j=i
    return pages[::-1]

class Layout:
    def __init__(self,atoms,pages,scale,stats):
        self.atoms,self.pages,self.scale,self.stats=atoms,pages,scale,stats
    @property
    def fills(self):
        return [c/cap for _,_,c,cap in self.pages]
    def page_atoms(self,p):
        return self.atoms[self.pages[p][0]:self.pages[p][1]]

def section_keys(data,photos):
    blocks=[k for k in list(LABELS)[3:] if data[k] or photos.get(k)]
    if not blocks:
        data['other']='Подборщик не добавил комментариев.'
        blocks=['other']
    return blocks

def plan_layout(data,link='',photos=None):
    """Split the report into pages. Photos shrink step by step only when that saves a page."""
    photos=photos or {}
    blocks=section_keys(data,photos)
    items={}
    for k,lst in photos.items():
        items[k]=[]
        for blob,caption in lst:
            reader=ImageReader(BytesIO(blob))
            w,h=reader.getSize()
            items[k].append((reader,w,h,caption))
    stats=header_stats(data)
    cap_first=END-((HEAD_FIRST if stats else HEAD_SLIM)+18)
    cap_next=END-(HEAD_NEXT+18)
    def attempt(scale):
        atoms=build_atoms(data,blocks,items,scale,link)
        pages=paginate(atoms,breaks(atoms,cap_first),cap_first,cap_next)
        if pages is None:pages=paginate(atoms,[True]*len(atoms),cap_first,cap_next)
        return Layout(atoms,pages,scale,stats)
    best=attempt(1)
    if len(best.pages)>1 and any(items.values()) and sum(best.fills)/len(best.pages)<TARGET_FILL:
        for s in SCALES[1:]:
            cand=attempt(s)
            if len(cand.pages)<len(best.pages):best=cand
    return best

def make_pdf(values,link='',brand=DEFAULT_BRAND,photos=None):
    photos=photos or {}
    data={k:clean(values.get(k,'') or '') for k in LABELS}
    if link and not album(link):
        raise ValueError('Некорректная ссылка')
    lay=plan_layout(data,link,photos)
    stream=BytesIO()
    doc=canvas.Canvas(stream,pagesize=(W,H),pageCompression=1)
    doc.setAuthor(brand)
    doc.setTitle(brand+' · Осмотр · '+(data['car'] or 'Автомобиль'))
    def rect(x,y,w,h,color,rad=0):
        doc.setFillColor(HexColor(color))
        doc.roundRect(x,H-y-h,w,h,rad,fill=1,stroke=0)
    def tx(x,y,txt,size=14,color=INK,font='I',right=False,fit=None):
        if fit and width(txt,font,size)>fit:
            size=max(10,size*fit/width(txt,font,size))
            if width(txt,font,size)>fit:
                while txt and width(txt+'…',font,size)>fit:txt=txt[:-1]
                txt+='…'
        doc.setFont(font,size)
        doc.setFillColor(HexColor(color))
        (doc.drawRightString if right else doc.drawString)(x,H-y,txt)
    def chrome(first):
        stats=lay.stats
        h=(HEAD_FIRST if stats else HEAD_SLIM) if first else HEAD_NEXT
        rect(0,0,W,h,NAVY)
        if brand.upper()==DEFAULT_BRAND:
            side=150 if first else 116
            # Place the original square artwork inside a wide header, clipping its margins.
            doc.saveState()
            path=doc.beginPath()
            path.rect(M-6,H-((12 if first else 7)+side*.4),side,side*.4)
            doc.clipPath(path,stroke=0,fill=0)
            top=(12 if first else 7)-side*.22
            doc.drawImage(str(ASSETS/'perfect-auto.jpg'),M-5,H-top-side,side,side)
            doc.restoreState()
        else:
            tx(M,45 if first else 34,brand,15,WHITE,'B',fit=206)
        tx(W-M,44 if first else 34,'ОТЧЁТ ОБ ОСМОТРЕ',11,LILAC,'B',True)
        car=data['car'] or 'Осмотр автомобиля'
        if first:
            rows=lines(car,W-2*M,26,'B')
            if len(rows)>1:
                rows=lines(car,W-2*M,18,'B')
                for i,row in enumerate(rows[:2]):tx(M,89+20*i,row,18,WHITE,'B',fit=W-2*M)
            else:tx(M,108,car,29,WHITE,'B',fit=W-2*M)
            two=len(stats)==2
            for x,(label,value) in zip((M,229),stats):
                tx(x,136,label,10,LILAC,'B')
                tx(x,161,value,19,WHITE,'B',fit=184 if two else W-2*M)
        else:
            tx(M,75,car,17,WHITE,'B',fit=W-2*M)
        rect(M,H-42,W-2*M,1,RULE)
        tx(M,H-19,'Отчёт составлен '+date.today().strftime('%d.%m.%Y'),11,FADE,fit=W-2*M-32)
        tx(W-M,H-19,f'{doc.getPageNumber():02d}',11,FADE,'B',True)
        return h+18
    def draw_row(a,y):
        frames,box_w,height=a.row
        for j,(reader,iw,ih,caption) in enumerate(frames):
            left=M+j*(box_w+GAP)
            dx=left+(box_w-iw)*.5
            dy=H-y-(height+ih)*.5
            rect(left,y,box_w,height,'#F5F4F7',6)
            doc.saveState()
            path=doc.beginPath()
            path.roundRect(dx,dy,iw,ih,5)
            doc.clipPath(path,stroke=0,fill=0)
            doc.drawImage(reader,dx,dy,iw,ih)
            doc.restoreState()
            for i,line in enumerate(caption):tx(left+2,y+height+15+14*i,line,11,FADE)
    def draw_run(run,y,last):
        """One section's part that sits on this page: its heading, text lines and photo rows."""
        a=run[0]
        if a.kind=='L':
            rect(M,y,W-2*M,47,VIOLET,9)
            tx(M+16,y+29,'Открыть фотографии осмотра',15,WHITE,'B')
            tx(W-M-17,y+29,'↗',19,WHITE,'B',True)
            doc.linkURL(link,(M,H-y-47,W-M,H-y),relative=0,thickness=0)
            return y+a.h
        title=LABELS[a.key]+('' if a.first else ' · продолжение')
        if a.kind=='v':
            rect(M,y,W-2*M,44+20*len(run),'#F1ECFD',11)
            tx(a.x,y+21,title.upper(),11,VIOLET,'B',fit=W-M-a.x-15)
            for m,t in enumerate(run):tx(t.x,y+42+20*m,t.text,15,INK)
            return y+a.head+sum(t.h+t.trail for t in run)+run[-1].foot
        if a.num is not None:
            tx(M,y+15,f'{a.num:02d}',13,VIOLET,'B')
        tx(M+33 if a.num is not None else M,y+15,title,16,INK,'B',fit=W-2*M-33)
        y+=a.head
        for t in run:
            if t.kind=='t':tx(t.x,y+20,t.text,15,INK)
            else:draw_row(t,y)
            y+=t.h
            if t.rule is not None and not (last and t is run[-1]):
                rect(M,y+t.rule,W-2*M,.8,RULE)
            y+=t.trail
        return y
    for p,(first,end,_,_) in enumerate(lay.pages):
        y=chrome(p==0)
        page=lay.atoms[first:end]
        i=0
        while i<len(page):
            j=i
            while j<len(page) and page[j].key==page[i].key:j+=1
            y=draw_run(page[i:j],y,j==len(page))
            i=j
        doc.showPage()
    doc.save()
    return stream.getvalue()

if __name__=='__main__':
    Path('Perfect-Auto-Kia-K5.pdf').write_bytes(make_pdf(EXAMPLE,photos=demo_photos()))
