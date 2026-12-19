from learnforge.mentor import teaching_plan,BASE

def strategy(turns,mode='socratic'):
 return teaching_plan([dict(role='assistant' if i%2 else 'user',content=t) for i,t in enumerate(turns)],mode)[0]
assert strategy(['什么是哲学'])=='先讲清楚'
assert strategy(['本质定义'])=='先讲清楚'
assert strategy(['我猜普遍性','为什么？','大家都关心','怎么区分？','我觉得和思考有关'])=='阶段回顾'
assert strategy(['我猜普遍性','为什么？','给点提示'])=='举例提示'
assert strategy(['给点提示','选哪个？','不知道呀'])=='换个讲法'
assert strategy(['给个例子','你怎么看？','直接讲解'])=='整理结论'
assert strategy(['我认为人人都关心的问题就是哲学。'],'debate')=='辩论'
assert strategy(['【模型实验】 x=2 与 x=3'],'debate')=='复核实验'
assert strategy(['请收束一下'],'debate')=='整理结论'
assert strategy(['不知道怎么验证'],'lab')=='生成实验'
assert '观点来源' in BASE
print('PASS 11 teaching strategy checks')
