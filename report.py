"""Mobile PDF renderer. All statements are supplied by the inspector and reviewed."""
from pathlib import Path
import re
from io import BytesIO
from datetime import date
from urllib.parse import urlparse
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics as fm
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.colors import HexColor

LABELS = {
    'car':'Автомобиль', 'mileage':'Пробег по одометру', 'price':'Цена продавца',
    'verdict':'Вывод подборщика', 'body':'Кузов и окрасы', 'engine':'Двигатель',
    'gearbox':'Коробка передач', 'running':'Ходовая часть',
    'interior':'Салон и электроника', 'other':'Другие замечания',
    'cost':'Расходы по оценке подборщика', 'next':'Что уточнить до сделки'
}
LIMITS = {k: (65 if k=='car' else 36 if k in ('price','mileage') else 900) for k in LABELS}

EXAMPLE = dict.fromkeys(LABELS,'')
EXAMPLE.update(car='Kia K5 · 2021',mileage='83 400 км',price='2 150 000 ₽',
    verdict='Можно рассматривать после диагностики подвески. Для торга есть два аргумента — окрас двери и износ передних шин.',
    body='Левую переднюю дверь перекрашивали. На ней 215–240 мкм, на соседних деталях 105–125 мкм. На капоте два скола.',
    engine='При холодном запуске посторонних звуков не услышал. Видимых подтёков сверху нет.',
    gearbox='На короткой поездке переключения плавные. На трассе коробку не проверял.',
    running='На неровностях слышен стук спереди справа. Причину пока не установил.',
    interior='На боковине водительского кресла потёртость. Кондиционер и подогрев сидений работают.',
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
INK='#142637'
NAVY='#102537'
FADE='#536878'
WHITE='#FFFFFF'
MINT='#86E9D1'
TEAL='#09695F'
RULE='#DFE7EA'
def make_pdf(values,link='',brand='Автоподбор',demo=False):
    data={k:clean(values.get(k,'') or '') for k in LABELS}
    if link and not album(link):
        raise ValueError('Некорректная ссылка')
    stream=BytesIO()
    doc=canvas.Canvas(stream,pagesize=(W,H),pageCompression=1)
    doc.setAuthor(brand)
    doc.setTitle(('Демо · ' if demo else '')+'Осмотр · '+(data['car'] or 'Автомобиль'))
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
        h=162 if first else 82
        rect(0,0,W,h,NAVY)
        for i,k in enumerate([8,14,20]):
            rect(M+i*6,39-k,4,k,MINT,1.3)
        tx(M+27,36,brand,14,WHITE,'B',fit=216)
        tx(W-M,36,'ДЕМО  /  ОСМОТР' if demo else 'ОТЧЁТ ОБ ОСМОТРЕ',11,MINT,'B',True)
        car=data['car'] or 'Осмотр автомобиля'
        if first:
            rows=lines(car,W-2*M,26,'B')
            if len(rows)>1:
                rows=lines(car,W-2*M,18,'B')
                for i,row in enumerate(rows[:2]):tx(M,65+21*i,row,18,WHITE,'B',fit=W-2*M)
            else:tx(M,82,car,29,WHITE,'B',fit=W-2*M)
            for x,k,c in [(M,'mileage','ОДОМЕТР'),(229,'price','ЦЕНА ПРОДАВЦА')]:
                tx(x,114,c,10,'#AAC3D3','B')
                tx(x,140,data[k] or 'Нет данных',19,WHITE,'B',fit=184)
        else:
            tx(M,64,car,17,WHITE,'B',fit=W-2*M)
        rect(M,H-42,W-2*M,1,RULE)
        tx(M,H-19,'Пример отчёта. Все данные вымышлены.' if demo else 'Отчёт составлен '+date.today().strftime('%d.%m.%Y'),11,FADE)
        tx(W-M,H-19,f'{doc.getPageNumber():02d}',11,FADE,'B',True)
        return h+18
    y=page(True)
    end=H-52
    def new():
        doc.showPage()
        return page(False)
    blocks=[k for k in list(LABELS)[3:] if data[k]]
    if not blocks:
        data['other']='Подборщик не добавил комментариев.'
        blocks=['other']
    idx=0
    for k in blocks:
        verdict=k=='verdict'
        idx+=int(not verdict)
        x=M+16 if verdict else M+33
        textlines=lines(data[k],W-M-x-(16 if verdict else 0),15)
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
                rect(M,y,W-M*2,44+20*len(part),'#E3F7F1',11)
                tx(x,y+21,title.upper(),11,TEAL,'B',fit=W-M-x-15)
                for i,l in enumerate(part):tx(x,y+42+i*20,l,15,INK)
                y+=60+len(part)*20
            else:
                tx(M,y+15,f'{idx:02d}',13,TEAL,'B')
                tx(x,y+15,title,16,INK,'B',fit=W-M-x)
                for i,l in enumerate(part):tx(x,y+37+i*20,l,15,INK)
                y+=32+20*len(part)
                rect(M,y,W-2*M,.8,RULE)
                y+=15
            first=False
    if link or demo:
        if y+59>end:y=new()
        if link:
            rect(M,y,W-2*M,47,TEAL,9)
            tx(M+16,y+29,'Открыть фотографии осмотра',15,WHITE,'B')
            tx(W-M-17,y+29,'↗',19,WHITE,'B',True)
            doc.linkURL(link,(M,H-y-47,W-M,H-y),relative=0,thickness=0)
        else:
            rect(M,y,W-2*M,53,'#EDF2F5',9)
            tx(M+14,y+21,'Фотоархив  /  300 снимков',14,INK,'B')
            tx(M+14,y+40,'В демоверсии нет ссылки на реальную папку.',12,FADE)
    doc.showPage()
    doc.save()
    return stream.getvalue()

if __name__=='__main__':
    Path('Osmotr-demo.pdf').write_bytes(make_pdf(EXAMPLE,demo=True))
