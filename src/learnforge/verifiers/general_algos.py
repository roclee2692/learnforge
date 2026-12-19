"""通用跨学科确定性验算器：语言学习、Linux 工程实战、数字图像处理（DIP/CV）。

全部纯 Python 标准库实现、零外部依赖、输出结构化结果与分步 trace。
"""
from __future__ import annotations

import re
import shlex
import unicodedata


# ---------------------------------------------------------------- 1. 语言学习（英语 / 德语）

_DE_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def _norm_lang(s: str, *, case_sensitive: bool = False, fold_umlaut: bool = False) -> str:
    t = unicodedata.normalize("NFKC", str(s)).strip()
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"[.。!！?？,，;；]+$", "", t).strip()
    if not case_sensitive:
        t = t.lower()
    if fold_umlaut:
        t = t.translate(_DE_FOLD)
    return t


def check_cloze(given, expected, *, case_sensitive: bool = False, ignore_umlaut_ascii: bool = True) -> dict:
    """语言填空/词性/格变化/变位判分。支持多可接受答案与德语变音 ASCII 容错（ä↔ae, ö↔oe, ü↔ue, ß↔ss）。"""
    alts = expected if isinstance(expected, list) else [expected]
    if not alts:
        raise ValueError("expected 不能为空")
    g_raw = str(given or "").strip()
    if not g_raw:
        return {"correct": False, "reason": "未作答"}
    g_strict = _norm_lang(g_raw, case_sensitive=case_sensitive, fold_umlaut=False)
    for a in alts:
        if g_strict == _norm_lang(str(a), case_sensitive=case_sensitive, fold_umlaut=False):
            return {"correct": True, "matched": str(a), "reason": "完全匹配"}
    if ignore_umlaut_ascii:
        g_fold = _norm_lang(g_raw, case_sensitive=case_sensitive, fold_umlaut=True)
        for a in alts:
            if g_fold == _norm_lang(str(a), case_sensitive=case_sensitive, fold_umlaut=True):
                return {"correct": True, "matched": str(a),
                        "reason": f"变音/ß 等价匹配（标准拼写：{a}）"}
    return {"correct": False, "reason": f"与参考答案不符，参考：{' / '.join(str(x) for x in alts)}"}


# ---------------------------------------------------------------- 2. Linux 命令与管道结构验算

def _split_pipeline(cmd: str) -> list[list[str]]:
    stages: list[list[str]] = []
    cur: list[str] = []
    try:
        toks = shlex.split(cmd)
    except ValueError as e:
        raise ValueError(f"命令行引号不匹配：{e}") from e
    for tok in toks:
        if tok == "|":
            if cur:
                stages.append(cur)
                cur = []
        elif "|" in tok and tok not in ("||", "|&"):
            parts = tok.split("|")
            for idx, p in enumerate(parts):
                if p:
                    cur.append(p)
                if idx < len(parts) - 1:
                    if cur:
                        stages.append(cur)
                        cur = []
        else:
            cur.append(tok)
    if cur:
        stages.append(cur)
    return stages


def _extract_flags(tokens: list[str]) -> set[str]:
    flags: set[str] = set()
    for t in tokens[1:]:
        if t.startswith("--") and len(t) > 2:
            flags.add(t.split("=", 1)[0])
        elif t.startswith("-") and len(t) > 1 and not t[1:].isdigit():
            flags.add(t)
            for ch in t[1:]:
                flags.add(f"-{ch}")
    return flags


def check_command(given, required_cmd: str, required_flags: list | None = None,
                  required_args: list | None = None, forbidden_flags: list | None = None,
                  pipe_stages: list | None = None) -> dict:
    """Linux 命令行确定性结构检查：允许参数顺序自由、合并短选项（如 -aux == -a -u -x），支持管道阶段核对。"""
    if not isinstance(given, str) or not given.strip():
        return {"correct": False, "reason": "命令不能为空"}
    try:
        stages = _split_pipeline(given.strip())
    except ValueError as e:
        return {"correct": False, "reason": str(e)}
    if not stages:
        return {"correct": False, "reason": "未解析出有效命令"}
    first = stages[0]
    cmd = first[0]
    if cmd == "sudo" and len(first) > 1:
        first = first[1:]
        cmd = first[0]
    valid_cmds = [required_cmd] if isinstance(required_cmd, str) else list(required_cmd)
    if cmd not in valid_cmds:
        return {"correct": False, "reason": f"主命令应为 {' 或 '.join(valid_cmds)}，实际收到 {cmd}"}
    flags = _extract_flags(first)
    for req in (required_flags or []):
        opts = req if isinstance(req, list) else [req]
        if not any(o in flags for o in opts):
            return {"correct": False, "reason": f"缺少必要选项 {' / '.join(opts)}"}
    for forb in (forbidden_flags or []):
        if forb in flags:
            return {"correct": False, "reason": f"不应包含危险或禁用选项 {forb}"}
    raw_lower = given.lower()
    for arg in (required_args or []):
        opts = arg if isinstance(arg, list) else [arg]
        if not any(str(o).lower() in raw_lower for o in opts):
            return {"correct": False, "reason": f"缺少必要参数或目标 {' / '.join(str(x) for x in opts)}"}
    if pipe_stages:
        stage_cmds = [s[0] for s in stages[1:]]
        for ps in pipe_stages:
            opts = ps if isinstance(ps, list) else [ps]
            if not any(o in stage_cmds for o in opts):
                return {"correct": False, "reason": f"管道后缺少阶段命令 {' / '.join(opts)}"}
    return {"correct": True, "stages": stages, "reason": "命令结构、选项与管道阶段校验通过"}


