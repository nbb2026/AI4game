"""Check a BetterGI JSON combat strategy and simulate its rotation, without the game.

Ported from BetterGI by babalae and contributors (GPL-3.0):
https://github.com/babalae/better-genshin-impact

The checks mirror BetterGI 0.67.0:
  * JsonCombatStrategyParser.Parse / ValidateActions   (info + actions present, action names valid)
  * ConditionEvaluator.Tokenize + recursive-descent parser (every expression parses, since()/count()
    name only declared actions, only known functions)
  * CombatScriptParser.ParseLineCommands + Method aliases  (every command in "action" is known)
The simulation replays AutoFightJsonTask's main loop: each round, take actions in index order and run
the first whose condition is true; since() is measured from the end of an action. Durations are
estimates, so the timeline shows the order and rough timing, not frame-exact behaviour.

usage: python3 check_strategy.py 钟离八重雷神桑多涅.json [seconds]
"""
import json
import math
import re
import sys

FUNCS = {"last-exec", "q-ready", "e-ready", "e-cd", "low-hp", "battle-time", "in-party", "onfield", "t",
         "since", "count", "min", "max", "last-check"}
METHODS = {"skill", "e", "burst", "q", "attack", "普攻", "普通攻击", "charge", "重击", "wait", "after", "等待",
           "ready", "完成", "check", "检测", "walk", "行走", "w", "a", "s", "d", "aim", "r", "瞄准", "dash", "冲刺",
           "jump", "j", "跳跃", "mousedown", "mouseup", "click", "moveby", "keydown", "keyup", "keypress",
           "scroll", "verticalscroll", "round"}


# ---------------------------------------------------------------- tokenizer (ConditionEvaluator.Tokenize)
def tokenize(expr, known):
    toks, i = [], 0
    ops = {"(": "LP", ")": "RP", ",": "COMMA", "!": "NOT", "+": "+", "-": "-", "*": "*", "/": "/",
           ">": ">", "<": "<", "=": "="}
    while i < len(expr):
        c = expr[i]
        if c.isspace():
            i += 1; continue
        if expr[i:i + 2] in ("&&", "||"):
            toks.append((expr[i:i + 2], expr[i:i + 2])); i += 2; continue
        if c in ops:
            toks.append((ops[c], c)); i += 1; continue
        if c.isdigit() or (c == "." and i + 1 < len(expr) and expr[i + 1].isdigit()):
            j = i
            while j < len(expr) and (expr[j].isdigit() or expr[j] == "."):
                j += 1
            toks.append(("NUM", expr[i:j])); i = j; continue
        if c.isalpha():
            j = i
            while j < len(expr) and expr[j].isalnum():
                j += 1
            if j < len(expr) and expr[j] == "-":      # hyphen merge, longest known identifier wins
                end = j + 1
                while end < len(expr) and (expr[end].isalnum() or expr[end] == "-"):
                    end += 1
                while end > j and expr[i:end] not in known:
                    end -= 1
                if end > j:
                    j = end
            w = expr[i:j]
            toks.append(("BOOL" if w in ("true", "false") else "ID", w)); i = j; continue
        raise ValueError(f"无法识别的字符 {c!r}")
    toks.append(("END", ""))
    return toks


# ---------------------------------------------------------------- parser -> nested tuples
class P:
    def __init__(self, toks): self.t, self.p = toks, 0
    def peek(self): return self.t[self.p][0]
    def take(self): tok = self.t[self.p]; self.p += 1; return tok

    def or_(self):
        n = self.and_()
        while self.peek() == "||": self.take(); n = ("||", n, self.and_())
        return n
    def and_(self):
        n = self.cmp()
        while self.peek() == "&&": self.take(); n = ("&&", n, self.cmp())
        return n
    def cmp(self):
        n = self.add()
        while self.peek() in (">", "<", "="): op = self.take()[0]; n = (op, n, self.add())
        return n
    def add(self):
        n = self.mul()
        while self.peek() in ("+", "-"): op = self.take()[0]; n = (op, n, self.mul())
        return n
    def mul(self):
        n = self.unary()
        while self.peek() in ("*", "/"): op = self.take()[0]; n = (op, n, self.unary())
        return n
    def unary(self):
        if self.peek() in ("NOT", "-"):
            op = self.take()[0]; return ("neg" if op == "-" else "not", self.unary())
        return self.prim()
    def prim(self):
        k, v = self.take()
        if k == "LP":
            n = self.or_()
            if self.take()[0] != "RP": raise ValueError("缺少右括号")
            return n
        if k == "ID":
            if self.peek() == "LP":
                self.take(); args = []
                if self.peek() != "RP":
                    args.append(self.or_())
                    while self.peek() == "COMMA": self.take(); args.append(self.or_())
                if self.take()[0] != "RP": raise ValueError(f"函数 {v} 缺少右括号")
                return ("call", v, args)
            return ("call", v, [])
        if k == "NUM": return ("num", float(v))
        if k == "BOOL": return ("bool", v == "true")
        raise ValueError(f"意外的 token {v!r}")


