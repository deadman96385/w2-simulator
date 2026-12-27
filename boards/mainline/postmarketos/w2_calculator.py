"""Session-local decimal calculator, conversions and exact bill allocation."""
from collections import deque
from decimal import Decimal, ROUND_HALF_UP, localcontext
import operator

from w2_art import BLUE, CARD, GOLD, INK, MINT, ORANGE, PINK, SOFT, TEXT, face


# source, target, numerator, denominator, target offset
UNITS = (
    ('km', 'mi', '1', '1.609344', '0'),
    ('°C', '°F', '9', '5', '32'),
    ('kg', 'lb', '1', '0.45359237', '0'),
    ('cm', 'in', '1', '2.54', '0'),
    ('m', 'ft', '1', '0.3048', '0'),
    ('L', 'US gal', '1', '3.785411784', '0'),
    ('km/h', 'mph', '1', '1.609344', '0'),
    ('min', 's', '60', '1', '0'),
)
OPS = {'+': operator.add, '−': operator.sub, '×': operator.mul, '÷': operator.truediv}


def display(value):
    if not value:
        return '0'
    with localcontext() as ctx:
        ctx.prec = 12
        ctx.Emax, ctx.Emin = 99, -99
        value = value.normalize()
        if not value.is_normal():
            raise ArithmeticError('Out of range')
        plain = format(value, 'f')
        return plain if len(plain) <= 14 else str(value)


def split_bill(amount, people, tip):
    """Round the base and gratuity half up, then distribute spare cents."""
    if not 0 <= amount < 100000000 or not 2 <= people <= 99 or not 0 <= tip <= 100:
        raise ValueError('Bill out of range')
    base = int((amount * 100).to_integral_value(rounding=ROUND_HALF_UP))
    total = base + (base * tip + 50) // 100
    each, extra = divmod(total, people)
    return total, each, extra


def money(cents):
    return f'{cents//100}.{cents%100:02}'


class Calc:
    def __init__(self):
        self.history = deque(maxlen=20)
        self.memory = None
        self.last = '0'
        self.unit, self.reverse = 0, False
        self.people, self.tip = 2, 0
        self.clear()

    def clear(self):
        self.text = '0'
        self.total = self.op = None
        self.error = ''
        self.fresh = True

    def fail(self, reason):
        self.clear()
        self.text, self.error = 'Error', reason

    def enter(self, text):
        """Recall into the active operand, including after an operator."""
        if self.error:
            self.clear()
        self.text = text
        self.fresh = self.op is None

    def record(self, expression, text):
        self.last = self.text = text
        self.history.appendleft((expression, text))
        self.fresh = True

    def memory_op(self, key):
        if key == 'Clear':
            self.memory = None
        elif key == 'Recall':
            if self.memory is not None:
                self.enter(self.memory)
        elif not self.error:
            try:
                value = Decimal(self.text)
                if key != 'Store':
                    value = OPS[key](Decimal(self.memory or '0'), value)
                self.memory = display(value)
            except ArithmeticError:
                self.fail('Memory overflow')

    def conversion(self):
        src, dst, a, b, offset = UNITS[self.unit]
        a, b, offset = map(Decimal, (a, b, offset))
        value = Decimal(self.text)
        try:
            if self.reverse:
                return dst, src, display((value-offset)*b/a)
            return src, dst, display(value*a/b+offset)
        except ArithmeticError:
            return (dst, src, None) if self.reverse else (src, dst, None)

    def press(self, key):
        if key == 'AC':
            self.clear()
            return
        if self.error:
            if key == '⌫':
                self.enter(self.last)
                return
            self.clear()
        if key == '⌫':
            if not self.fresh:
                self.text = self.text[:-1] or '0'
                if self.text == '-' or 'E' in self.text:
                    self.text = '0'
        elif key in '0123456789.':
            if self.fresh or 'E' in self.text:
                self.text, self.fresh = '0', False
            if key == '.' and '.' in self.text:
                return
            if len(self.text.lstrip('-').replace('.', '')) < 12:
                self.text = (self.text[:-1] if self.text in ('0', '-0') and key != '.' else self.text) + key
            elif key != '.':
                self.fail('12 digit limit')
        elif key in ('%', '±'):
            value = Decimal(self.text)
            if key == '%':
                factor = self.total if self.op in ('+', '−') else Decimal(1)
                value = value * factor / 100
            else:
                value = -value
            try:
                self.enter(display(value))
            except ArithmeticError:
                self.fail('Out of range')
        elif key in OPS or key == '=':
            if self.fresh and self.op:
                if key != '=':
                    self.op = key
                return
            value = Decimal(self.text)
            if self.op:
                if self.op == '÷' and not value:
                    self.fail('Divide by zero')
                    return
                try:
                    expression = f'{display(self.total)} {self.op} {self.text}'
                    result = display(OPS[self.op](self.total, value))
                except ArithmeticError:
                    self.fail('Out of range')
                    return
                self.record(expression, result)
                value = Decimal(result)
            self.total = value
            self.op = None if key == '=' else key
            self.fresh = True


