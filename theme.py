"""How the window looks: rounded cards, buttons, switches and icons for ttk.

Every shape is drawn here when the window opens, in the colours of the theme and as sharp as the screen allows, so the
window needs nothing but Python and Tk."""
import base64, math, struct, zlib

LIGHT = dict(back='#f3f5fa', side='#e9edf6', card='#ffffff', line='#d8deea', field='#f7f9fd', edge='#c3ccdd', text='#161c2b', soft='#5a667d', main='#2f5bd8', over='#2449b8', on='#ffffff',
             pick='#d7e1fb', good='#157347', warn='#935400', bad='#b3261e', chip='#e8eefc', off='#aab4c7', knob='#ffffff')
DARK = dict(back='#12151d', side='#0d1016', card='#1b202b', line='#2b3242', field='#141821', edge='#3b4458', text='#e9edf6', soft='#9aa6bd', main='#5b85f7', over='#7a9dff', on='#0b1020',
            pick='#26335a', good='#5ecb95', warn='#f0b44c', bad='#ff8a80', chip='#242d42', off='#4a556b', knob='#ffffff')


# ---- drawing ----------------------------------------------------------------------------------------
def rgb(colour):
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))


def plate(x0, y0, x1, y1, r):
    """Distance to a rectangle with round corners; below zero is inside."""
    cx, cy, w, h = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 - r, (y1 - y0) / 2 - r

    def d(x, y):
        a, b = abs(x - cx) - w, abs(y - cy) - h
        return math.hypot(max(a, 0), max(b, 0)) + min(max(a, b), 0) - r
    return d


def pen(lines, width=1.7):
    """Distance to lines drawn with a round pen: each line is a list of points."""
    parts = [(ax, ay, bx - ax, by - ay, (bx - ax) ** 2 + (by - ay) ** 2 or 1e-9) for l in lines for (ax, ay), (bx, by) in zip(l, l[1:] or l)]

    def d(x, y):
        best = 1e9
        for ax, ay, ux, uy, n in parts:
            t = min(max(((x - ax) * ux + (y - ay) * uy) / n, 0), 1)
            best = min(best, (x - ax - t * ux) ** 2 + (y - ay - t * uy) ** 2)
        return math.sqrt(best) - width / 2
    return d


def arc(cx, cy, r, start, end):
    n = max(int(abs(end - start) / 15), 2)
    return [(cx + r * math.cos(math.radians(start + (end - start) * i / n)), cy + r * math.sin(math.radians(start + (end - start) * i / n))) for i in range(n + 1)]


def draw(w, h, k, back, layers):
    """A picture of w by h units, k pixels to the unit, as the text Tk takes: layers of (distance, colour) on a colour."""
    layers, rows = [(d, rgb(c)) for d, c in layers], []
    for j in range(round(h * k)):
        row = bytearray(b'\0')
        for i in range(round(w * k)):
            x, y, now = (i + .5) / k, (j + .5) / k, rgb(back)
            for d, c in layers:
                a = min(max(.5 - d(x, y) * k, 0), 1)
                if a:
                    now = tuple(p + (q - p) * a for p, q in zip(now, c))
            row += bytes(round(v) for v in now)
        rows.append(bytes(row))
    part = lambda name, data: struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data))
    return base64.b64encode(b'\x89PNG\r\n\x1a\n' + part(b'IHDR', struct.pack('>IIBBBBB', round(w * k), round(h * k), 8, 2, 0, 0, 0)) + part(b'IDAT', zlib.compress(b''.join(rows))) + part(b'IEND', b''))


