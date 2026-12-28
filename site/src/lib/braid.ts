// Two servers that change places, as two strands. The wide one is where your application writes, the narrow one follows it.
const smooth = (x: number) => { const t = Math.min(1, Math.max(0, x)); return t * t * (3 - 2 * t); };

export interface Braid { width: number; height: number; wide: string; narrow: string }

/** `joins`: where the second server starts to follow. `turns`: where the two change places. All between 0 and 1. */
export function braid(width: number, height: number, joins: number, turns: number[], reach: number, bend: number): Braid {
  const top = reach + 4, bottom = height - reach - 4;
  const side = (x: number) => turns.reduce((at, turn, k) => at + (k % 2 ? -1 : 1) * smooth((x - turn * width) / bend + 0.5), 0);   // 0 is the upper line, 1 the lower one
  const strand = (from: number, y: (x: number) => number, amount: number, lines: number, wave: number) => {
    let d = '';
    for (let k = 0; k < lines; k++) for (let x = from, first = true; ; x = Math.min(width, x + 4), first = false) {
      const at = y(x) + amount * Math.sin((x / wave) * 2 * Math.PI + (k / lines) * 2 * Math.PI) * (0.72 + 0.28 * Math.sin((x / wave) * 1.31 + k));
      d += `${first ? 'M' : 'L'}${x.toFixed(0)} ${at.toFixed(1)}`;
      if (x >= width) break;
    }
    return d;
  };
  const leave = joins * width;
  return {
    width, height,
    wide: strand(0, (x) => top + (bottom - top) * side(x), reach, 11, width / 5.2),
    narrow: strand(leave, (x) => { const s = 1 - side(x); return top + (bottom - top) * s * smooth((x - leave) / bend); }, reach / 4.5, 5, width / 9),
  };
}