# ---------------------------------------------------------------- 3. 数字图像处理（DIP / CV）

def conv2d_point(image: list, kernel: list, row: int, col: int,
                 padding: str = "zero", mode: str = "correlation") -> dict:
    """二维离散相关 / 卷积在指定像素 (row, col) 处的精确计算（支持 zero / replicate 边界填充）。"""
    if not image or not isinstance(image, list) or not all(isinstance(r, list) and len(r) == len(image[0]) for r in image):
        raise ValueError("image 必须是非空矩形二维数组")
    if not kernel or not isinstance(kernel, list) or not all(isinstance(r, list) and len(r) == len(kernel[0]) for r in kernel):
        raise ValueError("kernel 必须是非空矩形二维数组")
    kh, kw = len(kernel), len(kernel[0])
    if kh % 2 == 0 or kw % 2 == 0:
        raise ValueError("kernel 尺寸必须是奇数（如 3×3）")
    H, W = len(image), len(image[0])
    if not (0 <= row < H and 0 <= col < W):
        raise ValueError(f"坐标 ({row}, {col}) 超出图像范围 {H}×{W}")
    if padding not in ("zero", "replicate"):
        raise ValueError("padding 只能是 zero 或 replicate")
    if mode not in ("correlation", "convolution"):
        raise ValueError("mode 只能是 correlation 或 convolution")

    k = [list(r) for r in kernel]
    if mode == "convolution":
        k = [list(reversed(r)) for r in reversed(k)]
    ry, rx = kh // 2, kw // 2
    total = 0.0
    trace = []
    for dy in range(-ry, ry + 1):
        for dx in range(-rx, rx + 1):
            ir, ic = row + dy, col + dx
            if 0 <= ir < H and 0 <= ic < W:
                val = image[ir][ic]
            elif padding == "zero":
                val = 0
            else:
                cr = min(max(ir, 0), H - 1)
                cc = min(max(ic, 0), W - 1)
                val = image[cr][cc]
            w = k[dy + ry][dx + rx]
            prod = val * w
            total += prod
            trace.append({"offset": [dy, dx], "pixel": val, "weight": w, "product": round(prod, 6)})
    res = int(round(total)) if abs(total - round(total)) < 1e-9 else round(total, 4)
    return {"value": res, "mode": mode, "padding": padding, "row": row, "col": col, "trace": trace}


def hist_equalize(pixels: list, levels: int = 8) -> dict:
    """离散灰度直方图均衡化（教科书 Gonzalez 口径：s_k = round((L - 1) * CDF(r_k))）。"""
    if not isinstance(levels, int) or isinstance(levels, bool) or levels < 2:
        raise ValueError("levels 必须是 >= 2 的整数")
    flat = []
    for item in pixels:
        if isinstance(item, list):
            flat.extend(item)
        else:
            flat.append(item)
    if not flat:
        raise ValueError("pixels 不能为空")
    for p in flat:
        if isinstance(p, bool) or not isinstance(p, int) or not (0 <= p < levels):
            raise ValueError(f"像素值 {p!r} 超出 [0, {levels - 1}]")
    n = len(flat)
    hist = [0] * levels
    for p in flat:
        hist[p] += 1
    cdf = []
    running = 0
    mapping = {}
    trace = []
    for g in range(levels):
        running += hist[g]
        c = running / n
        cdf.append(round(c, 6))
        s = int(round((levels - 1) * c))
        mapping[str(g)] = s
        if hist[g] > 0:
            trace.append({"gray": g, "count": hist[g], "prob": round(hist[g] / n, 6),
                          "cdf": round(c, 6), "mapped": s})
    equalized = [mapping[str(p)] for p in flat]
    return {"levels": levels, "total_pixels": n, "hist": hist, "mapping": mapping,
            "equalized": equalized, "trace": trace}


REGISTRY = {
    "lang.check_cloze": check_cloze,
    "linux.check_command": check_command,
    "dip.conv2d_point": conv2d_point,
    "dip.hist_equalize": hist_equalize,
}