# On a field of 20 by 20.
ICONS = {
    'recover': [[(10, 2.5), (17, 6.2), (10, 9.9), (3, 6.2), (10, 2.5)], [(3, 10.2), (10, 13.9), (17, 10.2)], [(3, 14.2), (10, 17.9), (17, 14.2)]],
    'update': [arc(10, 10, 6.6, -160, 0), arc(10, 10, 6.6, 20, 180), [(16.9, 5.4), (16.6, 10), (12.4, 8.6)], [(3.1, 14.6), (3.4, 10), (7.6, 11.4)]],
    'package': [[(10, 12), (10, 2.8)], [(6.4, 6.2), (10, 2.6), (13.6, 6.2)], [(3.2, 11), (3.2, 16.8), (16.8, 16.8), (16.8, 11)]],
    'about': [arc(10, 10, 7.4, 0, 360), [(10, 9.4), (10, 13.8)], [(10, 6.3), (10, 6.4)]],
    'good': [[(4.4, 10.6), (8.4, 14.6), (15.8, 6)]],
    'warn': [[(10, 3), (17.6, 16.6), (2.4, 16.6), (10, 3)], [(10, 8.2), (10, 11.8)], [(10, 14.3), (10, 14.4)]],
    'bad': [[(5, 5), (15, 15)], [(15, 5), (5, 15)]],
    'soft': [[(5, 10), (5, 10.1)], [(10, 10), (10, 10.1)], [(15, 10), (15, 10.1)]],
    'copy': [[(7.4, 7.4), (16.4, 7.4), (16.4, 16.8), (7.4, 16.8), (7.4, 7.4)], [(4.2, 12.6), (3.6, 12.6), (3.6, 3.2), (12.6, 3.2), (12.6, 4)]],
    'down': [[(5.6, 8), (10, 12.4), (14.4, 8)]],
    'less': [[(5, 10), (15, 10)]],
    'more': [[(5, 10), (15, 10)], [(10, 5), (10, 15)]],
}


