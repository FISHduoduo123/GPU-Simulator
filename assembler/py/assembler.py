#!/usr/bin/env python3
"""GPU 汇编编译器（Python 版，与 Rust 版功能对齐）。

把 `.asm` 汇编源文本译成一段连续半字内存（半字寻址：一个地址 = 16bit 半字；
每条 24bit 指令占 2 个半字地址），并以简易文本格式输出
（每行 `aaaa: wwwww ...`，每行 8 个半字，下一行地址 +8）。

纯标准库。用法：

    python assembler.py <输入.asm> <输出.hex>

功能：预处理（去注释 / #include 展开）、宏系统（.DEFINE / .define / .macro）、
解析、内存布局（地址 1 起：各 kernel 启动列表依次排列（共 N×6 半字），随后全局数据区，再每 kernel 局部静态区 + 指令区）、
单条指令 24bit 编码、.hex 文本输出、编译成功时向 stdout 打印四段诊断报告。
"""

import math
import os
import sys

# ==================== 模块: error ====================


class AsmError(Exception):
    """一条汇编错误，带可选的源码文件 + 行号。"""

    def __init__(self, msg, line=0, file=None):
        super().__init__(msg)
        self.msg = msg
        self.line = line
        self.file = file

    def location(self):
        if self.file is not None and self.file:
            if self.line > 0:
                return "{}:{}".format(self.file, self.line)
            return self.file
        if self.line > 0:
            return "行 {}".format(self.line)
        return ""

    def __str__(self):
        loc = self.location()
        if not loc:
            return self.msg
        return "{}: {}".format(loc, self.msg)


def at(line, msg):
    return AsmError(msg, line=line)


def at_file(file, line, msg):
    return AsmError(msg, line=line, file=file)


def global_err(msg):
    return AsmError(msg, line=0, file=None)


def eprintln(msg):
    # 写原始 UTF-8 字节，行尾固定 LF，与 Rust 版 eprintln 逐字节对齐（Windows 文本模式会转 CRLF）
    sys.stderr.buffer.write(str(msg).encode("utf-8") + b"\n")
    sys.stderr.flush()


class Result:
    """极简 Result：Ok(value) / Err(errobj)。"""

    __slots__ = ("ok", "value", "error")

    def __init__(self, ok, value=None, error=None):
        self.ok = ok
        self.value = value
        self.error = error

    def unwrap(self):
        if not self.ok:
            raise self.error
        return self.value

    def unwrap_err(self):
        if self.ok:
            raise AssertionError("called unwrap_err on Ok")
        return self.error


def ok(v=None):
    return Result(True, value=v)


def err(e):
    return Result(False, error=e)


# ==================== 模块: source ====================


class SourceLine:
    """带源码位置（文件 + 行号）的源码行。

    - file：文件标识（主文件为 MAIN_FILE，或 .inc 路径）
    - line：该文件内 1 起行号
    - text：已去行注释、include 已展开的文本
    """

    __slots__ = ("file", "line", "text")

    def __init__(self, file, line, text):
        self.file = file
        self.line = line
        self.text = text

    def __repr__(self):
        return "SourceLine({!r}, {}, {!r})".format(self.file, self.line, self.text)


# ==================== 模块: ast ====================

MAIN_FILE = "<主文件>"


class DataKind:
    HALF = "Half"
    SPACE = "Space"


class DataItem:
    __slots__ = ("label", "kind", "vals", "n", "line")

    def __init__(self, label, line, half=None, space=None):
        self.label = label
        self.line = line
        if half is not None:
            self.kind = DataKind.HALF
            self.vals = half
            self.n = 0
        else:
            self.kind = DataKind.SPACE
            self.vals = []
            self.n = space


class KernelConfig:
    __slots__ = ("grid_x", "grid_y", "warp_thread_x", "warp_thread_y",
                 "next_kernel", "line")

    def __init__(self, line):
        self.grid_x = 0
        self.grid_y = 0
        self.warp_thread_x = 0
        self.warp_thread_y = 0
        self.next_kernel = None
        self.line = line

    @staticmethod
    def empty(line):
        return KernelConfig(line)

    def block_x(self):
        # 0 基最大坐标 = grid / warp_thread - 1（与 Rust 版一致，见 commit 7a1bf69）
        return self.grid_x // self.warp_thread_x - 1

    def block_y(self):
        return self.grid_y // self.warp_thread_y - 1


class Instr:
    __slots__ = ("label", "mnemonic", "operands", "line")

    def __init__(self, label, mnemonic, operands, line):
        self.label = label
        self.mnemonic = mnemonic
        self.operands = operands
        self.line = line

    def __str__(self):
        if self.operands:
            return "{} {}".format(self.mnemonic, " ".join(self.operands))
        return self.mnemonic


class Kernel:
    __slots__ = ("name", "line", "data", "instrs", "config")

    def __init__(self, name, line):
        self.name = name
        self.line = line
        self.data = []
        self.instrs = []
        self.config = None


class Program:
    __slots__ = ("data", "kernels", "aliases")

    def __init__(self):
        self.data = []
        self.kernels = []
        # 无宿主的“裸标签”别名：映射到与主标签同一地址
        self.aliases = []


# ==================== 模块: expr ====================
# 算术表达式求值：十进制 / 0x / 0b / 小数、一元负号、四则、括号、空白。
# 纯整数表达式按 int 计算（对应 Rust i64，做溢出检查）；
# 任一操作数是小数则按 float（对应 Rust f64）计算。
# 需要 FP16 的位置（LDI 立即数、`.half` 数据值）由调用方把小数结果转成半精度位模式。

I64_MIN = -(2 ** 63)
I64_MAX = 2 ** 63 - 1


def is_float(v):
    return isinstance(v, float)


def num_add(a, b, line):
    if is_float(a) or is_float(b):
        return float(a) + float(b)
    return checked(a + b, line, False)


def num_sub(a, b, line):
    if is_float(a) or is_float(b):
        return float(a) - float(b)
    return checked(a - b, line, True)


def num_mul(a, b, line):
    if is_float(a) or is_float(b):
        return float(a) * float(b)
    return checked(a * b, line, False)


def num_div(a, b, line):
    if is_float(a) or is_float(b):
        return float(a) / float(b)
    if b == 0:
        raise at(line, "除以零")
    return trunc_div(a, b)


class Expr:
    def __init__(self, s, line):
        self.s = s
        self.i = 0
        self.line = line

    def peek(self):
        if self.i < len(self.s):
            return self.s[self.i]
        return None

    def skip_ws(self):
        while self.i < len(self.s) and self.s[self.i].isspace():
            self.i += 1

    def expr(self):
        v = self.term()
        while True:
            self.skip_ws()
            c = self.peek()
            if c == '+':
                self.i += 1
                v = num_add(v, self.term(), self.line)
            elif c == '-':
                self.i += 1
                v = num_sub(v, self.term(), self.line)
            else:
                break
        return v

    def term(self):
        v = self.unary()
        while True:
            self.skip_ws()
            c = self.peek()
            if c == '*':
                self.i += 1
                v = num_mul(v, self.unary(), self.line)
            elif c == '/':
                self.i += 1
                v = num_div(v, self.unary(), self.line)
            else:
                break
        return v

    def unary(self):
        self.skip_ws()
        if self.peek() == '-':
            self.i += 1
            v = self.unary()
            if is_float(v):
                return -v
            return checked(-v, self.line, False)
        return self.primary()

    def primary(self):
        self.skip_ws()
        c = self.peek()
        if c is None:
            raise at(self.line, "表达式为空")
        if c == '(':
            self.i += 1
            v = self.expr()
            self.skip_ws()
            if self.peek() != ')':
                raise at(self.line, "表达式缺少 ')'")
            self.i += 1
            return v
        return self.number()

    def number(self):
        self.skip_ws()
        start = self.i
        seen_dot = False
        while self.i < len(self.s):
            c = self.s[self.i]
            if c.isalnum():
                self.i += 1
            elif (
                c == "."
                and not seen_dot
                and not self.s[start:self.i].lower().startswith("0x")
            ):
                seen_dot = True
                self.i += 1
            else:
                break
        tok = self.s[start:self.i]
        if not tok:
            raise at(self.line, "表达式缺少数值: {}".format(self.s))
        if seen_dot:
            try:
                v = float(tok)
            except ValueError:
                raise at(self.line, "非法数字: {}".format(tok))
            if not math.isfinite(v):
                raise at(self.line, "非法数字: {}".format(tok))
            return v
        low = tok.lower()
        if low.startswith("0x"):
            body, base = tok[2:], 16
        elif low.startswith("0b"):
            body, base = tok[2:], 2
        else:
            body, base = tok, 10
        try:
            v = int(body, base)
        except ValueError:
            raise at(self.line, "非法数字: {}".format(tok))
        return v


def checked(v, line, under):
    if v > I64_MAX:
        raise at(line, "表达式上溢（i64）")
    if v < I64_MIN:
        raise at(line, "表达式下溢（i64）")
    return v


def trunc_div(a, b):
    q = abs(a) // abs(b)
    if (a >= 0) == (b >= 0):
        return q
    return -q


def eval_num(src, line):
    p = Expr(src, line)
    v = p.expr()
    p.skip_ws()
    if p.i != len(src):
        raise at(line, "表达式含多余字符: {}".format(src))
    return v