def parse_expr(expr, known):
    if not expr.strip():
        return ("bool", True)
    p = P(tokenize(expr, known))
    n = p.or_()
    if p.peek() != "END":
        raise ValueError(f"多余的内容：{p.t[p.p][1]!r}")
    return n


def check_calls(node, names, where):
    if node[0] == "call":
        name, args = node[1], node[2]
        if args or name in FUNCS:
            if name.lower() not in FUNCS:
                raise ValueError(f"{where}: 未知条件函数 {name}")
            if name in ("since", "count", "last-exec"):
                tgt = args[0] if name != "last-exec" else (args[2] if len(args) >= 3 else None)
                if tgt is not None and tgt[0] == "call" and not tgt[2] and tgt[1] not in names:
                    raise ValueError(f"{where}: {name}() 引用了未声明的动作名 {tgt[1]}")
        for a in args:
            if not (a[0] == "call" and not a[2]):
                check_calls(a, names, where)
    else:
        for x in node[1:]:
            if isinstance(x, tuple): check_calls(x, names, where)


def split_commands(action):
    out = []
    for part in action.replace("，", ",").replace("（", "(").replace("）", ")").split("|"):
        for cmd in re.findall(r"[^,(]+(?:\([^)]*\))?", part):
            cmd = cmd.strip()
            if cmd: out.append(cmd)
    return out


# ---------------------------------------------------------------- checks
def check(path):
    d = json.load(open(path, encoding="utf-8"))
    lower = {k.lower(): v for k, v in d.items()}
    assert lower.get("info") is not None, "缺少 Info 节点"
    actions = lower.get("actions") or []
    assert actions, "未定义任何动作"
    names = {a["name"] for a in actions if a.get("name")}
    known = FUNCS | names
    for a in actions:
        n = a.get("name", "")
        if n:
            toks = tokenize(n, known)
            if n in FUNCS or n in ("true", "false") or len(toks) != 2 or toks[0] != ("ID", n):
                raise ValueError(f"动作名称无法作为条件标识符解析：{n}")
        a["_ast"] = parse_expr(a.get("condition", {}).get("expression", ""), known)
        check_calls(a["_ast"], names, n)
        for cmd in split_commands(a["action"]):
            m = cmd.split("(")[0].strip().lower()
            if m not in METHODS:
                raise ValueError(f"{n}: 未知指令 {cmd}")
    print(f"OK  {d['info']['name']}: {len(actions)} actions, every name / condition / command is valid")
    return sorted(actions, key=lambda a: a["index"])


# ---------------------------------------------------------------- simulation
def evaluate(node, since):
    k = node[0]
    if k == "num": return node[1]
    if k == "bool": return node[1]
    if k == "not": return not evaluate(node[1], since)
    if k == "neg": return -evaluate(node[1], since)
    if k == "call":
        if node[1] == "since": return since(node[2][0][1])
        raise NotImplementedError(node[1])
    a, b = evaluate(node[1], since), evaluate(node[2], since)
    return {"&&": lambda: a and b, "||": lambda: a or b, ">": lambda: a > b, "<": lambda: a < b,
            "=": lambda: a == b, "+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b,
            "/": lambda: a / b}[k]()


# seconds per action as measured in a real Domain run on 2026-11-30 (log timestamps, switch included);
# Sandrone's charge(8) reached Overdrive (red-hot) and ended after ~4.3s every time
EST = {"钟离护盾": 2.2, "八重三樱": 2.2, "雷电战技": 1.1, "桑多涅刷新": 0.5, "桑多涅重击": 4.3, "桑多涅续击": 1.0, "等待护盾": 0.1}


def simulate(actions, seconds):
    t, last, on_field = 0.0, {}, None
    since = lambda name: t - last[name] if name in last else math.inf
    print(f"\n  t(s)  action        on field   since shield")
    while t < seconds:
        for a in actions:
            if evaluate(a["_ast"], since):
                if a["character"] and a["character"] != on_field:
                    t += 0.25; on_field = a["character"]
                t += EST.get(a["name"], 1.0)
                last[a["name"]] = t
                sh = since("钟离护盾")
                if a["name"] == "等待护盾" and last.get("_idle_printed") == last.get("钟离护盾"):
                    break
                last["_idle_printed"] = last.get("钟离护盾")
                print(f"{t:6.1f}  {a['name']:<8}  {a['character']:<6}  {sh:6.1f}")
                break


if __name__ == "__main__":
    acts = check(sys.argv[1])
    simulate(acts, float(sys.argv[2]) if len(sys.argv) > 2 else 45)
