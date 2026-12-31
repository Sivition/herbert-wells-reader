import os,sys,datetime as dt,json
from pathlib import Path
sys.path.insert(0,'telegram-control')
from control import telegram
sys.path.insert(0,'source/editorial')
from daily import queue,post,sunday_notes,moscow
from wells_daily import card,books
def items(day,evening):
    row=next(x for x in queue if x['date']==day.isoformat())
    i=row['id']
    if not evening or day.weekday()==6:
        text=post(row)['text']
        if evening:
            from daily import catalog
            text='Воскресное чтение · «'+catalog[i]['title']+'»\n\n'+sunday_notes[i]
        yield ('chehov_books','ChehovReadingRoomBot','TG_CHEKHOV_BOT_TOKEN',i,text)
    n=(day-dt.date(2026,12,31)).days
    text,i=card(n,evening)
    assert books[i]['title']==local[i]
    yield ('HW_books','WellsReadingRoomBot','TG_WELLS_BOT_TOKEN',i,text)
local={x['id']:x['title'] for x in json.load(open('data/catalog.json'))}
start=dt.date(2027,1,1)
if __name__=='__main__':
    allposts=[p for n in range(181) for e in (False,True) for p in items(start+dt.timedelta(days=n),e)]
    assert len(allposts)==len(set((p[0],p[-1]) for p in allposts))==569
    print('Preview verified',len(allposts))
    if sys.argv[1:]==['--preview']:sys.exit()
    now=dt.datetime.now(moscow)
    if os.getenv('GITHUB_EVENT_NAME')=='schedule':
        if not start<=now.date()<=dt.date(2027,6,30):sys.exit()
        eve={'0 7 * * *':False,'0 16 * * *':True}[os.environ['SLOT']]
        if not (19<=now.hour if eve else 10<=now.hour<19):sys.exit()
        if os.getenv('GITHUB_RUN_ATTEMPT')!='1':sys.exit('Prevent duplicate')
        outgoing=items(now.date(),eve)
    else:outgoing=items(start,False)
    errors=[]
    for channel,bot,key,i,text in outgoing:
        try:
            token=os.environ[key]
            assert telegram(token,'getMe')['username'].lower()==bot.lower()
            info=telegram(token,'getChat',{'chat_id':'@'+channel})
            assert info['type']=='channel' and info['username'].lower()==channel.lower()
            me=telegram(token,'getChatMember',{'chat_id':info['id'],'user_id':telegram(token,'getMe')['id']})
            assert me.get('can_post_messages')
            print(channel,'permissions OK')
            if os.getenv('GITHUB_EVENT_NAME')=='schedule':
                result=telegram(token,'sendMessage',{'chat_id':info['id'],'text':text,'reply_markup':{'inline_keyboard':[[{'text':'Читать','url':f'https://t.me/{bot}?startapp=book_{i}'}]]}})
                print(channel,result['message_id'])
        except Exception as e:
            errors.append((channel,type(e).__name__))
    if errors:sys.exit(str(errors))
