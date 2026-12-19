"""Local workbooks. A saved argument is never a certified proof."""
from __future__ import annotations
import json, re
from .store import atomic_write_text,file_lock,stamp,LFError
from .journeys import Conflict

FIELDS={'problem':6000,'attempt':6000,'block':1400,'reply':9000,'audit':5000,
        'challenge':1500,'solution':6000,'lesson':1500,'prediction':300,'check':300}
STAGES=['建立问题','独立尝试','检查推理','迁移练习','本轮回顾']

def handle(data,body):
    path=data.p('learner','inquiries-v1.json')
    key=body.get('id','')
    with file_lock(path):
        rows=json.loads(path.read_text(encoding='utf8')) if path.exists() else {}
        if body.get('op')=='list':
            return [dict(id=r['id'],problem=r['problem'][:100],stage=STAGES[r['step']],updated=r['updated'])
                    for r in reversed(list(rows.values()))]
        if not isinstance(key,str) or not re.fullmatch('[a-zA-Z0-9_-]{6,96}',key):
            raise LFError('无效的笔记编号')
        old=rows.get(key)
        if body.get('op')=='read':
            if not old:raise LFError('这份笔记不存在')
            return old
        if body.get('op')!='save':raise LFError('未知操作')
        v=body.get('value')
        if not isinstance(v,dict):raise LFError('无效笔记')
        row={k:v.get(k,'') for k in FIELDS}
        for k,limit in FIELDS.items():
            if not isinstance(row[k],str) or len(row[k])>limit:raise LFError('内容过长或格式错误')
        step=v.get('step')
        if type(step)!=int or step not in range(1,5) or not row['problem'].strip():raise LFError('请先写下一个具体问题')
        if v.get('mode') not in ('understand','debug','verify') or v.get('lab') not in ('math','graph','light',''):
            raise LFError('无效的练习类型')
        if step>=2 and not (row['attempt'].strip() or row['block'].strip()):raise LFError('写下你的尝试或具体卡点')
        if step>=3 and not row['audit'].strip():raise LFError('先写下如何检查关键一步')
        if step>=3 and not row["challenge"].strip():raise LFError("请补充迁移问题")
        if step==4 and not (row['challenge'].strip() and row['solution'].strip()):raise LFError('请补充新问题与自己的解法')
        row.update(id=key,mode=v['mode'],lab=v['lab'],step=step,hints=v.get('hints',0))
        if type(row['hints'])!=int or row['hints'] not in range(4):raise LFError('提示记录无效')
        if old and all(old[k]==val for k,val in row.items()):return old
        version=old['version'] if old else 0
        if type(v.get('version'))!=int or v['version']!=version:raise Conflict('另一窗口已更新这份笔记，请保留本页文字后重载。')
        row.update(version=version+1,updated=stamp())
        rows.pop(key,None)
        rows[key]=row
        atomic_write_text(path,json.dumps(rows,ensure_ascii=False))
        return row
