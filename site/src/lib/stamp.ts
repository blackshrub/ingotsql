// The stamp of a page: a line pattern like the one on a banknote, drawn from the fingerprint of the page. Pages that differ
// in one bit have fingerprints that share nothing, so their stamps share nothing either.

/** A closed curve around the middle: radius as a sum of waves. Half as many points as pixels are enough for a smooth line. */
function curve(radius: number, waves: [count: number, height: number, turn: number][], points = 180) {
  let path = '';
  for (let i = 0; i < points; i++) {
    const a = (i / points) * 2 * Math.PI;
    const r = radius + waves.reduce((sum, [count, height, turn]) => sum + height * Math.sin(count * a + turn), 0);
    path += `${i ? 'L' : 'M'}${(r * Math.cos(a)).toFixed(1)} ${(r * Math.sin(a)).toFixed(1)}`;
  }
  return path + 'Z';
}

export interface Ring { path: string; turns: number[] }

/** Three rings within a circle with a radius of 100. Each is one curve that is drawn several times, turned a little. */
export function stamp(fingerprint: number): Ring[] {
  const bits = (from: number, count: number) => (fingerprint >>> from) & ((1 << count) - 1);
  const ring = (radius: number, height: number, petals: number, second: number, turn: number, lines: number): Ring => ({
    path: curve(radius, [[petals, height, turn], [petals * (second + 2), height * 0.28, turn * 2]]),
    turns: Array.from({ length: lines }, (_, k) => +((k * 360) / petals / lines).toFixed(3)),
  });
  return [
    ring(76, 16 + bits(0, 3), 7 + bits(3, 4), bits(7, 1), bits(8, 3), 10),
    ring(48, 11 + bits(11, 3), 5 + bits(14, 3), bits(17, 1), bits(18, 3), 9),
    ring(21, 6 + bits(21, 3), 3 + bits(24, 3), bits(27, 1), bits(28, 3), 7),
  ];
}

/** As SVG. Each ring is drawn once and then turned, so `id` has to be the only one of its name on the page. */
export const stampSvg = (fingerprint: number, id: string) => stamp(fingerprint).map(({ path, turns }, n) =>
  `<path id="${id}${n}" d="${path}"/>${turns.slice(1).map((t) => `<use href="#${id}${n}" transform="rotate(${t})"/>`).join('')}`).join('');

/** Fine lines that repeat in both directions, for the inside of the numbers. */
export function engraving(colour: string, width = 260, lines = 20, pitch = 4.6) {
  let paths = '';
  for (let k = -3; k < lines + 3; k++) {
    let d = '';
    for (let x = 0; x <= width; x += 5) {
      const a = (x / width) * 2 * Math.PI, b = (k / lines) * 2 * Math.PI;
      const y = (k + 0.5) * pitch + 8 * Math.sin(a + b) + 3.4 * Math.sin(3 * a - 2 * b) + 1.6 * Math.sin(6 * a + 3 * b);
      d += `${x ? 'L' : 'M'}${x} ${y.toFixed(2)}`;
    }
    paths += `<path d="${d}"/>`;
  }
  const height = lines * pitch;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}"><g fill="none" stroke="${colour}" stroke-width="1.25">${paths}</g></svg>`;
}
