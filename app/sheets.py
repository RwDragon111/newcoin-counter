"""Fixed-cell Google Sheets adapter. No credentials or frames reach the browser."""
from pathlib import Path
from urllib.parse import quote
import re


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


class SheetWriter:
    def __init__(self,config,api=None):
        self.config=config
        self.api=api or SheetsAPI(config)
        self.tab=config['tab']
        self.name="'"+self.tab.replace("'","''")+"'!"
        self.last=int(config['last_row'])
        if not 2<=self.last<=5000:
            raise ValueError('Недопустимое число строк.')

    def cell(self, address):
        rsp=self.api.read([self.name+address])
        sheet=rsp['sheets'][0]
        if sheet['properties']['title']!=self.tab or sheet['properties']['sheetId']!=self.config['sheet_id']:
            raise ValueError('Лист изменился.')
        return [next(iter(row.get('values',[])),{}) for row in sheet['data'][0].get('rowData',[])]

    def __call__(self,entry):
        ident=entry['id']
        def result(status):
            return {'id':ident,'status':status}
        turn=entry['turn']
        col={1:'D',2:'F'}[turn]
        expected={1:'Первая инкассация',2:'Вторая инкассация'}[turn]
        ids=self.cell('A1:A'+str(self.last))
        if not ids or ids[0].get('formattedValue','').strip()!='№ дома':
            return result('pending')
        positions=[i for i,cell in enumerate(ids) if i and cell.get('formattedValue','').strip()==entry['house']]
        if len(positions)!=1:
            return result('conflict')
        row=positions[0]
        target=col+str(row+1)
        header=self.cell(col+'1')
        if not header or header[0].get('formattedValue','').strip()!=expected:
            return result('pending')
        old=next(iter(self.cell(target)),{})
        note='Newcoins '+ident
        value={'numberValue':entry['total']}
        def same(cell):
            return cell.get('note')==note and cell.get('userEnteredValue')==value
        if same(old):
            return result('sent')
        if any(old.get(field) for field in ('userEnteredValue','effectiveValue','formattedValue','dataValidation','note')):
            return result('conflict')
        # Only one authorized writer per tab. Never send the whole row.
        update={'start':{'sheetId':self.config['sheet_id'],'rowIndex':row,'columnIndex':ord(col)-65},
                'rows':[{'values':[{'userEnteredValue':value,'note':note}]}],
                'fields':'userEnteredValue,note'}
        self.api.write([{'updateCells':update}])
        new=next(iter(self.cell(target)),{})
        return result('sent' if same(new) else 'pending')
