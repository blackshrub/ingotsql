#!/usr/bin/env python3
"""Draw the pictures of the README from the raw data in evidence/.

Usage: pictures.py [--html]

Writes pictures/NAME-light.svg and NAME-dark.svg, 840 wide, and NAME-narrow-light.svg and NAME-narrow-dark.svg, 360 wide,
for a phone and for every column that is too narrow for the wide ones. No measured number is typed by hand: each one is counted in the raw data, and the script stops when a caption
would not be true. One colour means "wrong answer, and nobody told you" and is used for nothing else. Every outcome also
has a shape of its own, so that nobody needs the colour: a right answer is an ingot with its stamp, an error is empty.
With --html it prints the <picture> element of each picture with its text for people who cannot see it.
"""
import collections
import html
import json
import math
import pathlib
import sys
import textwrap
import zlib

HERE = pathlib.Path(__file__).resolve().parent.parent
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',Helvetica,Arial,sans-serif"
COLOURS = {"light": dict(ground="#ffffff", ink="#1f2328", muted="#59636e", quiet="#818b98", faint="#d1d9e0", metal="#6c7784", strong="#cf2e0e"),
           "dark": dict(ground="#0d1117", ink="#f0f6fc", muted="#9198a1", quiet="#7d8590", faint="#3d444d", metal="#8b949e", strong="#ff6b4a")}
KINDS = {"bitflip": ("one bit", "flipped"), "torn": ("only half", "written"), "misplaced_same_table": ("other page,", "same table"),
         "misplaced_other_table": ("page of", "another table"), "zeroed": ("nothing", "but zeros"), "lost_write": ("last write", "lost")}
WORDS = {"wrong": "wrong answer, and nobody told you", "error": "error, no answer", "right": "right answer"}


def load(name):
    return json.loads((HERE / "evidence" / name).read_text())


def must(true, caption):
    if not true:
        sys.exit(f"pictures.py: the raw data do not say: {caption}")


def n(x):
    return f"{x:.2f}".rstrip("0").rstrip(".")