def eval(src, line):
    """要求结果必须是整数（不接受小数）。"""
    v = eval_num(src, line)
    if is_float(v):
        raise at(line, "此处需要整数，不能是小数: {}（值为 {}）".format(src, v))
    return v


def f64_to_f16_bits(value, line):
    """小数 → IEEE754 binary16 位模式，round-to-nearest-even。超范围/NaN/Inf 报错。"""
    if math.isnan(value):
        raise at(line, "小数无法转换为 FP16：NaN")
    sign = 0x8000 if math.copysign(1.0, value) < 0 else 0
    a = abs(value)
    if a == 0.0:
        return sign
    if a >= 65520.0 or math.isinf(a):
        raise at(line, "小数 {} 超出 FP16 可表示范围".format(value))
    if a < 6.103515625e-05:
        # 次正规：步长 2^-24
        m = round_half_even(a / 5.960464477539063e-08)
        if m >= 1024:
            return sign | 0x0400
        return sign | m
    e = math.floor(math.log2(a))
    exp_field = e + 15
    mant_f = (a / (2.0 ** e) - 1.0) * 1024.0
    mant = round_half_even(mant_f)
    if mant == 1024:
        mant = 0
        exp_field += 1
    if exp_field < 1 or exp_field > 30:
        raise at(line, "小数 {} 超出 FP16 可表示范围".format(value))
    return sign | (exp_field << 10) | mant


def round_half_even(x):
    """四舍六入五取偶（Python round 对浮点本身就是 banker's rounding）。"""
    return int(round(x))



# ==================== 模块: preprocess ====================


def preprocess(source, base_dir):
    out = []
    stack = set()
    expand_lines(source, base_dir, MAIN_FILE, MAIN_FILE, stack, out)
    return out


def expand_lines(text, base_dir, file, key, stack, out):
    if key in stack:
        eprintln("[assembler] 警告：检测到 #include 递归，跳过 {}".format(file))
        return
    stack.add(key)
    for idx, line in enumerate(text.splitlines(), start=1):
        lineno = idx
        stripped = line.strip()
        if stripped == "":
            out.append(SourceLine(file, lineno, line))
            continue
        # 行注释剥除（保留前段）
        pos = line.find("//")
        if pos >= 0:
            out.append(SourceLine(file, lineno, line[:pos]))
            continue
        if stripped.startswith("#include"):
            name = parse_include(stripped)
            if name is None:
                raise at_file(file, lineno, "无法解析 #include 指令")
            contents, err_str = load_include(name, base_dir)
            if contents is None:
                eprintln(
                    '[assembler] 警告：无法读取被包含文件 "{}"（{}），已跳过该 include 行'.format(name, err_str)
                )
                out.append(SourceLine(file, lineno, ""))
                continue
            sub_display = resolved_display(name, base_dir)
            sub_key = resolved_key(name, base_dir)
            expand_lines(contents, base_dir, sub_display, sub_key, stack, out)
            continue
        out.append(SourceLine(file, lineno, line))
    stack.discard(key)


def parse_include(text):
    rest = text[len("#include"):].strip()
    if len(rest) >= 2 and rest[0] == '"' and rest[-1] == '"':
        return rest[1:-1]
    return None


def resolved_display(name, base_dir):
    if os.path.isabs(name):
        return name
    return os.path.join(base_dir, name)


def resolved_key(name, base_dir):
    return resolved_display(name, base_dir)


def load_include(name, base_dir):
    """读取被包含文件，返回 (内容, None) 或 (None, 错误字符串)。"""
    path = resolved_display(name, base_dir)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read(), None
    except OSError as e:
        return None, os.fsdecode(e.strerror or str(e))


# ==================== 模块: define ====================

SECTION_KEYS = [".DATA", ".DEFINE", ".kernel"]


class ConstantDef:
    __slots__ = ("name", "value", "file", "line")

    def __init__(self, name, value, file, line):
        self.name = name
        self.value = value
        self.file = file
        self.line = line


class MacroDef:
    __slots__ = ("name", "params", "body", "file", "line")

    def __init__(self, name, params, body, file, line):
        self.name = name
        self.params = params
        self.body = body
        self.file = file
        self.line = line


class DefineTable:
    __slots__ = ("constants", "macros")

    def __init__(self):
        self.constants = []
        self.macros = []


def is_define_header(t):
    return t == ".DEFINE" or t.startswith(".define")


def is_macro_header(t):
    return t.startswith(".macro")


def is_section(t):
    return any(t.startswith(k) for k in SECTION_KEYS)


def bad_ident(name):
    if not name:
        return "名称不能为空"
    c = name[0]
    if not (c.isalpha() and c.isascii()) and c != "_":
        return "首字符须字母或下划线"
    for ch in name:
        if not (ch.isascii() and (ch.isalnum() or ch == "_")):
            return "仅允许字母/数字/下划线"
    return None


def collect(lines):
    table = DefineTable()
    rest = []
    i = 0
    n = len(lines)
    while i < n:
        sl = lines[i]
        text = sl.text.strip()
        if text == "":
            i += 1
            continue
        if text == ".DEFINE":
            i += 1
            continue
        if text.startswith(".define"):
            c = parse_constant(sl, text)
            table.constants.append(c)
            i += 1
            continue
        if text.startswith(".macro"):
            m, j = parse_macro(lines, i, sl, text)
            table.macros.append(m)
            i = j  # parse_macro 收集宏体后推进到下一个定义/段声明
            continue
        rest.append(sl)
        i += 1
    return table, rest


def parse_constant(sl, text):
    body = text[len(".define"):].strip()
    parts = body.split(None, 1)
    if not parts:
        raise at_file(sl.file, sl.line, ".define 缺少名称")
    name = parts[0]
    value = parts[1].strip() if len(parts) > 1 else ""
    bad = bad_ident(name)
    if bad is not None:
        raise at_file(sl.file, sl.line,
                      "非法的 .define 名称: {}（{}）".format(name, bad))
    return ConstantDef(name, value, sl.file, sl.line)


def parse_macro(lines, i, header, text):
    body = text[len(".macro"):].strip()
    # 名字：取到首个 '(' 或空白
    name_end = len(body)
    for idx, ch in enumerate(body):
        if ch == "(" or ch.isspace():
            name_end = idx
            break
    name = body[:name_end]
    bad = bad_ident(name)
    if bad is not None:
        raise at_file(header.file, header.line,
                      "非法的 .macro 名称: {}（{}）".format(name, bad))
    # 参数：第一对括号内，逗号分隔，过滤空
    params = []
    lp = body.find("(")
    if lp >= 0:
        rp = body.find(")", lp + 1)
        if rp >= 0:
            inner = body[lp + 1:rp].strip()
            if inner:
                for p in inner.split(","):
                    p = p.strip()
                    if p:
                        params.append(p)
    # 宏体：从 i+1 收集，直到下一个 define/macro/段声明；空行与注释保留
    j = i + 1
    body_lines = []
    n = len(lines)
    while j < n:
        t = lines[j].text.strip()
        if is_define_header(t) or is_macro_header(t) or is_section(t):
            break
        body_lines.append(lines[j])
        j += 1
    return MacroDef(name, params, body_lines, header.file, header.line), j


def _is_simple_ident(s):
    if not s:
        return False
    if not (s[0] == "_" or s[0].isalpha()):
        return False
    return all(c == "_" or c.isalnum() for c in s)


def _split_top_level_args(inner):
    args = []
    cur = []
    depth = 0
    for c in inner:
        if c == "(":
            depth += 1
            cur.append(c)
        elif c == ")":
            depth -= 1
            cur.append(c)
        elif c == "," and depth == 0:
            t = "".join(cur).strip()
            if t:
                args.append(t)
            cur = []
        else:
            cur.append(c)
    t = "".join(cur).strip()
    if t:
        args.append(t)
    return args


# ==================== 模块: expand ====================

MAX_DEPTH = 64


class MacroCallRecord:
    __slots__ = ("name", "def_file", "def_line", "call_file", "call_line",
                 "start", "end")

    def __init__(self, name, def_file, def_line, call_file, call_line, start, end):
        self.name = name
        self.def_file = def_file
        self.def_line = def_line
        self.call_file = call_file
        self.call_line = call_line
        self.start = start
        self.end = end


class Expansion:
    __slots__ = ("lines", "calls")

    def __init__(self):
        self.lines = []
        self.calls = []


def is_reg_tok(t):
    low = t.strip().lower()
    if not low.startswith("r"):
        return False
    rest = low[1:]
    if not rest.isdigit():
        return False
    return int(rest) <= 15


def strip_uniquify_suffix(t):
    """`name__<digits>` → name；否则返回 None。"""
    pos = t.rfind("__")
    if pos <= 0:
        return None
    digits = t[pos + 2:]
    if digits and digits.isdigit():
        return t[:pos]
    return None


def extract_label_defs(text):
    toks = text.split()
    if not toks:
        return []
    first = toks[0]
    if first.endswith(":"):
        name = first.rstrip(":")
        if name and not name.startswith("."):
            return [name]
    if len(toks) >= 2 and toks[1] == ":":
        if first and not first.startswith("."):
            return [first]
    return []


