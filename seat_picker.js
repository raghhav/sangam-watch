// Picks N side-by-side seats on a District seat map.
// Rule: screen is at the bottom, so the back rows are at the top.
//   1. Skip back rows that have no free seats at all (e.g. blocked rows A, B).
//   2. Look at the next `nRows` rows, but never past the middle of the hall.
//   3. In those rows, find N free seats side by side (no aisle between them).
//   4. Prefer the middle block of seats (between the aisles) in any of those
//      rows; within it the row furthest back, then the pair closest to the
//      centre, moving outward. Side blocks only if every middle block is full.
// Returns {picked:{row, cls, offCenter, seats:[labels]}, considered:[...]} and,
// if clickIt is true, clicks those seats (selection only, no Proceed/Pay).
window.__pickSeats = function (nSeats, nRows, clickIt) {
  const spans = [...document.querySelectorAll(
    'span.available, span[class*="__disable"], span[class*="__blank"]')];
  const cells = spans.map(s => {
    const r = s.getBoundingClientRect();
    return {
      el: s, x: r.left + r.width / 2, y: Math.round(r.top + r.height / 2), w: r.width,
      kind: /__active/.test(s.className) || /^selected/i.test(s.getAttribute('aria-label') || '') ? 'S'
          : s.classList.contains('available') ? 'O' : (/__blank/.test(s.className) ? '_' : 'x'),
      label: s.getAttribute('aria-label') || '',
      // couple seats sold together: District marks the pair's left and right seat
      grp: /__leftGroupSeat/.test(s.className) ? 'L' : (/__rightGroupSeat/.test(s.className) ? 'R' : '')
    };
  }).filter(c => c.w > 0);
  if (!cells.length) return { error: 'no seat map on this page' };

  const rowsMap = new Map();
  for (const c of cells) {
    let key = [...rowsMap.keys()].find(k => Math.abs(k - c.y) < 6);
    if (key === undefined) { key = c.y; rowsMap.set(key, []); }
    rowsMap.get(key).push(c);
  }
  const rows = [...rowsMap.entries()].sort((a, b) => a[0] - b[0]).map(([y, cs]) => {
    cs.sort((a, b) => a.x - b.x);
    const lab = (cs.find(c => c.label) || {}).label || '';
    const m = /row ([^,]+),/.exec(lab), cm = /class ([^,]+),/.exec(lab);
    return { y, cells: cs, row: m ? m[1].trim() : '?', cls: cm ? cm[1].trim() : '' };
  }).filter(r => r.cells.some(c => c.kind !== '_'));
  if (!rows.length) return { error: 'no seat rows found' };

  const seats = cells.filter(c => c.kind !== '_');
  const minX = Math.min(...seats.map(c => c.x)), maxX = Math.max(...seats.map(c => c.x));
  const center = (minX + maxX) / 2, half = (maxX - minX) / 2 || 1;
  const midY = (rows[0].y + rows[rows.length - 1].y) / 2;

  let i = 0;
  while (i < rows.length && !rows[i].cells.some(c => c.kind === 'O')) i++;
  const cand = rows.slice(i, i + nRows);

  const pitchOf = r => {
    const xs = r.cells.filter(c => c.kind !== '_').map(c => c.x), d = [];
    for (let k = 1; k < xs.length; k++) d.push(xs[k] - xs[k - 1]);
    d.sort((a, b) => a - b);
    return d[Math.floor(d.length / 2)] || 30;
  };

  // Split a row into blocks separated by aisles (blank cells or wide gaps) and
  // return the block that holds the hall's centre line (or is nearest to it).
  const middleBlockOf = (r, p) => {
    const blocks = []; let cur = [], prevX = null;
    for (const c of r.cells) {
      if (c.kind === '_') { if (cur.length) blocks.push(cur); cur = []; prevX = null; continue; }
      if (prevX !== null && c.x - prevX > p * 1.5) { blocks.push(cur); cur = []; }
      cur.push(c); prevX = c.x;
    }
    if (cur.length) blocks.push(cur);
    let bestB = null, bestD = Infinity;
    for (const b of blocks) {
      const lo = b[0].x, hi = b[b.length - 1].x;
      const d = center < lo ? lo - center : center > hi ? center - hi : 0;
      if (d < bestD) { bestD = d; bestB = b; }
    }
    return new Set(bestB || []);
  };

  let best = null;
  cand.forEach((r, ri) => {
    if (r.y > midY) return;                      // front half of the hall: too close to the screen
    const p = pitchOf(r), cs = r.cells;
    const middle = middleBlockOf(r, p);
    for (let k = 0; k + nSeats <= cs.length; k++) {
      const grp = cs.slice(k, k + nSeats);
      if (!grp.every(c => c.kind === 'O')) continue;
      let together = true;
      for (let j = 1; j < grp.length; j++) if (grp[j].x - grp[j - 1].x > p * 1.5) together = false;
      if (!together) continue;
      // Don't split couple pairs: either all single seats, or whole pairs (L then R).
      const tags = grp.map(c => c.grp).join('');
      let clickEls;
      if (!/[LR]/.test(tags)) clickEls = grp.map(c => c.el);
      else if (/^(LR)+$/.test(tags)) clickEls = grp.filter(c => c.grp === 'L').map(c => c.el);  // one click per pair
      else continue;
      const gx = grp.reduce((s, c) => s + c.x, 0) / grp.length;
      const off = Math.abs(gx - center) / half;
      // Priority: middle block (any row) > side blocks; then back-most row; then closest to centre.
      const inMiddle = grp.every(c => middle.has(c));
      const score = (inMiddle ? 0 : 1000) + ri * 10 + off;
      if (!best || score < best.score) best = {
        score, row: r.row, cls: r.cls, off: +off.toFixed(2),
        seats: grp.map(c => c.label.replace(/\s+/g, ' ').trim()), els: clickEls,
        couple: /[LR]/.test(tags), middle: inMiddle
      };
    }
  });

  const considered = cand.map(r => `${r.cls} ${r.row}: ` + r.cells.map(c => c.kind).join(''));
  if (!best) return { picked: null, considered };
  if (clickIt) best.els.forEach(e => { e.scrollIntoView({ block: 'center' }); e.click(); });
  return { picked: { row: best.row, cls: best.cls, offCenter: best.off, seats: best.seats, couple: best.couple, middle: best.middle }, considered };
};
