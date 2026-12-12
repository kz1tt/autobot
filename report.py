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
def make_pdf(values,link='',brand=DEFAULT_BRAND,photos=None):
    photos=photos or {}
    data={k:clean(values.get(k,'') or '') for k in LABELS}
    if link and not album(link):
        raise ValueError('Некорректная ссылка')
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
    def page(first):
        h=183 if first else 91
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
            for x,k,c in [(M,'mileage','ОДОМЕТР'),(229,'price','ЦЕНА ПРОДАВЦА')]:
                tx(x,136,c,10,LILAC,'B')
                tx(x,161,data[k] or 'Нет данных',19,WHITE,'B',fit=184)
        else:
            tx(M,75,car,17,WHITE,'B',fit=W-2*M)
        rect(M,H-42,W-2*M,1,RULE)
        tx(M,H-19,'Отчёт составлен '+date.today().strftime('%d.%m.%Y'),11,FADE,fit=W-2*M-32)
        tx(W-M,H-19,f'{doc.getPageNumber():02d}',11,FADE,'B',True)
        return h+18
    y=page(True)
    end=H-52
    def new():
        doc.showPage()
        return page(False)
    def make_rows(images):
        for i in range(0,len(images),2):
            group=images[i:i+2]
            box_w=(W-2*M-10)/2 if len(group)==2 else W-2*M
            frames=[]
            for blob,caption in group:
                reader=ImageReader(BytesIO(blob))
                w,h=reader.getSize()
                scale=min(box_w/w,(178 if len(group)==2 else 236)/h)
                frames.append((reader,w*scale,h*scale,lines(caption,box_w-4,11)))
            height=max(f[2] for f in frames)
            caption_h=max(len(f[3]) for f in frames)*14
            yield (frames,box_w,height,height+caption_h+17)
    def heading(pos,k,continued):
        tx(M,pos+15,f'{idx:02d}',13,VIOLET,'B')
        tx(M+33,pos+15,LABELS[k]+(' · продолжение' if continued else ''),16,INK,'B',fit=W-2*M-33)
    blocks=[k for k in list(LABELS)[3:] if data[k] or photos.get(k)]
    if not blocks:
        data['other']='Подборщик не добавил комментариев.'
        blocks=['other']
    idx=0
    for k in blocks:
        verdict=k=='verdict'
        idx+=int(not verdict)
        x=M+16 if verdict else M+33
        textlines=lines(data[k],W-M-x-(16 if verdict else 0),15)
        rows=list(make_rows(photos.get(k,[])))
        # Keep a short description with its first photo whenever possible.
        if rows:
            first_h=47+len(textlines)*20+rows[0][3]
            if first_h<=end-109 and y+first_h>end:y=new()
        first=True
        while textlines:
            pad=60 if verdict else 47
            available=int((end-y-pad)//20)
            if available<min(3,len(textlines)) or (len(textlines)>available and len(textlines)*20+pad<end-102):
                y=new()
                available=int((end-y-pad)//20)
            part=textlines[:available]
            textlines=textlines[available:]
            title=LABELS[k]+(' · продолжение' if not first else '')
            if verdict:
                rect(M,y,W-M*2,44+20*len(part),'#F1ECFD',11)
                tx(x,y+21,title.upper(),11,VIOLET,'B',fit=W-M-x-15)
                for i,l in enumerate(part):tx(x,y+42+i*20,l,15,INK)
                y+=60+len(part)*20
            else:
                heading(y,k,not first)
                for i,l in enumerate(part):tx(x,y+37+i*20,l,15,INK)
                y+=32+20*len(part)
                if not rows or textlines:
                    rect(M,y,W-2*M,.8,RULE)
                    y+=15
            first=False
        for frames,box_w,height,total in rows:
            if y+total+15+(29 if first else 0)>end:
                y=new()
                heading(y,k,not first)
                y+=29
            elif first:
                heading(y,k,False)
                y+=29
            first=False
            for j,(reader,iw,ih,caption) in enumerate(frames):
                left=M+j*(box_w+10)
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
            y+=total
        if rows:
            rect(M,y,W-2*M,.8,RULE)
            y+=15
    if link:
        if y+59>end:y=new()
        rect(M,y,W-2*M,47,VIOLET,9)
        tx(M+16,y+29,'Открыть фотографии осмотра',15,WHITE,'B')
        tx(W-M-17,y+29,'↗',19,WHITE,'B',True)
        doc.linkURL(link,(M,H-y-47,W-M,H-y),relative=0,thickness=0)
    doc.showPage()
    doc.save()
    return stream.getvalue()

if __name__=='__main__':
    Path('Perfect-Auto-Kia-K5.pdf').write_bytes(make_pdf(EXAMPLE,photos=demo_photos()))
