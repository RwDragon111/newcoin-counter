"""Offline tests of row lookup, blank-cell guard and operation identity."""
from sheets import SheetWriter

class Grid:
    def __init__(self):
        self.cells={'A1:A4':['№ дома','2','1','3'],'D1':['Первая инкассация'],'F1':['Вторая инкассация']}
        self.writes=0

    def read(self,ranges):
        addr=ranges[0].split('!')[-1]
        if addr=='1:1':
            headers=[{'formattedValue':v} for v in self.cells.get(addr,[])]
            return {'sheets':[{'properties':{'title':'Test','sheetId':1},'data':[{'rowData':[{'values':headers}]}]}]}
        vals=self.cells.get(addr,[])
        rows=[{'values':[{'formattedValue':v} if isinstance(v,str) else v]} for v in vals]
        return {'sheets':[{'properties':{'title':'Test','sheetId':1},'data':[{'rowData':rows}]}]}

    def write(self,requests):
        self.writes+=1
        req=requests[0]['updateCells']
        assert req['start']['rowIndex']==2
        col={3:'D',5:'F',27:'AB'}[req['start']['columnIndex']]
        self.cells[col+'3']=req['rows'][0]['values']

api=Grid()
send=SheetWriter(dict(tab='Test',sheet_id=1,last_row=4),api)
for turn in (1,2):
    row=dict(id=str(turn),turn=turn,house='1',total=turn*38)
    assert send(row)['status']=='sent'
    assert send(row)['status']=='sent'
    assert send(dict(row,id='another'))['status']=='conflict'
assert api.writes==2
for field in ({'numberValue':0},{'formulaValue':'=0'}):
    api.cells['F3']=[{'userEnteredValue':field}]
    assert send(row)['status']=='conflict'
api.cells['A1:A4'].append('1')
assert send(row)['status']=='conflict'
assert api.writes==2
api.cells['A1:A4'].pop()
third=dict(row,id='third',turn=3)
assert send(third)['status']=='pending'
api.cells['1:1']=['']*7+['Третья (финальная) зарплата']+['']*19+['Третья (финальная) инкассация']
send.config['third_column']=send.third_column()
assert send.config['third_column']==28
assert send(third)['status']=='sent' and send(third)['status']=='sent'
assert api.writes==3 and 'AB3' in api.cells and 'H3' not in api.cells
api.cells['1:1'][7]='Третья инкассация'
assert send.third_column() is None and send(third)['status']=='pending'
api.cells['1:1'].pop()
assert send.third_column()==8 and send(third)['status']=='pending'
assert api.writes==3
print('Sheets checks OK: old layout, AB, salary, missing, duplicate, moved, retry')


def attribution():
    import json
    import sqlite3
    import tempfile
    from pathlib import Path
    from unittest.mock import patch
    from uuid import uuid4
    from ledger import Ledger

    api=Grid()
    config=dict(tab='Test',sheet_id=1,last_row=4,event='local',houses=['1'])
    writer=SheetWriter(config,api)
    outgoing=[]
    def deliver(item):
        outgoing.append(item.copy())
        result=writer(item)
        if len(outgoing)==1:
            raise TimeoutError('Response lost after write')
        return result

    def receipt(turn):
        return dict(id=str(uuid4()),event='local',date='2026-01-01T00:00:00.000Z',
                    house='1',turn=turn,counts=[1,0,0,0,0],total=1)

    with tempfile.TemporaryDirectory() as temp:
        path=Path(temp)/'queue.db'
        def reopen():
            return Ledger(config,path,deliver)
        before=reopen()
        assert before.lookup_device('ABCDEFGH') is None
        assert not path.exists()
        with patch('ledger.secrets.choice',side_effect=list('ABCDEFGHABCDEFGHJKLMNPQR')):
            first=before.register_device('Test operator')
            second=before.register_device('Test operator')
        assert first!=second and second=='JKLMNPQR'
        assert before.lookup_device(first.lower())==before.lookup_device(second)=='Test operator'
        assert before.lookup_device('not-found') is None
        new=before.register_device('Changed')
        entry=receipt(1)
        entry.update(device=second,name='untrusted',token='private',pin='0000')
        assert before.submit(entry,device=first)['status']=='pending'
        after=reopen()
        assert after.lookup_device(first.lower())=='Test operator'
        assert after.lookup_device(new)=='Changed'
        assert after.submit(entry,device=new)['status']=='sent'
        assert outgoing[0]==outgoing[1] and outgoing[0]['device']==first
        assert set(outgoing[0])=={'id','event','date','house','turn','counts','total','device'}
        assert after.submit(entry)['status']=='sent'
        assert after.submit(receipt(1),device=second)['status']=='duplicate'
        assert api.writes==1
        for secret in ('Test operator','Changed','untrusted','private',second):
            assert secret not in json.dumps(api.cells)
        old_note='Newcoins '+entry['id']
        full=old_note+'\nУстройство: '+first
        cell=api.cells['D3'][0]
        assert cell=={'userEnteredValue':{'numberValue':1},'note':full}
        assert writer(dict(outgoing[0],device=None))['status']=='sent'
        for bad in [old_note+'x','x'+full,full+'\n',old_note+'\nУстройство: '+second,
                    old_note+'\nУстройство: 123',full+'\ntext','Newcoins '+str(uuid4())]:
            cell['note']=bad
            assert writer(outgoing[0])['status']=='conflict' and cell['note']==bad
        cell['note']=old_note
        assert writer(outgoing[0])['status']=='sent' and cell['note']==old_note
        cell['userEnteredValue']={'numberValue':2}
        assert writer(outgoing[0])['status']=='conflict'
        assert api.writes==1
        desktop=dict(receipt(2),device=first)
        assert after.submit(desktop)['status']=='sent'
        assert api.cells['F3'][0]['note']=='Newcoins '+desktop['id']
        with sqlite3.connect(path) as db:
            assert db.execute('SELECT tag FROM order_devices').fetchall()==[(first,)]
            assert all('device' not in json.loads(body) for body, in db.execute('SELECT body FROM orders'))

        # Unmodified previous schema with an unsent operation, retried by a phone.
        prior=Path(temp)/'old.db'
        with sqlite3.connect(prior) as db:
            db.execute('CREATE TABLE orders(id TEXT PRIMARY KEY, event TEXT, house TEXT, turn INTEGER, body TEXT, state TEXT, UNIQUE(event,house,turn))')
            item=receipt(1)
            db.execute('INSERT INTO orders VALUES (?,?,?,?,?,?)',
                       (item['id'],'local','1',1,json.dumps(item,sort_keys=True),'pending'))
        legacy=Ledger(config,prior,lambda row:dict(id=row['id'],status='sent' if 'device' not in row else 'conflict'))
        assert legacy.lookup_device(first) is None
        assert legacy.submit(item,device=legacy.register_device('New'))['status']=='sent'
    print('Attribution: collisions, same names, lost response, snapshot, legacy and privacy OK')


attribution()
