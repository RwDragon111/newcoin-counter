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