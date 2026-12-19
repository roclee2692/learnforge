"""Small numeric expression interpreter. Never execute generated code."""
import ast, math, operator
from .store import LFError
from .mentor import FIELDS,BOUNDS
OPS={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv,ast.Pow:math.pow}
FUN=dict(sin=math.sin,cos=math.cos,exp=math.exp,sqrt=math.sqrt,log=math.log,abs=abs)

def grid(spec):
    if not isinstance(spec,dict) or any(not isinstance(spec.get(k),str) or not 0<len(spec[k].strip())<=480 for k in FIELDS):
        raise LFError('实验缺少变量或适用条件，请补充单位和公式后重试。')
    if any(type(spec.get(k)) not in (int,float) or not abs(spec[k])<=1e9 for k in BOUNDS):
        raise LFError('实验范围无效。')
    lo,hi,low,high=[spec[k] for k in BOUNDS]
    if lo>=hi or low>=high:raise LFError('变量上界须大于下界。')
    def parse(t):
        if isinstance(t,ast.Constant) and type(t.value) in (int,float) and abs(t.value)<=1e15:
            d=float(t.value);return lambda x,a:d
        if isinstance(t,ast.Name) and t.id in ('x','a','pi'):
            return {'x':lambda x,a:x,'a':lambda x,a:a,'pi':lambda x,a:math.pi}[t.id]
        if isinstance(t,ast.BinOp) and type(t.op) in OPS:
            op=OPS[type(t.op)];l=parse(t.left);r=parse(t.right)
            return lambda x,a:op(l(x,a),r(x,a))
        if isinstance(t,ast.UnaryOp) and isinstance(t.op,(ast.UAdd,ast.USub)):
            f=parse(t.operand);sign=-1 if isinstance(t.op,ast.USub) else 1
            return lambda x,a:sign*f(x,a)
        if isinstance(t,ast.Call) and isinstance(t.func,ast.Name) and t.func.id in FUN and len(t.args)==1 and not t.keywords:
            fn=FUN[t.func.id];f=parse(t.args[0]);return lambda x,a:fn(f(x,a))
        raise LFError('公式含不支持的运算，请仅使用 x、a 与基础数值函数。')
    try:
        t=ast.parse(spec['formula'].strip().replace('^','**'),mode='eval')
        if len(list(ast.walk(t)))>80:raise LFError('公式太复杂，请简化。')
        fn=parse(t.body)
        xs=[lo+(hi-lo)*i/80 for i in range(81)]
        aa=[low+(high-low)*i/40 for i in range(41)]
        ys=[[fn(x,a) for x in xs] for a in aa]
        if not all(math.isfinite(v) and abs(v)<=1e30 for row in ys for v in row):raise ValueError()
        if all(min(row)==max(row) for row in ys) or all(row==ys[0] for row in ys):
            raise LFError('需要两个有效变量，请明确自变量和可调参数。')
        return dict(xs=xs,aa=aa,ys=ys)
    except (SyntaxError,ArithmeticError,ValueError,RecursionError):
        raise LFError('公式在所选范围无法计算，请缩小范围或避开零点。')