class Expander:
    def __init__(self, table):
        self.table = table
        self.out = []
        self.calls = []
        self.local_labels = set()   # (macro_name, label)
        self.stack = []             # 精确宏名（环检测）
        self.known_labels = set()
        self.instance_counters = {}
        self._local_label_cache = {}  # macro name -> 该宏体内的局部标签集合

    # ---- 查找 ----
    def find_macro(self, name):
        for m in self.table.macros:
            if m.name == name:
                return m
        return None

    def find_const(self, name):
        for c in self.table.constants:
            if c.name == name:
                return c
        return None

    # ---- 顶层 ----
    def expand(self, program):
        self.collect_known_labels(program)
        self.analyze_labels()
        self.expand_lines(program, 0)
        return ExpansionWith(self.out, self.calls)

    def collect_known_labels(self, program):
        for m in self.table.macros:
            for sl in m.body:
                for lab in extract_label_defs(sl.text):
                    self.known_labels.add(lab)
        for sl in program:
            for lab in extract_label_defs(sl.text):
                self.known_labels.add(lab)
            t = sl.text.strip()
            if t.startswith(".kernel"):
                name = t[len(".kernel"):].strip().rstrip(":").split()
                if name:
                    self.known_labels.add(name[0])

    def analyze_labels(self):
        for m in self.table.macros:
            for idx, sl in enumerate(m.body):
                labs = extract_label_defs(sl.text)
                if not labs:
                    continue
                if line_label_is_static(m.body, idx):
                    continue  # 静态分配标签：保留原名、不唯一化
                for lab in labs:
                    self.local_labels.add((m.name, lab))

    def expand_lines(self, lines, depth):
        if depth > MAX_DEPTH:
            raise global_err("宏展开深度超过上限(64)")
        for sl in lines:
            self.expand_line(sl, depth)

    def expand_line(self, sl, depth):
        if sl.text.strip() == "":
            return
        call = self.parse_call(sl.text)
        if call is not None:
            m, args = call
            if any(m.name == s for s in self.stack):
                raise at_file(sl.file, sl.line,
                              "宏循环调用: {}".format(m.name))
            self.expand_macro_call(m, args, sl, depth)
            return
        text = self.subst(sl.text, [])
        if text.strip() == "":
            return
        self.check_undefined_idents(text, sl.file, sl.line)
        self.out.append(SourceLine(sl.file, sl.line, text))

    def parse_call(self, text):
        s = text.strip()
        lp = s.find("(")
        if lp < 0:
            if _is_simple_ident(s) and self.find_macro(s) is not None:
                return self.find_macro(s), []
            return None
        name = s[:lp].strip()
        if not _is_simple_ident(name):
            return None
        m = self.find_macro(name)
        if m is None:
            return None
        # 找与 '(' 配对的 ')'（支持参数内嵌套括号）
        depth = 0
        rp = -1
        for i in range(lp, len(s)):
            ch = s[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    rp = i
                    break
        if rp < 0:
            return None  # 括号未闭合 -> 非宏调用，交回上层报错/忽略
        if s[rp + 1:].strip():
            return None  # 右括号后还有内容 -> 不是合法的宏调用行
        args = _split_top_level_args(s[lp + 1:rp])
        return m, args

    def expand_macro_call(self, m, args, call, depth):
        if len(args) != len(m.params):
            raise at_file(call.file, call.line,
                          "宏 {} 实参个数 {} 与形参 {} 不符".format(
                              m.name, len(args), len(m.params)))
        has_local = any((m.name, lab) in self.local_labels
                        for sl in m.body for lab in extract_label_defs(sl.text))
        inst = None
        if has_local:
            cnt = self.instance_counters.get(m.name, 0)
            self.instance_counters[m.name] = cnt + 1
            inst = cnt
        start = len(self.out)
        self.stack.append(m.name)
        self.expand_macro_body(m, args, inst, call, depth)
        self.stack.pop()
        self.calls.append(MacroCallRecord(
            m.name, m.file, m.line, call.file, call.line, start, len(self.out)))

    def expand_macro_body(self, m, args, inst, call, depth):
        for sl in m.body:
            text = sl.text
            for p, a in zip(m.params, args):
                text = text.replace("\\(" + p + ")", a)
            text = self.uniquify_labels(text, m, inst)
            self.expand_line(SourceLine(sl.file, sl.line, text), depth + 1)

    def macro_local_labels(self, m):
        """该宏体内需要按实例唯一化的局部标签集合（静态分配标签除外）。

        必须对宏体所有行统一重命名：定义行出现的标签与其他行对它的引用必须
        一致替换，否则引用残留原名（Python 版曾因此把 `BRAF EDGE_DONE 1`
        当成数字解析失败：'非法数字: EDGE'）。"""
        cached = self._local_label_cache.get(m.name)
        if cached is not None:
            return cached
        labs = set()
        for sl in m.body:
            for lab in extract_label_defs(sl.text):
                if (m.name, lab) in self.local_labels:
                    labs.add(lab)
        self._local_label_cache[m.name] = labs
        return labs

    def uniquify_labels(self, text, m, inst):
        if inst is None:
            return text
        result = text
        for lab in self.macro_local_labels(m):
            result = word_replace(result, lab, "{}__{}".format(lab, inst))
        return result

    def subst(self, text, stack):
        toks = text.split()
        res = []
        for t in toks:
            colon = t.endswith(":")
            base = t[:-1] if colon else t
            c = self.find_const(base)
            if c is not None:
                if base in stack:
                    raise global_err("常量循环引用: {}".format(base))
                stack.append(base)
                v = self.subst(c.value, stack)
                stack.pop()
                res.append(v + (":" if colon else ""))
            else:
                res.append(t)
        return " ".join(res)

    def check_undefined_idents(self, text, file, line):
        toks = text.split()
        if not toks:
            return
        if toks[0].startswith("."):
            return
        # 数据指令（.half/.space）行：参数是表达式/符号，交给 .half 解析期校验
        if any(t in (".half", ".space") for t in toks):
            return
        for t in toks[1:]:
            bare = t[:-1] if t.endswith(":") else t
            if not bare:
                continue
            c = bare[0]
            if not ((c.isascii() and c.isalpha()) or c == "_"):
                continue
            if is_reg_tok(bare):
                continue
            if bare in self.known_labels:
                continue
            if is_known_mnemonic(bare):
                continue
            base = strip_uniquify_suffix(bare)
            if base is not None and base in self.known_labels:
                continue
            raise at_file(file, line, "未定义的标识符/常量: {}".format(bare))


class ExpansionWith(Expansion):
    def __init__(self, lines, calls):
        self.lines = lines
        self.calls = calls


def word_replace(text, old, new):
    """把 text 中作为完整 token 出现的 old 替换为 new（保留其后的 ':'）。"""
    toks = text.split()
    res = []
    for t in toks:
        colon = t.endswith(":")
        base = t[:-1] if colon else t
        if base == old:
            res.append(new + (":" if colon else ""))
        else:
            res.append(t)
    return " ".join(res)


def line_label_is_static(body, i):
    text = body[i].text.strip()
    if not text:
        return False
    if ":" not in text:
        return False
    pos = text.find(":")
    rest = text[pos + 1:].strip()
    if rest.startswith(".half") or rest.startswith(".space"):
        return True
    if rest:
        return False
    # 纯标签行：看下一非空行
    j = i + 1
    while j < len(body):
        t = body[j].text.strip()
        if t == "":
            j += 1
            continue
        return t.startswith(".half") or t.startswith(".space")
    return False


def expand(table, program):
    return Expander(table).expand(program)


# ==================== 模块: parse ====================


def take_pending(pending, own, aliases):
    """取本项主标签：行自带标签优先，否则取最早的挂起裸标签；其余挂起标签登记为别名（与主标签同地址）。"""
    if own is not None:
        label = own
    elif pending:
        label = pending[0]
    else:
        label = None
    if label is not None:
        for p in pending:
            if p != label:
                aliases.append((p, label))
        pending.clear()
        return label
    pending.clear()
    return None


def parse(lines):
    program = Program()
    in_data = False
    in_config = False
    cur = None
    pending_labels = []
    aliases = []

    def flush_kernel():
        nonlocal cur
        if cur is not None:
            program.kernels.append(cur)
            cur = None

    for sl in lines:
        line = sl.line
        text = sl.text.strip()
        if text == "":
            continue
        pos = text.find("//")
        if pos >= 0:
            text = text[:pos].strip()
        if text == "":
            continue
        toks = text.split()
        first = toks[0]

        # `.CONFIG` 属性段：必须位于 `.kernel` 内
        if first == ".CONFIG":
            if cur is None:
                raise at(line, ".CONFIG 必须位于 .kernel 内")
            if cur.config is not None:
                raise at(line, ".kernel {} 重复的 .CONFIG".format(cur.name))
            cur.config = KernelConfig.empty(line)
            in_config = True
            continue

        # 配置模式：`key = value`；非配置行则退出配置模式并继续正常语法
        if in_config:
            if "=" in text:
                key, val = text.split("=", 1)
                key = key.strip()
                val = val.strip()
                cfg = cur.config
                if key == "grid_x":
                    cfg.grid_x = parse_cfg_u32(val, line)
                elif key == "grid_y":
                    cfg.grid_y = parse_cfg_u32(val, line)
                elif key == "warp_thread_x":
                    cfg.warp_thread_x = parse_cfg_u32(val, line)
                elif key == "warp_thread_y":
                    cfg.warp_thread_y = parse_cfg_u32(val, line)
                elif key == "next_kernel":
                    cfg.next_kernel = val
                else:
                    raise at(line, ".CONFIG 未知配置项: {}（可用 grid_x/grid_y/"
                                   "warp_thread_x/warp_thread_y/next_kernel）".format(key))
                continue
            in_config = False

        label = scan_label(toks, first)
        if label is not None:
            if len(toks) == 1:
                pending_labels.append(label)
                continue
            if len(toks) == 2 and toks[1] == ":":
                pending_labels.append(label)
                continue
            if toks[1] == ":":
                directive = toks[2]
                rest = toks[3:]
            else:
                directive = toks[1]
                rest = toks[2:]
            if directive == ".half":
                vals = parse_half_values(" ".join(rest), line)
                item = DataItem(take_pending(pending_labels, label, aliases),
                                line, half=vals)
                pending_labels.clear()
                if cur is not None:
                    cur.data.append(item)
                else:
                    program.data.append(item)
                    in_data = True
                continue
            if directive == ".space":
                n = parse_space_count(" ".join(rest), line)
                item = DataItem(take_pending(pending_labels, label, aliases),
                                line, space=n)
                pending_labels.clear()
                if cur is not None:
                    cur.data.append(item)
                else:
                    program.data.append(item)
                    in_data = True
                continue
            if directive == ".kernel":
                flush_kernel()
                if not rest:
                    raise at(line, ".kernel 缺少名称")
                cur = Kernel(rest[0], line)
                in_data = False
                in_config = False
                pending_labels.clear()
                continue
            raise at(line, "无法识别的声明: {}".format(text))

        # `.half` / `.space`（全局数据区，或 kernel 内局部静态区）
        if first == ".half":
            vals = parse_half_values(text[6:].strip(), line)
            item = DataItem(take_pending(pending_labels, None, aliases), line, half=vals)
            pending_labels.clear()
            if cur is not None:
                cur.data.append(item)
            else:
                program.data.append(item)
                in_data = True
            continue
        if first == ".space":
            n = parse_space_count(text[7:].strip(), line)
            item = DataItem(take_pending(pending_labels, None, aliases), line, space=n)
            pending_labels.clear()
            if cur is not None:
                cur.data.append(item)
            else:
                program.data.append(item)
                in_data = True
            continue
        if first == ".DATA" or first == ".data":
            flush_kernel()
            in_data = True
            in_config = False
            pending_labels.clear()
            continue
        if first == ".kernel":
            flush_kernel()
            if len(toks) < 2:
                raise at(line, ".kernel 缺少名称")
            cur = Kernel(toks[1], line)
            in_data = False
            in_config = False
            pending_labels.clear()
            continue

        # 指令：kernel 内未识别的大写标识符裸行（宏调用）→ 跳过并告警
        if cur is not None and not in_data and not is_known_mnemonic(first):
            eprintln("[assembler] 警告: 行 {}: 忽略未识别的助记符/宏调用: {}".format(line, first))
            continue

        if cur is None:
            raise at(line, "指令 {} 出现在 .kernel 之外".format(first))
        if in_data:
            raise at(line, "指令 {} 出现在 .DATA 段内".format(first))
        label_from = take_pending(pending_labels, None, aliases)
        cur.instrs.append(Instr(label_from, first, list(toks[1:]), line))

    # 收尾
    flush_kernel()
    program.aliases = aliases
    return program


def scan_label(toks, first):
    if first.endswith(":"):
        name = first.rstrip(":")
        if name:
            return name
    if len(toks) >= 2 and toks[1] == ":":
        return first
    return None


def parse_half_values(s, line):
    """切分 .half 的 token 列表，不求值；符号表就绪后才由 resolve_half_token 求值。"""
    if s.strip() == "":
        raise at(line, ".half 缺少数值")
    out = []
    for part in s.split(","):
        for tok in part.split():
            out.append(tok)
    return out


def subst_symbols(tok, symbols, line):
    """把表达式里的标识符替换为其符号值（数字/运算符原样保留），供 eval_num 求值。

    - 数字 token：连续的 [0-9A-Za-z_.]（覆盖十六进制/小数）原样保留；
    - 标识符 token：[A-Za-z_][A-Za-z0-9_]*，查符号表替换为十进制数值；
    - 其余字符（运算符/括号/空白）原样保留。
    """
    def is_numchar(c):
        return c.isascii() and (c.isalnum() or c == '.')

    def is_idchar(c):
        return c.isascii() and (c.isalnum() or c == '_')

    out = []
    i, n = 0, len(tok)
    while i < n:
        c = tok[i]
        if c.isascii() and c.isdigit():
            j = i + 1
            while j < n and is_numchar(tok[j]):
                j += 1
            out.append(tok[i:j])
            i = j
        elif c.isascii() and (c.isalpha() or c == '_'):
            j = i + 1
            while j < n and is_idchar(tok[j]):
                j += 1
            name = tok[i:j]
            if name in symbols:
                out.append(str(symbols[name]))
            else:
                raise at(line, "未知符号: {}".format(name))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def resolve_half_token(tok, symbols, line):
    """解析 .half 中的一个 token：可含符号引用与表达式（如 VT、VT+4、V+2*3）。"""
    subst = subst_symbols(tok, symbols, line)
    v = eval_num(subst, line)
    if is_float(v):
        return f64_to_f16_bits(v, line)
    return to_u16(v, line)


def parse_cfg_u32(s, line):
    v = eval(s.strip(), line)
    if not (0 <= v <= 0xFFFF):
        raise at(line, ".CONFIG 数值超出 16bit: {}".format(s))
    return v


def parse_space_count(s, line):
    v = eval(s.strip(), line)
    if v < 0 or v > 0xFFFFFFFF:
        raise at(line, ".space 数量无效: {}".format(v))
    return v


# ==================== 模块: sync_lint ====================
# SYNC 配对契约静态检查（docs/warp/sync_spec.md §5，2026-12-24 用户拍板「顺序配对」）。
# 与 Rust 版 `lint_kernel`/`sync_lint` 等价（同一算法、同一警告文本）。只告警、不报错；编译产物不受影响。
# 污染源：MOV type 0010/0011/0100（warp_id / block_x / block_y，warp 间可能不同）；
# 0001（warp_thread_id）、0101/0110（grid_x/grid_y）与立即数不污染；LDR/POP/AT* 载入值不污染（已知漏报面）。
# BRAF 条件标志受污染 → 可能发散分支；控制依赖它的块内的 SYNC 告警。

def _lint_reg(tok):
    """寄存器 token（r0-r15，大小写皆可）→ 0..15，否则 None。"""
    t = tok.strip().lower()
    if not t.startswith("r"):
        return None
    try:
        v = int(t[1:])
    except ValueError:
        return None
    return v if 0 <= v <= 15 else None


def _lint_num(tok):
    try:
        return field4(tok.strip(), 0, "num")
    except Exception:
        return None


def _t_read(t, tok):
    r = _lint_reg(tok)
    return bool((t[0] >> r) & 1) if r is not None else False


def _t_write(t, tok, v):
    r = _lint_reg(tok)
    if r is not None:
        if v:
            t[0] |= 1 << r
        else:
            t[0] &= ~(1 << r)


def _t_join(a, b):
    return [a[0] | b[0], a[1] or b[1], a[2] or b[2], a[3] or b[3]]


def _lint_transfer(t, mnemonic, ops):
    """单条指令的污染转移；t = [regs(bitmask), iflags, fflags, mask] 就地修改。"""
    m = mnemonic
    if m == "MOV":
        if len(ops) >= 3:
            ty = _lint_num(ops[2])
            ty = 0 if ty is None else ty
            if ty == 0:
                _t_write(t, ops[0], _t_read(t, ops[1]))
            elif ty in (2, 3, 4):  # warp_id / block_x / block_y：warp 间可能不同
                _t_write(t, ops[0], True)
            elif ty == 7:          # mask ← reg[0]（不写 GP 寄存器）
                t[3] = _t_read(t, ops[1])
            else:
                _t_write(t, ops[0], False)
        elif len(ops) == 2:
            if _lint_reg(ops[1]) is not None:
                _t_write(t, ops[0], _t_read(t, ops[1]))
            else:
                ty = _lint_num(ops[1])
                ty = 0 if ty is None else ty
                if ty in (2, 3, 4):
                    _t_write(t, ops[0], True)
                elif ty == 7:
                    t[3] = bool(t[0] & 1)
                else:
                    _t_write(t, ops[0], False)
    elif m == "LDI":
        if ops:
            _t_write(t, ops[0], False)
    elif m == "SEL":
        if len(ops) >= 3:
            v = _t_read(t, ops[1]) or _t_read(t, ops[2]) or t[1] or t[2]
            _t_write(t, ops[0], v)
    elif m in ("ADD", "MUL", "XOR", "XNOR", "AND", "NAND", "OR", "NOR", "SHL", "SHR"):
        if len(ops) >= 3:
            v = _t_read(t, ops[1]) or _t_read(t, ops[2])
            _t_write(t, ops[0], v)
    elif m == "NOT":
        if len(ops) >= 2:
            _t_write(t, ops[0], _t_read(t, ops[1]))
    elif m in ("SUB", "CMP"):
        if len(ops) >= 3:
            v = _t_read(t, ops[1]) or _t_read(t, ops[2])
            _t_write(t, ops[0], v)
            t[1] = v
    elif m == "HSUB":
        if len(ops) >= 3:
            v = _t_read(t, ops[1]) or _t_read(t, ops[2])
            _t_write(t, ops[0], v)
            t[2] = v
    elif m in ("HADD", "HMUL", "HRECIP", "HMAX", "HMIN", "HCVT", "HFMA"):
        if len(ops) >= 2:
            v = any(_t_read(t, o) for o in ops[1:])
            _t_write(t, ops[0], v)
    elif m in ("LDR", "POP", "ATADD", "ATSWAP", "ATCAS"):
        if ops:
            _t_write(t, ops[0], False)


def _lint_flow(mnemonic):
    if mnemonic == "BRAF":
        return "cond"
    if mnemonic in ("BRA", "BRAP"):
        return "jump"
    if mnemonic == "CALL":
        return "call"
    if mnemonic == "RET":
        return "ret"
    if mnemonic in ("HLT", "DONE"):
        return "halt"
    return "next"


def lint_kernel(kernel, aliases):
    instrs = kernel.instrs
    n = len(instrs)
    if n == 0:
        return []
    label_idx = {}
    for i, ins in enumerate(instrs):
        if ins.label is not None:
            label_idx[ins.label] = i
    alias_map = {a: main for a, main in aliases}

    def resolve(name):
        cur = name
        for _ in range(8):
            if cur in label_idx:
                return label_idx[cur]
            nxt = alias_map.get(cur)
            if nxt is None:
                return None
            cur = nxt
        return None

    target_of = [None] * n
    for i, ins in enumerate(instrs):
        flow = _lint_flow(ins.mnemonic)
        if flow in ("cond", "jump", "call") and ins.operands:
            target_of[i] = resolve(ins.operands[0].strip())

    is_leader = [False] * n
    is_leader[0] = True
    for i in range(n):
        flow = _lint_flow(instrs[i].mnemonic)
        if flow != "next" and i + 1 < n:
            is_leader[i + 1] = True
        if target_of[i] is not None:
            is_leader[target_of[i]] = True
    block_start = []
    instr_block = [0] * n
    for i in range(n):
        if is_leader[i]:
            block_start.append(i)
        instr_block[i] = len(block_start) - 1
    nb = len(block_start)
    block_end = [block_start[b + 1] if b + 1 < nb else n for b in range(nb)]

    exit_ = nb
    succ = [[] for _ in range(nb + 1)]
    for b in range(nb):
        last = block_end[b] - 1
        flow = _lint_flow(instrs[last].mnemonic)
        next_block = instr_block[block_end[b]] if block_end[b] < n else None
        tgt = target_of[last]
        target_block = instr_block[tgt] if tgt is not None else None
        s = []
        if flow == "cond":
            if target_block is not None:
                s.append(target_block)
            if next_block is not None:
                s.append(next_block)
        elif flow == "jump":
            if target_block is not None:
                s.append(target_block)
        elif flow == "call":
            if target_block is not None:
                s.append(target_block)
            if next_block is not None:
                s.append(next_block)
        elif flow == "next":
            if next_block is not None:
                s.append(next_block)
        if not s:
            s.append(exit_)
        succ[b] = sorted(set(s))

    # 能到达出口的块（无出口循环 = 已知漏报面）。
    can_exit = [False] * (nb + 1)
    can_exit[exit_] = True
    changed = True
    while changed:
        changed = False
        for b in range(nb - 1, -1, -1):
            if not can_exit[b] and any(can_exit[s] for s in succ[b]):
                can_exit[b] = True
                changed = True

    # 后支配集 → 直接后支配者 ipdom。
    all_set = set(range(nb + 1))
    pdom = [set(all_set) for _ in range(nb + 1)]
    pdom[exit_] = {exit_}
    changed = True
    while changed:
        changed = False
        for b in range(nb - 1, -1, -1):
            if not can_exit[b]:
                continue
            v = set(all_set)
            for s in succ[b]:
                v &= pdom[s]
            v.add(b)
            if v != pdom[b]:
                pdom[b] = v
                changed = True
    ipdom = [None] * (nb + 1)
    for b in range(nb):
        if not can_exit[b]:
            continue
        cands = [x for x in range(nb + 1) if x != b and x in pdom[b]]
        for y in cands:
            if all(z == y or y in pdom[z] for z in cands):
                ipdom[b] = y
                break

    # 入口可达块（不可达块不参与警告）。
    reach = [False] * (nb + 1)
    reach[0] = True
    changed2 = True
    while changed2:
        changed2 = False
        for b in range(nb):
            if reach[b]:
                for s in succ[b]:
                    if not reach[s]:
                        reach[s] = True
                        changed2 = True

    # 前向污染数据流（may：入口 CLEAN，IN = 前驱 OUT 的并集，迭代到不变点）。
    t_in = [[0, False, False, False] for _ in range(nb)]
    t_out = [[0, False, False, False] for _ in range(nb)]
    work = [b for b in range(nb) if can_exit[b] and reach[b]]
    guard = 0
    while True:
        guard += 1
        if guard > 1000:
            break
        any_change = False
        for b in work:
            inb = [0, False, False, False]
            for p in range(nb):
                if can_exit[p] and reach[p] and b in succ[p]:
                    inb = _t_join(inb, t_out[p])
            t_in[b] = inb
            t = inb[:]
            for i in range(block_start[b], block_end[b]):
                ins = instrs[i]
                _lint_transfer(t, ins.mnemonic, ins.operands)
            if t != t_out[b]:
                t_out[b] = t
                any_change = True
        if not any_change:
            break

    # 逐指令重放：记录执行到 BRAF 时的标志污染（发散分支）与 SYNC 所在块。
    divergent_branches = []  # (block, line)
    syncs = []               # (instr idx, block)
    for b in range(nb):
        t = t_in[b][:]
        for i in range(block_start[b], block_end[b]):
            ins = instrs[i]
            if ins.mnemonic == "BRAF" and (t[1] or t[2]):
                divergent_branches.append((b, ins.line))
            if ins.mnemonic == "SYNC":
                syncs.append((i, b))
            _lint_transfer(t, ins.mnemonic, ins.operands)

    # 控制依赖：发散分支 b 的后继到 ipdom[b]（不含）之间的块被 b 控制。
    cd = [[] for _ in range(nb)]
    for b, _line in divergent_branches:
        ip = ipdom[b]
        if ip is None:
            continue
        for s in succ[b]:
            r = s
            steps = 0
            while r != ip and r != exit_ and steps <= nb:
                cd[r].append(b)
                if ipdom[r] is None:
                    break
                r = ipdom[r]
                steps += 1

    br_line = {}
    for b, line in divergent_branches:
        if b not in br_line:
            br_line[b] = line

    out = []
    for idx, b in syncs:
        if not reach[b]:
            continue
        lines = sorted({br_line[bb] for bb in cd[b] if bb in br_line})
        for bl in lines:
            out.append(
                "[assembler] 警告: 行 {}: SYNC 位于可能发散的分支内（控制依赖 行 {} 的 BRAF 条件；该条件依赖 warp 间不同值 warp_id/block_x/block_y）；warp 间可能不同步到达栅栏，违反 SYNC 顺序配对契约（docs/warp/sync_spec.md §5）".format(
                    instrs[idx].line, bl))
    out.sort()
    dedup = []
    for x in out:
        if not dedup or dedup[-1] != x:
            dedup.append(x)
    return dedup


def sync_lint(program):
    """全程序 SYNC 配对契约静态检查（只告警、不报错）。返回警告文本行。"""
    out = []
    for k in program.kernels:
        out.extend(lint_kernel(k, program.aliases))
    return out


# ==================== 模块: layout ====================


class InstrAddr:
    __slots__ = ("label", "addr", "line", "kernel_idx", "seq_in_kernel")

    def __init__(self, label, addr, line, kernel_idx, seq_in_kernel):
        self.label = label
        self.addr = addr
        self.line = line
        self.kernel_idx = kernel_idx
        self.seq_in_kernel = seq_in_kernel


def insert_symbol(symbols, label, addr, line):
    if label in symbols:
        raise at(line, "重复符号: {}".format(label))
    symbols[label] = addr


def insert_data(symbols, addr, item):
    """addr 以单元素 list 传入，便于原地更新。"""
    if item.label is not None:
        if addr[0] > 0xFFFF:
            raise at(item.line, "数据区地址超过 16bit 半字地址上限 (65535)")
        insert_symbol(symbols, item.label, addr[0] & 0xFFFF, item.line)
    if item.kind == DataKind.HALF:
        words = len(item.vals)
    else:
        words = item.n
    addr[0] = addr[0] + words
    if addr[0] > 0x10000:
        raise at(item.line, "数据区超出半字地址空间 (65536)")


def layout(prog):
    symbols = {}
    # 地址 0 保留（填 0 占位，其他设备的控制映射），镜像内容从地址 1 开始
    addr = [1]

    # 1) 所有 kernel 的启动列表区依次排在地址 1 起（每个固定 6 半字）——cfg-base 恒为 1
    launch_bases = []
    for kernel in prog.kernels:
        launch_base = addr[0]
        addr[0] += 6
        if addr[0] > 0x10000:
            raise at(kernel.line, "启动列表区超出半字地址空间 (65536)")
        launch_bases.append(launch_base)

    # 2) 全局数据区
    for item in prog.data:
        insert_data(symbols, addr, item)

    instr_addrs = []
    kernel_locals = []
    kernel_bases = []

    for ki, kernel in enumerate(prog.kernels):
        # 3a) kernel 局部静态区
        local = {}
        for item in kernel.data:
            insert_data(local, addr, item)
        code_start = addr[0] & 0xFFFF
        kernel_bases.append((launch_bases[ki] & 0xFFFF, code_start))
        # 3b) kernel 指令区
        for si, instr in enumerate(kernel.instrs):
            if instr.label is not None:
                if addr[0] > 0xFFFF:
                    raise at(instr.line, "指令区地址超过 16bit 半字地址上限")
                insert_symbol(symbols, instr.label, addr[0] & 0xFFFF, instr.line)
            instr_addrs.append(InstrAddr(instr.label, addr[0] & 0xFFFF,
                                         instr.line, ki, si))
            addr[0] += 2
            if addr[0] > 0x10000:
                raise at(instr.line, "指令区超出半字地址空间")
        kernel_locals.append(local)

    # 4) 解析别名：裸标签（无宿主项）指向别名主标签，同地址。
    #    主标签在全局表 → 别名也进全局表；主标签在某 kernel 局部表 → 别名进同一局部表。
    for alias, target in prog.aliases:
        if target in symbols:
            insert_symbol(symbols, alias, symbols[target], 0)
            continue
        hit = False
        for local in kernel_locals:
            if target in local:
                insert_symbol(local, alias, local[target], 0)
                hit = True
                break
        if not hit:
            raise at(0, "别名 {} 指向未定义符号: {}".format(alias, target))

    return symbols, kernel_locals, instr_addrs, kernel_bases


# ==================== 模块: encode ====================

KNOWN_MNEMONICS = [
    "NOP", "MOV", "LDI", "SEL", "ADD", "SUB", "CMP", "MUL", "XOR", "XNOR", "AND", "NAND",
    "OR", "NOR", "NOT", "SHL", "SHR", "HADD", "HSUB", "HMUL", "HRECIP", "HFMA", "HMAX",
    "HMIN", "HCVT", "BRA", "BRAF", "BRAP", "REA", "CALL", "RET", "STR", "LDR", "PUSH",
    "POP", "ATADD", "ATSWAP", "ATCAS", "SYNC", "HLT", "HLTF", "DONE", "DONEF",
]


def is_known_mnemonic(m):
    return m.upper() in KNOWN_MNEMONICS


def build(op, f1, f2, f3, f4, f5):
    return (op << 20) | (f1 << 16) | (f2 << 12) | (f3 << 8) | (f4 << 4) | f5


def build_branch(op, addr, f5):
    return (op << 20) | ((addr & 0xFFFF) << 4) | f5


def parse_reg(tok, line):
    t = tok.strip().lower()
    if not t.startswith("r"):
        raise at(line, "需要寄存器 r0-r15，得到: {}".format(tok))
    n = t[1:]
    if not n.isdigit():
        raise at(line, "非法寄存器: {}".format(tok))
    v = int(n)
    if v > 15:
        raise at(line, "寄存器超出 r15: {}".format(tok))
    return v


def is_reg(tok):
    t = tok.strip().lower()
    if not t.startswith("r"):
        return False
    n = t[1:]
    if not n.isdigit():
        return False
    return int(n) <= 15


def field4(tok, line, what):
    v = resolve_value(tok, {}, line)
    if v > 0xF:
        raise at(line, "{} 超出 4bit 范围: {}".format(what, tok))
    return v


def resolve_value(tok, symbols, line):
    t = tok.strip()
    if t in symbols:
        return symbols[t]
    v = eval(t, line)
    if v < 0:
        raise at(line, "操作数不能为负: {}".format(tok))
    return v


def resolve_imm16(tok, symbols, line):
    """16bit 立即数：符号、整数表达式，或小数（自动转 FP16 位模式）。"""
    t = tok.strip()
    if t in symbols:
        return symbols[t]
    v = eval_num(t, line)
    if is_float(v):
        return f64_to_f16_bits(v, line)
    if v < 0:
        raise at(line, "立即数不能为负: {}".format(tok))
    if v > 0xFFFF:
        raise at(line, "LDI 立即数超出 16bit: {}".format(tok))
    return v


def branch_addr(tok, symbols, line):
    t = tok.strip()
    if t in symbols:
        return symbols[t]
    v = eval(t, line)
    if not (0 <= v <= 0xFFFF):
        raise at(line, "分支地址超出 16bit: {}".format(tok))
    return v


def require(op, n, msg, line):
    if len(op) < n:
        raise at(line, msg)
    if len(op) > n:
        raise at(line, "{}（操作数过多）".format(msg))


def int_alu(op, func, line):
    require(op, 3, "整数运算需要 3 个操作数: 目的 a b", line)
    f1 = parse_reg(op[0], line)
    f2 = parse_reg(op[1], line)
    f3 = parse_reg(op[2], line)
    return build(0x4, f1, f2, f3, 0, func)


def int_alu_sh(op, func, line):
    require(op, 3, "移位需要 3 个操作数: 目的 源 移位量寄存器", line)
    f1 = parse_reg(op[0], line)
    f2 = parse_reg(op[1], line)
    f3 = parse_reg(op[2], line)
    return build(0x4, f1, f2, f3, 0, func)


def fp_alu(op, func, n, line):
    require(op, n, "浮点运算操作数数量错误", line)
    f1 = parse_reg(op[0], line)
    f2 = parse_reg(op[1], line)
    f3 = parse_reg(op[2], line)
    return build(0x5, f1, f2, f3, 0, func)


def fp_cmp(op, func, line):
    return fp_alu(op, func, 3, line)


def fp_hfma(op, line):
    require(op, 4, "HFMA 需要 4 个操作数: 目的 a b c", line)
    f1 = parse_reg(op[0], line)
    f2 = parse_reg(op[1], line)
    f3 = parse_reg(op[2], line)
    f4 = parse_reg(op[3], line)
    return build(0x5, f1, f2, f3, f4, 0x4)


def fp_cvt(op, line):
    if len(op) > 3:
        raise AsmError("HCVT 最多 3 个操作数: 目的 源 [func]", line=line)
    if len(op) < 2:
        raise AsmError("HCVT 需要 2 或 3 个操作数: 目的 源 [func]", line=line)
    f1 = parse_reg(op[0], line)
    f2 = parse_reg(op[1], line)
    func = 0x7
    if len(op) == 3:
        func = field4(op[2], line, "func")
        if func not in (0x7, 0x8):
            raise AsmError(f"HCVT func 仅支持 0x7(i2f)/0x8(f2i): {func}", line=line)
    return build(0x5, f1, f2, 0, 0, func)


def mem_str(op, line, symbols):
    require(op, 3, "STR 需要 3 个操作数: 数据 基址 偏移", line)
    f2 = parse_reg(op[0], line)
    f3 = parse_reg(op[1], line)
    f4 = mem_off(op[2], symbols, line)
    return build(0xA, 0, f2, f3, f4, 0x0)


def mem_ldr(op, line, symbols):
    require(op, 3, "LDR 需要 3 个操作数: 目的 基址 偏移", line)
    f1 = parse_reg(op[0], line)
    warn_r15_dest(f1, "LDR", line)
    f3 = parse_reg(op[1], line)
    f4 = mem_off(op[2], symbols, line)
    return build(0xA, f1, 0, f3, f4, 0x1)


def mem_push(op, line):
    require(op, 1, "PUSH 需要 1 个操作数: 待压值", line)
    f2 = parse_reg(op[0], line)
    return build(0xA, 0, f2, 0, 0, 0x2)


def mem_pop(op, line):
    require(op, 1, "POP 需要 1 个操作数: 目的", line)
    f1 = parse_reg(op[0], line)
    warn_r15_dest(f1, "POP", line)
    return build(0xA, f1, 0, 0, 0, 0x3)


def mem_at(op, func, line, symbols):
    require(op, 4, "原子操作需要 4 个操作数: 目的 值 基址 偏移", line)
    f1 = parse_reg(op[0], line)
    warn_r15_dest(f1, "原子操作", line)
    f2 = parse_reg(op[1], line)
    f3 = parse_reg(op[2], line)
    f4 = mem_off(op[3], symbols, line)
    return build(0xA, f1, f2, f3, f4, func)


def mem_atcas(op, line, symbols):
    require(op, 4, "ATCAS 需要 4 个操作数: 目的 比较值 基址 新值", line)
    f1 = parse_reg(op[0], line)
    warn_r15_dest(f1, "ATCAS", line)
    f2 = parse_reg(op[1], line)
    f3 = parse_reg(op[2], line)
    f4 = mem_off(op[3], symbols, line)
    return build(0xA, f1, f2, f3, f4, 0x6)


def warn_r15_dest(f1, mnemonic, line):
    if f1 == 15:
        eprintln("[assembler] 警告: 行 {}: {} 的目的寄存器是 r15（栈基址），"
                 "读内存结果会覆盖栈指针，PUSH/POP 将访问错误地址".format(line, mnemonic))


def mem_off(tok, symbols, line):
    # 偏移量只能是寄存器 r0-r15（核把 field4 当寄存器索引读）；
    # 裸整数会被编码成寄存器索引，悄悄读错寄存器，故直接报错。
    try:
        return parse_reg(tok, line)
    except AsmError:
        raise at(line, "访存偏移必须为寄存器 r0-r15（偏移由寄存器提供）: {}".format(tok))


def encode_instr(instr, symbols):
    m = instr.mnemonic
    op = instr.operands
    line = instr.line

    if m == "NOP":
        return build(0x0, 0, 0, 0, 0, 0)
    if m == "MOV":
        if len(op) == 3:
            return build(0x1, parse_reg(op[0], line), parse_reg(op[1], line), 0, 0,
                         field4(op[2], line, "type"))
        if len(op) == 2:
            if is_reg(op[1]):
                return build(0x1, parse_reg(op[0], line), parse_reg(op[1], line), 0, 0, 0)
            return build(0x1, parse_reg(op[0], line), 0, 0, 0,
                         field4(op[1], line, "type"))
        raise at(line, "MOV 需要 2 或 3 个操作数: 目的 [源] type")
    if m == "LDI":
        require(op, 2, "LDI 需要 2 个操作数: 目的 立即数", line)
        imm = resolve_imm16(op[1], symbols, line)
        return build(0x2, parse_reg(op[0], line),
                     (imm >> 12) & 0xF, (imm >> 8) & 0xF, (imm >> 4) & 0xF, imm & 0xF)
    if m == "SEL":
        require(op, 4, "SEL 需要 4 个操作数: 目的 a b cond", line)
        return build(0x3, parse_reg(op[0], line), parse_reg(op[1], line),
                     parse_reg(op[2], line), 0, field4(op[3], line, "cond"))
    int_map = {"ADD": 0x0, "SUB": 0x1, "CMP": 0x1, "MUL": 0x2, "XOR": 0x4,
               "XNOR": 0x5, "AND": 0x6, "NAND": 0x7, "OR": 0x8, "NOR": 0x9,
               "NOT": 0xA}
    if m in int_map:
        return int_alu(op, int_map[m], line)
    if m == "SHL":
        return int_alu_sh(op, 0xB, line)
    if m == "SHR":
        return int_alu_sh(op, 0xC, line)
    fp_map = {"HADD": 0x0, "HMUL": 0x2, "HRECIP": 0x3, "HMAX": 0x5, "HMIN": 0x6}
    if m in fp_map:
        return fp_alu(op, fp_map[m], 3, line)
    if m in ("HSUB", "CMP"):
        return fp_cmp(op, 0x1, line)
    if m == "HFMA":
        return fp_hfma(op, line)
    if m == "HCVT":
        return fp_cvt(op, line)
    if m == "BRA":
        require(op, 2, "BRA 需要 2 个操作数: 目标 f5属性", line)
        return build_branch(0x6, branch_addr(op[0], symbols, line),
                            field4(op[1], line, "f5属性"))
    if m == "BRAF":
        require(op, 2, "BRAF 需要 2 个操作数: 目标 cond", line)
        return build_branch(0x7, branch_addr(op[0], symbols, line),
                            field4(op[1], line, "cond"))
    if m == "BRAP":
        require(op, 1, "BRAP 需要 1 个操作数: 目标", line)
        return build_branch(0x8, branch_addr(op[0], symbols, line), 0x0)
    if m == "REA":
        require(op, 1, "REA 需要 1 个操作数: 目标", line)
        return build_branch(0x8, branch_addr(op[0], symbols, line), 0x1)
    if m == "CALL":
        require(op, 1, "CALL 需要 1 个操作数: 目标", line)
        return build_branch(0x9, branch_addr(op[0], symbols, line), 0x0)
    if m == "RET":
        return build(0x9, 0, 0, 0, 0, 0x1)
    if m == "STR":
        return mem_str(op, line, symbols)
    if m == "LDR":
        return mem_ldr(op, line, symbols)
    if m == "PUSH":
        return mem_push(op, line)
    if m == "POP":
        return mem_pop(op, line)
    if m == "ATADD":
        return mem_at(op, 0x4, line, symbols)
    if m == "ATSWAP":
        return mem_at(op, 0x5, line, symbols)
    if m == "ATCAS":
        return mem_atcas(op, line, symbols)
    if m == "SYNC":
        return build(0xB, 0, 0, 0, 0, 0)
    if m == "HLT":
        return build(0xC, 0, 0, 0, 0, 0)
    if m == "HLTF":
        require(op, 1, "HLTF 需要 1 个操作数: cond", line)
        return build(0xD, 0, 0, 0, 0, field4(op[0], line, "cond"))
    if m == "DONE":
        return build(0xE, 0, 0, 0, 0, 0)
    if m == "DONEF":
        require(op, 1, "DONEF 需要 1 个操作数: cond", line)
        return build(0xF, 0, 0, 0, 0, field4(op[0], line, "cond"))
    raise at(line, "未知助记符: {}".format(m))


# ==================== 模块: output ====================


def instr_words(instr):
    hi = (instr >> 8) & 0xFFFF
    lo = (instr & 0xFF) << 8
    return hi, lo


def build_image(data_words, instrs):
    words = list(data_words)
    for instr in instrs:
        hi, lo = instr_words(instr)
        words.append(hi)
        words.append(lo)
    return words


def render(words):
    out = []
    for i in range(0, len(words), 8):
        chunk = words[i:i + 8]
        addr = i  # 半字寻址：每行 8 个半字 = 8 个地址
        s = "{:04X}:".format(addr)
        for w in chunk:
            s += " {:04X}".format(w)
        out.append(s + "\n")
    return "".join(out)


# ==================== 模块: report ====================


class LaunchList:
    __slots__ = ("name", "code_start", "next", "grid_x", "grid_y",
                 "block_x", "block_y", "has_config")

    def __init__(self, name, code_start, next_, grid_x, grid_y, block_x, block_y, has_config):
        self.name = name
        self.code_start = code_start
        self.next = next_
        self.grid_x = grid_x
        self.grid_y = grid_y
        self.block_x = block_x
        self.block_y = block_y
        self.has_config = has_config


class Region:
    __slots__ = ("name", "start", "end")

    def __init__(self, name, start, end):
        self.name = name
        self.start = start
        self.end = end

    def size(self):
        return self.end - self.start if self.end >= self.start else 0


def display_width(s):
    total = 0
    for ch in s:
        u = ord(ch)
        if (0x0300 <= u <= 0x036F) or (0x200B <= u <= 0x200F) or (0xFE00 <= u <= 0xFE0F) or u == 0:
            total += 0
        elif is_wide(u):
            total += 2
        else:
            total += 1
    return total


def is_wide(u):
    return (
        0x1100 <= u <= 0x115F
        or 0x2E80 <= u <= 0x303E
        or 0x3041 <= u <= 0x33FF
        or 0x3400 <= u <= 0x4DBF
        or 0x4E00 <= u <= 0x9FFF
        or 0xA000 <= u <= 0xA4CF
        or 0xAC00 <= u <= 0xD7A3
        or 0xF900 <= u <= 0xFAFF
        or 0xFE10 <= u <= 0xFE19
        or 0xFE30 <= u <= 0xFE6F
        or 0xFF00 <= u <= 0xFF60
        or 0xFFE0 <= u <= 0xFFE6
        or 0x1F300 <= u <= 0x1F64F
        or 0x1F900 <= u <= 0x1F9FF
        or 0x20000 <= u <= 0x2FFFD
        or 0x30000 <= u <= 0x3FFFD
    )


def render_ascii_table(header, rows, align):
    cols = len(header)
    widths = []
    for c in range(cols):
        w = display_width(header[c])
        for r in rows:
            if len(r) != cols:
                raise AssertionError("表格列数与表头不一致")
            w = max(w, display_width(r[c]))
        widths.append(w)

    def draw_border(s):
        s.append("+")
        for w in widths:
            s.append("-" * (w + 2))
            s.append("+")
        s.append("\n")

    def draw_row(s, cells):
        s.append("|")
        for c, cell in enumerate(cells):
            pad = max(0, widths[c] - display_width(cell))
            if align[c] == "L":
                s.append(" {} {}|".format(cell, " " * pad))
            else:
                s.append(" {} {}|".format(" " * pad, cell))
        s.append("\n")

    s = []
    draw_border(s)
    draw_row(s, list(header))
    draw_border(s)
    for r in rows:
        draw_row(s, r)
    draw_border(s)
    return "".join(s)


# ------------------------- ① 内存结构 -------------------------


def render_memory(regions, total):
    s = "=== 内存结构 ===\n"
    header = ["区域", "起始", "结束", "大小(半字)"]
    rows = []
    for r in regions:
        if r.size() == 0:
            rows.append([r.name, "—", "—", "0"])
        else:
            rows.append([r.name, "{:04X}".format(r.start), "{:04X}".format(r.end),
                         str(r.size())])
    all_rows = list(rows)
    all_rows.append(["总计", "", "", str(total)])
    s += render_ascii_table(header, all_rows, ["L", "R", "R", "R"])
    return s


def render_launch_lists(lists):
    s = "=== 启动列表区 ===\n"
    if not lists:
        s += "(无 kernel 启动列表)\n"
        return s
    header = ["kernel", "code_start", "next", "grid_x", "grid_y", "block_x", "block_y", "CONFIG"]
    rows = []
    for l in lists:
        rows.append([
            l.name,
            "{:04X}".format(l.code_start),
            "{:04X}".format(l.next),
            "{:04X}".format(l.grid_x),
            "{:04X}".format(l.grid_y),
            "{:04X}".format(l.block_x),
            "{:04X}".format(l.block_y),
            "有" if l.has_config else "无",
        ])
    s += render_ascii_table(header, rows, ["L", "R", "R", "R", "R", "R", "R", "L"])
    return s


# ------------------------- ② 宏列表 -------------------------


def render_macros(table, expansion):
    s = "=== 宏列表 ===\n"
    if not table.macros and not expansion.calls:
        s += "(无宏定义/调用)\n"
        return s

    if table.macros:
        s += "--- 宏定义 ---\n"
        header = ["宏", "参数", "定义位置"]
        rows = []
        for m in table.macros:
            params = ", ".join(m.params) if m.params else ""
            rows.append([".macro {}".format(m.name), params,
                         "{}:{}".format(m.file, m.line)])
        s += render_ascii_table(header, rows, ["L", "L", "L"])

    if expansion.calls:
        s += "--- 宏调用展开点 ---\n"
        header = ["宏", "调用位置", "展开自", "行流段"]
        rows = []
        for c in expansion.calls:
            rows.append([c.name,
                         "{}:{}".format(c.call_file, c.call_line),
                         "{}:{}".format(c.def_file, c.def_line),
                         "{}..{}".format(c.start, c.end)])
        s += render_ascii_table(header, rows, ["L", "L", "L", "R"])
    return s


# ------------------------- ③ 标签列表 -------------------------


def render_labels(symbols):
    rows = sorted(symbols.items(), key=lambda kv: (kv[1], kv[0]))
    s = "=== 标签列表 ===\n"
    if not rows:
        s += "(无标签)\n"
        return s
    header = ["标签", "地址"]
    data = [[n, "{:04X}".format(a)] for n, a in rows]
    s += render_ascii_table(header, data, ["L", "R"])
    return s


def render_report(regions, table, expansion, symbols, total, launch_lists):
    s = render_memory(regions, total)
    s += "\n"
    s += render_launch_lists(launch_lists)
    s += "\n"
    s += render_macros(table, expansion)
    s += "\n"
    s += render_labels(symbols)
    return s


# ==================== 模块: compile ====================


class Artifact:
    __slots__ = ("words", "symbols", "regions", "table", "expansion", "launch_lists")

    def __init__(self, words, symbols, regions, table, expansion, launch_lists):
        self.words = words
        self.symbols = symbols
        self.regions = regions
        self.table = table
        self.expansion = expansion
        self.launch_lists = launch_lists


def kernel_index(program, name):
    for i, kk in enumerate(program.kernels):
        if kk.name == name:
            return i
    raise at(0, ".CONFIG next_kernel 引用了不存在的 kernel: {}".format(name))


def compile_source(source, base_dir):
    lines = preprocess(source, base_dir)
    table, program_lines = collect(lines)
    expansion = expand(table, program_lines)
    expanded = expansion.lines
    program = parse(expanded)
    for w in sync_lint(program):
        eprintln(w)
    symbols, kernel_locals, _instr_addrs, kernel_bases = layout(program)

    # 地址 0 保留（填 0 占位，其他设备的控制映射），镜像内容从地址 1 开始
    words = [0]
    regions = [Region("保留区（地址 0，其他设备控制映射）", 0, 1)]
    launch_lists = []

    # 校验带 .CONFIG 的 kernel
    for kernel in program.kernels:
        cfg = kernel.config
        if cfg is None:
            continue
        if cfg.grid_x == 0 or cfg.grid_y == 0:
            raise at(cfg.line, ".kernel {} 的 .CONFIG 缺少 grid_x/grid_y（或为 0）".format(kernel.name))
        if cfg.warp_thread_x == 0 or cfg.warp_thread_y == 0:
            raise at(cfg.line, ".kernel {} 的 .CONFIG 缺少 warp_thread_x/warp_thread_y（或为 0）".format(kernel.name))
        if cfg.grid_x // cfg.warp_thread_x == 0 or cfg.grid_y // cfg.warp_thread_y == 0:
            raise at(cfg.line, ".kernel {} 的 grid（{}x{}）小于 warp_thread（{}x{}），放不下至少一个 block".format(
                kernel.name, cfg.grid_x, cfg.grid_y, cfg.warp_thread_x, cfg.warp_thread_y))
        if (cfg.grid_x % cfg.warp_thread_x != 0) or (cfg.grid_y % cfg.warp_thread_y != 0):
            eprintln("[assembler] 警告: 行 {}: kernel {} 的 grid 不能被 warp_thread 整除，"
                     "block 数按整数除法截断".format(cfg.line, kernel.name))
        if cfg.next_kernel is not None:
            kernel_index(program, cfg.next_kernel)

    # 启动列表区：所有 kernel 的 6 半字依次排在地址 1 起（cfg-base 恒为 1）
    for ki, kernel in enumerate(program.kernels):
        _launch_base, code_start = kernel_bases[ki]
        start = len(words)
        cfg = kernel.config
        if cfg is None or cfg.next_kernel is None:
            next_ = 0
        else:
            idx = kernel_index(program, cfg.next_kernel)
            next_ = kernel_bases[idx][0]
        if cfg is not None:
            grid_x = cfg.grid_x & 0xFFFF
            grid_y = cfg.grid_y & 0xFFFF
            block_x = cfg.block_x() & 0xFFFF
            block_y = cfg.block_y() & 0xFFFF
        else:
            grid_x = grid_y = block_x = block_y = 0
        words.append(code_start)
        words.append(next_)
        words.append(grid_x)
        words.append(grid_y)
        words.append(block_x)
        words.append(block_y)
        launch_lists.append(LaunchList(kernel.name, code_start, next_, grid_x, grid_y,
                                       block_x, block_y, cfg is not None))
        regions.append(Region("kernel{} 启动列表区:{}".format(ki, kernel.name),
                              start, len(words)))

    # 全局数据区
    start = len(words)
    for item in program.data:
        push_data(words, item, symbols)
    regions.append(Region("全局数据区 (.DATA)", start, len(words)))

    # 逐 kernel：局部静态区 → 指令区
    for ki, kernel in enumerate(program.kernels):
        # kernel 局部静态区（符号表 = 全局 + 本 kernel 局部，与指令编码一致）
        syms = dict(symbols)
        local = kernel_locals[ki] if ki < len(kernel_locals) else {}
        syms.update(local)
        start = len(words)
        for item in kernel.data:
            push_data(words, item, syms)
        regions.append(Region("kernel{} 局部静态区:{}".format(ki, kernel.name),
                              start, len(words)))

        # kernel 指令区：同一合并符号表
        start = len(words)
        for inst in kernel.instrs:
            hi, lo = instr_words(encode_instr(inst, syms))
            words.append(hi)
            words.append(lo)
        regions.append(Region("kernel{} 指令区:{}".format(ki, kernel.name),
                              start, len(words)))

    all_symbols = dict(symbols)
    for local in kernel_locals:
        for k, v in local.items():
            if k not in all_symbols:
                all_symbols[k] = v

    return Artifact(words, all_symbols, regions, table, expansion, launch_lists)


def push_data(words, item, symbols):
    if item.kind == DataKind.HALF:
        for tok in item.vals:
            words.append(resolve_half_token(tok, symbols, item.line))
    else:
        n = item.n
        for _ in range(n):
            words.append(0)


def to_u16(v, line):
    if not (-0x8000 <= v <= 0xFFFF):
        raise at(line, "值超出 16bit: {}".format(v))
    return v & 0xFFFF


def assemble(source, base_dir):
    return compile_source(source, base_dir).words


# ==================== 入口: main ====================


def _utf8_stdio():
    """在 Windows 上强制 stdout/stderr 用 UTF-8，避免中文报告乱码。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def main():
    _utf8_stdio()
    argv = sys.argv
    if len(argv) != 3:
        eprintln("用法: {} <输入.asm> <输出.hex>".format(argv[0] if argv else "assembler"))
        eprintln("例如: assembler asm.asm out.hex")
        return 2
    in_path = argv[1]
    out_path = argv[2]

    try:
        with open(in_path, "r", encoding="utf-8") as f:
            source = f.read()
    except OSError as e:
        eprintln("无法读取输入文件 {}: {}".format(in_path, e))
        return 1

    base_dir = os.path.dirname(in_path)

    try:
        artifact = compile_source(source, base_dir)
    except AsmError as e:
        eprintln("汇编失败: {}".format(e))
        return 1

    try:
        text = render(artifact.words)
    except AsmError as e:
        eprintln("输出渲染失败: {}".format(e))
        return 1

    try:
        with open(out_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    except OSError as e:
        eprintln("无法写入输出文件 {}: {}".format(out_path, e))
        return 1

    rep = render_report(artifact.regions, artifact.table, artifact.expansion,
                        artifact.symbols, len(artifact.words), artifact.launch_lists)
    # 用原始 UTF-8 字节写 stdout，避免 Windows 把 \n 转成 \r\n（与 Rust 版逐字节对齐）
    sys.stdout.buffer.write(rep.encode("utf-8"))
    sys.stdout.flush()
    eprintln("汇编完成: {} 个 16bit 字, 输出 {}".format(len(artifact.words), out_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
