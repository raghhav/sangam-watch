// Picks N side-by-side seats on a District seat map.
// Screen is at the bottom, so the back rows are at the top.
//   1. Only rows in the back half of the main seating (never close to the
//      screen); `depth` (default 0.5) sets how far forward it may go.
//   2. In each row, the "middle block": the block of seats crossing the row's
//      centre line, or the blocks on either side of a centre aisle. Blocks off
//      to one side (e.g. Kamala's Lounge rows) are never "middle". Every row is
//      limited to the same reach from the centre as the hall's middle blocks.
//   3. The pair closest to the centre wins, moving outward one seat at a time;
//      between equally central pairs, the one further back wins.
//   4. Couple seats sold together: one click selects the pair; never split pairs.
//   5. If no middle pair is free: pick nothing (unless allowSide is true).
// Returns {picked:{row, cls, seats, couple, middle, seatsFromCentre}, rows:[...]}.
window.__pickSeats = function (nSeats, nRows, clickIt, allowSide, depth) {
  depth = depth || 0.5;
  const spans = [...document.querySelectorAll(
    'span.available, span[class*="__disable"], span[class*="__blank"]')];
  const cells = spans.map(s => {
    const r = s.getBoundingClientRect();
    return {
      el: s, x: r.left + r.width / 2, y: Math.round(r.top + r.height / 2), w: r.width,
      kind: /__active/.test(s.className) || /^selected/i.test(s.getAttribute('aria-label') || '') ? 'S'
          : s.classList.contains('available') ? 'O' : (/__blank/.test(s.className) ? '_' : 'x'),
      label: s.getAttribute('aria-label') || '',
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
  const hallW = (maxX - minX) || 1, hallC = (minX + maxX) / 2;
  const median = a => { const s = [...a].sort((p, q) => p - q); return s[Math.floor(s.length / 2)]; };

  // One seat spacing for the whole hall (rows with only a few scattered seats would mislead).
  const allD = [];
  for (const r of rows) {
    const xs = r.cells.filter(c => c.kind !== '_').map(c => c.x);
    for (let k = 1; k < xs.length; k++) allD.push(xs[k] - xs[k - 1]);
  }
  const pitch = median(allD.length ? allD : [30]) || 30;

  // Per row: blocks (split at aisles), centre line and middle blocks.
  for (const r of rows) {
    const real = r.cells.filter(c => c.kind !== '_');
    const xs = real.map(c => c.x);
    r.p = pitch;
    const blocks = []; let cur = [], prevX = null;
    for (const c of r.cells) {
      if (c.kind === '_') { if (cur.length) blocks.push(cur); cur = []; prevX = null; continue; }
      if (prevX !== null && c.x - prevX > r.p * 1.5) { blocks.push(cur); cur = []; }
      cur.push(c); prevX = c.x;
    }
    if (cur.length) blocks.push(cur);
    r.blocks = blocks;
    const lo = xs[0], hi = xs[xs.length - 1];
    r.c = (hi - lo) >= 0.7 * hallW ? (lo + hi) / 2 : hallC;   // short side rows use the hall's centre
    const containing = blocks.find(b => b[0].x <= r.c && r.c <= b[b.length - 1].x);
    if (containing) r.mid = [containing];
    else {                                                  // centre aisle: the blocks either side
      const left = blocks.filter(b => b[b.length - 1].x < r.c).pop();
      const right = blocks.find(b => b[0].x > r.c);
      r.mid = [left, right].filter(b => b && Math.min(Math.abs(b[0].x - r.c),
                                                       Math.abs(b[b.length - 1].x - r.c)) <= 5 * r.p);
    }
  }
  // How far the middle block reaches from the centre, taken from rows whose middle
  // block crosses the centre line and that have aisles. Every row (incl. long rows
  // with no aisles, or rows with a centre aisle) is limited to that reach.
  const reachRows = rows.filter(r => r.blocks.length >= 2 && r.mid.length === 1 &&
                                     r.mid[0][0].x <= r.c && r.c <= r.mid[0][r.mid[0].length - 1].x);
  const reach = reachRows.length
    ? median(reachRows.map(r => Math.max(r.c - r.mid[0][0].x, r.mid[0][r.mid[0].length - 1].x - r.c)))
    : hallW / 4;

  // "Back half" is measured from the first row that has a middle block (side-only
  // rows like Kamala's Lounges don't use it up) to the front row.
  const firstMid = rows.find(r => r.mid.length) || rows[0];
  const limitY = firstMid.y + depth * (rows[rows.length - 1].y - firstMid.y);

  let best = null;
  const report = [];
  rows.forEach((r, ri) => {
    if (r.y > limitY) return;                            // too close to the screen
    const midSet = new Set(r.mid.flat());
    const inZone = c => Math.abs(c.x - r.c) <= reach + r.p * 0.6;
    const midCols = [...midSet].filter(inZone).map(c => (/column (\d+)/.exec(c.label) || [])[1]).filter(Boolean);
    report.push(`${r.cls} ${r.row}: middle cols ${midCols.length ? midCols[0] + '-' + midCols[midCols.length - 1] : 'none'}`);
    const cs = r.cells;
    for (let k = 0; k + nSeats <= cs.length; k++) {
      const grp = cs.slice(k, k + nSeats);
      if (!grp.every(c => c.kind === 'O')) continue;
      let together = true;
      for (let j = 1; j < grp.length; j++) if (grp[j].x - grp[j - 1].x > r.p * 1.5) together = false;
      if (!together) continue;
      const tags = grp.map(c => c.grp).join('');
      let clickEls;
      if (!/[LR]/.test(tags)) clickEls = grp.map(c => c.el);
      else if (/^(LR)+$/.test(tags)) clickEls = grp.filter(c => c.grp === 'L').map(c => c.el);  // one click per pair
      else continue;
      const inMiddle = grp.every(c => midSet.has(c) && inZone(c));
      if (!inMiddle && !allowSide) continue;
      const gx = grp.reduce((s, c) => s + c.x, 0) / grp.length;
      const fromCentre = Math.round(Math.abs(gx - r.c) / r.p);   // in seats
      const score = (inMiddle ? 0 : 1e6) + fromCentre * 1000 + ri;  // centre first, then back rows
      if (!best || score < best.score) best = {
        score, row: r.row, cls: r.cls, fromCentre, middle: inMiddle,
        seats: grp.map(c => c.label.replace(/\s+/g, ' ').trim()), els: clickEls, couple: /[LR]/.test(tags),
        printed: grp.map(c => (c.el.innerText || '').trim())
      };
    }
  });

  if (!best) return { picked: null, rows: report };
  if (clickIt) best.els.forEach(e => { e.scrollIntoView({ block: 'center' }); e.click(); });
  return {
    picked: { row: best.row, cls: best.cls, seats: best.seats, couple: best.couple,
              middle: best.middle, seatsFromCentre: best.fromCentre, printed: best.printed },
    rows: report
  };
};