class Drawing:
    def __init__(self, width):
        self.width, self.height, self.body, self.shapes = width, 0, [], {}
        self.small = 14 if width > 360 else 16  # the smallest text: a phone shows the narrow drawing at 0.82 of its size

    def add(self, line, bottom=0):
        self.body.append(line)
        self.height = max(self.height, bottom)

    def text(self, x, y, words, size=0, look="", anchor=""):
        size = size or self.small
        self.add(f'<text x="{n(x)}" y="{n(y)}" font-size="{size}"' + (f' class="{look}"' if look else "")
                 + (f' text-anchor="{anchor}"' if anchor else "") + f">{html.escape(words)}</text>", y + size * 0.35)

    def path(self, d, look, bottom=0, name=""):
        self.add(f'<path{f" id={chr(34)}{name}{chr(34)}" if name else ""} class="{look}" d="{d}"/>', bottom)

    def mark(self, outcome, x, y, side):
        """One page or one power cut. The shapes are drawn once and used many times."""
        key = f"{outcome}-{n(side)}"
        if key not in self.shapes:
            r, c, h, i = side * 0.12, side / 2, side * 0.23, side - 0.5
            block = f"M{n(r)} 0H{n(side - r)}L{n(side)} {n(r)}V{n(side - r)}L{n(side - r)} {n(side)}H{n(r)}L0 {n(side - r)}V{n(r)}Z"
            stamp = f"M{n(c)} {n(c - h)}L{n(c + h)} {n(c)}L{n(c)} {n(c + h)}L{n(c - h)} {n(c)}Z"
            empty = f'<path class="empty" d="M.5 .5H{n(i)}V{n(i)}H.5Z"/>'
            self.shapes[key] = {"wrong": f'<path class="wrong" d="{block}"/>', "error": empty,
                                "right": f'<path class="right" d="{block}{stamp}"/>',
                                "alarm": f'{empty}<path class="right" d="{stamp}"/>',
                                "reported": f'{empty}<path class="right" d="M.5 {n(i)}H{n(i)}V.5Z"/>'}[outcome]
        return f'<use href="#{key}" x="{n(x)}" y="{n(y)}"/>'

    def marks(self, name, outcomes, x, y, pitch, across=0, down=0):
        """Rows from left to right with `across` marks in each, or columns from top to bottom with `down` marks in each."""
        side = round(pitch * 0.85, 1)
        spots = ((i // down, i % down) if down else (i % across, i // across) for i in range(len(outcomes)))
        self.add(f'<g id="{name}">' + "".join(self.mark(o, x + a * pitch, y + b * pitch, side) for o, (a, b) in zip(outcomes, spots)) + "</g>",
                 y + math.ceil(len(outcomes) / (across or 1)) * pitch if across else y + down * pitch)

    def key(self, x, y, outcome, words, look=""):
        side = self.small - 2
        self.add(self.mark(outcome, x, y - side + 1, side))
        self.text(x + side + 7, y, words, 0, look)

    def svg(self, title, about, colours):
        shapes = "".join(f'<g id="{k}">{v}</g>' for k, v in self.shapes.items())
        c = colours
        style = (f"text{{font-family:{FONT};font-variant-numeric:tabular-nums;fill:{c['ink']}}}.b{{font-weight:600}}.m{{fill:{c['muted']}}}"
                 f".s,.wrong{{fill:{c['strong']}}}.right,.page{{fill:{c['metal']};fill-rule:evenodd}}.empty{{fill:none;stroke:{c['quiet']}}}"
                 f".on{{fill:{c['ground']}}}.stamp{{fill:{c['ground']};stroke:{c['ink']};stroke-width:1.5}}.old{{fill:none;stroke:{c['quiet']};stroke-width:1.5;stroke-linejoin:round}}"
                 f".thin{{fill:none;stroke:{c['faint']}}}.tick{{fill:none;stroke:{c['quiet']}}}.way{{fill:none;stroke:{c['ink']};stroke-width:2;stroke-linecap:round;stroke-linejoin:round}}.sign{{stroke-width:4}}"
                 f".dot{{fill:{c['ink']};stroke:{c['ink']};stroke-width:2}}.ring{{fill:{c['ground']};stroke:{c['ink']};stroke-width:2}}")
        w, h = self.width, math.ceil(self.height)
        shown = 1 if w > 360 else 1.25  # a narrow drawing grows to 450 and not further: its titles stay smaller than the headings of the page
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{n(w * shown)}" height="{n(h * shown)}" viewBox="0 0 {w} {h}" role="img" aria-labelledby="title about">\n'
                f'<title id="title">{html.escape(title)}</title>\n<desc id="about">{html.escape(about)}</desc>\n<style>{style}</style>\n'
                + (f"<defs>{shapes}</defs>\n" if shapes else "") + "\n".join(self.body) + "\n</svg>\n")


def pages(d, narrow):
    engines = {r["engine"]: r for r in load("2026-12-27-seven-patches-damage.json")["results"]}
    postgres = engines.pop("postgresql-19.0")
    ours, = engines.values()

    def outcomes(part, kind):
        found = part[kind]["by_key"]
        return ["right"] * found.get("correct", 0) + ["error"] * found.get("error", 0) + ["wrong"] * found.get("wrong", 0)

    rows = [("postgresql", postgres["with_standby"]), ("ingotsql", ours["with_standby"]), ("alone", ours["alone"])]
    count = {name: collections.Counter(o for k in KINDS for o in outcomes(part, k)) for name, part in rows}
    total = {sum(c.values()) for c in count.values()}
    must(len(total) == 1, "every engine got the same number of pages")
    total, = total
    must(all(outcomes(postgres["alone"], k) == outcomes(postgres["with_standby"], k) for k in KINDS), "PostgreSQL: with a standby or not")
    p, i, a = (count[name] for name, _ in rows)
    must(p["wrong"] and p["wrong"] + p["error"] == total, "PostgreSQL: wrong answers and errors only")
    must(i["right"] == total and a["error"] == total, "IngotSQL: all right with a standby, all errors without one")
    says = {"postgresql": ("PostgreSQL 19.0", "with a standby or not", f"{p['wrong']} wrong", f"{p['error']} errors", "b s"),
            "ingotsql": ("IngotSQL", "with a standby", f"{i['right']} right", f"{i['wrong']} wrong, {i['error']} errors", "b"),
            "alone": ("IngotSQL", "without a standby", f"{a['wrong']} wrong", f"{a['error']} errors", "b")}
    title = f"{total} damaged pages, one square each"
    if narrow:
        d.text(0, 16, title, 16, "b")
        for k, o in enumerate(("wrong", "error", "right")):
            d.key(0, 43 + 23 * k, o, WORDS[o], "m")
        for x, (name, part) in zip((0, 188), rows):
            who, standby, big, small, look = says[name]
            for y, words, size, l in ((128, who, 16, "b"), (149, standby, 0, "m"), (181, big, 26, look), (203, small, 0, "m")):
                d.text(x, y, words, size, l)
            for k, kind in enumerate(KINDS):
                if not x:
                    d.text(0, 239 + 77 * k, " ".join(KINDS[kind]))
                d.marks(f"{name}.{kind}", outcomes(part, kind), x, 248 + 77 * k, 8.6, across=20)
        who, standby, big, small, look = says["alone"]
        d.text(0, 716, f"{who} {standby}", 16, "b")
        d.text(0, 738, f"{big}, {small}", 0, "m")
        for k, kind in enumerate(KINDS):
            d.marks(f"alone.{kind}", outcomes(ours["alone"], kind), 60 * k, 750, 6, across=10)
    else:
        d.text(0, 18, title, 16, "b")
        for x, o in zip((0, 272, 420), ("wrong", "error", "right")):
            d.key(x, 48, o, WORDS[o], "m")
        for k, kind in enumerate(KINDS):
            for line, words in enumerate(KINDS[kind]):
                d.text(180 + 112.6 * k, 86 + 17 * line, words)
        for r, (name, part) in enumerate(rows):
            who, standby, big, small, look = says[name]
            y = 114 + 123 * r
            for down, words, size, l in ((13, who, 16, "b"), (32, standby, 0, "m"), (66, big, 27, look), (87, small, 0, "m")):
                d.text(0, y + down, words, size, l)
            for k, kind in enumerate(KINDS):
                d.marks(f"{name}.{kind}", outcomes(part, kind), 180 + 112.6 * k, y, 9.8, across=10)
    return title, (f"Out of {total} damaged pages, PostgreSQL 19.0 gave {p['wrong']} wrong answers without an error and {p['error']} errors, with a standby or not. "
                   f"IngotSQL gave {i['right']} right answers with a standby, and {a['error']} errors and {a['wrong']} wrong answers without one.")


def power_cuts(d, narrow):
    plain = {"right": "right", "right, with an alarm": "alarm", "error": "error", "wrong, but reported": "reported", "silently wrong": "wrong"}
    count, forgets = {}, set()
    for name in ("postgresql", "ours"):
        files = [load(f"2026-12-26-forgetful-disk-{name}-{k}.json") for k in (1, 2, 3, 4)]
        forgets |= {f["lie"] for f in files}
        must(all(f["standby_after"] for f in files), "both had a standby")
        cuts = [c for f in files for m in f["machines"] for c in m["cuts"]]
        count[name] = collections.Counter(plain[c["outcome"]] for c in cuts)
    p, i = count["postgresql"], count["ours"]
    total = sum(p.values())
    must(total == sum(i.values()) and len(forgets) == 1, "the same number of cuts and the same disk for both")
    must(i["right"] + i["error"] == total and i["error"] == 1, "IngotSQL: all right but one")
    output, = (" ".join(c["output"]) for c in cuts if plain[c["outcome"]] == "error")
    must("no start" in output and 'Set "pg_selfheal.fetch_wal" to "on"' in output, "IngotSQL asked for a decision before it started")
    title = f"{total} power cuts on a disk that forgets its last {forgets.pop()} flushes"
    says = {"right": "right", "alarm": "right, with a false alarm", "error": "errors or no start", "reported": "wrong, but reported", "wrong": "wrong, and nobody told you"}
    note = "One mark per cut. Both had a standby."
    asked = f"{i['error']} error: it asked for a decision", "before it started"
    line = {name: [o for o in says for _ in range(c[o])] for name, c in count.items()}
    if narrow:
        half = title.index("that")
        d.text(0, 16, title[:half].strip(), 16, "b")
        d.text(0, 37, title[half:], 16, "b")
        d.text(0, 62, note, 0, "m")
        y = 102
        for who, name in (("PostgreSQL 19.0", "postgresql"), ("IngotSQL", "ours")):
            d.text(0, y, who, 16, "b")
            d.marks(name, line[name], 0, y + 11, 9, down=10)
            y += 127
            for o in sorted(says, key=count[name].get, reverse=True) if name == "postgresql" else ("right", "error"):
                if count[name][o]:
                    d.key(0, y, o, asked[0] if name == "ours" and o == "error" else f"{count[name][o]} {says[o]}", "b s" if o == "wrong" else "b" if o == "right" else "")
                    y += 23
            y += 20
        d.text(21, y - 22, asked[1])
    else:
        d.text(0, 18, title, 16, "b")
        d.text(0, 42, note, 0, "m")
        for y, who, name in ((82, "PostgreSQL 19.0", "postgresql"), (322, "IngotSQL", "ours")):
            d.text(0, y, who, 16, "b")
            d.marks(name, line[name], 0, y + 40, 16.8, down=8)
            for o in says:
                if name == "ours" and o == "error":
                    d.text(840, y + 194, " ".join(asked), 0, "", "end")
                elif count[name][o]:
                    above = o in ("right", "alarm", "wrong")
                    x = 16.8 * math.ceil(line[name].index(o) / 8)
                    big = o in ("right", "wrong")
                    d.text(x, y + (30 if above else 194), f"{count[name][o]} {says[o]}", 22 if big else 14, "b s" if o == "wrong" else "b" if big else "")
    return title, (f"After {title}, PostgreSQL 19.0 came back wrong without an error {p['wrong']} times, wrong but reported {p['reported']} times, with an error or "
                   f"not at all {p['error']} times, right with a false alarm {p['alarm']} times and right {p['right']} times. IngotSQL came back right {i['right']} times, and gave {' '.join(asked)}.")


def databases(d, narrow):
    names = dict(ours="IngotSQL", cockroachdb="CockroachDB", yugabytedb="YugabyteDB", tidb="TiDB", clickhouse="ClickHouse", duckdb="DuckDB", postgresql="PostgreSQL", mysql="MySQL")
    data = load("2026-12-27-damaged-files-eight-databases.json")
    must(set(data) == set(names), "the databases have these names")
    totals = {len(v["trials"]) for v in data.values()}
    must(len(totals) == 1, "every database got the same number of damaged blocks")
    total, = totals
    wrong = {k: sum(t["verdict"] == "wrong" for t in data[k]["trials"]) for k in names}
    order = sorted(names, key=wrong.get)
    none = [k for k in order if not wrong[k]]
    title = f"Wrong answers without an error, out of {total} damaged blocks"
    if narrow:
        d.text(0, 16, "Wrong answers without an error,", 16, "b")
        d.text(0, 37, f"out of {total} damaged blocks", 16, "b")
    else:
        d.text(0, 18, title, 16, "b")
        d.text(840, 52, f"{total} blocks", 0, "m", "end")
    left, scale = (0, 360 / total) if narrow else (210, 630 / total)
    for k, name in enumerate(order):
        y = (74 + 42 * k if narrow else 76 + 31 * k) + (12 if wrong[name] else 0)
        d.text(0, y, names[name], 16)
        d.text(360 if narrow else 185, y, str(wrong[name]), 18, "b s" if wrong[name] else "b", "end")
        top = y + 8 if narrow else y - 14
        middle = top + (5 if narrow else 9)
        d.path(f"M{left} {middle}H{n(left + total * scale)}", "thin", middle + 6, f"{name}.all")
        if wrong[name]:  # one block out of 600 would be thinner than a pixel, so a bar is at least 2 wide
            d.add(f'<rect id="{name}.wrong" class="wrong" x="{left}" y="{top}" width="{n(max(2, wrong[name] * scale))}" height="{10 if narrow else 18}"/>')
    some = [f"{wrong[k]} from {names[k]}" for k in order if wrong[k]]
    return title, f"{title}: none from {', '.join(names[k] for k in none[:-1])} and {names[none[-1]]}, {', '.join(some[:-1])} and {some[-1]}."


def read(d, narrow):
    old, new = 100, 1000  # the account of bench/damage/demo.sh, not a measurement
    stamp = {v: f"{zlib.crc32(b'balance %d' % v) & 0xffff:04x}" for v in (old, new, 1, 2)}

    def ingot(x, y, value, look, words):
        d.path(f"M{x + 14} {y}H{x + 156}L{x + 170} {y + 78}H{x}Z", look, y + 80)
        d.text(x + 19, y + 27, "balance", 0, words)
        d.text(x + 19, y + 57, str(value), 26, f"b {words}".strip())
        hallmark(x + 90, y + 32, stamp[value])

    def hallmark(x, y, words, look="stamp"):
        d.path(f"M{x + 7} {y}H{x + 53}L{x + 60} {y + 14}L{x + 53} {y + 28}H{x + 7}L{x} {y + 14}Z", look)
        d.text(x + 30, y + 19.5, words, 0, "b" if look == "stamp" else "m", "middle")

    def sign(x, y, fits, tx, ty, anchor):
        d.path(f"M{x - 11} {y - 5}H{x + 11}M{x - 11} {y + 5}H{x + 11}" + ("" if fits else f"M{x - 6} {y + 14}L{x + 6} {y - 14}"), "way sign")
        d.text(tx, ty, "fit" if fits else "do not fit", 0, "", anchor)

    title = "One read of a page whose last write was lost"
    steps = (("The page comes", "from the disk."), ("Its fingerprint is kept", "outside the page."), ("The right copy comes", "from the standby."), ("The query gets", "the right answer."))
    if narrow:
        d.text(0, 16, "One read of a page", 16, "b")
        d.text(0, 37, "whose last write was lost", 16, "b")
        ingot(24, 62, old, "old", "")
        sign(109, 165, False, 134, 170, "")
        hallmark(79, 190, stamp[1], "thin"), hallmark(79, 222, stamp[new]), hallmark(79, 254, stamp[2], "thin")
        sign(109, 303, True, 134, 308, "")
        ingot(24, 324, new, "page", "on")
        d.path("M109 410V446M103 440L109 446L115 440", "way")
        d.text(109, 482, str(new), 32, "b", "middle")
        d.path("M20 363H4V101H26M20 95L26 101L20 107", "way")
        for (a, b), middle in zip(steps, (101, 236, 363, 471)):
            lines = textwrap.wrap(f"{a} {b}", 17)
            for k, words in enumerate(lines):
                d.text(208, middle + 6 + 21 * (k - (len(lines) - 1) / 2), words)
        d.text(24, 519, "Then the page on the disk is repaired.")
    else:
        d.text(0, 18, title, 16, "b")
        ingot(1, 64, old, "old", "")
        sign(216, 103, False, 216, 140, "middle")
        hallmark(262, 57, stamp[1], "thin"), hallmark(262, 89, stamp[new]), hallmark(262, 121, stamp[2], "thin")
        sign(369, 103, True, 369, 140, "middle")
        ingot(416, 64, new, "page", "on")
        d.path("M606 103H692M684 95L692 103L684 111", "way")
        d.text(712, 116, str(new), 36, "b")
        for (a, b), x in zip(steps, (0, 240, 416, 712)):
            d.text(x, 176, a)
            d.text(x, 194, b)
        d.path("M501 208V232H86V210M78 218L86 210L94 218", "way", 236)
        d.text(293, 254, "Then the page on the disk is repaired.", 0, "", "middle")
    return title, ("A page comes from the disk and does not fit its fingerprint, which is kept outside the page. The right copy comes from the standby, "
                   "the query gets the right answer, and the page on the disk is repaired.")


def switch(d, narrow):
    steps = (("1", "join", "IngotSQL copies your server and follows it"), ("2", "compare", "checks every table while people write"),
             ("3", "take-over", "you stop the old server, IngotSQL takes over"), ("4", "follow", "the old server follows and is the way back"))
    # Where each step is on the line of time: x of its mark, and where the bar of the old server ends and that of the new one starts
    (one, two, three, four), old_ends, new_starts, left, right = ((24, 112, 217, 282), 204, 230, 0, 360) if narrow else ((172, 347, 527, 702), 512, 542, 160, 840)
    app, before, after = (88, 131, 219) if narrow else (62, 88, 172)
    high = 30

    def serves(a, b, y):
        d.path(f"M{a + 5} {y}H{b - 5}L{b} {y + high}H{a}Z", "page", y + high)
        d.text(a + 14, y + high / 2 + 5.5, "takes changes", 0, "on")

    title = "One restart to switch, one to go back"
    if narrow:
        d.text(0, 16, "One restart to switch,", 16, "b")
        d.text(0, 37, "one to go back", 16, "b")
        d.text(0, app - 14, "Your application")
        d.text(0, before - 8, "PostgreSQL 19")
        d.text(one + 14, after + high / 2 - 10, "IngotSQL")
        d.text(one + 90, after + high / 2 - 10, "follows", 0, "m")
        d.text(four + 14, before + high / 2 - 10, "follows", 0, "m")
    else:
        d.text(0, 18, title, 16, "b")
        for y, words in ((app, "Your application"), (before + high / 2, "PostgreSQL 19"), (after + high / 2, "IngotSQL")):
            d.text(0, y + 5, words)
        d.text(one + 14, after + high / 2 - 9, "follows", 0, "m")
        d.text(four + 14, before + high / 2 - 9, "follows", 0, "m")
    d.path(f"M{left + 1} {app}H{old_ends}M{new_starts} {app}H{right - 1}", "way")
    serves(left, old_ends, before)
    serves(new_starts, right, after)
    d.path(f"M{one} {before + high + 4}V{after + high / 2}H{old_ends}M{one - 7} {after + high / 2 - 7}L{one} {after + high / 2}L{one + 7} {after + high / 2 - 7}", "way")
    d.path(f"M{four} {after - 4}V{before + high / 2}H{right - 1}M{four - 7} {before + high / 2 + 7}L{four} {before + high / 2}L{four + 7} {before + high / 2 + 7}", "way")
    middle = (before + high + after) / 2
    d.path(f"M{two - 11} {middle - 5}H{two + 11}M{two - 11} {middle + 5}H{two + 11}", "way sign")
    for (number, _, _), x, y in zip(steps, (one + 12, two + 20, three - 4.5, four + 12), (middle - 4, middle + 5.5, app + 5.5, middle + 14)):
        d.text(x, y, number, 16, "b")
    y = after + high + 36
    for (number, command, words), x in zip(steps, (one, two, three, four)):
        if narrow:
            d.text(0, y, number, 16, "b")
            d.text(18, y, command, 16, "b")
            for line in textwrap.wrap(words, 27):
                d.text(112, y, line)
                y += 21
            y += 9
        else:
            d.text(x - 12, y, f"{number}  {command}", 16, "b")
            for k, line in enumerate(textwrap.wrap(words, 21)):
                d.text(x - 12, y + 22 + 18 * k, line)
    return title, ("Time runs from left to right. PostgreSQL 19 takes the changes of your application. 1, join: IngotSQL copies the running server and follows it. "
                   "2, compare: it checks every table while people write. 3, take-over: you stop PostgreSQL 19, IngotSQL takes over, and the application connects again. "
                   "4, follow: PostgreSQL 19 follows IngotSQL and is the way back.")


def cost(d, narrow):
    rows = [("read", "read_us"), ("write", "write_us"), ("scan of a table", "scan_ms"), ("load", "load_and_index_700k_rows_ms"),
            ("300 new tables", "create_300_tables_ms"), ("checkpoint after 300 new tables", "checkpoint_ms")]
    data = {place: load(f"2026-12-27-map-cost-{place}.json")["cost_percent"] for place in ("memory", "disk")}
    found = {(name, place): data[place][f"{key}: map_on against postgresql"] for name, key in rows for place in data}
    rows.sort(key=lambda row: -max(found[row[0], place]["median"] for place in data))
    reach = 17
    must(all(-reach < v["low"] <= v["median"] <= v["high"] < reach for v in found.values()), f"every interval lies within {reach}%")
    signed = lambda v: ("+" if v > 0 else "\u2212" if v < 0 else "") + f"{abs(v)}%"
    title = "Extra time against PostgreSQL 19.0"
    left, right, value, place_x = (164, 352, 150, 0) if narrow else (330, 836, 290, 155)
    zero, scale = (left + right) / 2, (right - left) / 2 / reach
    d.text(0, 16 if narrow else 18, title, 16, "b")
    d.text(0, 38 if narrow else 42, "Median and 95% interval.", 0, "m")
    top = 78
    d.text(zero - 10, top, "less time", 0, "m", "end")
    d.text(zero + 10, top, "more time", 0, "m")
    y, marks = top + 14, []
    for name, _ in rows:
        y += 34 if narrow else 14
        words = textwrap.wrap(name, 16)
        if narrow:
            for line in words:
                d.text(0, y - 8, line, 16, "b")
                y += 20
            y -= 20
        for place in data:
            y += 24 if narrow else 25
            v = found[name, place]
            base = y - 10
            if not narrow and place == "memory":
                for k, line in enumerate(words):
                    d.text(0, base + 20 * k, line, 16, "b")
            d.text(place_x, base, {"memory": "in memory", "disk": "on a disk"}[place], 0, "m")
            d.text(value, base, signed(v["median"]), 16 if narrow else 15, "b", "end")
            m = base - 5
            marks.append(f'<g id="{name}.{place}"><path class="way" d="M{n(zero + v["low"] * scale)} {m}H{n(zero + v["high"] * scale)}"/>'
                         f'<circle class="{"ring" if place == "memory" else "dot"}" cx="{n(zero + v["median"] * scale)}" cy="{m}" r="5"/></g>')
    for step in (-15, -10, -5, 5, 10, 15):
        d.path(f"M{n(zero + step * scale)} {top + 14}V{y}", "thin", 0, f"at{step}")
    for step in (-10, 0, 10) if narrow else (-15, -10, -5, 0, 5, 10, 15):
        d.text(zero + step * scale, y + 18, signed(step) if step else "0", 0, "m", "middle")
    d.path(f"M{n(zero)} {top - 12}V{y}", "way", 0, "at0")
    for m in marks:
        d.add(m)
    pairs = [f"{name} {signed(found[name, 'memory']['median'])} in memory and {signed(found[name, 'disk']['median'])} on a disk" for name, _ in rows]
    return title, f"{title}, median: {', '.join(pairs)}."


for name, draw in (("pages", pages), ("power-cuts", power_cuts), ("databases", databases), ("read", read), ("switch", switch), ("cost", cost)):
    for narrow in (False, True):
        drawing = Drawing(360 if narrow else 840)
        title, about = draw(drawing, narrow)
        for theme, colours in COLOURS.items():
            (HERE / "pictures" / f"{name}{'-narrow' if narrow else ''}-{theme}.svg").write_text(drawing.svg(title, about, colours))
    if "--html" in sys.argv:
        print(f'<picture>\n  <source media="(max-width: 767px) and (prefers-color-scheme: dark)" srcset="pictures/{name}-narrow-dark.svg">\n'
              f'  <source media="(max-width: 767px)" srcset="pictures/{name}-narrow-light.svg">\n'
              f'  <source media="(prefers-color-scheme: dark)" srcset="pictures/{name}-dark.svg">\n'
              f'  <img src="pictures/{name}-light.svg" alt="{html.escape(about)}">\n</picture>\n')