class CalculatorPages:
    def draw_calc(self, now):
        c = self.calc
        square = self.panel.square
        self.chip(50 if square else 117, 73, 56, 'AC', lambda: c.press('AC'), CARD, PINK, 52)
        self.chip(350 if square else 283, 73, 56, '⌫', lambda: c.press('⌫'), CARD, SOFT, 52, 24)
        width = 228 if square else 108
        size = 30
        while size > 15 and face(size).getlength(c.text) > width:
            size -= 1
        if face(size).getlength(c.text) > width:
            # Preserve every digit on the round panel, including the exponent.
            mid = (len(c.text)+1)//2
            self.text(200, 60, c.text[:mid], size)
            self.text(200, 81, c.text[mid:], size)
        else:
            self.text(200, 71, c.text, size, width=width)
        hint = c.error or '  '.join(filter(None, ('M' if c.memory is not None else '', c.op)))
        if hint:
            self.text(200, 33, hint, 15 if c.error else 18, ORANGE, width=159)
        for i, k in enumerate('789÷456×123−0.=+'):
            self.chip(59+94*(i%4) if square else 107+62*(i%4), 134+62*(i//4),
                      86 if square else 56, k, lambda key=k: c.press(key),
                      MINT if k == '=' else CARD,
                      INK if k == '=' else ORANGE if i%4 == 3 else TEXT, 56, 25)
        more = lambda: self.push('result')
        self.button((84, 47, 316, 101) if square else (147, 47, 253, 101), more)
        for x, label, fn in ((165, 'Back', self.back), (235, 'More', more)):
            self.pair_chip(x, 365, 66, label, fn, CARD, MINT, 34, 15)

    def draw_result(self, now):
        c = self.calc
        self.header('Result')
        self.text(200, 130, c.error or c.text, 21, width=400 - 2*self.panel.row_inset(43))
        def unary(key):
            c.press(key)
            self.back()
        def restore():
            c.enter(c.last)
            self.back()
        for x, name, target in ((129, 'History', 'calchistory'), (271, 'Memory', 'calcmemory')):
            self.pair_chip(x, 180, 134, name, lambda p=target: self.push(p), CARD, BLUE, 48, 17)
        if c.error:
            self.row_chip(236, 280, 'Restore last result', restore, MINT, INK, 48, 17)
        else:
            self.pair_chip(129, 236, 134, '%', lambda: unary('%'), CARD, MINT, 48, 22)
            self.pair_chip(271, 236, 134, '±', lambda: unary('±'), CARD, MINT, 48, 22)
            bill = 0 <= Decimal(c.text) < 100000000
            self.pair_chip(129, 292, 134, 'Split bill', (lambda: self.push('calcbill')) if bill else None,
                           CARD, GOLD, 48, 17)
            self.pair_chip(271, 292, 134, 'Convert', lambda: self.push('calcunit'), CARD, GOLD, 48, 17)
        if self.registry.supports('x11'):
            self.row_chip(344, 172, 'Scientific', lambda: self.tool('calc'), CARD, BLUE, 42, 16)

    def draw_calchistory(self, now):
        c = self.calc
        self.header('History', action=bool(c.history))
        if c.history:
            self.chip(self.panel.action_x, 75, 64, 'Clear', c.history.clear, CARD, PINK, 44, 15)
        else:
            self.text(200, 194, 'No results this session', 19, SOFT)
        self.scroll_window(len(c.history), 3)
        def recall(text):
            c.enter(text)
            self.push('calc')
        for i, (expr, text) in enumerate(list(c.history)[self.scroll:self.scroll+3]):
            y = 139 + i*65
            edge = self.panel.row_inset(50)
            rect = (edge, y-29, 400-edge, y+29)
            self.d.rounded_rectangle(rect, 19, CARD)
            self.text(200, y-12, expr, 15, SOFT, width=380-2*edge)
            self.text(200, y+10, text, 18, MINT, width=380-2*edge)
            self.button(rect, lambda t=text: recall(t))
        if self.max_scroll:
            self.row_chip(329, 177, 'More', self.more_rows, height=43, size=16)

    def draw_calcmemory(self, now):
        c = self.calc
        self.header('Memory')
        self.text(200, 134, c.memory if c.memory is not None else 'Empty', 22, MINT, width=310)
        def apply(key):
            c.memory_op(key)
            if key == 'Recall' or c.error:
                self.push('calc')
        for i, (label, key) in enumerate((('Store', 'Store'), ('Recall', 'Recall'), ('M +', '+'), ('M −', '−'))):
            enabled = c.memory is not None if key == 'Recall' else not c.error
            self.pair_chip(130+140*(i%2), 194+62*(i//2), 132, label,
                           (lambda k=key: apply(k)) if enabled else None, height=52)
        self.row_chip(318, 184, 'Clear memory', (lambda: apply('Clear')) if c.memory is not None else None,
                      CARD, PINK, 48, 17)

    def draw_calcunit(self, now):
        c = self.calc
        self.header('Convert')
        if c.error:
            return
        src, dst, text = c.conversion()
        def convert():
            c.record(f'{c.text} {src} → {dst}', text)
            c.enter(text)
            self.push('calc')
        def cycle():
            c.unit = (c.unit+1) % len(UNITS)
        def swap():
            c.reverse = not c.reverse
        self.row_chip(132, 280, src+' → '+dst+'   ›', cycle, CARD, BLUE, 48)
        self.text(200, 185, c.text+' '+src, 18, SOFT, width=330)
        self.text(200, 229, text+' '+dst if text else 'Out of range', 22, MINT, width=340)
        self.pair_chip(134, 296, 122, 'Swap', swap, height=52)
        self.pair_chip(266, 296, 122, 'Use', convert if text else None, MINT, INK, 52)

    def draw_calcbill(self, now):
        c = self.calc
        self.header('Split bill')
        if c.error or not 0 <= Decimal(c.text) < 100000000:
            self.text(200, 185, 'Enter a valid bill', 20, SOFT)
            return
        total, each, extra = split_bill(Decimal(c.text), c.people, c.tip)
        def adjust(key, delta, low, high):
            setattr(c, key, min(high, max(low, getattr(c, key)+delta)))
        self.text(200, 125, 'Total  '+money(total), 21, MINT, width=290)
        for y, key, label, step, low, high in ((175, 'people', f'{c.people} people', 1, 2, 99),
                                               (232, 'tip', f'{c.tip}% tip', 5, 0, 100)):
            self.text(200, y, label, 18)
            for direction in (-1, 1):
                x = 200 + direction*(135 if self.panel.square else 109)
                enabled = low <= getattr(c, key)+direction*step <= high
                self.chip(x, y, 90 if self.panel.square else 64, '−' if direction < 0 else '+',
                          (lambda k=key,d=direction*step,a=low,b=high: adjust(k,d,a,b)) if enabled else None,
                          height=48, size=24)
        self.text(200, 288, f'{c.people-extra} × {money(each)}', 21, MINT, width=277)
        self.text(200, 325, f'{extra} × {money(each+1)}' if extra else 'Equal shares', 17, SOFT, width=246)
