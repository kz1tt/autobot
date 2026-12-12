"""Offline checks. They use no network and do not require API keys."""
import json,re,sqlite3,base64,unittest
from reportlab.pdfbase import pdfmetrics
import httpx
from bot import *
from analysis_engine import group_notes
from report import *
from unittest.mock import patch

class FakeTG:
    def __init__(self):
        self.out=[]
        self.pdf=[]
    def call(self,api,**kw):
        self.out.append(kw)
        if api=='sendDocument':
            if '_pdf' in kw:self.pdf.append(kw['_pdf'])
            return {'document':{'file_id':'example-file-id'}}
    def voice(self,id):
        return b'OggS-test-'+id.encode()
    def photo(self,id):
        return (ASSETS/f'example-{id}.jpg').read_bytes()

class TestBot(unittest.TestCase):
    def setUp(self):
        self.t=FakeTG()
        self.db=sqlite3.connect(':memory:')
        self.calls=[]
        def extract(items):
            self.calls.append(items)
            return EXAMPLE.copy()
        self.bot=Bot(self.t,'TestBot',self.db,extract,True)
        self.write('/start '+self.bot.join)
    def write(self,text,uid=4,**kw):
        self.bot.handle({'chat':{'id':uid,'type':'private'},'from':{'id':uid},'text':text,**kw})
    def test_voice_and_pdf(self):
        for text in [NEW,'https://disk.yandex.ru/d/fake','Kia K5']:self.write(text)
        for id in ['a','b']:self.write('',voice={'file_id':id,'duration':61,'file_size':250})
        self.write(PREP)
        self.assertEqual(self.calls[0],[('text','Kia K5'),('voice',b'OggS-test-a'),('voice',b'OggS-test-b')])
        self.assertFalse(self.t.pdf)
        for x in [EDIT,LABELS['mileage'],'73 000 км']:self.write(x)
        self.assertEqual(self.bot.drafts[4]['draft']['mileage'],'73 000 км')
        self.write(PDF)
        self.assertIn(b'%PDF',self.t.pdf[0])
        self.assertIn(b'https://disk.yandex.ru/d/fake',self.t.pdf[0])
        self.write(PAST)
        self.write('№1 · Kia')
        self.assertEqual(self.t.out[-1]['document'],'example-file-id')
        for s in [SETTINGS,DELETE,CONFIRM]:self.write(s)
        self.assertFalse(self.db.execute('SELECT * FROM reports').fetchall())
    def test_isolation(self):
        self.write(NEW,99)
        self.assertNotIn(99,self.bot.drafts)
        for t in (SETTINGS,INVITE):self.write(t)
        start='/start '+self.bot.invite[0]
        self.write(start,55)
        self.write(start,56)
        self.write(NEW,55)
        self.write(NEW,56)
        self.assertIn(55,self.bot.drafts)
        self.assertNotIn(56,self.bot.drafts)
        self.bot.save(4,'private','file')
        self.write(PAST,55)
        self.write('№1 · private',55)
        self.assertNotIn('document',self.t.out[-1])
        self.write(REVOKE)
        self.write('Да, отключить гостей')
        self.assertNotIn(55,self.bot.drafts)
    def test_local(self):
        d=local_report([('text','Автомобиль Kia. Пробег 102 тыс. км. Кузов. Есть скол. Вывод. Проверить документы.')])
        self.assertEqual(d['body'],'Есть скол')
        self.assertEqual(d['verdict'],'Проверить документы')
        self.assertEqual(d['price'],'')
    def test_gemini_shape(self):
        def fake(r):
            payload=json.loads(r.content)
            self.assertEqual(r.headers['x-goog-api-key'],'test-key')
            self.assertEqual(payload['contents'][0]['parts'][0]['inlineData']['data'],base64.b64encode(b'OggS').decode())
            self.assertEqual(payload['generationConfig']['responseMimeType'],'application/json')
            return httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':json.dumps(EXAMPLE)}]}}]})
        with httpx.Client(transport=httpx.MockTransport(fake)) as client:
            self.assertEqual(cloud_report([('voice',b'OggS')],client,'test-key','gemini-3.1-flash-lite'),EXAMPLE)
        for status in [200,400,403,429,500]:
            with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(status,json={}))) as client:
                with self.assertRaises(UserError):cloud_report([('text','проба')],client,'test','gemini-x')
    def test_persistence(self):
        self.write(SETTINGS)
        self.write(RENAME)
        self.write('ОСМОТР')
        self.assertIsNone(Bot(self.t,'TestBot',self.db,lambda x:None,False).join)
        self.assertEqual(self.db.execute('select brand from users').fetchone()[0],'ОСМОТР')
        for i in range(13):self.bot.save(4,str(i),'file')
        self.assertEqual(self.db.execute('select count(*) from reports').fetchone()[0],10)
    def test_file_transport(self):
        def fake(r):
            if r.url.path.endswith('getFile'):return httpx.Response(200,json={'ok':True,'result':{'file_path':'voice/test.oga'}})
            if r.url.path.endswith('test.oga'):return httpx.Response(200,content=b'OggS-demo')
            self.assertIn(b'application/pdf',r.content)
            return httpx.Response(200,json={'ok':True,'result':{'document':{'file_id':'test'}}})
        with httpx.Client(transport=httpx.MockTransport(fake)) as c:
            t=Telegram(c,'fake')
            self.assertEqual(t.voice('id'),b'OggS-demo')
            self.assertIn('document',t.call('sendDocument',_pdf=b'%PDF',chat_id=4))
    def test_limits_and_links(self):
        self.write(NEW)
        self.write(SKIP)
        with self.assertRaises(UserError):self.write('',voice={'file_id':'x','duration':1201})
        for bad in ['javascript:1','https://disk.yandex.ru.fake.net/a','https://x.ru','https://user@disk.yandex.ru/d/x','https://disk.yandex.ru/']:
            self.assertFalse(album(bad))
        self.write(CANCEL)
        self.assertFalse(self.bot.drafts)
        self.write(SAMPLE)
        self.assertIn(b'%PDF',self.t.pdf[0])

    def voice(self,i):
        self.write('',message_id=1000+i,voice={'file_id':str(i),'duration':5,'file_size':1500})
    def pic(self,i,**kw):
        sizes=[{'file_id':'thumb','width':64,'height':48},
               {'file_id':str(i),'width':768,'height':512}]
        self.write('',photo=sizes,**kw)
    def section(self,key):
        self.write(PHOTOS)
        row_texts=[b['text'] for row in self.t.out[-1]['reply_markup']['keyboard'] for b in row]
        self.write(next(t for t in row_texts if t.startswith('📷 '+LABELS[key])))

    def test_continuous_recording_and_two_photo_sections(self):
        self.write(NEW)
        self.voice(0)
        self.section('body')
        self.pic(0,media_group_id='one',caption='Общий вид')
        self.pic(1,media_group_id='one')
        for i in range(1,11):self.voice(i)
        self.assertIn('🎙 11',self.t.out[-1]['text'])
        self.assertTrue(self.t.out[-1]['disable_notification'])
        self.section('interior')
        self.pic(2)
        self.voice(11)
        self.assertEqual(self.calls,[])
        self.assertEqual([p['key'] for p in self.bot.drafts[4]['photos']],['body','body','interior'])
        self.write(PREP)
        self.assertEqual(self.calls,[[('voice',self.t.voice(str(i))) for i in range(12)]])
        self.assertIn('Кузов и окрасы — 2 фото',self.t.out[-2]['text'])
        self.write(PDF)
        self.assertIn(b'%PDF',self.t.pdf[-1])
        self.assertGreaterEqual(self.t.pdf[-1].count(b'/Subtype /Image'),4)
        self.assertNotIn(4,self.bot.drafts)
        self.assertIsNone(self.db.execute('select * from active').fetchone())
    def test_pending_album_and_interleaving(self):
        self.write(NEW)
        self.pic(0,media_group_id='x')
        self.voice(1)
        self.pic(1,media_group_id='x')
        self.write(LABELS['body'])
        self.section('engine')
        self.pic(3,media_group_id='x')
        self.pic(2)
        self.assertEqual([p['key'] for p in self.bot.drafts[4]['photos']],['body']*3+['engine'])
        self.write(STATUS)
        self.write('Убрать №2')
        self.assertEqual([p['file_id'] for p in self.bot.drafts[4]['photos']],['0','3','2'])
        self.write(CANCEL)
        self.assertIsNone(self.db.execute('select * from active').fetchone())
    def test_restore_and_deduplicate(self):
        self.write(NEW)
        self.voice(0)
        self.section('body')
        self.pic(0,message_id=11)
        self.bot=Bot(self.t,'TestBot',self.db,self.bot.analyze,True)
        self.voice(0)
        self.pic(0,message_id=11)
        self.pic(1,message_id=12)
        self.voice(1)
        self.write(PREP)
        self.assertEqual(len(self.calls[0]),2)
        self.assertEqual([p['file_id'] for p in self.bot.drafts[4]['photos']],['0','1'])
        self.bot=Bot(self.t,'TestBot',self.db,self.bot.analyze,True)
        self.write(PDF)
        self.assertEqual(len(self.t.pdf),1)
    def test_quick_repeated_photo_controls_do_not_become_notes(self):
        self.write(NEW)
        self.voice(0)
        self.voice(1)
        self.section('body')
        self.pic(0)
        self.write(PHOTOS)
        self.write('📷 Салон')
        self.write('📷 Салон')
        self.write(MORE)
        self.write('📷 Кузов и окрасы · 1')
        self.write('📷 Салон')
        self.pic(2)
        d=self.bot.drafts[4]
        self.assertEqual([p['key'] for p in d['photos']],['body','interior'])
        self.assertEqual([k for k,_ in d['items']],['voice','voice'])
        self.write(PREP)
        self.assertEqual(self.calls,[[('voice',self.t.voice('0')),('voice',self.t.voice('1'))]])
    def test_restore_while_telegram_confirmation_pending(self):
        self.write(NEW)
        self.voice(0)
        snapshots=[]
        def capture(api,**kw):
            view,data=self.db.execute('SELECT view,state FROM active WHERE user=4').fetchone()
            snapshots.append((view,json.loads(data)))
            raise UserError('Telegram timeout')
        with patch.object(self.t,'call',side_effect=capture):
            with self.assertRaises(UserError):self.write(PHOTOS,message_id=5)
            with self.assertRaises(UserError):self.write('📷 Салон',message_id=6)
            with self.assertRaises(UserError):self.pic(2,message_id=7)
        self.assertEqual(snapshots[0][0],'photos')
        self.assertEqual(snapshots[1][1]['section'],'interior')
        self.assertIn(7,snapshots[2][1]['received'])
        self.assertEqual(snapshots[2][1]['photos'][0]['key'],'interior')
        self.bot=Bot(self.t,'TestBot',self.db,self.bot.analyze,True)
        self.pic(2,message_id=7)
        self.assertEqual(len(self.bot.drafts[4]['photos']),1)
        self.voice(1)
        self.assertEqual(len(self.bot.drafts[4]['items']),2)
    def test_photo_only_and_retry(self):
        self.write(NEW)
        self.section('wheels')
        self.pic(3,caption='Протектор')
        self.write(PREP)
        self.assertFalse(self.calls)
        with patch.object(self.t,'photo',return_value=b'bad'):
            with self.assertRaises(UserError):self.write(PDF)
        self.assertFalse(self.t.pdf)
        self.assertEqual(self.bot.views[4],'preview')
        self.write(PDF)
        self.assertIn(b'/Subtype /Image',self.t.pdf[-1])
    def test_caps_and_new_car(self):
        self.write(NEW)
        for i in range(20):self.voice(i)
        with self.assertRaises(UserError):self.voice(20)
        self.section('wheels')
        for i in range(30):self.pic(3,media_group_id=str(i//10))
        with self.assertRaises(UserError):self.pic(3)
        self.write(CANCEL)
        self.write(NEW)
        self.assertEqual(self.bot.drafts[4]['photos'],[])
        self.assertEqual(self.bot.drafts[4]['items'],[])
    def test_new_fields_local(self):
        result=group_notes(['Электроника. Датчик не проверял. Шины. Износ. Документы. Есть договор.'])
        self.assertEqual(result['electronics'],'Датчик не проверял')
        self.assertEqual(result['wheels'],'Износ')
        self.assertEqual(result['documents'],'Есть договор')
    def test_foreign_photos_and_guest_removal(self):
        self.write(NEW)
        self.section('interior')
        self.write(SETTINGS)
        self.write(INVITE)
        self.write('/start '+self.bot.invite[0],uid=6)
        self.write(NEW,uid=6)
        self.write('',uid=6,photo=[{'file_id':'3'}])
        self.assertEqual(self.bot.drafts[4]['photos'],[])
        self.write(REVOKE)
        self.write('Да, отключить гостей')
        other=Bot(self.t,'TestBot',self.db,self.bot.analyze,True)
        self.assertNotIn(6,other.drafts)
        self.assertIn(4,other.drafts)

class TestReport(unittest.TestCase):
    LINK='https://disk.yandex.ru/d/fake'
    SCENARIOS=[{},{'wheels':1},{'body':3},{'body':5,'interior':2},{'body':3,'engine':1,'interior':3},
               {'body':4,'interior':3,'wheels':2},{'body':5,'engine':2,'interior':4,'wheels':2},
               {'body':6,'interior':5,'running':4},{'body':8,'engine':3,'interior':5,'wheels':3,'running':2}]
    def data(self,**kw):
        d={k:clean(v) for k,v in EXAMPLE.items()}
        d.update(kw)
        return d
    def photos(self,counts):
        out={}
        n=0
        for key,count in counts.items():
            out[key]=[]
            for _ in range(count):
                blob=prepare_photo((ASSETS/f'example-{n%4}.jpg').read_bytes())
                out[key].append((blob,'Подпись' if n%2 else ''))
                n+=1
        return out
    def test_empty_price_is_not_printed(self):
        names=lambda d:[label for label,_ in header_stats(d)]
        self.assertEqual(names(self.data()),['ОДОМЕТР','ЦЕНА ПРОДАВЦА'])
        for empty in ('',' ','Нет данных','нет данных.','—','Не указана'):
            self.assertEqual(names(self.data(price=empty)),['ОДОМЕТР'])
        self.assertEqual(names(self.data(mileage='')),['ЦЕНА ПРОДАВЦА'])
        self.assertEqual(header_stats(self.data(price='',mileage='')),[])
        self.assertEqual(names(self.data(price='0 ₽')),['ОДОМЕТР','ЦЕНА ПРОДАВЦА'])
        for values in ({**EXAMPLE,'price':''},{**EXAMPLE,'price':'','mileage':''}):
            self.assertIn(b'%PDF',make_pdf(values,photos=demo_photos()))
    def test_pages_have_no_hanging_tail(self):
        for counts in self.SCENARIOS:
            for link in ('',self.LINK):
                lay=plan_layout(self.data(),link,self.photos(counts))
                msg=f'{counts} link={bool(link)} fills={lay.fills}'
                for fill in lay.fills:self.assertLessEqual(fill,1,msg)
                if len(lay.pages)>1:
                    self.assertGreaterEqual(lay.fills[-1],.3,msg)
                    self.assertNotEqual({a.kind for a in lay.page_atoms(-1)},{'L'},msg)
    def test_numbering_photos_and_page_count(self):
        counts={'body':5,'engine':2,'interior':4,'wheels':2}
        photos=self.photos(counts)
        lay=plan_layout(self.data(),self.LINK,photos)
        self.assertEqual([a.num for a in lay.atoms if a.first and a.num],list(range(1,10)))
        self.assertEqual(sum(len(a.row[0]) for a in lay.atoms if a.kind=='r'),sum(counts.values()))
        self.assertEqual(sum(1 for a in lay.atoms if a.kind=='L'),1)
        pdf=make_pdf(self.data(),self.LINK,photos=photos)
        self.assertEqual(len(re.findall(rb'/Type /Page\b(?!s)',pdf)),len(lay.pages))
        self.assertEqual(len(lay.pages),4)
        self.assertEqual(len(plan_layout(self.data(),'',{}).pages),2)
    def test_cyrillic_fonts(self):
        text='абвгдеёжзийклмнопрстуфхцчшщъыьэюяАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ₽№«»—–…·↗'
        for name in ('I','B'):
            glyphs=pdfmetrics.getFont(name).face.charToGlyph
            self.assertEqual([c for c in text if ord(c) not in glyphs],[])
        pdf=make_pdf(EXAMPLE,photos=demo_photos())
        self.assertIn(b'Inter-Regular',pdf)
        self.assertIn(b'Inter-Bold',pdf)

if __name__=='__main__':unittest.main()