class Theme:
    """Styles for every widget the window uses. Shapes are kept here, because Tk forgets a picture nobody holds."""
    def __init__(self, root, dark):
        import tkinter as tk
        import tkinter.font as tf
        from tkinter import ttk
        self.tk, self.root, self.c, self.kept = tk, root, DARK if dark else LIGHT, {}
        self.k = min(max(root.winfo_fpixels('1i') / 96, 1), 4)
        base = tf.nametofont('TkDefaultFont')
        fam, n = base.cget('family'), max(abs(base.cget('size')), 10)
        base.configure(size=n)
        mono = tf.nametofont('TkFixedFont')
        mono.configure(size=max(n - 1, 9))
        self.fonts = {'page': (fam, n + 11, 'bold'), 'name': (fam, n + 3, 'bold'), 'head': (fam, n + 1, 'bold'), 'bold': (fam, n, 'bold'), 'small': (fam, max(n - 1, 8)), 'number': (fam, n + 9, 'bold'), 'mono': (mono.cget('family'), max(n - 1, 8))}
        self.style(ttk.Style(root))

    def px(self, n):
        return round(n * self.k)

    def picture(self, key, *what):
        if key not in self.kept:
            self.kept[key] = self.tk.PhotoImage(master=self.root, data=draw(*what), format='png')
        return self.kept[key]

    def box(self, fill, behind, line=None, r=9, w=1.0):
        """A shape that ttk can stretch: only its corners are drawn."""
        fill, behind, line = (self.c.get(x, x) for x in (fill, behind, line or fill))
        n = 2 * r + 4
        return self.picture((fill, behind, line, r, w), n, n, self.k, behind, [(plate(0, 0, n, n, r), line), (plate(w, w, n - w, n - w, r - w), fill)])

    def icon(self, name, colour, behind, size=20, width=1.7):
        colour, behind = self.c.get(colour, colour), self.c.get(behind, behind)
        return self.picture((name, colour, behind, size, width), 20, 20, self.k * size / 20, behind, [(pen(ICONS[name], width), colour)])

    def style(self, s):
        c, px = self.c, self.px
        s.theme_use('clam')
        self.root.configure(background=c['back'])
        for k, v in (('background', c['field']), ('foreground', c['text']), ('selectBackground', c['main']), ('selectForeground', c['on']), ('borderWidth', 0), ('relief', 'flat')):
            self.root.option_add(f'*TCombobox*Listbox.{k}', v)
        s.configure('.', background=c['back'], foreground=c['text'], fieldbackground=c['field'], bordercolor=c['line'], lightcolor=c['line'], darkcolor=c['line'], troughcolor=c['line'],
                    focuscolor=c['main'], insertcolor=c['text'], selectbackground=c['main'], selectforeground=c['on'])
        made = set()

        def element(name, normal, *states, r=9, pad=0, **more):
            """An element of stretched shapes. Tk never forgets an element, so a later theme uses names of its own; it finds
            some of them by what stands after the dot."""
            name = f'T{id(self)}.{name}'
            if name not in made:
                s.element_create(name, 'image', normal, *states, border=px(r + 1), padding=px(pad), sticky='nswe', **more)
                made.add(name)
            return name

        def around(name, shape, inner, part, pad):
            """A widget that is one shape with its padding and its content."""
            s.layout(name, [(shape, {'sticky': 'nswe', 'children': [(f'{inner}.padding', {'sticky': 'nswe', 'children': [(f'{inner}.{part}', {'sticky': 'nswe'})]})]})])
            s.configure(name, padding=tuple(px(p) for p in pad), borderwidth=0)

        # Frames and words. Every place a word stands on has a style: page, side, card, field.
        for name, back in (('Page', 'back'), ('Side', 'side'), ('In', 'card'), ('Log', 'field')):
            s.configure(f'{name}.TFrame', background=c[back])
        card = element('card', self.box('card', 'back', 'line', 12), r=12)
        s.layout('Card.TFrame', [(card, {'sticky': 'nswe'})])
        well = element('well', self.box('field', 'card', 'line', 9))
        s.layout('Well.TFrame', [(well, {'sticky': 'nswe'})])
        s.configure('Well.TFrame', background=c['field'])
        for name, colour in (('Card', 'text'), ('Soft', 'soft'), ('Good', 'good'), ('Warn', 'warn'), ('Bad', 'bad')):
            s.configure(f'{name}.TLabel', background=c['card'], foreground=c[colour])
            s.configure(f'Page{name}.TLabel', background=c['back'], foreground=c[colour])
            s.configure(f'Small{name}.TLabel', background=c['card'], foreground=c[colour], font=self.fonts['small'])
        s.configure('Head.TLabel', background=c['card'], font=self.fonts['head'])
        s.configure('Bold.TLabel', background=c['card'], font=self.fonts['bold'])
        s.configure('Title.TLabel', background=c['back'], font=self.fonts['page'])
        s.configure('Percent.TLabel', background=c['back'], foreground=c['main'], font=self.fonts['number'])
        s.configure('Number.TLabel', background=c['card'], foreground=c['main'], font=self.fonts['number'])
        s.configure('Mono.TLabel', background=c['field'], font=self.fonts['mono'])
        s.configure('Name.TLabel', background=c['side'], font=self.fonts['name'])
        s.configure('Side.TLabel', background=c['side'], foreground=c['soft'], font=self.fonts['small'])
        around('Chip.TLabel', element('chip', self.box('chip', 'card', r=8), r=8), 'Label', 'label', (10, 4, 10, 4))
        s.configure('Chip.TLabel', background=c['chip'], foreground=c['text'], font=self.fonts['small'])

        # Buttons: on a card, on the page, the main one, flat ones with an icon, and the pages' names at the side.
        for name, behind in (('TButton', 'card'), ('Page.TButton', 'back')):
            shape = element(name, self.box('field', behind, 'edge'), ('disabled', self.box(behind, behind, 'line')), ('pressed', self.box('line', behind, 'edge')), ('active', self.box('chip', behind, 'edge')), ('focus', self.box('field', behind, 'main', w=1.6)))
            around(name, shape, 'Button', 'label', (14, 7, 14, 7))
            s.configure(name, anchor='center')
            s.map(name, foreground=[('disabled', c['soft'])], background=[])
        shape = element('main', self.box('main', 'back', r=11), ('disabled', self.box('line', 'back', r=11)), ('active', self.box('over', 'back', r=11)), ('focus', self.box('main', 'back', 'text', r=11, w=1.6)), r=11)
        around('Main.TButton', shape, 'Button', 'label', (24, 11, 24, 11))
        s.configure('Main.TButton', foreground=c['on'], font=self.fonts['head'], anchor='center')
        s.map('Main.TButton', foreground=[('disabled', c['soft'])], background=[])
        shape = element('flat', self.box('card', 'card', r=8), ('active', self.box('chip', 'card', r=8)), ('focus', self.box('card', 'card', 'main', r=8, w=1.6)), r=8)
        around('Flat.TButton', shape, 'Button', 'label', (6, 5, 6, 5))
        shape = element('link', self.box('side', 'side', r=8), ('active', self.box('pick', 'side', r=8)), ('focus', self.box('side', 'side', 'main', r=8, w=1.6)), r=8)
        around('Link.TButton', shape, 'Button', 'label', (10, 5, 10, 5))
        s.configure('Link.TButton', foreground=c['soft'], font=self.fonts['small'], anchor='w')
        s.map('Link.TButton', foreground=[('active', c['text'])], background=[])
        shape = element('nav', self.box('side', 'side', r=10), ('selected', self.box('pick', 'side', r=10)), ('disabled', self.box('side', 'side', r=10)), ('active', self.box('chip', 'side', r=10)), ('focus', self.box('side', 'side', 'main', r=10, w=1.6)), r=10)
        around('Nav.Toolbutton', shape, 'Toolbutton', 'label', (12, 9, 12, 9))
        s.configure('Nav.Toolbutton', foreground=c['soft'], anchor='w')
        s.map('Nav.Toolbutton', foreground=[('selected', c['text']), ('disabled', c['off']), ('active', c['text'])], background=[], font=[('selected', self.fonts['bold'])])

        # Switches: a round pin in a lane.
        def lane(on, back, behind='card', ring=False):
            b, pin = c[behind], 27 if on else 11
            layers = [(plate(1, 1, 37, 21, 10), c['text'] if ring else c[back]), (plate(2.4, 2.4, 35.6, 19.6, 8.6), c[back]), (plate(pin - 6.5, 4.5, pin + 6.5, 17.5, 6.5), c['knob'])]
            return self.picture(('lane', on, back, b, ring), 44, 22, self.k, b, layers)
        for name, behind in (('TCheckbutton', 'card'), ('Side.TCheckbutton', 'side')):
            off, on = lane(False, 'off', behind), lane(True, 'main', behind)
            mark = f'{name}.lane{id(self)}'
            s.element_create(mark, 'image', off, ('selected', 'focus', lane(True, 'main', behind, True)), ('focus', lane(False, 'off', behind, True)), ('selected', on), sticky='w')
            s.layout(name, [(mark, {'side': 'left', 'sticky': ''}), ('Checkbutton.label', {'side': 'left', 'sticky': 'nswe'})])
            s.configure(name, background=c[behind])
            s.map(name, background=[], foreground=[('disabled', c['off'])])
        s.configure('Side.TCheckbutton', foreground=c['soft'], font=self.fonts['small'])

        # Fields.
        def field(name, behind='card'):
            return element(name, self.box('field', behind, 'edge'), ('disabled', self.box(behind, behind, 'line')), ('focus', self.box('field', behind, 'main', w=1.8)))
        s.layout('TEntry', [(field('entry'), {'sticky': 'nswe', 'children': [('Entry.padding', {'sticky': 'nswe', 'children': [('Entry.textarea', {'sticky': 'nswe'})]})]})])
        s.configure('TEntry', padding=(px(10), px(8)))
        arrow = f'arrow{id(self)}'
        s.element_create(arrow, 'image', self.icon('down', 'soft', 'field', 18), sticky='')
        s.layout('TCombobox', [(field('combo'), {'sticky': 'nswe', 'children': [('Combobox.padding', {'sticky': 'nswe', 'children': [(arrow, {'side': 'right', 'sticky': ''}), ('Combobox.textarea', {'sticky': 'nswe'})]})]})])
        s.configure('TCombobox', padding=(px(10), px(7)))
        s.map('TCombobox', fieldbackground=[('readonly', c['field'])], foreground=[('readonly', c['text'])], selectbackground=[('readonly', c['field'])], selectforeground=[('readonly', c['text'])])

        # Progress and scrolling.
        s.layout('Horizontal.TProgressbar', [(element('trough', self.box('line', 'back', r=5), r=5), {'sticky': 'nswe', 'children': [(element('pbar', self.box('main', 'line', r=5), r=5), {'side': 'left', 'sticky': 'ns'})]})])
        thumb = element('thumb', self.box('edge', 'field', r=4), ('disabled', self.box('field', 'field', r=4)), ('active', self.box('soft', 'field', r=4)), r=4)
        s.layout('Vertical.TScrollbar', [('Vertical.Scrollbar.trough', {'sticky': 'ns', 'children': [(thumb, {'expand': '1', 'sticky': 'nswe'})]})])
        s.configure('Vertical.TScrollbar', troughcolor=c['field'], bordercolor=c['field'], lightcolor=c['field'], darkcolor=c['field'], borderwidth=0, relief='flat', arrowsize=px(10))
