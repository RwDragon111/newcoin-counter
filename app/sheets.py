"""Fixed-cell Google Sheets adapter. No credentials or frames reach the browser."""
from pathlib import Path
from urllib.parse import quote
import re

DEVICE_ALPHABET='ABCDEFGHJKLMNPQRSTUVWXYZ23456789'


class SheetsAPI:
    def __init__(self, config, credentials=None):
        from google.oauth2.service_account import Credentials
        from google.auth.transport.requests import AuthorizedSession
        credentials=credentials or Credentials.from_service_account_file(
            str(Path(config['key_file']).expanduser()),
            scopes=['https://www.googleapis.com/auth/spreadsheets'])
        self.session=AuthorizedSession(credentials)
        sheet=config['spreadsheet_id']
        if not re.fullmatch('[A-Za-z0-9_-]+',sheet):
            raise ValueError('Некорректный идентификатор таблицы.')
        self.url='https://sheets.googleapis.com/v4/spreadsheets/'+quote(sheet,safe='')

    def metadata(self):
        fields='properties(title),sheets(properties(sheetId,title,sheetType,hidden,gridProperties(rowCount,columnCount)))'
        response=self.session.get(self.url,params={'fields':fields},timeout=12)
        response.raise_for_status()
        return response.json()

    def read(self,ranges):
        params={'ranges':ranges,'fields':'sheets(properties(sheetId,title),data(startRow,startColumn,rowData(values(userEnteredValue,effectiveValue,formattedValue,note,dataValidation))))'}
        res=self.session.get(self.url,params=params,timeout=12)
        res.raise_for_status()
        return res.json()

    def write(self,requests):
        res=self.session.post(self.url+':batchUpdate',json={'requests':requests},timeout=12)
        res.raise_for_status()


THIRD_HEADERS = {'третья инкассация', 'третья (финальная) инкассация', '3-я инкассация'}


def column_name(index):
    out = ''
    while index:
        index, digit = divmod(index-1, 26)
        out = chr(65+digit) + out
    return out


class SheetWriter:
    def __init__(self,config,api=None):
        self.config=config
        self.api=api or SheetsAPI(config)
        self.tab=config['tab']
        self.name="'"+self.tab.replace("'","''")+"'!"
        self.last=int(config['last_row'])
        if not 2<=self.last<=5000:
            raise ValueError('Недопустимое число строк.')

    def rows(self, address):
        rsp=self.api.read([self.name+address])
        sheet=rsp['sheets'][0]
        if sheet['properties']['title']!=self.tab or sheet['properties']['sheetId']!=self.config['sheet_id']:
            raise ValueError('Лист изменился.')
        return sheet['data'][0].get('rowData',[])

    def cell(self, address):
        return [next(iter(row.get('values',[])),{}) for row in self.rows(address)]

    def third_column(self):
        # The final collection and salary may be adjacent. Never match just a prefix.
        row = next(iter(self.rows('1:1')), {})
        matches = []
        for index, cell in enumerate(row.get('values', []), 1):
            label = ' '.join(cell.get('formattedValue', '').casefold().split())
            if label in THIRD_HEADERS:
                matches.append(index)
        if len(matches) != 1 or matches[0] in (1, 4, 6):
            return None
        return matches[0]


    def __call__(self,entry):
        ident=entry['id']
        def result(status):
            return {'id':ident,'status':status}
        turn=entry['turn']
        if turn == 3:
            index = self.third_column()
            if not index or index != self.config.get('third_column'):
                return result('pending')
        else:
            index = {1:4, 2:6}[turn]
        col = column_name(index)
        ids=self.cell('A1:A'+str(self.last))
        if not ids or ids[0].get('formattedValue','').strip()!='№ дома':
            return result('pending')
        positions=[i for i,cell in enumerate(ids) if i and cell.get('formattedValue','').strip()==entry['house']]
        if len(positions)!=1:
            return result('conflict')
        row=positions[0]
        target=col+str(row+1)
        if turn != 3:
            expected = {1:'Первая инкассация', 2:'Вторая инкассация'}[turn]
            header=self.cell(col+'1')
            if not header or header[0].get('formattedValue','').strip()!=expected:
                return result('pending')
        old=next(iter(self.cell(target)),{})
        legacy='Newcoins '+ident
        device=entry.get('device')
        if device is not None and not re.fullmatch('['+DEVICE_ALPHABET+']{8}',device):
            raise ValueError('Некорректный ID устройства.')
        note=legacy if device is None else legacy+'\nУстройство: '+device
        value={'numberValue':entry['total']}
        def same(cell):
            existing=cell.get('note','')
            if cell.get('userEnteredValue')!=value:
                return False
            if existing==legacy or existing==note:
                return True
            # A previous-format outbox can encounter a newer, fully attributed note.
            return device is None and bool(re.fullmatch(
                re.escape(legacy)+r'\nУстройство: ['+DEVICE_ALPHABET+']{8}',existing))
        if same(old):
            return result('sent')
        if any(old.get(field) for field in ('userEnteredValue','effectiveValue','formattedValue','dataValidation','note')):
            return result('conflict')
        # Only one authorized writer per tab. Never send the whole row.
        update={'start':{'sheetId':self.config['sheet_id'],'rowIndex':row,'columnIndex':index-1},
                'rows':[{'values':[{'userEnteredValue':value,'note':note}]}],
                'fields':'userEnteredValue,note'}
        self.api.write([{'updateCells':update}])
        new=next(iter(self.cell(target)),{})
        return result('sent' if same(new) else 'pending')
