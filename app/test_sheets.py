"""Offline tests of row lookup, blank-cell guard and operation identity."""
from sheets import SheetWriter

class Grid:
    def __init__(self):
        self.cells={'A1:A4':['№ дома','2','1','3'],'D1':['Первая инкассация'],'F1':['Вторая инкассация']}
        self.writes=0

    def read(self,ranges):
        addr=ranges[0].split('!')[-1]
        vals=self.cells.get(addr,[])
        rows=[{'values':[{'formattedValue':v} if isinstance(v,str) else v]} for v in vals]
        return {'sheets':[{'properties':{'title':'Test','sheetId':1},'data':[{'rowData':rows}]}]}

    def write(self,requests):
        self.writes+=1
        req=requests[0]['updateCells']
        assert req['start']['rowIndex']==2
        col={3:'D',5:'F'}[req['start']['columnIndex']]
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
print('Sheets checks OK')