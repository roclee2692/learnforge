"""Explicitly saved excerpts only. No transcript or automatic model submission."""
import json
import re
from .store import atomic_write_text,file_lock,stamp,LFError
from .journeys import Conflict

def handle(data,body):
    path=data.p('learner','dialogue-notes-v1.json')
    if not isinstance(body,dict):
        raise LFError('请求格式错误')
    with file_lock(path):
        records=json.loads(path.read_text(encoding='utf8')) if path.exists() else {}
        if body.get('op')=='list':
            return list(reversed(list(records.values())))
        if body.get('op')!='save':
            raise LFError('未知操作')
        row={}
        for name,n in dict(id=128,source=200,title=300,quote=12000,kind=16,thought=4000,reflection=4000,origin=30).items():
            value=body.get(name)
            if not isinstance(value,str) or len(value)>n:
                raise LFError('摘录或笔记过长，请缩短后重试')
            row[name]=value
        if not re.fullmatch(r'[A-Za-z0-9_-]{6,128}',row['id']) or not row['quote'].strip() or not row['thought'].strip() or row['kind'] not in ('质疑','假设','批注'):
            raise LFError('请保留引文并写下你的想法')
        old=records.get(row['id'])
        v=old['version'] if old else 0
        if type(body.get('version')) is not int or body['version']!=v:
            raise Conflict('这条笔记已更新，请先复制你的修改，再打开最新版。')
        if old and any(row[k]!=old[k] for k in ('source','title','quote','origin','kind','thought')):
            raise LFError('原始记录不可覆盖，请新建批注')
        row.update(version=v+1,updated=stamp(),created=old['created'] if old else stamp())
        records.pop(row['id'],None)
        records[row['id']]=row
        atomic_write_text(path,json.dumps(records,ensure_ascii=False))
        return row
